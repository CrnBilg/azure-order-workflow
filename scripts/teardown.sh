#!/usr/bin/env bash
# Stop costs. "disable" only disables the schedule + order trigger; "delete" removes the whole resource group.
set -euo pipefail
cd "$(dirname "$0")/.."
PREFIX="${PREFIX:-ordflow}"; RG="${RG:-${PREFIX}-rg}"
ORDER_WF="${ORDER_WF:-${PREFIX}-order-workflow}"; REPORT_WF="${REPORT_WF:-${PREFIX}-report-workflow}"
case "${1:-}" in
  disable)
    az logic workflow update -g "$RG" -n "$REPORT_WF" --state Disabled -o none 2>/dev/null || \
      az rest --method post --uri "https://management.azure.com/subscriptions/$(az account show --query id -o tsv)/resourceGroups/$RG/providers/Microsoft.Logic/workflows/$REPORT_WF/disable?api-version=2019-05-01"
    echo "report schedule disabled" ;;
  delete)
    read -r -p "Delete resource group '$RG' with ALL data? type the group name to confirm: " ans
    [ "$ans" = "$RG" ] && az group delete -n "$RG" --yes --no-wait && echo "deletion started" || echo "aborted" ;;
  *) echo "usage: $0 disable|delete"; exit 1 ;;
esac
