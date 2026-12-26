#!/usr/bin/env bash
# Upload one or more sample order files to the orders/ container. Usage: scripts/upload_orders.sh sample-orders/T1-valid-order.json
# Each upload fires Event Grid -> Logic App. The blob name gets a timestamp so re-uploads create new BlobCreated events.
set -euo pipefail
SD="$(cd "$(dirname "$0")" && pwd)"
source "$SD/.env"
[ $# -ge 1 ] || { echo "usage: $0 file.json [file.json ...]"; exit 1; }
for f in "$@"; do
  name="$(date -u +%Y%m%dT%H%M%S)-$(basename "$f")"
  az storage blob upload --account-name "$STORAGE_ACCOUNT" --account-key "$STORAGE_KEY" \
    --container-name orders --file "$f" --name "$name" --only-show-errors -o none
  echo "uploaded $f as orders/$name"
  sleep 1
done
