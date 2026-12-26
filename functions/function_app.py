"""Azure Functions entry point (Python v2 model).

Each blueprint is an independent HTTP-triggered function with one responsibility. The order of
calls, branching, parallelism, retries and error handling live in the Logic Apps workflows,
not here.
"""
import azure.functions as func

from fn_calculate_total import bp as calculate_total
from fn_check_customer import bp as check_customer
from fn_check_inventory import bp as check_inventory
from fn_confirm_and_update_inventory import bp as confirm_and_update_inventory
from fn_generate_report import bp as generate_report
from fn_process_payment import bp as process_payment
from fn_read_and_validate import bp as read_and_validate
from fn_reject_order import bp as reject_order
from fn_send_notification import bp as send_notification

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)
for blueprint in (read_and_validate, check_customer, check_inventory, calculate_total, process_payment,
                  confirm_and_update_inventory, send_notification, generate_report, reject_order):
    app.register_functions(blueprint)
