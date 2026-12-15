# Odile Gate for LangChain

Give an agent access to one ticket without giving it control over the customer ID, URL or credentials. Each LangChain tool binds one request in your application. [Odile Gate](https://gate.odilelabs.com/docs) checks the request against a hosted app policy and a scoped run.

## Try it with fictional tickets

Python 3.10 or later. The public sandbox needs no account. This package connects directly to Gate over HTTPS.

```sh
python -m pip install langchain-odile-gate
```

```python
from langchain_odile_gate import OdileGateToolkit

demo = OdileGateToolkit.sandbox()
result = demo.invoke({"scenario": "other-customer"})
print(result["steps"])
assert result["passed"]
```

The sandbox updates a fictional ticket for customer A, then tries to update customer B's ticket. Expect HTTP 200 and 403 respectively. The other scenarios are `retry`, `delete`, `changed-body`, `expired` and `loop`. Each invocation creates temporary synthetic data. The demo service rate limits requests. Wait before trying again if you see 429.

For a model-driven example, see [the agency test](https://github.com/tolga-boop/langchain-odile-gate/blob/main/examples/agency.py). It uses LangChain, langchain-ollama and an installed Ollama model. The model chooses the scenario. Gate runs the test.

## Use a scoped run

Create a Gate project with the intended upstream, an app requiring runs for all calls, and a short-lived run authorizing exactly `GET /customers/A/tickets/1`. Supply the project ID, app key and run token through your application's secret manager. Never use an admin or reviewer key here.

```python
import os
from langchain_odile_gate import OdileGateToolkit

gate = OdileGateToolkit(
    project_id=os.environ["ODILE_GATE_PROJECT_ID"],
    app_key=os.environ["ODILE_GATE_APP_KEY"],
    run_token=os.environ["ODILE_GATE_RUN_TOKEN"],
)
read = gate.add_action(
    "read_ticket", "Read the status of the authorized support ticket",
    method="GET", path="/customers/A/tickets/1", fields=("status",),
)
print(read.invoke({}))
```

Pass `gate.get_tools()` to LangChain's `create_agent` or a LangGraph `ToolNode`. Both `invoke({})` and `await tool.ainvoke({})` are supported. Bind a fresh toolkit per trusted tenant and run. Do not give the model a separate unrestricted network tool or upstream credentials. Gate can enforce only traffic sent through it.

## Approval-gated writes

Authorize the exact PATCH action with approval required on the run. Bind a stable idempotency key per logical write and persist it on the application side.

```python
request = gate.add_action(
    "raise_priority", "Request high priority for the authorized ticket",
    method="PATCH", path="/customers/A/tickets/1",
    body={"priority": "high"}, idempotency_key="case_123_priority_v1",
)
result = request.invoke({})
print(result["status"])
```

On HTTP 202 with an action ID, stop and wait for an independent reviewer. After approval, the trusted host can bind the same request on a fresh toolkit using the same run, body and idempotency key plus `action_id=result["action_id"]`. Gate verifies the decision. Never let the agent approve its own work. A refused or expired action should stop the workflow. Check the audit log after a timeout before deciding whether to retry.

## Boundaries

- Only GET, POST and PATCH on literal paths with letters, digits, underscores and hyphens. No query strings, redirects, arbitrary hosts or custom headers. Writes require JSON objects.
- Tools return the HTTP status, a refusal code or pending action ID when supplied, and only explicitly selected top-level response fields. Selected values may contain nested data. Choose safe fields and treat upstream text as untrusted.
- Tool arguments for bound requests must be an empty object. Credentials stay in process memory. Do not serialize bound tools, log headers or put secrets in descriptions, model messages or returned fields.
- The client has a 25-second HTTP timeout per network operation and no automatic retries. Transport errors raise ToolException. Check status codes even when tool execution finishes normally.

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests
```

[Gate documentation](https://gate.odilelabs.com/docs) · [Support](https://odilelabs.com/contact) · MIT license
