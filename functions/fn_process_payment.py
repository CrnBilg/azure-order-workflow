"""F5 ProcessPayment: simulated payment gateway with an idempotency key.

200 = captured (or already captured earlier: replay, no second charge)
503 = temporary failure -> Logic Apps retry policy retries
402 = permanent failure (declined) -> not retried, order rejected
"""

import azure.functions as func
from azure.cosmos import exceptions

from shared import db
from shared.http import BadRequest, handler, read_json, require, respond, utcnow
from shared.simulators import payment_outcome, transaction_id

bp = func.Blueprint()


@bp.route(route="ProcessPayment", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def ProcessPayment(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "orderId")
    oid = body["orderId"]
    key = body.get("idempotencyKey") or oid
    container = db.orders()
    try:
        order = container.read_item(oid, partition_key=oid)
    except exceptions.CosmosResourceNotFoundError as exc:
        raise BadRequest(f"order {oid} not registered") from exc

    payment = order.get("payment") or {}
    if payment.get("status") == "CAPTURED":
        return respond({"orderId": oid, "status": "CAPTURED", "transactionId": payment["transactionId"],
                        "amount": payment["amount"], "idempotentReplay": True})
    if payment.get("status") == "DECLINED":
        return respond({"orderId": oid, "status": "DECLINED", "idempotentReplay": True}, 402)
    if order["status"] != "PRICED":
        raise BadRequest(f"order {oid} is {order['status']}, payment requires PRICED")

    attempt = int(payment.get("attempts", 0)) + 1
    now = utcnow()
    outcome = payment_outcome(order.get("testPaymentBehaviour", "SUCCESS"), attempt)
    base = [{"op": "set", "path": "/payment", "value": {**payment, "attempts": attempt, "lastAttemptAt": now,
                                                           "idempotencyKey": key, "status": "PENDING"}}]

    if outcome == "TEMPORARY":
        base[0]["value"]["lastError"] = "GATEWAY_UNAVAILABLE"
        container.patch_item(oid, partition_key=oid, patch_operations=base)
        return respond({"orderId": oid, "status": "TEMPORARY_FAILURE", "attempt": attempt,
                        "retryable": True}, 503)

    if outcome == "DECLINED":
        base[0]["value"].update(status="DECLINED", lastError="CARD_DECLINED")
        container.patch_item(oid, partition_key=oid, patch_operations=base)
        return respond({"orderId": oid, "status": "DECLINED", "attempt": attempt, "retryable": False}, 402)

    txn = transaction_id(key)
    base[0]["value"].update(status="CAPTURED", transactionId=txn, amount=order["totalAmount"],
                            method=order["paymentMethod"], capturedAt=now)
    ops = base + [{"op": "set", "path": "/status", "value": "PAYMENT_CAPTURED"},
                  {"op": "add", "path": "/history/-",
                   "value": {"at": now, "status": "PAYMENT_CAPTURED", "by": "ProcessPayment", "attempt": attempt}}]
    try:
        # Only one writer can move PRICED -> PAYMENT_CAPTURED, so a concurrent duplicate call cannot double charge.
        container.patch_item(oid, partition_key=oid, patch_operations=ops,
                             filter_predicate="FROM c WHERE c.status = 'PRICED'")
    except exceptions.CosmosAccessConditionFailedError:
        current = container.read_item(oid, partition_key=oid).get("payment") or {}
        if current.get("status") == "CAPTURED":
            return respond({"orderId": oid, "status": "CAPTURED", "transactionId": current["transactionId"],
                            "amount": current["amount"], "idempotentReplay": True})
        raise
    return respond({"orderId": oid, "status": "CAPTURED", "transactionId": txn,
                    "amount": order["totalAmount"], "attempt": attempt, "idempotentReplay": False})
