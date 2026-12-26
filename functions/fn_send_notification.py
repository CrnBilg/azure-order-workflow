"""F7 SendNotification: simulated customer notification.

The notification result is stored on the order. A failure returns 502 so Logic Apps retries only
THIS action; payment is never repeated and the order stays CONFIRMED.
"""
import azure.functions as func
from azure.cosmos import exceptions

from shared import db
from shared.http import BadRequest, handler, read_json, require, respond, utcnow
from shared.simulators import notification_fails

bp = func.Blueprint()


@bp.route(route="SendNotification", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def SendNotification(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "orderId")
    oid = body["orderId"]
    orders = db.orders()
    try:
        order = orders.read_item(oid, partition_key=oid)
    except exceptions.CosmosResourceNotFoundError as exc:
        raise BadRequest(f"order {oid} not registered") from exc

    note = order.get("notification") or {}
    if note.get("status") == "SENT":
        return respond({"orderId": oid, "status": "SENT", "idempotentReplay": True})

    now = utcnow()
    attempts = int(note.get("attempts", 0)) + 1
    if order["status"] == "CONFIRMED":
        message = (f"Dear customer {order['customerId']}, your order {oid} is confirmed. "
                   f"Total charged: ${order['totalAmount']:.2f}.")
    else:
        message = (f"Dear customer {order.get('customerId')}, your order {oid} could not be completed "
                   f"({order.get('rejectionReason', order['status'])}).")

    if notification_fails(order.get("testNotificationBehaviour", "SUCCESS")):
        orders.patch_item(oid, partition_key=oid, patch_operations=[
            {"op": "set", "path": "/notification",
             "value": {"status": "FAILED", "attempts": attempts, "lastAttemptAt": now,
                       "lastError": "EMAIL_PROVIDER_UNAVAILABLE", "message": message}}])
        return respond({"orderId": oid, "status": "FAILED", "attempt": attempts}, 502)

    orders.patch_item(oid, partition_key=oid, patch_operations=[
        {"op": "set", "path": "/notification",
         "value": {"status": "SENT", "channel": "EMAIL (simulated)", "attempts": attempts,
                   "sentAt": now, "message": message}}])
    return respond({"orderId": oid, "status": "SENT", "message": message})
