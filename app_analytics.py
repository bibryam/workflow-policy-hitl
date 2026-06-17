"""analytics app (DENIED caller): a read-only insights service that has no business
charging customers. It runs the same tiny AnalyticsOrder workflow as checkout, calling
ProcessOrder on the orders app as a cross-app child workflow.

Because the access policy lists only checkout, analytics's cross-app call is denied:
its AnalyticsOrder instance FAILS when it tries to run ProcessOrder on orders.
"""
from contextlib import asynccontextmanager

import dapr.ext.workflow as wf
from fastapi import FastAPI, status
from pydantic import BaseModel

wfr = wf.WorkflowRuntime()


@wfr.workflow(name="AnalyticsOrder")
def analytics_order(ctx: wf.DaprWorkflowContext, order: dict):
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
        analytics_order, input=order.model_dump()
    )
    return {"instance_id": instance_id}
