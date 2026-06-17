"""checkout app (ALLOWED caller): runs a tiny CheckoutOrder workflow whose only job is
to call ProcessOrder on the orders app as a cross-app child workflow.

Cross-app scheduling only works from inside a workflow (ctx.call_child_workflow
takes app_id); a plain client cannot schedule a workflow on another app-id. The
access policy governs whether checkout may run ProcessOrder on orders.
"""
from contextlib import asynccontextmanager

import dapr.ext.workflow as wf
from fastapi import FastAPI, status
from pydantic import BaseModel

wfr = wf.WorkflowRuntime()


@wfr.workflow(name="CheckoutOrder")
def checkout_order(ctx: wf.DaprWorkflowContext, order: dict):
    return (yield ctx.call_child_workflow("ProcessOrder", input=order, app_id="orders"))


class Order(BaseModel):
    id: str
    amount: float


@asynccontextmanager
async def lifespan(app: FastAPI):
    wfr.start()
    yield
    wfr.shutdown()


app = FastAPI(lifespan=lifespan)


@app.post("/order", status_code=status.HTTP_202_ACCEPTED)
def start_order(order: Order):
    instance_id = wf.DaprWorkflowClient().schedule_new_workflow(
        checkout_order, input=order.model_dump()
    )
    return {"instance_id": instance_id}
