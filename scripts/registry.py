"""Migrate or explicitly seed the configured local InvoiceIQ database."""

import argparse
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from invoiceiq.registry.db import Database, RegistryError, configured_path
    from invoiceiq.registry.repository import Registry
    from invoiceiq.registry.seed import seed_demo

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "seed-demo"])
    args = parser.parse_args()
    try:
        database = Database(configured_path())
        try:
            if args.command == "seed-demo":
                print(
                    f"Inserted {seed_demo(Registry(database))} synthetic invoice records."
                )
            print(f"Local schema is current at {database.path}")
        finally:
            database.close()
    except (OSError, RegistryError, ValueError) as exc:
        parser.exit(2, f"Registry initialization failed: {exc}\n")
