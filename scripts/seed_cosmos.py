#!/usr/bin/env python3
"""Seed Cosmos DB with customers and products (idempotent: re-running resets catalog and customers).

Needs COSMOS_ENDPOINT and COSMOS_KEY (see scripts/.env created by deploy.sh).
Orders are NOT touched, so existing order history survives a re-seed. Use --reset-orders to wipe them.
"""
import json
import os
import sys
from pathlib import Path

from azure.cosmos import CosmosClient

ROOT = Path(__file__).resolve().parent.parent / "database" / "seed"


def main() -> None:
    client = CosmosClient(os.environ["COSMOS_ENDPOINT"], credential=os.environ["COSMOS_KEY"])
    db = client.get_database_client(os.environ.get("COSMOS_DATABASE", "orderdb"))

    for name, file in (("customers", "customers.json"), ("products", "products.json")):
        container = db.get_container_client(name)
        for doc in json.loads((ROOT / file).read_text(encoding="utf-8")):
            container.upsert_item(doc)
        print(f"seeded {name}")

    products = db.get_container_client("products")
    for marker in products.query_items("SELECT c.id FROM c WHERE c.type = 'inventoryDeduction'", partition_key="catalog"):
        products.delete_item(marker["id"], partition_key="catalog")  # forget old deductions so tests can be re-run

    if "--reset-orders" in sys.argv:
        orders = db.get_container_client("orders")
        for o in orders.query_items("SELECT c.id FROM c", enable_cross_partition_query=True):
            orders.delete_item(o["id"], partition_key=o["id"])
        print("orders cleared")


if __name__ == "__main__":
    main()
