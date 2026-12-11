"""Local operator console. No replay, score update, force-unlock or production defaults."""

import argparse
import json
import os
from pathlib import Path

from .adapter import XiyueAdapter
from .bindings import BindingError, resolve
from .ledger import ledger_path
from .transport import Offline


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("db", "project", "target"):
        ap.add_argument("--" + key, required=True)
    ap.add_argument("--mode", choices=("business", "model"), required=True)
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("status").add_argument("--run")
    for name in ("read-control", "read-request", "close-session"):
        sub.add_parser(name).add_argument("id")
    args = ap.parse_args(argv)
    db = Path(args.db)
    if not db.is_absolute() or not db.is_file() or not ledger_path(db).is_file():
        ap.error("须指定该环境现有中台库及配套回执账本；不会新建或猜测路径")
    os.environ["AI_EVAL_DB"] = str(db)
    try:
        a = XiyueAdapter(resolve(args.project, args.target, "xiyue." + args.mode))
        if args.action == "status":
            data = a.book.by_run(args.run) if args.run else a.book.receipts()
        elif args.action == "read-control":
            session = a.read_control(args.id)
            data = {"control_id": args.id, "state": "completed", "session": session}
        elif args.action == "read-request":
            r = a.read_request(args.id)
            data = {
                "request_id": args.id,
                "state": r.status,
                "trace_id": r.trace_id,
                "effects": r.extensions.get("xiyue", {}).get("effects"),
            }
        else:
            a.end_if_active(args.id)
            data = {"session_id": args.id, "closed": True}
    except (KeyError, ValueError, TimeoutError, Offline, BindingError) as exc:
        ap.exit(2, f"未确认：{exc}\n")
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
