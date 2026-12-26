"""F4 CalculateTotal: read current unit prices from Cosmos DB, apply discount and delivery rules,
and freeze the result (unit price at purchase time) on the order document (T10)."""
import azure.functions as func
from azure.cosmos import exceptions

from shared import db
from shared.db import CATALOG_PK
from shared.http import BadRequest, handler, read_json, require, respond, utcnow
from shared.pricing import price_order

bp = func.Blueprint()
FROZEN = {"PAYMENT_CAPTURED", "CONFIRMED", "REJECTED", "NEEDS_REVIEW"}


@bp.route(route="CalculateTotal", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def CalculateTotal(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "orderId")
    oid = body["orderId"]
    try:
        order = db.orders().read_item(oid, partition_key=oid)
    except exceptions.CosmosResourceNotFoundError as exc:
        raise BadRequest(f"order {oid} not registered") from exc

    keys = ("items", "subtotal", "discount", "deliveryCharge", "totalAmount", "currency")
    if order["status"] in FROZEN:
        # Once money has moved the amount is immutable; return the stored snapshot.
        return respond({"orderId": oid, "frozen": True, **{k: order.get(k) for k in keys}})

    ids = [i["productId"] for i in order["items"]]
    rows = db.products().query_items(
        "SELECT c.id, c.name, c.unitPrice FROM c WHERE c.type = 'product' AND ARRAY_CONTAINS(@ids, c.id)",
        parameters=[{"name": "@ids", "value": ids}], partition_key=CATALOG_PK)
    catalog = {r["id"]: r for r in rows}
    missing = [p for p in ids if p not in catalog]
    if missing:
        raise BadRequest(f"unknown product(s): {missing}")

    lines = [{"productId": i["productId"], "productName": catalog[i["productId"]]["name"],
              "quantity": i["quantity"], "unitPrice": catalog[i["productId"]]["unitPrice"]}
             for i in order["items"]]
    pricing = price_order(lines, order["deliveryType"])
    now = utcnow()
    ops = [{"op": "set", "path": f"/{k}", "value": pricing[k]} for k in keys]
    ops += [{"op": "set", "path": "/status", "value": "PRICED"}, {"op": "set", "path": "/pricedAt", "value": now},
            {"op": "add", "path": "/history/-", "value": {"at": now, "status": "PRICED", "by": "CalculateTotal"}}]
    db.orders().patch_item(oid, partition_key=oid, patch_operations=ops)
    return respond({"orderId": oid, "frozen": False, **pricing})
