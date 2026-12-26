# Cosmos DB data model (database `orderdb`, NoSQL API)

Three containers. The assignment's four logical entities map to them as follows.

| Container | Partition key | Holds | Assignment entity |
|---|---|---|---|
| `customers` | `/id` | one document per customer | Customers |
| `products` | `/pk` (always `"catalog"`) | products + `inventoryDeduction` marker documents | Products |
| `orders` | `/id` (= orderId) | one document per order, line items embedded | Orders + Order Items |

## customers
```json
{ "id": "CUST-101", "type": "customer", "name": "Ayşe Yılmaz", "email": "...", "eligibilityStatus": "ACTIVE" }
```
`eligibilityStatus`: `ACTIVE` (may order) or `BLOCKED` / anything else (rejected).

## products
```json
{ "id": "P100", "pk": "catalog", "type": "product", "name": "Wireless Mouse", "unitPrice": 25.00, "stock": 100, "active": true }
```
All products share one logical partition on purpose: a **transactional batch** (all-or-nothing, multi-document) is only possible inside one
partition, and it is what makes multi-item inventory deduction atomic. See README, "Concurrent access" for the trade-off.

Marker document, one per order whose stock was deducted (the idempotency record for inventory):
```json
{ "id": "deduction-ORD-1001", "pk": "catalog", "type": "inventoryDeduction", "orderId": "ORD-1001", "items": [ ... ], "createdAt": "..." }
```

## orders
```json
{
  "id": "ORD-1001", "orderId": "ORD-1001", "type": "order", "customerId": "CUST-101",
  "status": "CONFIRMED",
  "paymentMethod": "CREDIT_CARD", "deliveryType": "EXPRESS",
  "items": [
    { "productId": "P100", "productName": "Wireless Mouse", "quantity": 2, "unitPrice": 25.0, "lineTotal": 50.0 },
    { "productId": "P200", "productName": "Mechanical Keyboard", "quantity": 1, "unitPrice": 120.0, "lineTotal": 120.0 }
  ],
  "subtotal": 170.0, "discount": 0.0, "deliveryCharge": 15.0, "totalAmount": 185.0, "currency": "USD",
  "payment": { "status": "CAPTURED", "transactionId": "TXN-...", "attempts": 1, "amount": 185.0, "capturedAt": "..." },
  "notification": { "status": "SENT", "attempts": 1, "sentAt": "...", "message": "..." },
  "receivedAt": "...", "pricedAt": "...", "processedAt": "...", "inventoryDeductedAt": "...",
  "sourceBlob": "orders/....json", "workflowRunId": "...",
  "history": [ { "at": "...", "status": "RECEIVED", "by": "ReadAndValidate" }, ... ]
}
```
`items[].unitPrice` is the price **at purchase time** (copied from `products` by `CalculateTotal`); later price changes never touch it (T10).

### Order status life cycle
`RECEIVED` -> `PRICED` -> `PAYMENT_CAPTURED` -> `CONFIRMED` (success)
`RECEIVED | PRICED | PAYMENT_CAPTURED` -> `REJECTED` (business or technical rejection; payment refunded if it was captured and stock not deducted)
`PAYMENT_CAPTURED` + stock deducted + later technical error -> `NEEDS_REVIEW` (manual decision)

Invalid files are stored as `INVALID-<orderId>-<hash>` documents with `validationErrors`, so they count as rejected in reports but do not reserve the orderId.

### Query used by the report
Cross-partition read of `status` and `totalAmount` filtered by `processedAt` in the window (see `functions/fn_generate_report.py`).
