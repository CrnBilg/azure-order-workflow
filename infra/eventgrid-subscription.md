# Event Grid subscription (equivalent of the EventBridge rule)

Created by `scripts/deploy.sh` with this command (values in `<>` come from your deployment):

```bash
az eventgrid event-subscription create \
  --name order-file-created \
  --source-resource-id "/subscriptions/<sub>/resourceGroups/<rg>/providers/Microsoft.Storage/storageAccounts/<storage>" \
  --endpoint-type webhook \
  --endpoint "<Logic App callback URL, fetched with listCallbackUrl, contains a secret signature>" \
  --included-event-types Microsoft.Storage.BlobCreated \
  --subject-begins-with /blobServices/default/containers/orders/blobs/ \
  --subject-ends-with .json
```

## Filter explained (EventBridge rule equivalent)

| Filter | Value | Why |
|---|---|---|
| Event type | `Microsoft.Storage.BlobCreated` only | Deleted / tier-changed events never start a workflow |
| Subject begins with | `/blobServices/default/containers/orders/blobs/` | Only the `orders` container. Reports are written to the **`reports`** container, so the reporting workflow can never trigger the order workflow (no recursion) |
| Subject ends with | `.json` | Ignores stray files such as `.txt` or `.tmp` uploads |

Defence in depth: `ReadAndValidate` re-checks that the blob is in `orders/` and ends with `.json`.

## Equivalent JSON (`properties` of the event subscription)

```json
{
  "destination": {
    "endpointType": "WebHook",
    "properties": { "endpointUrl": "<Logic App callback URL>" }
  },
  "filter": {
    "includedEventTypes": [ "Microsoft.Storage.BlobCreated" ],
    "subjectBeginsWith": "/blobServices/default/containers/orders/blobs/",
    "subjectEndsWith": ".json"
  },
  "eventDeliverySchema": "EventGridSchema",
  "retryPolicy": { "maxDeliveryAttempts": 10, "eventTimeToLiveInMinutes": 1440 }
}
```

The Logic App request trigger answers Event Grid's `SubscriptionValidationEvent` handshake itself
(first condition of `order-processing.workflow.json`).
