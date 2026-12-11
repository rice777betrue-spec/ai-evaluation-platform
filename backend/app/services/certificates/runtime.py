"""Opt-in renewal worker; starts only after an approved enrollment installation."""

import json
import os
import sqlite3
from pathlib import Path
from threading import Event, Thread

from cryptography.fernet import InvalidToken
from filelock import FileLock, Timeout

from . import pki
from .coordinator import Coordinator
from .managed import store as managed_store
from .signer import LocalSigner
from .transport import Transport

HEALTH = {"state": "not_started", "error": None}


def scheduler_health():
    return dict(HEALTH)


class DeploymentTransport:
    def __init__(self, store, deployments, private_dir):
        self.store, self.deployments, self.private_dir = store, deployments, private_dir
        self.selected = None

    def credential(self, enrollment):
        try:
            return self.store.current(enrollment)["material"]
        except pki.CertificateError:
            e = self.store.enrollment(enrollment)
            pki.require(e["state"] == "active")
            # Only an already-signed, saved candidate may recover an interrupted
            # maintenance rotation after the old leaf expires. Never generate anew.
            with self.store.tx() as db:
                row = db.execute(
                    "SELECT id FROM rotations WHERE enrollment=? AND phase IN ('commit_sent','peer_active','proven','confirmed')",
                    (enrollment,),
                ).fetchone()
            pki.require(row is not None, "maintenance identity unavailable")
            material = self.store.job(row["id"])["material"]
            self.not_revoked(enrollment, material["candidate"])
            self.store.material_public(
                material, e["policy"], csr=material["csr"], renewal=True
            )
            return material

    def not_revoked(self, enrollment, generation):
        with self.store.tx() as db:
            row = db.execute(
                "SELECT state FROM generations WHERE enrollment=? AND generation=?",
                (enrollment, generation),
            ).fetchone()
        pki.require(
            row is None or row["state"] not in ("revoked", "retired"),
            "candidate is no longer authorized",
        )

    def pins(self, enrollment):
        e = self.store.enrollment(enrollment)
        pki.require(e["state"] == "active")
        pins = []
        try:
            pins.append(self.store.current(enrollment)["public"]["fingerprint"])
        except pki.CertificateError:
            pass
        with self.store.tx() as db:
            jobs = db.execute(
                "SELECT id FROM rotations WHERE enrollment=? AND phase IN ('signed','commit_sent','peer_active','proven','confirmed','local_active')",
                (enrollment,),
            ).fetchall()
        for row in jobs:
            material = self.store.job(row["id"])["material"]
            self.not_revoked(enrollment, material["candidate"])
            self.store.material_public(
                material, e["policy"], csr=material["csr"], renewal=True
            )
            pins.append(pki.fingerprint(pki.certs(material["cert"])[0]))
        return pins

    def request(self, method, path, body=None, **kwargs):
        config = self.deployments[self.selected]
        transport = Transport(
            config["base_url"],
            lambda: self.credential(config["maintenance"]),
            self.private_dir,
            lambda: self.pins(config["server"]),
        )
        return transport.request(method, path, body, **kwargs)


class RenewalWorker:
    def __init__(self, config, store=None):
        self.config = config
        self.store = store or managed_store()
        self.stop = Event()
        self.thread = Thread(target=self.run, name="certificate-renewal", daemon=True)

    def run_once(self):
        from app.services.connection_vault import root

        # Entire deployment is serialized, including management/server credentials.
        with FileLock(str(self.store.path) + ".worker.lock", timeout=0):
            deployments = self.config["deployments"]
            result = {}
            for deployment, config in deployments.items():
                transport = DeploymentTransport(self.store, deployments, root())
                transport.selected = deployment
                signer = LocalSigner(
                    config["signer_address"], config["signer_auth_file"]
                )
                coordinator = Coordinator(self.store, transport, signer)
                # One configured deployment at a time; never sends its maintenance
                # identity to another device from the global due list.
                result[deployment] = coordinator.tick(deployment_id=deployment)
            return result

    def run(self):
        # Enrollment next_check supplies the persisted 12h/1h cadence; minute wakeups
        # are local only. No eval health or model ready condition is consulted.
        while not self.stop.is_set():
            try:
                self.run_once()
                HEALTH.update(state="running", error=None)
            except (
                OSError,
                ValueError,
                sqlite3.Error,
                Timeout,
                InvalidToken,
                KeyError,
            ):
                HEALTH.update(state="failed", error="renewal_worker_unavailable")
            self.stop.wait(60)


def start():
    file = os.environ.get("AI_EVAL_CERT_RENEWAL_CONFIG")
    if not file:
        HEALTH.update(state="not_installed", error=None)
        return None
    try:
        config = json.loads(Path(file).read_text("utf-8"))
        pki.require(config.get("version") == 1 and config.get("enabled") is True)
        pki.require(
            isinstance(config.get("deployments"), dict) and config["deployments"]
        )
        worker = RenewalWorker(config)
        for deployment, entry in config["deployments"].items():
            for role in ("maintenance", "server"):
                enrolled = worker.store.enrollment(entry[role])
                pki.require(
                    enrolled["policy"]["role"] == role
                    and enrolled["policy"]["deployment_id"] == deployment
                )
        HEALTH.update(state="starting", error=None)
        worker.thread.start()
        return worker
    except (OSError, ValueError, sqlite3.Error, InvalidToken, KeyError):
        # Historical UI must remain available even when renewal cannot start.
        HEALTH.update(state="failed", error="renewal_start_failed")
        return None
