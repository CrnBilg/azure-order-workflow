"""F9 RejectOrder: persist a rejection (or a technical failure) and compensate if money moved.

- Never touches a CONFIRMED order (a late failure cannot undo a completed order).
- Payment captured but inventory not deducted -> simulated refund, status REJECTED.
- Payment captured AND inventory deducted (technical error after both) -> NEEDS_REVIEW.
- Idempotent: calling it twice gives the same result.
"""
import azure.functions as func
from azure.cosmos import exceptions

from shared import db
from shared.db import CATALOG_PK
from shared.http import handler, read_json, require, respond, utcnow
from shared.simulators import refund_id

bp = func.Blueprint()


@bp.route(route="RejectOrder", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def RejectOrder(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "recordId", "reason")
    rid, reason = body["recordId"], body["reason"]
    orders = db.orders()
    now = utcnow()
    try:
        order = orders.read_item(rid, partition_key=rid)
    except exceptions.CosmosResourceNotFoundError:
        # e.g. failure before registration: still persist the outcome for reporting
        order = {"id": rid, "orderId": body.get("orderId") or rid, "type": "order", "status": "RECEIVED",
                 "receivedAt": now, "history": []}
        orders.upsert_item(order)

    if order["status"] in ("CONFIRMED", "REJECTED", "NEEDS_REVIEW"):
        return respond({"recordId": rid, "status": order["status"], "idempotentReplay": True})

    payment = order.get("payment") or {}
    deducted = False
    if payment.get("status") == "CAPTURED":
        try:
            db.products().read_item(f"deduction-{order['orderId']}", partition_key=CATALOG_PK)
            deducted = True
        except exceptions.CosmosResourceNotFoundError:
            pass

    ops = []
    if payment.get("status") == "CAPTURED" and deducted:
        status = "NEEDS_REVIEW"  # paid and stock taken: do not auto-refund, a person decides
    else:
        status = "REJECTED"
        if payment.get("status") == "CAPTURED":
            ops.append({"op": "set", "path": "/refund",
                        "value": {"status": "REFUNDED (simulated)", "refundId": refund_id(payment["idempotencyKey"]),
                                  "amount": payment["amount"], "refundedAt": now}})
    ops += [{"op": "set", "path": "/status", "value": status},
            {"op": "set", "path": "/rejectionReason", "value": reason},
            {"op": "set", "path": "/rejectionDetails", "value": body.get("details")},
            {"op": "set", "path": "/failedAction", "value": body.get("failedAction")},
            {"op": "set", "path": "/processedAt", "value": now},
            {"op": "add", "path": "/history/-", "value": {"at": now, "status": status, "reason": reason,
                                                           "by": "RejectOrder"}}]
    orders.patch_item(rid, partition_key=rid, patch_operations=ops)
    return respond({"recordId": rid, "status": status, "reason": reason,
                    "refunded": status == "REJECTED" and payment.get("status") == "CAPTURED"})
