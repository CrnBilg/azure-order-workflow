"""F8 GenerateReport: summarise processed orders from Cosmos DB and store the report in Blob Storage."""
import json
import os
import re
from datetime import datetime, timezone
from decimal import Decimal

import azure.functions as func
from azure.storage.blob import BlobServiceClient, ContentSettings

from shared import db
from shared.http import BadRequest, handler, read_json, require, respond, utcnow

bp = func.Blueprint()
TERMINAL = ["CONFIRMED", "REJECTED", "NEEDS_REVIEW"]


def _parse(value: str) -> datetime:
    # Accept 'Z' and Logic Apps' 7-digit fractions: keep at most microseconds.
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})?$", value.strip())
    if not m:
        raise BadRequest(f"not an ISO-8601 timestamp: {value}")
    frac = (m.group(2) or "")[:7]
    tz = m.group(3) or "Z"
    dt = datetime.fromisoformat(m.group(1) + frac + ("+00:00" if tz == "Z" else tz))
    return dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _summary(where: str, params: list) -> dict:
    # Plain projection + aggregation in code (portable across SDK query-feature differences).
    query = ("SELECT c.status, c.totalAmount FROM c "
             f"WHERE c.type = 'order' AND ARRAY_CONTAINS(@terminal, c.status) {where}")
    rows = db.orders().query_items(query, parameters=[{"name": "@terminal", "value": TERMINAL}] + params,
                                   enable_cross_partition_query=True)
    counts = {s: 0 for s in TERMINAL}
    revenue = Decimal("0")
    for r in rows:
        counts[r["status"]] += 1
        if r["status"] == "CONFIRMED":
            revenue += Decimal(str(r.get("totalAmount") or 0))
    return {
        "totalProcessedOrders": sum(counts.values()),
        "successfulOrders": counts["CONFIRMED"],
        "rejectedOrders": counts["REJECTED"],
        "needsReviewOrders": counts["NEEDS_REVIEW"],
        "totalRevenue": float(revenue.quantize(Decimal("0.01"))),
    }


@bp.route(route="GenerateReport", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def GenerateReport(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "windowStart", "windowEnd")
    start, end = _parse(body["windowStart"]), _parse(body["windowEnd"])
    if start >= end:
        raise BadRequest("windowStart must be before windowEnd")
    s, e = _iso(start), _iso(end)

    period = _summary("AND c.processedAt >= @s AND c.processedAt < @e",
                      [{"name": "@s", "value": s}, {"name": "@e", "value": e}])
    report = {
        "reportType": "ORDER_SUMMARY",
        "reportGeneratedAt": utcnow(),
        "reportingPeriod": {"start": s, "end": e, "timezone": "UTC"},
        **period,
        "currency": "USD",
        "note": "No orders were processed in this period." if period["totalProcessedOrders"] == 0 else None,
        "cumulativeSinceStart": _summary("", []),
        "workflowRunId": body.get("runId"),
    }
    name = f"summary-{end.strftime('%Y%m%dT%H%MZ')}.json"  # deterministic: a retry overwrites, never duplicates
    BlobServiceClient.from_connection_string(os.environ["STORAGE_CONNECTION_STRING"]) \
        .get_blob_client(os.environ.get("REPORTS_CONTAINER", "reports"), name) \
        .upload_blob(json.dumps(report, indent=2), overwrite=True,
                     content_settings=ContentSettings(content_type="application/json"))
    report["reportBlob"] = f"{os.environ.get('REPORTS_CONTAINER', 'reports')}/{name}"
    return respond(report)
