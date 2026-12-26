# Test scenarios and results

How to run every test: `source scripts/.env` (once per shell), upload the file with `bash scripts/upload_orders.sh <file>`, wait about 10-30 s,
then check **Logic App > Runs history** and `python scripts/show_state.py [orderId]`.
Reset between full test rounds with `python scripts/seed_cosmos.py --reset-orders`.

**Status: T1-T11 and X1-X3 were executed on the deployed system (Azure for Students subscription, Sweden Central) on 2026-12-17 and passed; the X4 `.txt` filter check passed on 2026-12-26. Results were read from Cosmos DB with `scripts/show_state.py`, the Logic Apps run history API and the `reports` container.**

Seed data: P100 Wireless Mouse $25 (stock 100), P200 Keyboard $120 (50), P300 USB-C Hub $45 (5), P500 Laptop $1200 (10),
P600 Webcam $60 (20), P700 Limited Edition Headset $200 (1). Customers CUST-101/102/103 ACTIVE, CUST-999 BLOCKED.
Run the tests in the order below; the expected stock numbers assume that order starting from a fresh seed.

## Mandatory scenarios

| # | Scenario | Input file | Expected result | Actual result | Pass |
|---|---|---|---|---|---|
| T1 | Valid order | `T1-valid-order.json` (ORD-1001: 2x P100 + 1x P200, EXPRESS) | `CONFIRMED`; subtotal 170 + 15 delivery = **185.00**; payment CAPTURED; notification SENT; run Succeeded | ORD-1001 `CONFIRMED`, total 185 (subtotal 170, discount 0, delivery 15), notification SENT, run Succeeded. P100 100->98, P200 50->49 | PASS |
| T2 | Invalid order | `T2-invalid-order.json` (empty items, bad payment method) and `T2b-malformed-json.json` | Record `INVALID-...` with status `REJECTED`, reason `INVALID_ORDER`, validation errors listed; no payment, no stock change; run Succeeded (handled rejection) | `INVALID-ORD-1002-...` and `INVALID-...T2b-malformed-json` stored `REJECTED`, reason `INVALID_ORDER`; no payment; runs Succeeded | PASS |
| T3 | Insufficient availability | `T3-insufficient-stock.json` (ORD-1003: 6x P300, stock 5) | `REJECTED`, reason `INSUFFICIENT_STOCK`; no payment attempted; P300 stock stays 5 | ORD-1003 `REJECTED`, reason `INSUFFICIENT_STOCK`; P300 stock still 5 | PASS |
| T4 | Blocked customer | `T4-blocked-customer.json` (CUST-999) | `REJECTED`, reason `CUSTOMER_BLOCKED`; no payment; stock unchanged | ORD-1004 `REJECTED`, reason `CUSTOMER_BLOCKED` | PASS |
| T5 | Multiple products | `T5-multiple-products-discount.json` (ORD-1005: 2x P100, 1x P200, 1x P500, EXPRESS) | `CONFIRMED`; 3 item lines each with own unit price; subtotal 1370.00, discount **137.00** (10%), delivery 15.00, total **1248.00**; all three stocks reduced (P100 -2, P200 -1, P500 -1) | ORD-1005 `CONFIRMED`, total 1248; P500 10->9 (P100 and P200 also reduced) | PASS |
| T6 | Temporary payment failure | `T6-temporary-payment-failure.json` (ORD-1006) | Payment action retried: attempts 1 and 2 return 503, attempt 3 succeeds; `CONFIRMED`; `payment.attempts = 3`; only one transaction id; retries visible in the Logic App run (action `Process_Payment`, "Retry history") | ORD-1006 `CONFIRMED`, `payment.attempts = 3`, notification SENT | PASS |
| T7 | Permanent payment failure | `T7-permanent-payment-failure.json` (ORD-1007) | Gateway answers 402, **no retry**; `REJECTED`, reason `PAYMENT_DECLINED`; stock unchanged; notification written; run Succeeded (handled) | ORD-1007 `REJECTED`, reason `PAYMENT_DECLINED`, no retries, run Succeeded | PASS |
| T8 | Duplicate submission | upload `T8-duplicate-original.json`, wait for completion, then upload `T8-duplicate-resubmission.json` (same orderId ORD-1008) | First run `CONFIRMED`. Second run stops at `Condition_Duplicate` (action `Terminate_Duplicate`); still exactly one payment (`payment.attempts = 1`), P600 reduced by 2 only once, original order document unchanged | First ORD-1008 `CONFIRMED` (attempts 1); resubmission started a run that stopped at the duplicate check; payment attempts still 1, P600 deducted once | PASS |
| T9 | Inventory updated | `T9-inventory-update.json` (ORD-1009: 4x P600) | `CONFIRMED`; P600 stock 20 -> 18 (T8) -> **14**; marker document `deduction-ORD-1009` exists | ORD-1009 `CONFIRMED` total 240; P600 20 -> 14 (2 from T8 + 4 from T9 = 6) | PASS |
| T10 | Price change after completion | run `python scripts/change_price.py P100 30.00`, then `python scripts/show_state.py ORD-1001`; then upload `T10-after-price-change.json` | ORD-1001 still shows unitPrice 25.0 and total **185.00**. New order ORD-1010 uses the new price: 2 x 30 = **60.00** | After `change_price.py P100 30`: ORD-1001 still 25.0 / 185; new ORD-1010 uses 30.0 and total 60 | PASS |
| T11 | Scheduled report | nothing to upload; wait for the next 5-minute run of the report workflow | Report workflow starts by itself; `reports/summary-<timestamp>.json` appears with totals, successful, rejected, revenue, timestamp. An empty window still produces a report with `totalProcessedOrders: 0` | Report workflow ran automatically every 5 minutes; `reports/summary-20261217T0947Z.json`: totalProcessedOrders 12, successful 6, rejected 6, totalRevenue 1843.0, timestamp present | PASS |

## Additional scenarios (edge cases the assignment asks us to consider)

| # | Scenario | Input | Expected result | Actual result | Pass |
|---|---|---|---|---|---|
| X1 | Notification failure | `X1-notification-failure.json` (ORD-1011) | Notification action retried 3 times then fails; failure is handled (`Notification_Outcome_Confirmed` = Failed); order stays `CONFIRMED`, payment not repeated (`payment.attempts = 1`), `notification.status = FAILED`; run Succeeded | ORD-1011 stayed `CONFIRMED`, `payment.attempts = 1`, `notification.status = FAILED`; run Succeeded | PASS |
| X2 | Last unit race | upload `X2-last-unit-race-A.json` and `X2-last-unit-race-B.json` within a second (P700 stock = 1) | Exactly one order `CONFIRMED` (P700 stock 0, never negative). The other: payment captured, then `ConfirmAndUpdateInventory` returns 409, order `REJECTED` with reason `OUT_OF_STOCK_AT_CONFIRMATION` and a simulated refund; the run ends Failed with code `ConfirmationFailed` (the failure is compensated, see README). If one order finishes before the other starts, the second is rejected earlier with `INSUFFICIENT_STOCK` | ORD-1013 `CONFIRMED`, ORD-1012 `REJECTED` (`OUT_OF_STOCK_AT_CONFIRMATION`) with refund recorded; the P700 stock never went negative; its run ended Failed with `ConfirmationFailed` | PASS |
| X3 | Payment retries exhausted | `X3-payment-retries-exhausted.json` (ORD-1014) | 503 on every attempt; after the retry policy is used up the order is `REJECTED`, reason `PAYMENT_UNAVAILABLE_RETRIES_EXHAUSTED` | ORD-1014 `REJECTED`, reason `PAYMENT_UNAVAILABLE_RETRIES_EXHAUSTED` | PASS |
| X4 | Filter works (no recursion) | upload `X4-not-an-order.txt` (a valid order body, ORD-1015, but with a `.txt` name) to `orders/`, wait 2 minutes, then wait for a report run | The blob is stored, but Event Grid drops the event (`subjectEndsWith .json`): no order workflow run is started and ORD-1015 does not exist in Cosmos DB. The report blob in `reports/` starts no order run either. Control: a `.json` file uploaded afterwards starts exactly one run | 2026-12-26: `.txt` uploaded at 11:55:26 (local time); after 2 minutes there was no new order run (newest still 2026-12-18 11:35:44). Control: `T1-valid-order.json` uploaded at 12:14:42 did start the workflow, so the trigger was working. That single upload started 4 runs instead of 1, see the note below. Report check (after the fix below): `summary-20261226T0937Z.json` was written at 12:37:36 and no order run appeared for it | PASS (`.txt` filter) |

### Finding during X4: repeated runs for one upload
The one upload of `T1-valid-order.json` started runs at 12:14:42, 12:14:53, 12:15:26 and 12:16:28, all Succeeded. The gaps (about 10 s, 30 s, 1 min) match the Event Grid retry schedule.
- **Cause (from the workflow definition, HTTP code not yet confirmed in the portal):** the only Response action was in the handshake branch, so an order event got no success answer and Event Grid delivered it again.
- **Effect on orders:** by design none. A redelivered event has the same orderId and stops at `Condition_Duplicate`, before payment and stock. T8 showed this for a resubmitted file (one payment, stock deducted once). Stock was not re-read after these 4 runs.
- **Fix:** action `Respond_Accepted` (HTTP 202) added to the other branch in `workflows/order-processing.workflow.json`. **Status: applied in the portal and re-tested on 2026-12-26.** `T9-inventory-update.json` uploaded at 12:36:52 gave one run (Succeeded, 2.31 s), `Respond_Accepted` succeeded and no redelivery had appeared at the time of the check.
- Runs at 12:21:29 and 12:31:31 were not opened. Their times fit later redeliveries of the earlier T1 event (5 and 10 minute steps).
- `Scope_Try` shows **Terminated** in that run. This is expected: the normal outcomes (confirmed, rejected, duplicate) end with a `Terminate` action inside the scope. Which one this run took was not checked.

### How to run X4
1. Note the time and the newest run in **Order Logic App > Runs history**.
2. Run `bash scripts/upload_orders.sh sample-orders/X4-not-an-order.txt` (or upload the file to the `orders` container in the portal).
3. Wait 2 minutes and refresh **Runs history**: there must be no new run. The order list printed by `python scripts/show_state.py` must not contain ORD-1015.
4. Wait for the next report run (every 5 minutes) and check that a new blob in `reports/` started no order run.
5. Control: run `bash scripts/upload_orders.sh sample-orders/T1-valid-order.json`. Exactly one new run must appear (it ends as a duplicate if ORD-1001 already exists). This shows that the trigger was working during the test.

## Evidence to collect for the video / repository
- Logic App run history screenshots: one succeeded run (T1), one with retries (T6), one handled rejection (T4), one Failed run (X2 loser).
- Output of `python scripts/show_state.py` before and after T9 / T10.
- The report JSON of T11 from the `reports` container.
