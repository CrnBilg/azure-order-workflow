#!/usr/bin/env python3
"""T10 helper: change a product price. Usage: change_price.py P100 30.00"""
import os
import sys

from azure.cosmos import CosmosClient

pid, price = sys.argv[1], float(sys.argv[2])
client = CosmosClient(os.environ["COSMOS_ENDPOINT"], credential=os.environ["COSMOS_KEY"])
products = client.get_database_client(os.environ.get("COSMOS_DATABASE", "orderdb")).get_container_client("products")
products.patch_item(pid, partition_key="catalog", patch_operations=[{"op": "set", "path": "/unitPrice", "value": price}])
print(f"{pid} unitPrice -> {price}")
