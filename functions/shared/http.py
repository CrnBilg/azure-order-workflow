import json
import logging
from datetime import datetime, timezone

import azure.functions as func


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def respond(body: dict, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(body, default=str), status_code=status, mimetype="application/json")


def read_json(req: func.HttpRequest) -> dict:
    try:
        body = req.get_json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise BadRequest("request body must be a JSON object")
    return body


def require(body: dict, *names: str) -> None:
    missing = [n for n in names if body.get(n) in (None, "")]
    if missing:
        raise BadRequest(f"missing field(s): {', '.join(missing)}")


class BadRequest(Exception):
    pass


def handler(fn):
    """Uniform error handling: 400 for caller mistakes, 500 (retryable by the workflow) otherwise."""
    def wrapper(req: func.HttpRequest) -> func.HttpResponse:
        try:
            return fn(req)
        except BadRequest as exc:
            return respond({"error": "BAD_REQUEST", "message": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001 - surfaced to Logic Apps as a retryable 500
            logging.exception("Unhandled error in %s", fn.__name__)
            return respond({"error": "INTERNAL_ERROR", "message": str(exc)}, 500)
    wrapper.__name__ = fn.__name__
    return wrapper
