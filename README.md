# Serverless Order Processing on Azure (SE 4458, Assignment 3)

An event-driven, serverless order processing system built with **Azure Logic Apps, Azure Functions, Blob Storage, Event Grid and Cosmos DB**.
The assignment text is written for AWS (Step Functions, Lambda, S3, EventBridge, DynamoDB). The instructor allowed the Azure equivalents
(Logic Apps and Functions) to avoid AWS charges, with a cost analysis in this README (see [Cost analysis](#11-cost-analysis)).

> **Why Azure:** in the course forum announcement "About Assignment 3 - Using Azure" (13 December 2026), the instructor allowed Azure Logic Apps and Functions for this assignment and asked for the cost analysis to be explained in the README.

| AWS (assignment text) | Azure (this project) |
|---|---|
| Lambda | Azure Functions (Python, Flex Consumption plan), 9 independent HTTP functions |
| Step Functions (Standard) | Logic Apps **Consumption** (stateful, run history), definition in JSON (Workflow Definition Language) |
| Choice / Parallel / Map / Retry / Catch | Condition / parallel branches / For each / retry policy / Scope + run-after |
| S3 | Blob Storage (`orders/` for incoming files, `reports/` for reports) |
| EventBridge rule | Event Grid subscription, filtered to `BlobCreated`, `orders/`, `.json` |
| EventBridge Scheduler | Logic Apps Recurrence trigger |
| DynamoDB | Cosmos DB for NoSQL (free tier) |
| CloudWatch + execution history | Logic Apps run history + Application Insights |
| SQS (question 4) | Service Bus queue |

> **Status of this repository:** deployed and tested on Azure (Azure for Students, Sweden Central) on 2026-12-17. All mandatory scenarios T1-T11 and the extra cases X1-X3 passed
> (see [docs/test-results.md](docs/test-results.md)). The `.txt` filter check (X4) passed on 2026-12-26. Business rules also have unit tests (`cd functions && python -m pytest`).

## Contents
1. [Application overview](#1-application-overview) | 2. [Architecture](#2-system-architecture) | 3. [Workflows](#3-workflow-descriptions) | 4. [Database](#4-database-design-and-selection)
5. [Business assumptions and design decisions](#5-business-assumptions-and-design-decisions) | 6. [Deployment](#6-deployment-and-configuration)
7. [Testing](#7-test-scenarios) | 8. [Monitoring](#8-monitoring) | 9-11 [Architecture questions](#9-answers-to-the-architecture-and-scalability-questions), [limitations](#10-known-limitations), [cost](#11-cost-analysis)

## 1. Application overview

A customer (or test script) uploads an order as a JSON file into the Blob container `orders/`. The upload automatically starts the **order workflow**, which:
validates the file, registers the order (duplicate detection), checks the customer and the stock **in parallel**, calculates the total
(10% discount above $500, $15 for express delivery), takes the (simulated) payment with retry, confirms the order and deducts the stock,
and creates a (simulated) notification. Every outcome (confirmed, rejected) is stored in Cosmos DB.
A second **report workflow** runs on a schedule (every 5 minutes for the demo, daily at 23:00 in production), reads the orders from the database
and writes a JSON summary to the `reports/` container.

Repository layout:

```
functions/            Azure Functions source (9 functions), unit tests, host.json, local.settings.example.json
workflows/            Logic App definitions (exported JSON): order-processing.workflow.json, report.workflow.json
infra/                Event Grid subscription config (eventgrid-subscription.md), production schedule (report-trigger-production.json)
database/             Data model (data-model.md) and seed data (seed/customers.json, seed/products.json)
sample-orders/        Order files for T1-T11 and extra scenarios
scripts/              deploy.sh, teardown.sh, seed_cosmos.py, upload_orders.sh, show_state.py, change_price.py
docs/                 architecture.svg / architecture.png, test-results.md
```

## 2. System architecture

![Architecture](docs/architecture.png)

Flow: **Blob upload** -> **Event Grid** (`BlobCreated`, subject begins with `/blobServices/default/containers/orders/blobs/`, ends with `.json`)
-> **Logic App (order workflow)** -> HTTP calls to **Azure Functions** -> **Cosmos DB**. The report path is **Recurrence** -> **Logic App (report workflow)** ->
`GenerateReport` function -> Cosmos DB read, report written to Blob `reports/`.

### Functions (Lambda equivalents): one responsibility each

| # | Function | Responsibility |
|---|---|---|
| 1 | `ReadAndValidate` | Read the blob, validate structure and values, register the order with a conditional create (duplicate detection) |
| 2 | `CheckCustomer` | Customer exists and `eligibilityStatus = ACTIVE` (database lookup) |
| 3 | `CheckInventory` | Product exists, is active and has enough stock (called once per order line) |
| 4 | `CalculateTotal` | Read current prices, apply discount and delivery charge, freeze unit prices on the order |
| 5 | `ProcessPayment` | Simulated payment gateway with idempotency; 503 = temporary, 402 = permanent |
| 6 | `ConfirmAndUpdateInventory` | Atomic stock deduction (transactional batch) and status `CONFIRMED` |
| 7 | `SendNotification` | Simulated notification; result stored on the order |
| 8 | `GenerateReport` | Aggregate orders for a time window, write report blob |
| 9 | `RejectOrder` | Persist the rejection reason, compensate (refund) when money was taken |

The functions contain **no workflow logic**: they never call each other. Order of steps, branching, parallelism, retry and error handling are in the Logic Apps.
Shared helpers (`functions/shared/`) are pure rules (validation, pricing, simulators) plus the Cosmos client.

## 3. Workflow descriptions

### 3.1 Order workflow (`workflows/order-processing.workflow.json`)

| Step | Logic Apps construct | Step Functions equivalent |
|---|---|---|
| Event Grid handshake: first action answers `SubscriptionValidationEvent`; order events are answered with 202 so Event Grid does not redeliver them | Condition + Response | (no equivalent) |
| `Scope_Try` wraps the whole business process | Scope | Try part of Task Catch |
| `ReadAndValidate` | HTTP action, retry policy | Task |
| `Condition_Valid`: invalid -> `RejectOrder` -> end | Condition + Terminate | Choice + Fail/Succeed |
| `Condition_Duplicate`: duplicate -> end without any side effect | Condition + Terminate | Choice |
| `Check_Customer` **and** `Foreach_Check_Inventory` start at the same time | two actions with the same `runAfter` | **Parallel** |
| `Foreach_Check_Inventory`: one `CheckInventory` call per item | For each | **Map** |
| `Condition_Eligible_And_Available` (join of both branches): blocked or out of stock -> `RejectOrder` + notification | Condition | Choice |
| `Calculate_Total` | HTTP | Task |
| `Process_Payment`: retry on 5xx with exponential backoff (4 retries, 5 s to 30 s); 402 is not retried | HTTP + retry policy | Task + Retry |
| `Condition_Payment_OK`: failure -> `RejectOrder` (reason `PAYMENT_DECLINED` or `PAYMENT_UNAVAILABLE_RETRIES_EXHAUSTED`) + notification | Condition + run-after Failed | Catch + Choice |
| `Confirm_And_Update_Inventory` | HTTP + retry policy | Task |
| `Condition_Confirmed`: failure -> `RejectOrder` (refund or `NEEDS_REVIEW`) + notification + Terminate **Failed** | Condition + run-after Failed | Catch |
| `Send_Notification_Confirmed` (retry 3 times) then `Notification_Outcome_Confirmed` which runs after success **or** failure | HTTP + run-after | Task + Catch that continues |
| `Terminate_Confirmed` | Terminate Succeeded | Succeed |
| `Scope_Catch` (runs when anything in `Scope_Try` failed unexpectedly): filter the failed actions, `RejectOrder` with reason `TECHNICAL_ERROR`, notification, Terminate **Failed** | Scope + run-after Failed/TimedOut | **Catch** |

**Run status semantics.** *Business rejections* (invalid order, blocked customer, no stock, declined payment) are *handled* outcomes: the order is stored as
`REJECTED` and the run ends **Succeeded** through a named Terminate action; the reason is stored in `rejectionReason` on the order. *Technical failures* end the run **Failed**
(Terminate `Failed` with an error code). This is the same idea as a Step Functions `Succeed` state with a rejection output versus a `Fail` state.
The order's real outcome is always in the database.

**Which workflow plan and why (Standard vs Express equivalent).** A Logic Apps **Consumption** workflow is stateful: it keeps a full run history with the inputs
and outputs of every action, like Step Functions *Standard* workflows. We chose it over a stateless workflow (the Express equivalent, available in Logic Apps Standard)
because the assignment asks to show which action failed and how it was handled, and because payments should have a durable, auditable trail. See question 1.

### 3.2 Report workflow (`workflows/report.workflow.json`)
- **Trigger:** `Recurrence` every 5 minutes (demo). Production: daily at 23:00, `Turkey Standard Time`, with `reportWindowMinutes = 1440`
  (`infra/report-trigger-production.json`). The workflow is enabled by `deploy.sh`, so it runs without manual intervention.
- **Reporting window:** `[scheduled time - reportWindowMinutes, scheduled time)`, by order `processedAt`.
- `Generate_Report` calls the `GenerateReport` function, which reads orders from Cosmos DB and writes `reports/summary-<yyyymmddThhmmZ>.json` containing
  total processed, successful, rejected (and needs-review) orders, total revenue of successful orders, the report generation timestamp and the period.
- `Condition_Any_Orders` handles an empty period (a report with zero counts is still written). Errors: `Scope_Catch` -> Terminate Failed.

Example report:
```json
{ "reportType": "ORDER_SUMMARY", "reportGeneratedAt": "2026-12-14T21:00:03.114Z",
  "reportingPeriod": { "start": "2026-12-14T20:55:00.000Z", "end": "2026-12-14T21:00:00.000Z", "timezone": "UTC" },
  "totalProcessedOrders": 4, "successfulOrders": 2, "rejectedOrders": 2, "needsReviewOrders": 0,
  "totalRevenue": 245.0, "currency": "USD", "note": null,
  "cumulativeSinceStart": { "totalProcessedOrders": 12, "successfulOrders": 7, "rejectedOrders": 5, "needsReviewOrders": 0, "totalRevenue": 1583.0 } }
```

## 4. Database design and selection

**Cosmos DB for NoSQL (free tier).** Full schema and example documents: [database/data-model.md](database/data-model.md). Seed data: `database/seed/`, loaded by `scripts/seed_cosmos.py`.

| Container | Partition key | Content |
|---|---|---|
| `customers` | `/id` | customer id, name, `eligibilityStatus` |
| `products` | `/pk` (`"catalog"`) | product id, name, `unitPrice`, `stock`, plus `deduction-<orderId>` marker documents |
| `orders` | `/id` (orderId) | order with embedded items (`productId`, `quantity`, **`unitPrice` at purchase time**), status, total, timestamps, payment, notification, history |

Why Cosmos DB (the Azure counterpart of the DynamoDB choice): schemaless JSON documents fit an order with embedded line items (one read/write per order),
point reads by `id` cost about 1 RU, **conditional writes (ETag / filter predicate) and transactional batches** give the atomicity the duplicate and last-unit rules need,
it scales horizontally by partition and has a permanent free tier. See question 2 for concurrency.

## 5. Business assumptions and design decisions

Each item: **Scenario**, **Decision**, **Reason**, **Implementation**, **Limitation**.

### 5.1 What is a valid order?
- **Scenario:** the sample order can be extended; many inputs are possible (empty items, negative quantities, wrong enums).
- **Decision:** valid = JSON object file below 256 KB with `orderId` and `customerId` (1-64 chars: letters, digits, `-`, `_`), 1 to 50 distinct items each with `productId` and an integer `quantity` from 1 to 100, `paymentMethod` in {CREDIT_CARD, DEBIT_CARD, WALLET}, `deliveryType` in {STANDARD, EXPRESS}. Unknown extra fields are ignored. An unknown customer or product is also a rejection (but at the checks, not at validation).
- **Reason:** cheap structural checks first, so bad input never touches payment or stock. Distinct items avoid hidden double lines for the same product.
- **Implementation:** `functions/shared/validation.py`, called by `ReadAndValidate`. Invalid files are stored as `INVALID-<id>-<hash>` documents with `REJECTED` status and the error list.
- **Limitation:** limits (50 items, 100 per line) are our own business choices. Malformed JSON that has no readable `orderId` is stored under the blob name.

### 5.2 When is inventory updated?
- **Scenario:** stock could be reserved at order start, or deducted at the end.
- **Decision:** stock is **checked** early (so cheap rejections happen before payment) and **deducted only after successful payment**, in the same step that confirms the order.
- **Reason:** no reservation to release when payment fails; stock is only touched for orders that are really completed (requirement "Successfully completed order: update inventory").
- **Implementation:** `CheckInventory` is a read-only advisory check; `ConfirmAndUpdateInventory` does the authoritative atomic deduction.
- **Limitation:** between check and deduction the stock can vanish (see 5.9), so a customer can be charged and then refunded. A reservation scheme would avoid that at the price of complexity.

### 5.3 Temporary vs permanent payment failure
- **Scenario:** a payment can fail because the gateway is down or because the card is declined.
- **Decision:** HTTP **503 = temporary** (retry), **402 = permanent** (decline, no retry, order rejected). Any other 4xx from the payment function is a bug and goes to the catch path.
- **Reason:** retrying a decline is pointless and could annoy the customer or cost fees; not retrying an outage loses orders.
- **Implementation:** the Logic Apps HTTP retry policy retries only 408, 429 and 5xx (exponential, 4 retries, 5 s to 30 s), so 402 is never retried. `Condition_Payment_OK` maps 402 to `PAYMENT_DECLINED` and exhausted retries to `PAYMENT_UNAVAILABLE_RETRIES_EXHAUSTED`. The gateway is **simulated**: the optional order field `testPaymentBehaviour` (`TEMPORARY_FAILURE` = fails twice then succeeds, `PERMANENT_FAILURE`, `ALWAYS_UNAVAILABLE`, default `SUCCESS`) lets us reproduce T6/T7. The attempt counter is stored in the order so retries are counted correctly.
- **Limitation:** `testPaymentBehaviour` and `testNotificationBehaviour` are test hooks that a real system would not accept from customers.

### 5.4 Payment succeeded but a later step fails
- **Scenario:** money is captured, then stock deduction or another step fails.
- **Decision:** (a) stock deduction retried; (b) if confirmation still fails because stock ran out (HTTP 409) or an error occurs **and stock was not deducted**: order `REJECTED` with a **simulated refund** and a notification; (c) if stock **was** deducted but a later technical error occurs: `NEEDS_REVIEW`, no automatic refund; (d) a notification failure never undoes a confirmed order.
- **Reason:** never keep the customer's money without an order, never take back an order whose stock is gone without a person looking at it. This is the saga / compensation pattern.
- **Implementation:** `RejectOrder` checks `payment.status` and the `deduction-<orderId>` marker, and is idempotent. Invoked from `Condition_Confirmed` and from `Scope_Catch`.
- **Limitation:** the refund is simulated (marker on the order). If the Logic App is killed between payment and compensation the order stays `PAYMENT_CAPTURED` until a re-drive or manual check; no automatic sweeper exists.

### 5.5 Duplicate order submissions
- **Scenario:** same file uploaded twice, a user clicks twice, Event Grid delivers an event twice (at-least-once delivery).
- **Decision:** the **orderId is the identity**. The first valid submission wins; any later submission with the same orderId does nothing (no payment, no stock, original record untouched), whatever the content or the previous outcome. A rejected orderId cannot be reused: a corrected order must use a new orderId.
- **Reason:** simple and safe; prevents double payment/deduction in every case including concurrent uploads.
- **Implementation:** three layers. (1) `ReadAndValidate` does a Cosmos **conditional create** with `id = orderId`; the second create fails with 409 -> `duplicate = true` -> `Condition_Duplicate` ends the run. (2) Payment idempotency: key = orderId, status stored in the order, state change `PRICED -> PAYMENT_CAPTURED` guarded by a filter predicate, deterministic transaction id. (3) Inventory idempotency: the `deduction-<orderId>` marker is created in the same transactional batch as the stock decrement; a second create fails the whole batch. Invalid files do not reserve the orderId.
- **Limitation:** a run that crashed technically leaves the order in a non-final state and a resubmission with the same id is ignored as duplicate (needs a manual re-drive). Duplicate runs are not counted in reports.

### 5.6 Notification failure
- **Scenario:** the notification channel is down after the order is confirmed.
- **Decision:** retry the notification only (3 times, 5 s apart); if it still fails, record `notification.status = FAILED`, keep the order `CONFIRMED`, end the run Succeeded.
- **Reason:** the customer's order is valid regardless of the e-mail; repeating the payment would be wrong.
- **Implementation:** `Send_Notification_*` is followed by `Notification_Outcome_*` with run-after Succeeded/Failed/TimedOut, so the failure is handled and does not trigger `Scope_Catch`. Test hook `testNotificationBehaviour = FAILURE` (X1). Invalid files get **no** notification because there is no trustworthy customer to notify.
- **Limitation:** no automatic later re-send job; a failed notification stays `FAILED` in the database for operations to retry.

### 5.7 Reporting period
- **Scenario:** the assignment leaves the period open.
- **Decision:** demo: every 5 minutes, covering the last 5 minutes. Production: daily at 23:00 Istanbul time, covering the last 24 hours (`reportWindowMinutes = 1440`). Windows are `[start, end)` by `processedAt` (the time an order became CONFIRMED or REJECTED), in UTC. Report counts: total processed = confirmed + rejected + needs-review; revenue = sum of `totalAmount` of confirmed orders. A `cumulativeSinceStart` block is added for convenience.
- **Reason:** a daily report matches "every night at 23:00"; the 5-minute interval makes the demo visible.
- **Implementation:** `workflows/report.workflow.json`, `infra/report-trigger-production.json`, `fn_generate_report.py`. The report name derives from the window end, so a retry overwrites instead of duplicating.
- **Limitation:** an order that finishes exactly while the report runs lands in the next window. Windows are based on the scheduled start time, so a delayed run still covers the right slice; a skipped run is not backfilled.

### 5.8 No orders in the period
- **Decision:** still produce a report with all counts 0 and a note. **Reason:** consumers can distinguish "nothing happened" from "report did not run". **Implementation:** `GenerateReport` adds `note`, `Condition_Any_Orders` takes the else branch.

### 5.9 Concurrent access to the same product
- **Scenario:** two workflow runs buy the last unit at the same time.
- **Decision:** the database decides, atomically; exactly one order wins, the other is rejected (and refunded if it already paid).
- **Reason:** application-level locking does not work across independent function instances.
- **Implementation:** `ConfirmAndUpdateInventory` runs one **transactional batch** in the `catalog` partition: create the deduction marker, then for every line a patch `stock -= qty` with the condition `stock >= qty`. All succeed or none does, so stock can never go negative and a multi-item order never half-deducts. The loser gets 409 -> `OUT_OF_STOCK_AT_CONFIRMATION`.
- **Limitation:** all products share one logical partition (needed for the batch). A logical partition handles about 10,000 RU/s and 20 GB, a hot-product bottleneck at very high volume (question 4). The loser has been charged before being refunded.

### 5.10 Pricing rules
- **Decision:** discount = 10% of the **item subtotal** when the subtotal is **strictly above $500**; the $15 express charge is added **after** the discount and is not discounted; amounts in USD, rounded half-up to cents with `Decimal`. Examples: 500.00 -> no discount; 500.01 -> 50.00 discount; 1370 + EXPRESS -> 1370 - 137 + 15 = 1248.
- **Implementation:** `functions/shared/pricing.py` (unit tested). **Limitation:** no taxes, coupons, or per-product discounts.

### 5.11 Price changes after purchase
- **Decision:** the unit price is copied into the order line when the total is calculated; once the payment is captured the stored amounts are immutable.
- **Implementation:** `items[].unitPrice`, `lineTotal`, `totalAmount` on the order; `CalculateTotal` returns the stored snapshot if the order is already past payment. T10 demonstrates it. **Limitation:** an order that is retried before payment is re-priced with the current price.

### 5.12 Customer eligibility
- **Decision:** only `ACTIVE` customers may order. `BLOCKED` (or any other status) and **unknown customers** are rejected (`CUSTOMER_BLOCKED`, `CUSTOMER_NOT_FOUND`). Unknown or inactive products are also rejected (`PRODUCT_NOT_FOUND`/`PRODUCT_INACTIVE` shown as insufficient availability).
- **Limitation:** no guest checkout. If a customer is blocked *and* an item is out of stock, only the customer reason is stored.

### 5.13 Where do events come from and what do we ignore?
- **Decision:** only `BlobCreated` for `orders/*.json` starts the workflow. Reports are in a different container, so the report writer can never trigger orders (no recursion). Overwriting a blob raises a new `BlobCreated` event; it is treated as a duplicate of the same orderId.
- **Implementation:** `infra/eventgrid-subscription.md`, plus a defensive check inside `ReadAndValidate`.

### 5.14 Simulation scope
Payment and notification are simulated as allowed (`functions/shared/simulators.py`). Secrets (Cosmos key, storage connection string, function key) are never committed: they are read from Azure at deployment, stored as app settings and a secure Logic App parameter, and `local.settings.json` and `scripts/.env` are gitignored.

## 6. Deployment and configuration

### What you need
An Azure subscription (Azure for Students credit is enough), **Azure CLI** (`az login` done), `python3` (3.10+), and a bash shell (Linux, macOS, WSL or Azure Cloud Shell).

### Deploy everything (about 10 minutes)
```bash
git clone <your repo url> && cd <repo>
az login
az account show                       # make sure it is the student subscription
# optional: LOCATION=swedencentral COSMOS_MODE=free (default) | serverless
bash scripts/deploy.sh
```
`deploy.sh` creates, in this order: resource providers, resource group `ordflow-rg`, storage account with containers `orders` and `reports`, Cosmos DB account (free tier) with database
`orderdb` and three containers, seed data, Function App (Flex Consumption, Python 3.11) with app settings and the zipped code (remote build), the two Logic Apps from `workflows/*.json`
(function URL and key injected as parameters, nothing in the JSON files), and the Event Grid subscription. It prints the names at the end and writes `scripts/.env` (gitignored).

### Run the tests
```bash
source scripts/.env
python3 -m venv .venv && . .venv/bin/activate && pip install -r scripts/requirements.txt
bash scripts/upload_orders.sh sample-orders/T1-valid-order.json
python scripts/show_state.py ORD-1001
```
Then follow [docs/test-results.md](docs/test-results.md). The portal view: resource group `ordflow-rg` -> `ordflow-order-workflow` -> **Runs history**.

### Local unit tests (no Azure needed)
```bash
cd functions && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt pytest && python -m pytest -q
```
To run the functions locally create `functions/local.settings.json` from `local.settings.example.json` (Azure Functions Core Tools required; never commit it).

### Region problems (student subscriptions)
Student subscriptions often allow only some regions, and Flex Consumption or Cosmos free tier may not be offered in all of them. If `deploy.sh` fails, set `LOCATION` to another region
(`az functionapp list-flexconsumption-locations -o table` lists supported ones) and run again; if the free tier is not available use `COSMOS_MODE=serverless` (costs cents).
If the subscription already has a Cosmos free-tier account (only one is allowed) also use `COSMOS_MODE=serverless`. The script is safe to re-run.

### Problems met during the first real deployment (already fixed in this repository)
- **Region policy:** Azure for Students allowed only `italynorth, spaincentral, switzerlandnorth, uaenorth, swedencentral` on the test subscription; deploy with `LOCATION=swedencentral`. Check your own list with `az policy assignment list --query "[].parameters.listOfAllowedLocations.value"`.
- **Resource providers register slowly** (Microsoft.Logic took about 5 minutes). If `deploy.sh` seems stuck right after the subscription line, it is waiting for that; just wait.
- Logic Apps require retry intervals of at least 5 seconds (fixed in the workflow JSON).
- On Flex Consumption `az functionapp show --query defaultHostName` returns null; the script now reads it with `az resource show`.
- `scripts/deploy.sh` can be re-run safely. `SKIP_CODE=1` skips the code upload.

### Things to verify after a deployment
1. Event Grid subscription creation succeeds (it validates the Logic App by handshake). If it fails, run the `az eventgrid event-subscription create` command from `infra/eventgrid-subscription.md` manually with the callback URL from the portal.
2. The key lookup (`az functionapp keys list`) returned a key; if the Logic App HTTP actions return 401, paste a host key from Function App -> App keys into the Logic App parameter `functionKey` (or simply re-run `deploy.sh`, which rewrites the Logic Apps with the current key).
3. The `Filter_Failed_Actions` catch path (`result('Scope_Try')`) was not triggered by any test, because every test failure is handled by a Condition. Open a failed run once to confirm it if you want to show it.
After a successful verification, **export your deployed definitions again** from the portal (Logic App -> Logic app code view) if you change anything, and commit them.

### Turn everything off after the demo (avoids charges)
```bash
bash scripts/teardown.sh disable   # stops the 5-minute schedule
bash scripts/teardown.sh delete    # deletes the resource group and all data
```

## 7. Test scenarios
All 11 mandatory scenarios (T1-T11) plus four edge cases are described with inputs, expected results and a table for actual results in
[docs/test-results.md](docs/test-results.md). Sample files are in `sample-orders/`. Unit tests for validation, pricing and payment simulation: `functions/tests/test_rules.py`.

## 8. Monitoring
- **Logic Apps run history** is the Step Functions execution view: every run shows each action (green/red), its inputs and outputs, retry history of the payment action, and which branch of a condition ran. Failed runs show the failed action and the error.
- **Where a failure is visible:** `Scope_Try` fails -> `Scope_Catch` -> `Reject_On_Technical_Error` output contains `failedAction`; the same data is stored in the order (`rejectionReason`, `failedAction`, `history`).
- **Application Insights** (created with the Function App) collects function logs, request traces and failures (Logs -> `requests | where success == false`). Logic Apps diagnostics can be sent to Azure Monitor Logs if needed.
- Secrets and payloads: HTTP inputs are marked secure (`secureData`) so the function key is not shown in run history.

## 9. Answers to the architecture and scalability questions

**1. Workflow selection (Standard or Express equivalent).** We use **Logic Apps Consumption** workflows, which are stateful with full run history: the equivalent of *Standard* workflows.
Volume: the assignment peak is 100,000 orders per hour (about 28 per second); the express-type, high-volume alternative is a **stateless** workflow in the Logic Apps **Standard** plan, which is cheaper per
action at high volume and faster but has no per-action history. Duration: an order run takes seconds, so either type would fit; the retry back-off adds up to about two minutes in the worst case. Cost: Consumption
is pay per action (about $0.000025 per built-in action) with nothing to pay when idle, ideal for a demo and low volume. Reliability: payments need a durable, auditable record of each step and
exactly-once-style behaviour is built on top (idempotency), so we prefer the stateful type. At 100,000 orders/hour we would move to Logic Apps Standard (or keep Consumption and accept the limits discussed in question 4).

**2. Database selection and concurrency.** **Cosmos DB for NoSQL**, the document database counterpart of DynamoDB: an order with its items is a single document, key lookups are cheap,
free tier is permanent, and it supports conditional writes and transactional batches, which our consistency rules use. Under many concurrent Function instances: Cosmos scales out by partition;
`orders` and `customers` are partitioned by id, so writes spread evenly with no contention. Throughput is provisioned in request units; when exceeded Cosmos returns 429, which the SDK retries with the server-given
wait and, if it persists, the Logic App retry policy retries the action. For heavy load we would switch the database to **autoscale** throughput. The hot spot is the single `catalog` partition (needed for atomic
multi-product stock deduction): at very high volume stock would be sharded per product, or counters split into several documents, or the deduction moved behind a queue (question 4).

**3. Parallel processing.** *Parallel:* `CheckCustomer` and the per-item `CheckInventory` loop; they are independent (different containers, no shared data), only need the validated order, and the slower one defines the latency.
(The per-item loop runs with concurrency 1 on purpose: appending to a shared variable from parallel iterations gives unpredictable results according to the Logic Apps documentation. With more items one would collect results with
`Select`/`Filter` instead and raise the concurrency.) *Sequential:* validation/registration before everything (it creates the identity and detects duplicates); the join (Choice) needs both check results;
`CalculateTotal` needs the order to be eligible; payment needs the final amount; inventory deduction and confirmation need a captured payment (we only deduct for paid orders); notification needs the final status.
Notification could be done in parallel with other things only after the final state is known, so it is last.

**4. Scalability: 100,000 order files in one hour.** That is about 28 orders per second, and one order run is about 25 to 35 actions, so roughly 3 million actions per hour. Bottlenecks in our system:
(a) **Logic Apps Consumption throttling:** there are documented per-workflow limits on actions and concurrent runs per period, so runs would queue or be throttled; (b) **Event Grid** delivers fine, but retries a webhook that answers with an error and may deliver duplicates (handled by orderId);
(c) **Cosmos DB:** with the free 1,000 RU/s shared throughput we would see 429 throttling almost immediately; also the single `catalog` partition for stock; (d) **Function app** scale-out limits and cold starts (Flex Consumption scales automatically but has a maximum instance count);
(e) the **payment provider** rate limit in real life. **How a queue helps:** the Azure equivalent of SQS is **Azure Service Bus**. Event Grid would deliver the blob event into a **Service Bus queue** (or the order workflow would be triggered from the queue), which
(1) absorbs the peak and lets the workflows drain at a controlled rate (queue-based load levelling), (2) provides a concurrency limit on the consumer so the database is not overwhelmed, (3) keeps messages when downstream parts are down,
(4) has built-in retry with a **dead-letter queue** for orders that keep failing, and (5) can use **duplicate detection with MessageId = orderId** and **sessions** to serialize orders of the same product. Not implemented, as allowed by the assignment.

**5. Data consistency and reliability.** *Last unit:* two orders can both pass the advisory `CheckInventory`; both may even be paid. At confirmation the transactional batch `stock >= qty` decrements atomically. Cosmos DB serializes writes inside the logical partition,
so exactly one batch succeeds. The loser gets 409, is `REJECTED` (`OUT_OF_STOCK_AT_CONFIRMATION`), refunded (simulated) and notified; stock never goes negative. (Test X2.) A stricter alternative is reserving stock before payment.
*Payment succeeded but a later step failed:* the payment is idempotent and recorded first; if inventory/confirmation fails, `RejectOrder` compensates: refund when stock was not deducted, `NEEDS_REVIEW` when stock was deducted. A notification failure never reverses anything and never repeats the payment.
*Process crashes:* every function is idempotent (replaying a step returns the stored result, no second charge or deduction), so a re-drive of the same order is safe.

## 10. Known limitations
- Tested end to end on one deployment only.
- Payment gateway, refund and notification are simulated; test hooks (`testPaymentBehaviour`, `testNotificationBehaviour`) are accepted in the order file.
- A technically failed run is not automatically re-driven; a resubmission of the same orderId is ignored as duplicate. An order stuck in `PAYMENT_CAPTURED` after a crash needs manual handling (no sweeper).
- Rejected orderIds cannot be reused.
- The per-item inventory check runs sequentially (concurrency 1) to keep variable handling safe.
- All products share one partition: hot-product bottleneck at very high volume; free-tier Cosmos throughput (1,000 RU/s) would throttle long before 100,000 orders/hour.
- Reports are by `processedAt` windows in UTC without backfilling; an order finishing at the window boundary lands in the next window.
- The Logic Apps definitions are generated by a script; if you edit them in the portal, export them again (Logic app code view) and commit the result.
- Function keys are used for function authentication, stored as a secure Logic App parameter; a production system would use managed identity and Key Vault.
- No taxes, coupons, currency conversion, partial shipments or order cancellation.

## 11. Cost analysis
Prices are approximate (the Logic Apps pricing page could not be read automatically) and change; check the Azure pricing pages and the Azure pricing calculator. The last row is the **measured** cost from Azure Cost Management. All numbers below are for the demo scale (about 30-100 orders, resources deleted afterwards).

| Service | Plan | Free allowance (approx.) | Demo usage | Estimated cost |
|---|---|---|---|---|
| Azure Functions | Flex Consumption, 512 MB | about 250,000 executions and 100,000 GB-s per month | under 1,000 executions | **$0** |
| Logic Apps | Consumption, pay per action | none to very small | order run about 30 actions, 100 runs = 3,000 actions; report: 12 runs/hour x about 8 actions | order workflow about $0.08 at $0.000025 per action; report workflow about $0.002/hour, about $1.5-2/month if left on |
| Cosmos DB | NoSQL, free tier | 1,000 RU/s and 25 GB per account (one account per subscription) | tiny | **$0** (serverless mode instead: well under $1) |
| Blob Storage | Standard LRS | none | a few KB of files | well under $0.01 |
| Event Grid | system topic events | first 100,000 operations per month | about 100 events | **$0** |
| Application Insights | with Function App | about 5 GB ingestion per month | MBs | **$0** |
| **Measured total** | Cost Management, resource group `ordflow-sc-rg` | n/a | 2026-12-17 to `<END DATE>` | **`<MEASURED COST AND CURRENCY>`** (actual cost) |

<!-- TODO before submission: fill the two <...> placeholders above, then delete this comment.
Azure portal > Resource groups > ordflow-sc-rg > Cost Management > Cost analysis. Set the date range to start on 2026-12-17,
check that the view shows actual cost, and copy the total with its currency. Group by "Service name" to see the split.
Usage appears with a delay (allow a day), so read the value before deleting the resource group and take a screenshot. -->

**Total for the whole assignment: roughly $0.1-0.5, covered by the Azure for Students credit.** The one cost that grows by itself is the Recurrence trigger every 5 minutes (about 8,600 runs per month) if you leave it enabled:
about $1-2 per month, so run `scripts/teardown.sh disable` after recording. For comparison, the AWS version would use Step Functions Standard (about $0.025 per 1,000 state transitions), Lambda, S3, EventBridge and DynamoDB, with small but non-zero cost, the reason the instructor allowed Azure.
Production at 100,000 orders per hour would be dominated by Logic Apps actions (3 million actions/hour at $0.000025 = about $75/hour on Consumption), which is why the question-1 answer recommends Logic Apps Standard or a function-based orchestration at that scale.
