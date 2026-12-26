"""F6 ConfirmAndUpdateInventory: decrement stock exactly once, atomically, then confirm the order.

One Cosmos DB transactional batch in the 'catalog' partition contains:
  op 0  create  deduction-<orderId> marker   -> 409 if this order was already deducted (idempotency)
  op 1+ patch   stock -= qty  only if stock >= qty (filter predicate) -> 412 if not enough left
Either every operation commits or none does, so two orders racing for the last unit cannot both win.
"""
import azure.functions as func
from azure.cosmos import exceptions

from shared import db
from shared.db import CATALOG_PK
from shared.http import BadRequest, handler, read_json, require, respond, utcnow

bp = func.Blueprint()


@bp.route(route="ConfirmAndUpdateInventory", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def ConfirmAndUpdateInventory(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "orderId")
    oid = body["orderId"]
    orders = db.orders()
    try:
        order = orders.read_item(oid, partition_key=oid)
    except exceptions.CosmosResourceNotFoundError as exc:
        raise BadRequest(f"order {oid} not registered") from exc

    if order["status"] == "CONFIRMED":
        return respond({"orderId": oid, "status": "CONFIRMED", "idempotentReplay": True})
    if (order.get("payment") or {}).get("status") != "CAPTURED":
        raise BadRequest(f"order {oid} has no captured payment")

    now = utcnow()
    marker = {"id": f"deduction-{oid}", "pk": CATALOG_PK, "type": "inventoryDeduction", "orderId": oid,
              "items": [{"productId": i["productId"], "quantity": i["quantity"]} for i in order["items"]],
              "createdAt": now}
    batch = [("create", (marker,))]
    for item in order["items"]:
        qty = int(item["quantity"])
        batch.append(("patch", (item["productId"], [{"op": "incr", "path": "/stock", "value": -qty}]),
                      {"filter_predicate": f"FROM c WHERE c.stock >= {qty}"}))

    already = False
    try:
        db.products().execute_item_batch(batch_operations=batch, partition_key=CATALOG_PK)
    except exceptions.CosmosBatchOperationError as exc:
        idx = exc.error_index
        code = exc.operation_responses[idx].get("statusCode") if exc.operation_responses else exc.status_code
        if idx == 0 and code == 409:
            already = True  # a previous attempt already deducted stock for this order: do not deduct again
        elif code in (412, 404):
            product = order["items"][idx - 1]["productId"]
            return respond({"orderId": oid, "status": "OUT_OF_STOCK", "productId": product,
                            "reason": "OUT_OF_STOCK_AT_CONFIRMATION"}, 409)
        else:
            raise

    ops = [{"op": "set", "path": "/status", "value": "CONFIRMED"},
           {"op": "set", "path": "/processedAt", "value": now},
           {"op": "set", "path": "/inventoryDeductedAt", "value": now},
           {"op": "add", "path": "/history/-", "value": {"at": now, "status": "CONFIRMED",
                                                          "by": "ConfirmAndUpdateInventory"}}]
    orders.patch_item(oid, partition_key=oid, patch_operations=ops)
    return respond({"orderId": oid, "status": "CONFIRMED", "totalAmount": order["totalAmount"],
                    "inventoryAlreadyDeducted": already, "idempotentReplay": False})
