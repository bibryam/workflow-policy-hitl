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
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"A","amount":50}'
```

```bash
curl -X POST http://localhost:5403/order -H 'Content-Type: application/json' -d '{"id":"B","amount":50}'
```
Both complete — *anything in the namespace can charge a customer.*

**Lock all workflow APIs down:**
```bash
diagrid workflow access-policy create orders-policy
```

**Inspect the policy**
```bash
diagrid workflow access-policy get orders-policy -o yaml
```


**Try the same call after the policy is applied.**
```bash
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"A","amount":50}'
```


**Update the policy (allow only checkout app to schedule workflows or activities):**
```bash
diagrid workflow access-policy update orders-policy --scopes orders --callers checkout
```


**After: checkout's order completes, analytics's is denied.** Both POSTs return `202` (each caller
schedules its own workflow); the difference is what happens on the cross-app call to `orders`:

```bash
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"A","amount":50}'
```

```bash
curl -X POST http://localhost:5403/order -H 'Content-Type: application/json' -d '{"id":"B","amount":50}'
```

**Alternatively, create/update policies in YAML for more granular control:**
```bash
diagrid apply -f orders-policy.yaml
```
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



# Start a large order from checkout. It requires approval
```bash
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"big-1","amount":1000}'
```
```bash
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"big-2","amount":2000}'
```
```bash
curl -X POST http://localhost:5402/order -H 'Content-Type: application/json' -d '{"id":"big-3","amount":3000}'
```

# Check workflow status and raise events
```bash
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
 