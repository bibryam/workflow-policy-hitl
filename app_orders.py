"""orders app: hosts the ProcessOrder workflow + activities and runs the runtime.

This app is a pure workflow worker — it deliberately exposes NO HTTP endpoint for
scheduling. Only authorized caller apps (per the access policy) may start
ProcessOrder; orders just runs it.
"""
from contextlib import asynccontextmanager
from datetime import timedelta

import dapr.ext.workflow as wf
from fastapi import FastAPI

# Large orders wait this long for a human approval; if it times out, escalate to a
# manager who gets a much shorter window.
APPROVAL_TIMEOUT = timedelta(seconds=260)
MANAGER_TIMEOUT = timedelta(seconds=10)

wfr = wf.WorkflowRuntime()


@wfr.activity
def reserve_inventory(ctx, order: dict) -> str:
    return f"reserved inventory for {order['id']}"


@wfr.activity
def charge_payment(ctx, order: dict) -> str:
    return f"charged {order['amount']} for {order['id']}"


@wfr.activity
def notify_manager(ctx, order: dict) -> str:
    return f"manager notified to approve order {order['id']}"


# Escalation child workflow: runs when the approver doesn't respond in time. Notify a
# manager, then wait a short window for their decision (or auto-reject).
@wfr.workflow(name="EscalateToManager")
def escalate_to_manager(ctx: wf.DaprWorkflowContext, order: dict):
    yield ctx.call_activity(notify_manager, input=order)
    try:
        yield ctx.wait_for_external_event("manager_decision", timeout=MANAGER_TIMEOUT)
        yield ctx.call_activity(charge_payment, input=order)
        return f"order {order['id']} confirmed by manager"
    except TimeoutError:
        return f"order {order['id']} auto-rejected (no manager response)"


@wfr.workflow(name="ProcessOrder")
def process_order(ctx: wf.DaprWorkflowContext, order: dict):
    yield ctx.call_activity(reserve_inventory, input=order)

    # Orders over 500 wait for a human to approve before charging.
    if order["amount"] > 500:
        try:
            decision = yield ctx.wait_for_external_event("approval", timeout=APPROVAL_TIMEOUT)
        except TimeoutError:
            # No approval in time -> escalate to a manager child workflow.
            outcome = yield ctx.call_child_workflow(
                escalate_to_manager, input=order, instance_id=f"{ctx.instance_id}-escalation"
            )
            return f"escalated -> {outcome}"
        if str(decision).lower() != "yes":
            return f"order {order['id']} rejected"

    yield ctx.call_activity(charge_payment, input=order)
    return f"order {order['id']} confirmed"


@asynccontextmanager
async def lifespan(app: FastAPI):
    wfr.start()
    yield
    wfr.shutdown()


# No business endpoints: orders only hosts and runs the workflow. The FastAPI app
# exists to run the workflow runtime (via lifespan) and hold the Dapr app port.
app = FastAPI(lifespan=lifespan)
