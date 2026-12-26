"""F2 CheckCustomer: is the customer known and eligible (status ACTIVE) according to Cosmos DB?"""
import azure.functions as func
from azure.cosmos import exceptions

from shared import db
from shared.http import handler, read_json, require, respond

bp = func.Blueprint()


@bp.route(route="CheckCustomer", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
@handler
def CheckCustomer(req: func.HttpRequest) -> func.HttpResponse:
    body = read_json(req)
    require(body, "customerId")
    cid = body["customerId"]
    try:
        customer = db.customers().read_item(cid, partition_key=cid)
    except exceptions.CosmosResourceNotFoundError:
        return respond({"customerId": cid, "exists": False, "eligible": False, "reason": "CUSTOMER_NOT_FOUND"})
    status = customer.get("eligibilityStatus")
    eligible = status == "ACTIVE"
    return respond({"customerId": cid, "exists": True, "name": customer.get("name"),
                    "eligibilityStatus": status, "eligible": eligible,
                    "reason": None if eligible else f"CUSTOMER_{status}"})
