"""Pure validation rules for an incoming order file (unit-tested, no Azure dependencies)."""
import re

ORDER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PAYMENT_METHODS = {"CREDIT_CARD", "DEBIT_CARD", "WALLET"}
DELIVERY_TYPES = {"STANDARD", "EXPRESS"}
MAX_ITEMS = 50
MAX_QUANTITY = 100
# Optional test hooks so T6/T7/T12 can be reproduced on demand (documented in README).
PAYMENT_TEST_BEHAVIOURS = {"SUCCESS", "TEMPORARY_FAILURE", "ALWAYS_UNAVAILABLE", "PERMANENT_FAILURE"}
NOTIFICATION_TEST_BEHAVIOURS = {"SUCCESS", "FAILURE"}


def validate_order(order) -> list[str]:
    if not isinstance(order, dict):
        return ["order file must contain a JSON object"]
    errors: list[str] = []

    oid = order.get("orderId")
    if not isinstance(oid, str) or not ORDER_ID_RE.match(oid):
        errors.append("orderId is required: 1-64 chars, letters, digits, '-' or '_'")

    cid = order.get("customerId")
    if not isinstance(cid, str) or not ID_RE.match(cid):
        errors.append("customerId is required")

    items = order.get("items")
    if not isinstance(items, list) or not items:
        errors.append("items must be a non-empty array")
    elif len(items) > MAX_ITEMS:
        errors.append(f"an order may contain at most {MAX_ITEMS} item lines")
    else:
        seen = set()
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(f"items[{i}] must be an object")
                continue
            pid = item.get("productId")
            qty = item.get("quantity")
            if not isinstance(pid, str) or not ID_RE.match(pid):
                errors.append(f"items[{i}].productId is required")
            elif pid in seen:
                errors.append(f"items[{i}].productId {pid} appears more than once")
            else:
                seen.add(pid)
            if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= MAX_QUANTITY:
                errors.append(f"items[{i}].quantity must be an integer between 1 and {MAX_QUANTITY}")

    if order.get("paymentMethod") not in PAYMENT_METHODS:
        errors.append(f"paymentMethod must be one of {sorted(PAYMENT_METHODS)}")
    if order.get("deliveryType") not in DELIVERY_TYPES:
        errors.append(f"deliveryType must be one of {sorted(DELIVERY_TYPES)}")

    tp = order.get("testPaymentBehaviour")
    if tp is not None and tp not in PAYMENT_TEST_BEHAVIOURS:
        errors.append(f"testPaymentBehaviour must be one of {sorted(PAYMENT_TEST_BEHAVIOURS)}")
    tn = order.get("testNotificationBehaviour")
    if tn is not None and tn not in NOTIFICATION_TEST_BEHAVIOURS:
        errors.append(f"testNotificationBehaviour must be one of {sorted(NOTIFICATION_TEST_BEHAVIOURS)}")
    return errors


def normalise(order: dict) -> dict:
    """Keep only the fields the workflow uses (unknown extra fields are ignored)."""
    return {
        "orderId": order["orderId"],
        "customerId": order["customerId"],
        "items": [{"productId": i["productId"], "quantity": i["quantity"]} for i in order["items"]],
        "paymentMethod": order["paymentMethod"],
        "deliveryType": order["deliveryType"],
        "testPaymentBehaviour": order.get("testPaymentBehaviour", "SUCCESS"),
        "testNotificationBehaviour": order.get("testNotificationBehaviour", "SUCCESS"),
    }
