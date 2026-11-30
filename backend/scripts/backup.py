import argparse
import json
import sqlite3

from backend.app.backups import Backups, inspect
from backend.app.config import PROJECT_ROOT
from backend.app.jobs_api import DATABASE_PATH


def main():
    parser = argparse.ArgumentParser(description="Local database-only backup and offline recovery")
    parser.add_argument("action",choices=["create","list","verify","preview","restore"])
    parser.add_argument("--name")
    parser.add_argument("--confirm")
    parser.add_argument("--keep",type=int,help="After creating a backup, retain this many newest snapshots.")
    args = parser.parse_args()
    store = Backups(DATABASE_PATH,PROJECT_ROOT / "data/backups")
    try:
        if args.action == "create":
            result = store.create(args.keep)
        elif args.action == "list":
            result = store.list()
        elif args.action == "verify":
            result = inspect(store.resolve(args.name or ""))
        elif args.action == "preview":
            result = store.preview(args.name or "")
        else:
            result = store.restore(args.name or "",args.confirm)
    except (ValueError,OSError,RuntimeError,sqlite3.Error) as exc:
        parser.exit(1,str(exc)+"\n")
    print(json.dumps(result,indent=2))


if __name__ == "__main__":
    main()

