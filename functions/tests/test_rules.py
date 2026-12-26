"""Unit tests for the pure business rules. Run: cd functions && python -m pytest -q"""
from fn_generate_report import _parse
from shared.pricing import price_order
from shared.simulators import payment_outcome, transaction_id
from shared.validation import validate_order

VALID = {"orderId": "ORD-1001", "customerId": "CUST-101",
         "items": [{"productId": "P100", "quantity": 2}, {"productId": "P200", "quantity": 1}],
         "paymentMethod": "CREDIT_CARD", "deliveryType": "EXPRESS"}


def test_sample_order_is_valid():
    assert validate_order(VALID) == []


def test_invalid_orders_are_rejected():
    assert validate_order([]) != []
    assert validate_order({**VALID, "items": []})
    assert validate_order({**VALID, "items": [{"productId": "P100", "quantity": 0}]})
    assert validate_order({**VALID, "items": [{"productId": "P100", "quantity": True}]})
    assert validate_order({**VALID, "items": [{"productId": "P100", "quantity": 1}] * 2})
    assert validate_order({k: v for k, v in VALID.items() if k != "deliveryType"})
    assert validate_order({**VALID, "paymentMethod": "CASH"})
    assert validate_order({**VALID, "orderId": ""})


def test_t1_express_no_discount():
    p = price_order([{"productId": "P100", "quantity": 2, "unitPrice": 25},
                     {"productId": "P200", "quantity": 1, "unitPrice": 120}], "EXPRESS")
    assert (p["subtotal"], p["discount"], p["deliveryCharge"], p["totalAmount"]) == (170.0, 0.0, 15.0, 185.0)


def test_discount_only_strictly_above_500():
    assert price_order([{"productId": "X", "quantity": 1, "unitPrice": 500}], "STANDARD")["discount"] == 0
    p = price_order([{"productId": "X", "quantity": 1, "unitPrice": 500.01}], "STANDARD")
    assert p["discount"] == 50.0 and p["totalAmount"] == 450.01


def test_t5_discount_then_express():
    p = price_order([{"productId": "P500", "quantity": 1, "unitPrice": 1200}], "EXPRESS")
    assert p["totalAmount"] == 1095.0  # 1200 - 120 + 15


def test_payment_simulation():
    assert [payment_outcome("TEMPORARY_FAILURE", a) for a in (1, 2, 3)] == ["TEMPORARY", "TEMPORARY", "CAPTURED"]
    assert payment_outcome("PERMANENT_FAILURE", 1) == "DECLINED"
    assert payment_outcome("SUCCESS", 1) == "CAPTURED"
    assert transaction_id("ORD-1") == transaction_id("ORD-1") != transaction_id("ORD-2")


def test_logic_apps_timestamps_parse():
    assert _parse("2026-12-14T07:00:00.1234567Z").microsecond == 123456
    assert _parse("2026-12-14T07:00:00Z").hour == 7
