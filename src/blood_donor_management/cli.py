"""Command-line interface for HemaCare Blood Donor Management."""

from __future__ import annotations

import argparse
import sys

from .config import AppConfig
from .database import DatabaseManager
from .seed import DEMO_USERS, seed_database
from .server import create_server
from .services import BloodBankService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blood-bank",
        description="HemaCare Blood Donor & Blood Bank Management System CLI",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Path to SQLite database file (defaults to data/blood_bank.db or BDM_DB_PATH).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Run the Blood Bank web application and REST API.")
    serve_p.add_argument("--host", default=None, help="Bind host (default 127.0.0.1).")
    serve_p.add_argument("--port", type=int, default=None, help="Bind port (default 8080).")
    serve_p.add_argument(
        "--seed",
        action="store_true",
        help="Seed demo staff accounts and clinical sample data if database is empty.",
    )

    sub.add_parser("seed", help="Initialize database schema and populate demo data.")
    sub.add_parser("expire-check", help="Scan inventory and mark expired blood units.")
    sub.add_parser("stats", help="Print blood bank inventory and donor readiness summary.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = AppConfig.from_env(
        db_path=args.db,
        host=getattr(args, "host", None),
        port=getattr(args, "port", None),
    )

    if args.command == "seed":
        db = DatabaseManager(config.db_path)
        res = seed_database(db)
        if res["seeded"]:
            print(
                f"Seeded {config.db_path}: {res['donors']} donors, {res['units']} blood units, "
                f"{res['camps']} camps, {res['requests']} requests."
            )
            print("Demo staff logins:")
            for username, full_name, role, pw in DEMO_USERS:
                print(f"  - {role:11s} | {username:11s} / {pw} ({full_name})")
        else:
            print(f"Skipped seeding ({res['reason']}).")
        return 0

    if args.command == "expire-check":
        db = DatabaseManager(config.db_path)
        db.initialize()
        service = BloodBankService(db)
        res = service.run_expiry_scan()
        print(f"Expiry check as of {res['as_of']}: marked {res['expired_count']} unit(s) Expired.")
        for u in res["expired_units"]:
            print(f"  - {u['unit_code']} ({u['blood_group']} {u['component']}, expired {u['expiry_date']})")
        return 0

    if args.command == "stats":
        db = DatabaseManager(config.db_path)
        db.initialize()
        service = BloodBankService(db)
        summary = service.get_dashboard_summary()
        k = summary["kpis"]
        print(f"HemaCare Summary (as of {summary['as_of']}):")
        print(f"  Donors   : {k['eligible_donors']} eligible / {k['total_donors']} total")
        print(
            f"  Inventory: {k['available_cleared_units']} cleared ready, "
            f"{k['pending_screening_units']} pending screening, {k['expiring_soon_units']} expiring <=7d"
        )
        print(f"  Requests : {k['open_requests']} open ({k['emergency_requests']} emergency)")
        print("  Stock by group:")
        for row in summary["inventory_by_group"]:
            print(
                f"    {row['blood_group']:3s}: {row['available_cleared']:2d} ready "
                f"[{row['stock_health']}] (pending={row['pending_screening']}, exp_soon={row['expiring_soon']})"
            )
        return 0

    if args.command == "serve":
        if args.seed:
            db = DatabaseManager(config.db_path)
            seed_res = seed_database(db)
            if seed_res["seeded"]:
                print(f"Seeded sample dataset into {config.db_path}")
        server = create_server(config)
        print(f"HemaCare Blood Bank server listening at http://{config.host}:{config.port}")
        print(f"Using database: {config.db_path}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down server...")
        finally:
            server.server_close()
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
