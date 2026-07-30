"""Точка входа: python3 -m lidgen server|worker|add-client|add-source|report"""
from __future__ import annotations

import sys

from .config import load_config
from .db import DB, init_db


def main() -> None:
    cfg = load_config()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "server"

    if cmd == "server":
        from .server import run
        run(cfg)
    elif cmd == "worker":
        from .worker import run
        run(cfg)
    elif cmd == "add-client":
        # add-client KEY NAME B24_BASE_URL B24_WEBHOOK [B24_OUT_TOKEN]
        init_db(cfg.db_path)
        db = DB(cfg.db_path)
        a = sys.argv[2:]
        db.execute(
            "INSERT INTO clients(client_key, name, b24_base_url, b24_webhook, b24_out_token, created_at)"
            " VALUES(?,?,?,?,?, strftime('%s','now'))",
            (a[0], a[1] if len(a) > 1 else "", a[2] if len(a) > 2 else "",
             a[3] if len(a) > 3 else "", a[4] if len(a) > 4 else ""))
        print(f"client added: {a[0]}")
    elif cmd == "add-source":
        # add-source CLIENT_KEY SOURCE_TYPE TOKEN [FIELD_MAP_JSON]
        init_db(cfg.db_path)
        db = DB(cfg.db_path)
        a = sys.argv[2:]
        cl = db.get_client_by_key(a[0])
        if not cl:
            print(f"no client {a[0]}"); sys.exit(1)
        db.execute(
            "INSERT INTO sources(client_id, source_type, token, field_map) VALUES(?,?,?,?)",
            (cl["id"], a[1], a[2], a[3] if len(a) > 3 else "{}"))
        print(f"source added: {a[1]} for {a[0]}")
    elif cmd == "report":
        # report CLIENT_KEY — отчёт по лидгенам за 7 дней
        init_db(cfg.db_path)
        db = DB(cfg.db_path)
        a = sys.argv[2:]
        cl = db.get_client_by_key(a[0])
        if not cl:
            print(f"no client {a[0]}"); sys.exit(1)
        week = 7 * 86400
        import time as _t
        rows = db.query(
            "SELECT source_name, action, COUNT(*) c FROM leads_log"
            " WHERE client_id=? AND ts>? GROUP BY source_name, action",
            (cl["id"], int(_t.time()) - week))
        print(f"=== lidGen отчёт: {cl['name']} (7 дней) ===")
        agg = {}
        for r in rows:
            agg.setdefault(r["source_name"], {})[r["action"]] = r["c"]
        for src, acts in agg.items():
            print(f"  {src}: " + ", ".join(f"{k}={v}" for k, v in sorted(acts.items())))
    else:
        print(f"unknown command: {cmd}")
        sys.exit(2)


if __name__ == "__main__":
    main()
