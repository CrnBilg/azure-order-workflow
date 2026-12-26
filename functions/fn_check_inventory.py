"""F3 CheckInventory: called once per order line by the For each (Map) loop.

Read-only, advisory check. The authoritative, race-safe stock decrement happens later in
ConfirmAndUpdateInventory with a conditional transactional batch.
"""
import azure.functions as func
from azure.cosmos import exceptions

from shared import db
from shared.db import CATALOG_PK
from shared.http import BadRequest, handler, read_json, require, respond

bp = func.Blueprint()


@bp.route(route="CheckInventory", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def CheckInventory(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "productId", "quantity")
    pid, qty = body["productId"], body["quantity"]
    if not isinstance(qty, int) or qty < 1:
        raise BadRequest("quantity must be a positive integer")
    try:
        product = db.products().read_item(pid, partition_key=CATALOG_PK)
    except exceptions.CosmosResourceNotFoundError:
        return respond({"productId": pid, "requested": qty, "exists": False, "available": False,
                        "reason": "PRODUCT_NOT_FOUND"})
    stock = int(product.get("stock", 0))
    active = product.get("active", True)
    available = active and stock >= qty
    reason = None if available else ("PRODUCT_INACTIVE" if not active else "INSUFFICIENT_STOCK")
    return respond({"productId": pid, "requested": qty, "exists": True, "inStock": stock,
                    "available": available, "reason": reason})
