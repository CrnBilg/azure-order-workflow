"""F1 ReadAndValidate: fetch the uploaded order file from Blob Storage, validate it and register it.

Registering = conditional create of the order document with id = orderId. Cosmos rejects a second
create with 409, which is how duplicate submissions are detected atomically (T8).
"""
import hashlib
import json
import os
import re
from urllib.parse import unquote, urlparse

import azure.functions as func
from azure.cosmos import exceptions
from azure.storage.blob import BlobServiceClient

from shared import db
from shared.http import BadRequest, handler, read_json, require, respond, utcnow
from shared.validation import normalise, validate_order

bp = func.Blueprint()
MAX_BYTES = 256 * 1024


def _split_blob_url(url: str) -> tuple[str, str]:
    path = unquote(urlparse(url).path).lstrip("/")
    container, _, name = path.partition("/")
    if not container or not name:
        raise BadRequest("blobUrl must point to a blob")
    return container, name


@bp.route(route="ReadAndValidate", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def ReadAndValidate(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "blobUrl")
    container, name = _split_blob_url(body["blobUrl"])
    if container != os.environ.get("ORDERS_CONTAINER", "orders") or not name.lower().endswith(".json"):
        # Defence in depth: Event Grid already filters, but never process anything outside orders/*.json
        raise BadRequest(f"refusing to process {container}/{name}: not an order file")

    blob = BlobServiceClient.from_connection_string(os.environ["STORAGE_CONNECTION_STRING"]) \
        .get_blob_client(container, name)
    raw = blob.download_blob(max_concurrency=1).readall()

    errors: list[str] = []
    order = None
    if len(raw) > MAX_BYTES:
        errors.append(f"order file larger than {MAX_BYTES} bytes")
    else:
        try:
            order = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(f"file is not valid JSON: {exc}")
    if not errors:
        errors = validate_order(order)

    now = utcnow()
    base = {
        "type": "order",
        "status": "RECEIVED",
        "sourceBlob": f"{container}/{name}",
        "eventId": body.get("eventId"),
        "workflowRunId": body.get("runId"),
        "receivedAt": now,
        "history": [{"at": now, "status": "RECEIVED", "by": "ReadAndValidate"}],
    }

    if errors:
        # Invalid files never reserve the orderId, so a corrected re-submission with the same
        # orderId is still processed. The rejection is recorded under its own id.
        raw_id = order.get("orderId") if isinstance(order, dict) and isinstance(order.get("orderId"), str) else name
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", raw_id)[:40]
        suffix = hashlib.sha256(f"{container}/{name}/{body.get('eventId')}".encode()).hexdigest()[:8]
        record_id = f"INVALID-{safe}-{suffix}"
        doc = {**base, "id": record_id, "orderId": raw_id, "validationErrors": errors,
               "customerId": order.get("customerId") if isinstance(order, dict) else None}
        db.orders().upsert_item(doc)  # deterministic id: Event Grid redelivery overwrites, never duplicates
        return respond({"valid": False, "duplicate": False, "recordId": record_id,
                        "orderId": raw_id, "errors": errors})

    clean = normalise(order)
    doc = {**base, **clean, "id": clean["orderId"]}
    try:
        db.orders().create_item(doc)
    except exceptions.CosmosResourceExistsError:
        existing = db.orders().read_item(clean["orderId"], partition_key=clean["orderId"])
        return respond({"valid": True, "duplicate": True, "recordId": clean["orderId"],
                        "orderId": clean["orderId"], "existingStatus": existing.get("status"),
                        "errors": [], "order": clean})
    return respond({"valid": True, "duplicate": False, "recordId": clean["orderId"],
                    "orderId": clean["orderId"], "errors": [], "order": clean})
