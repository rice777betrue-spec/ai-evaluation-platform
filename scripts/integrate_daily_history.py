"""One-time additive import of the approved PRE-002B project. Does not send network requests.

Requires an offline destination at schema head. Retains every source ID and raw JSON.
Never replace the daily DB or copy secrets into the public delivery directory.
"""

import argparse
import json
import sqlite3
from pathlib import Path
from contextlib import closing
from hashlib import sha256
from filelock import FileLock
from app import models as m
from app.core.db import Session, engine
from app.services import connection_vault as vault

PID = "9ca0b51cad8e4dee94fd7f2a8be322fa"
TID = "47317d01bea347f6a36d6f1f3e062889"
RID = "39abf6123ee748a298ee2a97b02ea1c9"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lab", type=Path, required=True)
    parser.add_argument("--bindings", type=Path, required=True)
    parser.add_argument("--access", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    dest = Path(engine.url.database)
    assert dest.name == "platform.sqlite" and dest.parent.name == "runtime-8112"
    stats = {}
    with FileLock(str(dest) + ".server.lock", timeout=0):
        with (
            closing(sqlite3.connect(args.lab.as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(dest)) as dst,
        ):
            assert dst.execute(
                "select version_num from alembic_version"
            ).fetchone() == ("0013",)
            assert not dst.execute(
                "select 1 from runs where lifecycle in ('running','queued','paused','pausing','stopping')"
            ).fetchone()
            dst.execute("PRAGMA foreign_keys=ON")
            originals = {
                t.name: list(dst.execute("SELECT * FROM " + t.name))
                for t in m.Base.metadata.sorted_tables
            }
            with dst:
                for table in m.Base.metadata.sorted_tables:
                    name = table.name
                    if not src.execute(
                        "select 1 from sqlite_master where type='table' and name=?",
                        (name,),
                    ).fetchone():
                        continue
                    field = "id" if name == "projects" else "project_id"
                    cur = src.execute(f"SELECT * FROM {name} WHERE {field}=?", (PID,))
                    cols = [v[0] for v in cur.description]
                    records = cur.fetchall()
                    for row in records:
                        ident = row[cols.index("id")]
                        old = dst.execute(
                            f"SELECT * FROM {name} WHERE id=?", (ident,)
                        ).fetchone()
                        if old:
                            assert old == row, f"ID collision: {name}"
                        else:
                            dst.execute(
                                f"INSERT INTO {name} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                                row,
                            )
                    stats[name] = len(records)
                for name, rows in originals.items():
                    assert set(rows).issubset(
                        set(dst.execute("SELECT * FROM " + name))
                    ), name
                assert not dst.execute("PRAGMA foreign_key_check").fetchall()
        # Keep dispatch/identity receipts so old IDs can never be replayed as new work.
        old_ledger = Path(str(args.lab) + ".xiyue-ledger.sqlite3")
        new_ledger = Path(str(dest) + ".xiyue-ledger.sqlite3")
        if old_ledger.exists():
            with closing(
                sqlite3.connect(old_ledger.as_uri() + "?mode=ro", uri=True)
            ) as src:
                assert not src.execute(
                    "select 1 from sessions where active=1"
                ).fetchone()
                assert not src.execute(
                    "select 1 from controls where state='open'"
                ).fetchone()
                if new_ledger.exists():
                    with sqlite3.connect(new_ledger) as check:
                        assert (
                            check.execute("select count(*) from requests").fetchone()
                            == src.execute("select count(*) from requests").fetchone()
                        ), "Existing ledger must be reviewed, never replaced"
                else:
                    with closing(sqlite3.connect(new_ledger)) as dst:
                        src.backup(dst)
        with Session() as db:
            from sqlalchemy import select

            prior = db.scalar(select(m.ProductConnection).filter_by(target_id=TID))
            if not prior:
                cfg = next(
                    x
                    for x in json.loads(args.bindings.read_text("utf-8"))
                    if x["project_id"] == PID and x["target_id"] == TID
                )
                material = {
                    k: Path(cfg[k + "_file"]).read_text("ascii")
                    for k in ("ca", "cert", "key")
                }
                public = vault.validate_mtls(**material)
                public["ca_digest"] = sha256(material["ca"].encode()).hexdigest()
                cred = m.ConnectionCredential(
                    project_id=PID,
                    name="B0 独立模型 · 原专用 mTLS 证书",
                    kind="mtls",
                    public=public,
                    encrypted=vault.protect(PID, material),
                )
                db.add(cred)
                db.flush()
                snap = db.get(m.Run, RID).snapshot
                db.add(
                    m.ProductConnection(
                        project_id=PID,
                        target_id=TID,
                        credential_id=cred.id,
                        enabled=True,
                        config=dict(
                            base_url=cfg["base_url"],
                            environment=cfg["environment"],
                            revision=cfg["revision"],
                            suggested_timeout_ms=cfg.get("suggested_timeout_ms", 30000),
                        ),
                        verified=dict(
                            window_id=None,
                            version=snap["target"]["xiyue"],
                            capabilities=snap["target"]["capabilities"],
                            historical_only=True,
                        ),
                        check_state="historical",
                        check_message="上次独立模型单题已验证；本轮无设备窗口，未连接设备。",
                    )
                )
                business = m.Target(
                    project_id=PID,
                    name="西月小夜灯 · 完整业务（待真机验证）",
                    adapter="xiyue.business",
                )
                db.add(business)
                db.flush()
                db.add(
                    m.ProductConnection(
                        project_id=PID,
                        target_id=business.id,
                        enabled=True,
                        config=dict(
                            base_url=cfg["base_url"],
                            environment="business-dedicated-pending",
                            revision="web-business-draft",
                            suggested_timeout_ms=30000,
                        ),
                        check_state="unverified",
                        check_message="注册准备已保存；业务证书、隔离环境及实际业务能力尚待核验。",
                    )
                )
                db.commit()
        # Expose legacy local objects in the same web manager without changing their IDs.
        with Session() as db:
            from sqlalchemy import select

            for t in db.scalars(select(m.Target)):
                if t.adapter.startswith("mock.") and not db.scalar(
                    select(m.ProductConnection.id).filter_by(target_id=t.id)
                ):
                    db.add(
                        m.ProductConnection(
                            project_id=t.project_id,
                            target_id=t.id,
                            enabled=True,
                            config=dict(
                                base_url="",
                                environment="local-simulation",
                                revision="legacy-local",
                                suggested_timeout_ms=1000,
                            ),
                            check_state="unverified",
                            check_message="本机模拟对象，非真实产品。",
                        )
                    )
            db.commit()
        # A project token is only copied to an ACL-protected LOCAL access file; never a URL/log/source archive.
        access = json.loads(args.access.read_text("utf-8"))
        assert access["project_id"] == PID
        folder = Path(__import__("os").environ["LOCALAPPDATA"]) / "AI-Eval-Access/8112"
        vault.private_directory(folder)
        (folder / "project-access.json").write_text(
            json.dumps(
                {**access, "origin": "http://127.0.0.1:8112"},
                ensure_ascii=False,
                indent=2,
            ),
            "utf-8",
        )
    args.evidence.write_text(
        json.dumps(
            dict(
                imported_project=PID,
                real_run=RID,
                source=str(args.lab),
                destination=str(dest),
                imported_counts=stats,
                old_rows_preserved=True,
                device_requests=0,
                windows_enabled=0,
            ),
            ensure_ascii=False,
            indent=2,
        ),
        "utf-8",
    )


if __name__ == "__main__":
    main()
