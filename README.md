# Workflow Access Policy + Human-in-the-Loop (Dapr 1.18 / Catalyst)

Two demos on one shared `ProcessOrder` workflow and a single 3-app Catalyst project:

- **Demo 1 — Workflow access policies:** only the `checkout` app may *schedule* the privileged
  `ProcessOrder` workflow on `orders`. The `analytics` app is denied.
- **Demo 2 — Human-in-the-loop:** the same workflow pauses on a human `approval` event for large orders.

## Apps

| App | Port | Role |
|-----|------|------|
| `orders` | 5401 | Pure workflow worker — hosts/runs `ProcessOrder`, no scheduling endpoint |
| `checkout` | 5402 | Allowed caller — runs `CheckoutOrder`, which calls `ProcessOrder` on `orders` |
| `analytics` | 5403 | Unauthorized caller — runs `AnalyticsOrder`; its cross-app call to `orders` is denied |

`ProcessOrder` reserves inventory, then charges payment. Orders over **500** wait up to **60s** for a
human `approval` (`"yes"`/`"no"`); on timeout they escalate to a manager child workflow (10s window).

## Prerequisites

- Python 3.11+
- `diagrid` CLI, logged in, default project `dapr-118-celebration`
- Demos run against Catalyst's managed workflow store — no local Redis needed

## Setup

```bash
cd workflow-policy-hitl
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Run all three apps against Catalyst (the App IDs are created from dapr.yaml)
diagrid dev run -f dapr.yaml
```

> **How cross-app scheduling works.** A plain client can't start a workflow on another app-id — in
> Dapr 1.18, cross-app scheduling only works *from inside a workflow*. So each caller runs a one-line
> workflow (`CheckoutOrder` / `AnalyticsOrder`) that calls `ctx.call_child_workflow("ProcessOrder", app_id="orders")`. The
> access policy governs that cross-app call.

## Demo 1 — Workflow access policies

```
                     WorkflowAccessPolicy  (scope: orders)
                     allow:  checkout → schedule(ProcessOrder)
                     default: DENY everything else
                     ───────────────────────────────────────

   ┌────────────┐   schedule ProcessOrder   ┌───────────┐
   │  checkout  │ ────────────────────────▶ │  ALLOW ✓  │ ──▶ ┌──────────────────────┐
   └────────────┘                           └───────────┘     │        orders        │
                                                              │  hosts ProcessOrder  │
   ┌────────────┐   schedule ProcessOrder   ┌───────────┐     │  reserve → charge    │
   │ analytics  │ ────────────────────────▶ │  DENY  ✗  │     └──────────────────────┘
   └────────────┘                           └───────────┘
```

**Before (no policy): everyone can schedule.**
```bash
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"a","amount":50}'
curl -X POST http://localhost:5403/order -H 'Content-Type: application/json' -d '{"id":"b","amount":50}'
```
Both complete — *anything in the mesh can charge a customer.*

**Apply the policy (allow only checkout):**
```bash
diagrid workflow access-policy create -f orders-policy.yaml --wait
```

**After: checkout's order completes, analytics's is denied.** Both POSTs return `202` (each caller
schedules its own workflow); the difference is what happens on the cross-app call to `orders`:
```bash
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"c","amount":50}'
curl -X POST http://localhost:5403/order -H 'Content-Type: application/json' -d '{"id":"d","amount":50}'

# checkout's CheckoutOrder COMPLETED; analytics's AnalyticsOrder FAILED (denied calling ProcessOrder on orders)
diagrid workflow list --app-id checkout
diagrid workflow list --app-id analytics
```
The denial shows up as `analytics`'s `AnalyticsOrder` **failing** on the cross-app call — error
`access denied by workflow access policy` — visible in the Catalyst workflow graph (a
`ChildWorkflowInstanceFailed` event), not as an HTTP error. checkout's run completes normally.

**Encore (optional): add analytics, and it's instantly allowed.**
Add `- appID: analytics` under `callers` in `orders-policy.yaml`, then:
```bash
diagrid apply -f orders-policy.yaml
```
Revert the file afterwards to restore the deny.

## Demo 2 — Human-in-the-loop

```
                 ProcessOrder  (large order)
                        │
                        ▼
                wait "approval"  (60s)
            ┌───────────┼───────────────┐
          "yes"       "no"          60s timeout
            ▼           ▼                ▼
        ✓ charged   ✗ rejected   EscalateToManager (child workflow)
                                   notify_manager
                                   wait "manager_decision"  (10s)
                                     ├─ raised  → ✓ charged (by manager)
                                     └─ timeout → ✗ auto-rejected
```

```bash
# Start a large order from checkout. Its CheckoutOrder calls ProcessOrder on orders, which parks.
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"big-1","amount":5000}'

# Find the parked ProcessOrder instance on orders (RUNNING — waiting on "approval", up to 60s)
diagrid workflow list --app-id orders

# Approve within 60s (or send '"no"' to reject):
diagrid workflow raise-event --app-id orders --instance-id <orders_instance_id> \
  --event-name approval --data '"yes"'

# ...or do nothing for 60s -> it escalates to the EscalateToManager child (<orders_instance_id>-escalation).
# Approve as the manager within 10s, else it auto-rejects:
diagrid workflow raise-event --app-id orders --instance-id <orders_instance_id>-escalation \
  --event-name manager_decision
```
On approval (or manager approval) the order charges and completes, and checkout's `CheckoutOrder`
finishes too. Send `'"no"'` to see the reject path, or let both windows lapse to see auto-rejection.

> **Note on scope:** In Dapr 1.18 only the `schedule` operation is enforced cross-app by access
> policies. Raising the `approval` event is a self-operation on `orders`, so it is an operational
> action (from the console/CLI), not a policy-gated cross-app call. The two demos stay separate.

## Teardown

```bash
diagrid dev stop
diagrid workflow access-policy delete orders-policy
```
