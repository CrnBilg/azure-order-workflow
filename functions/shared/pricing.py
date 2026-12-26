"""Pure pricing rules (unit-tested). Money is handled with Decimal and rounded half-up to cents."""
from decimal import ROUND_HALF_UP, Decimal

DISCOUNT_THRESHOLD = Decimal("500.00")  # strictly above $500
DISCOUNT_RATE = Decimal("0.10")
EXPRESS_CHARGE = Decimal("15.00")
CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def price_order(lines: list[dict], delivery_type: str) -> dict:
    """lines: [{productId, quantity, unitPrice}] where unitPrice is read from the database now."""
    priced = []
    subtotal = Decimal("0")
    for line in lines:
        unit = _money(line["unitPrice"])
        total = _money(unit * line["quantity"])
        subtotal += total
        priced.append({**line, "unitPrice": float(unit), "lineTotal": float(total)})
    subtotal = _money(subtotal)
    discount = _money(subtotal * DISCOUNT_RATE) if subtotal > DISCOUNT_THRESHOLD else Decimal("0.00")
    delivery = EXPRESS_CHARGE if delivery_type == "EXPRESS" else Decimal("0.00")
    total = _money(subtotal - discount + delivery)
    return {
        "items": priced,
        "subtotal": float(subtotal),
        "discount": float(discount),
        "deliveryCharge": float(delivery),
        "totalAmount": float(total),
        "currency": "USD",
    }
