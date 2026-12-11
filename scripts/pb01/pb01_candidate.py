"""PB-01 offline binding validation. Never publish yesterday's binding as a live target."""

import os
import sqlite3
import ssl
from contextlib import closing
from pathlib import Path

from pb01_lab import (
    ARCHIVE_MANIFEST,
    ARCHIVE_PROFILE,
    LAB,
    LEDGER,
    OLD,
    PROJECT,
    REVISION,
    RULES,
    TARGET,
    need,
    read,
    sha,
)


def check_candidate():
    # Only before application startup (or in the standalone preflight interpreter).
    # Use the existing loader and TLS context factory; never call verify/health/exchange.
    from app.adapters.xiyue.bindings import catalogue, leaf_identity
    from app.adapters.xiyue.protocol import digest
    from app.adapters.xiyue.transport import Channel
    from app.schemas import Task

    registry_key = "AI_EVAL_XIYUE_BINDINGS"
    runtime_key = "AI_EVAL_XIYUE_RUNTIME_IDS"
    previous = (os.environ[registry_key], os.environ[runtime_key])
    need(
        not catalogue() and not previous[1], "Expected sealed application configuration"
    )
    cfg = OLD / "field-bindings.json"
    manifest = OLD / "manifest.json"
    profile = OLD / "profile.json"
    need(
        sha(manifest) == ARCHIVE_MANIFEST and sha(profile) == ARCHIVE_PROFILE,
        "Archived runtime/profile changed",
    )
    (row,) = read(cfg)
    need(Path(row["manifest_file"]) == manifest, "Wrong manifest reference")
    expected = LAB / "pki/pending"
    expected_paths = [
        expected / "server-ca.pem",
        expected / "model-client.pem",
        LAB / "pki/model-client.key",
    ]
    need(
        [
            Path(row[k]).resolve(strict=True)
            for k in ("ca_file", "cert_file", "key_file")
        ]
        == expected_paths,
        "Wrong credential references",
    )
    try:
        os.environ[registry_key] = str(cfg)
        os.environ[runtime_key] = "librkllmrt.so"
        (b,) = catalogue()
        need(
            (
                b.project_id,
                b.target_id,
                b.revision,
                b.adapter,
                b.environment,
                b.base_url,
            )
            == (
                PROJECT,
                TARGET,
                REVISION,
                "xiyue.model",
                "pre002b-b0-slot",
                "https://192.168.1.180:18443/eval/v1",
            ),
            "Unexpected connection scope",
        )
        m = b.manifest
        pr = read(profile)
        need(
            m["runtime_id"] == "librkllmrt.so"
            and m["profile_sha256"] == ARCHIVE_PROFILE
            and m["parameters"] == pr["parameters"],
            "Profile does not match manifest",
        )
        fingerprints = [
            b.identity,
            leaf_identity(expected / "server.pem"),
            leaf_identity(expected / "server-ca.pem"),
        ]
        need(
            fingerprints
            == [
                "f906b5a1ac1fe42961fc84207019c0b6354b5c8f546ceca254a2b684b275b13c",
                "06aba5c4da7a280d2fc17adf08ed7693789e2fad85ea08565225fb724bc2da5b",
                "51738db20aea32c72f857e67a4df10246ec61b040e8375ff66662a3088c88ae9",
            ],
            "Pin mismatch",
        )
        ctx = Channel(
            b
        ).tls_context()  # local native load; returns no private key bytes
        need(
            ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname,
            "TLS verification is off",
        )
        with closing(sqlite3.connect(LEDGER.as_uri() + "?mode=ro", uri=True)) as c:
            need(
                c.execute(
                    "SELECT stamp FROM verified WHERE owner=? AND revision=?",
                    (b.owner, b.revision),
                ).fetchone()
                == (b.stamp,),
                "Archived binding stamp mismatch",
            )
            need(
                c.execute(
                    "SELECT digest FROM manifests WHERE owner=? AND manifest_id=?",
                    (b.owner, m["manifest_id"]),
                ).fetchone()
                == (digest(m),),
                "Archived manifest receipt mismatch",
            )
        result = {
            "source": "closed-window artifacts; not a new permit",
            "manifest_id": m["manifest_id"],
            "archived_hash": ARCHIVE_MANIFEST,
            "profile_hash": ARCHIVE_PROFILE,
            "runtime": m["runtime_id"],
            "runtime_sha256": m["runtime_sha256"],
            "adapter": b.adapter,
            "project": PROJECT,
            "target": TARGET,
            "revision": REVISION,
            "binding_stamp": b.stamp,
            "pins_client_server_ca": fingerprints,
            "local_tls_context_loaded": True,
            "request_or_handshake": False,
        }
    finally:
        os.environ[registry_key], os.environ[runtime_key] = previous
    need(not catalogue(), "Archived binding still visible after offline validation")
    # Pydantic validation only: no client key reserved, task submitted, or result fabricated.
    task = Task.model_validate(
        {
            "target_id": TARGET,
            "input": "三加五等于几？只回答数字。",
            "client_key": "offline-schema-example-not-for-submission",
            "metric_version_ids": list(RULES),
            "require_trace": True,
            "timeout_ms": 1000 * pr["timeout_s"],
        }
    )
    result.update(
        question=task.input,
        local_rule_versions=task.metric_version_ids,
        question_budget_ms=task.timeout_ms,
        trace_required=task.require_trace,
        registry_after_validation=[],
        dispatch_enabled=False,
    )
    return result
