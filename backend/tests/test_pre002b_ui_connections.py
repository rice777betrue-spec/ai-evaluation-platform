"""Loopback-only contracts. Never contact a device or external model."""

import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4
import pytest
from test_http import API, server, migrated  # noqa: F401
from xiyue_fixture import wire, certs  # noqa: F401
from test_dev004b_integration import finished


def config(wire, **kw):
    return dict(
        name="web model",
        adapter="xiyue.model",
        base_url=wire.url,
        environment="offline-fixture",
        **kw,
    )


def credential(api, certs):
    data = dict(
        name="local test certificate",
        ca=(certs / "ca.pem").read_text(),
        cert=(certs / "model.pem").read_text(),
        key=(certs / "model.key").read_text(),
    )
    row = api.post("/connection-credentials", data)
    assert not any(
        x in json.dumps(row) for x in ("PRIVATE KEY", "BEGIN CERTIFICATE", "encrypted")
    )
    return row, data


def window(wire, **kw):
    now = datetime.now(timezone.utc)
    return dict(
        starts_at=(now - timedelta(seconds=1)).isoformat(),
        ends_at=(now + timedelta(minutes=3)).isoformat(),
        approval_reference="OFFLINE TEST ONLY",
        device_window_id="synthetic-window",
        readiness_note="loopback fixture, not a real observation",
        manifest=wire.manifests["model"],
        allowed_inputs=["only synthetic question"],
        **kw,
    )


def approve(api, dbpath, cid, body):
    operator = (Path(str(dbpath) + ".credentials") / "operator.key").read_text()
    r = api.c.post(
        api.base + "/connections/" + cid + "/windows",
        json=body,
        headers={**api.headers, "X-Eval-Operator": operator},
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]


def test_save_is_inert_project_scope_vault_and_crud(migrated, wire, certs):
    env, path = migrated
    with server(env, path) as http:
        a, b = API(http), API(http)
        row = a.post("/connections", config(wire))
        assert row["state"] == "draft"
        assert not wire.calls
        a.do("POST", f"/connections/{row['id']}/verify", {}, 409)
        assert not wire.calls
        cred, secret = credential(a, certs)
        b.do("PUT", f"/connections/{row['id']}", config(wire), 404)
        b.do("POST", "/connections", config(wire, credential_id=cred["id"]), 404)
        b.do("POST", "/connection-credentials", secret, 409)
        a.do("PUT", f"/connections/{row['id']}", config(wire, credential_id=cred["id"]))
        a.do("DELETE", "/connection-credentials/" + cred["id"], expect=409)
        a.do("POST", f"/connections/{row['id']}/windows", window(wire), 403)
        a.do(
            "POST",
            "/tasks",
            dict(
                target_id=row["target_id"],
                client_key=uuid4().hex,
                input="only synthetic question",
            ),
            409,
        )
        assert not wire.calls
        # SQL stores ciphertext, not private key. The key and the DB are separate backup assets.
        with sqlite3.connect(path) as db:
            encrypted = db.execute(
                "SELECT encrypted FROM connection_credentials"
            ).fetchone()[0]
            assert "PRIVATE KEY" not in encrypted and encrypted.startswith("gAAAA")
        a.do("DELETE", "/connections/" + row["id"])
        a.do("DELETE", "/connection-credentials/" + cred["id"])
        assert a.do("GET", "/connections") == []


def test_web_connection_full_offline_path_and_history_survives(migrated, wire, certs):
    env, path = migrated
    with server(env, path) as http:
        a = API(http)
        cred, _ = credential(a, certs)
        row = a.post("/connections", config(wire, credential_id=cred["id"]))
        cid = row["id"]
        tid = row["target_id"]
        approved = approve(a, path, cid, window(wire))
        assert not wire.calls  # approval and save are also inert
        a.do(
            "POST",
            "/tasks",
            dict(
                target_id=tid,
                client_key="before-verify",
                input="only synthetic question",
            ),
            409,
        )
        checked = a.do("POST", f"/connections/{cid}/verify", {})
        assert checked["state"] == "verified" and len(wire.calls) == 4
        a.do(
            "POST",
            "/tasks",
            dict(target_id=tid, client_key="out-of-scope", input="not approved"),
            409,
        )
        assert len(wire.calls) == 4
        mid = a.post(
            "/metrics",
            dict(
                name="observed",
                rule=dict(kind="behavior", value="xy.llm.generate", state="completed"),
            ),
        )["id"]
        run = a.do(
            "POST",
            "/tasks",
            dict(
                target_id=tid,
                client_key="one-question",
                input="only synthetic question",
                metric_version_ids=[mid],
            ),
            202,
        )
        report = finished(a, run["id"])
        assert (
            len(wire.posted) == 1 and report["run"]["source"] == "real"
        )  # protocol fixture enum, not device evidence
        assert (
            a.do(
                "POST",
                "/tasks",
                dict(
                    target_id=tid,
                    client_key="one-question",
                    input="only synthetic question",
                    metric_version_ids=[mid],
                ),
                202,
            )["id"]
            == run["id"]
        )
        a.do("POST", f"/tasks/{run['id']}/end-conversation", {})
        a.do("POST", f"/connections/{cid}/windows/{approved['id']}/revoke", {})
        previous = len(wire.calls)
        a.do("POST", f"/connections/{cid}/verify", {}, 409)
        assert len(wire.calls) == previous
        assert a.do("GET", f"/reports/tasks/{run['id']}")["run"]["source"] == "real"
        deleted = a.do("DELETE", "/connections/" + cid)
        assert deleted["deleted"] is False
        assert a.do("GET", f"/reports/tasks/{run['id']}")


def test_expired_window_bad_cert_and_invalid_endpoint(migrated, wire, certs):
    env, path = migrated
    with server(env, path) as http:
        a = API(http)
        cred, data = credential(a, certs)
        for url in (
            "http://127.0.0.1/eval/v1",
            "https://a:1/eval/v1?key=secret",
            "https://u:p@host/eval/v1",
        ):
            a.do("POST", "/connections", {**config(wire), "base_url": url}, 409)
        a.do(
            "POST",
            "/connection-credentials",
            {**data, "key": (certs / "business.key").read_text()},
            422,
        )
        row = a.post("/connections", config(wire, credential_id=cred["id"]))
        approve(a, path, row["id"], window(wire))
        with sqlite3.connect(path) as db:
            db.execute(
                "UPDATE connection_windows SET ends_at=?",
                ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),),
            )
            db.commit()
        a.do("POST", f"/connections/{row['id']}/verify", {}, 409)
        assert not wire.calls
