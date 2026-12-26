#!/usr/bin/env bash
# Deploys the whole system to YOUR Azure subscription. Run from the repo root:   bash scripts/deploy.sh
# Prerequisites: Azure CLI (az login done), python3, internet. Nothing secret is written to git:
# keys are read from Azure at deploy time and stored only in Azure app settings and in scripts/.env (gitignored).
set -euo pipefail
cd "$(dirname "$0")/.."

# ------------------------------------------------------------------ configuration (override with env vars)
LOCATION="${LOCATION:-swedencentral}"          # student subscriptions often restrict regions: see README "Region problems"
PREFIX="${PREFIX:-ordflow}"
RG="${RG:-${PREFIX}-rg}"
COSMOS_MODE="${COSMOS_MODE:-free}"          # free = Cosmos DB free tier (1 per subscription), serverless = pay per request (cents)
SUB_ID="$(az account show --query id -o tsv)"
SUFFIX="${SUFFIX:-$(echo "$SUB_ID" | tr -d '-' | cut -c1-5)}"
STORAGE="${STORAGE:-${PREFIX}st${SUFFIX}}"; STORAGE="${STORAGE//-/}"
FUNCAPP="${FUNCAPP:-${PREFIX}-func-${SUFFIX}}"
COSMOS="${COSMOS:-${PREFIX}-cosmos-${SUFFIX}}"
ORDER_WF="${ORDER_WF:-${PREFIX}-order-workflow}"
REPORT_WF="${REPORT_WF:-${PREFIX}-report-workflow}"
DB=orderdb
echo "Subscription: $SUB_ID | RG: $RG | Region: $LOCATION | Storage: $STORAGE | FunctionApp: $FUNCAPP | Cosmos: $COSMOS ($COSMOS_MODE)"

# ------------------------------------------------------------------ 1. providers + resource group
for ns in Microsoft.Storage Microsoft.Web Microsoft.DocumentDB Microsoft.Logic Microsoft.EventGrid Microsoft.Insights; do
  az provider register --namespace "$ns" --wait --only-show-errors
done
az group create -n "$RG" -l "$LOCATION" -o none

# ------------------------------------------------------------------ 2. storage (orders/ + reports/ containers)
az storage account create -n "$STORAGE" -g "$RG" -l "$LOCATION" --sku Standard_LRS --kind StorageV2 \
  --allow-blob-public-access false --min-tls-version TLS1_2 -o none
STORAGE_KEY="$(az storage account keys list -n "$STORAGE" -g "$RG" --query '[0].value' -o tsv)"
STORAGE_CONN="$(az storage account show-connection-string -n "$STORAGE" -g "$RG" --query connectionString -o tsv)"
for c in orders reports; do
  az storage container create --account-name "$STORAGE" --account-key "$STORAGE_KEY" -n "$c" --public-access off -o none
done

# ------------------------------------------------------------------ 3. Cosmos DB (NoSQL API) + containers
if ! az cosmosdb show -n "$COSMOS" -g "$RG" -o none 2>/dev/null; then
  if [ "$COSMOS_MODE" = "free" ]; then
    az cosmosdb create -n "$COSMOS" -g "$RG" --enable-free-tier true --default-consistency-level Session \
      --locations regionName="$LOCATION" failoverPriority=0 isZoneRedundant=False -o none
  else
    az cosmosdb create -n "$COSMOS" -g "$RG" --capabilities EnableServerless --default-consistency-level Session \
      --locations regionName="$LOCATION" failoverPriority=0 isZoneRedundant=False -o none
  fi
fi
if [ "$COSMOS_MODE" = "free" ]; then
  az cosmosdb sql database create -a "$COSMOS" -g "$RG" -n "$DB" --throughput 1000 -o none   # shared 1000 RU/s = the free grant
else
  az cosmosdb sql database create -a "$COSMOS" -g "$RG" -n "$DB" -o none
fi
az cosmosdb sql container create -a "$COSMOS" -g "$RG" -d "$DB" -n customers --partition-key-path /id -o none
az cosmosdb sql container create -a "$COSMOS" -g "$RG" -d "$DB" -n products  --partition-key-path /pk -o none
az cosmosdb sql container create -a "$COSMOS" -g "$RG" -d "$DB" -n orders    --partition-key-path /id -o none
COSMOS_ENDPOINT="$(az cosmosdb show -n "$COSMOS" -g "$RG" --query documentEndpoint -o tsv)"
COSMOS_KEY="$(az cosmosdb keys list -n "$COSMOS" -g "$RG" --type keys --query primaryMasterKey -o tsv)"

# ------------------------------------------------------------------ 4. local helper env (gitignored)
cat > scripts/.env <<ENVEOF
STORAGE_ACCOUNT=$STORAGE
STORAGE_KEY=$STORAGE_KEY
export COSMOS_ENDPOINT=$COSMOS_ENDPOINT
export COSMOS_KEY=$COSMOS_KEY
export COSMOS_DATABASE=$DB
ENVEOF
chmod 600 scripts/.env

# ------------------------------------------------------------------ 5. seed data (customers, products)
python3 -m venv .venv && . .venv/bin/activate && pip install -q -r scripts/requirements.txt
COSMOS_ENDPOINT="$COSMOS_ENDPOINT" COSMOS_KEY="$COSMOS_KEY" COSMOS_DATABASE="$DB" python scripts/seed_cosmos.py
deactivate

# ------------------------------------------------------------------ 6. Function App (Flex Consumption, Python) + deploy code
az functionapp show -n "$FUNCAPP" -g "$RG" -o none 2>/dev/null || az functionapp create -n "$FUNCAPP" -g "$RG" --storage-account "$STORAGE" \
  --flexconsumption-location "$LOCATION" --runtime python --runtime-version 3.11 --instance-memory 512 -o none
az functionapp config appsettings set -n "$FUNCAPP" -g "$RG" -o none --settings \
  COSMOS_ENDPOINT="$COSMOS_ENDPOINT" COSMOS_KEY="$COSMOS_KEY" COSMOS_DATABASE="$DB" \
  STORAGE_CONNECTION_STRING="$STORAGE_CONN" ORDERS_CONTAINER=orders REPORTS_CONTAINER=reports
rm -f /tmp/functions.zip
( cd functions && python3 -c "
import os, zipfile
skip = {'.venv', '__pycache__', 'tests', '.pytest_cache'}
with zipfile.ZipFile('/tmp/functions.zip', 'w', zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk('.'):
        dirs[:] = [d for d in dirs if d not in skip]
        for f in files:
            if f.startswith('local.settings'): continue
            z.write(os.path.join(root, f), os.path.relpath(os.path.join(root, f), '.'))
" )
[ -n "${SKIP_CODE:-}" ] || az functionapp deployment source config-zip -n "$FUNCAPP" -g "$RG" --src /tmp/functions.zip --build-remote true -o none
FUNC_HOST="$(az resource show -g "$RG" -n "$FUNCAPP" --resource-type Microsoft.Web/sites --query properties.defaultHostName -o tsv)"
FUNC_KEY="$(az functionapp keys list -n "$FUNCAPP" -g "$RG" --query 'functionKeys.default' -o tsv 2>/dev/null || true)"
[ -n "$FUNC_KEY" ] && [ "$FUNC_KEY" != "null" ] || FUNC_KEY="$(az functionapp keys list -n "$FUNCAPP" -g "$RG" --query masterKey -o tsv)"

# ------------------------------------------------------------------ 7. Logic Apps (Consumption) from the exported definitions
deploy_workflow () {  # $1 name, $2 definition file
  local body; body="$(mktemp)"
  python3 - "$2" "$LOCATION" "https://$FUNC_HOST" "$FUNC_KEY" > "$body" <<'PYEOF'
import json, sys
definition, location, base, key = json.load(open(sys.argv[1])), sys.argv[2], sys.argv[3], sys.argv[4]
print(json.dumps({"location": location, "properties": {
    "state": "Enabled", "definition": definition,
    "parameters": {"functionBaseUrl": {"value": base}, "functionKey": {"value": key}}}}))
PYEOF
  az rest --method put -o none \
    --uri "https://management.azure.com/subscriptions/$SUB_ID/resourceGroups/$RG/providers/Microsoft.Logic/workflows/$1?api-version=2019-05-01" \
    --body @"$body"
  rm -f "$body"
}
deploy_workflow "$ORDER_WF"  workflows/order-processing.workflow.json
deploy_workflow "$REPORT_WF" workflows/report.workflow.json

# ------------------------------------------------------------------ 8. Event Grid subscription: BlobCreated, orders/*.json -> order workflow
CALLBACK="$(az rest --method post --query value -o tsv \
  --uri "https://management.azure.com/subscriptions/$SUB_ID/resourceGroups/$RG/providers/Microsoft.Logic/workflows/$ORDER_WF/triggers/manual/listCallbackUrl?api-version=2019-05-01")"
STORAGE_ID="$(az storage account show -n "$STORAGE" -g "$RG" --query id -o tsv)"
az eventgrid event-subscription create --name order-file-created --source-resource-id "$STORAGE_ID" \
  --endpoint-type webhook --endpoint "$CALLBACK" --included-event-types Microsoft.Storage.BlobCreated \
  --subject-begins-with /blobServices/default/containers/orders/blobs/ --subject-ends-with .json -o none

cat <<DONE

Deployment finished.
  Function app : https://$FUNC_HOST
  Logic Apps   : $ORDER_WF (event driven), $REPORT_WF (every 5 minutes, already enabled)
  Next steps   : source scripts/.env ; bash scripts/upload_orders.sh sample-orders/T1-valid-order.json
                 then open the Logic App > Runs history in the portal.
  When finished: bash scripts/teardown.sh   (disables the schedule / deletes everything)
DONE
