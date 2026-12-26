"""Cosmos DB access. Connection settings come from app settings, never from code."""
import functools
import os

from azure.cosmos import CosmosClient

CATALOG_PK = "catalog"  # every product + inventory-deduction marker lives in this logical partition


@functools.lru_cache(maxsize=1)
def _database():
    client = CosmosClient(os.environ["COSMOS_ENDPOINT"], credential=os.environ["COSMOS_KEY"])
    return client.get_database_client(os.environ.get("COSMOS_DATABASE", "orderdb"))


def customers():
    return _database().get_container_client("customers")


def products():
    return _database().get_container_client("products")


def orders():
    return _database().get_container_client("orders")


def public(doc: dict) -> dict:
    """Strip Cosmos system properties before returning a document to the workflow."""
    return {k: v for k, v in doc.items() if not k.startswith("_")}
