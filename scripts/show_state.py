#!/usr/bin/env python3
"""Print customers, products (stock/price) and orders: use for the video and to fill the test results."""
import json
import os
import sys

from azure.cosmos import CosmosClient

client = CosmosClient(os.environ["COSMOS_ENDPOINT"], credential=os.environ["COSMOS_KEY"])
db = client.get_database_client(os.environ.get("COSMOS_DATABASE", "orderdb"))

print("== products")
for p in db.get_container_client("products").query_items("SELECT c.id, c.name, c.unitPrice, c.stock FROM c WHERE c.type='product' ORDER BY c.id", partition_key="catalog"):
    print(f"  {p['id']:6} {p['name']:26} price={p['unitPrice']:>8} stock={p['stock']}")
print("== orders")
rows = list(db.get_container_client("orders").query_items(
    "SELECT c.id, c.orderId, c.customerId, c.status, c.totalAmount, c.rejectionReason, c.processedAt FROM c ORDER BY c.receivedAt",
    enable_cross_partition_query=True))
for o in rows:
    print(f"  {o['id'][:34]:34} {o.get('customerId') or '-':9} {o['status']:15} total={o.get('totalAmount')} reason={o.get('rejectionReason')}")
if len(sys.argv) > 1:
    oid = sys.argv[1]
    print(f"== full document {oid}")
    print(json.dumps(db.get_container_client("orders").read_item(oid, partition_key=oid), indent=2, default=str))
