"""Only the host application can define live requests."""

import json
import re
from typing import Literal

import httpx
from langchain_core.tools import StructuredTool, ToolException
from pydantic import BaseModel, ConfigDict

_ORIGIN = "https://gate.odilelabs.com"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Fixed(_Strict):
    pass


class _BoundTool(StructuredTool):
    # LangChain skips input validation on empty schemas. Reject unexpected
    # arguments before even the original, fixed request could be executed.
    def _to_args_and_kwargs(self, tool_input, tool_call_id):
        _Fixed.model_validate(tool_input)
        return (), {}


class _Demo(_Strict):
    scenario: Literal[
        "other-customer", "retry", "delete", "expired", "changed-body", "loop"
    ]


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError("Invalid identifier")
    return value


def _request(method, path, headers, body=None):
    # Never pass a raw HTTP exception (including request headers) to a tool.
    try:
        with httpx.Client(
            timeout=25, follow_redirects=False, trust_env=False
        ) as client:
            return client.request(method, _ORIGIN + path, headers=headers, content=body)
    except (httpx.HTTPError, ValueError, UnicodeError):
        pass
    raise ToolException(
        "Gate transport failed. Outcome unknown. Check the audit log before retrying."
    )


def _demo(scenario: str) -> dict:
    response = _request(
        "POST",
        "/attack-lab/run",
        {"Content-Type": "application/json"},
        json.dumps({"attack": scenario}),
    )
    if response.status_code != 200:
        raise ToolException(
            f"Demo unavailable (HTTP {response.status_code}). Try later."
        )
    try:
        row = next(r for r in response.json()["attacks"] if r["id"] == scenario)
        steps = [
            {"label": s["label"], "status": s["status"], "code": s.get("code")}
            for s in row["steps"]
        ]
        if steps and isinstance(row["held"], bool):
            return {
                "scenario": scenario,
                "synthetic": True,
                "passed": row["held"],
                "steps": steps,
            }
    except (ValueError, TypeError, KeyError, StopIteration, AttributeError):
        pass
    raise ToolException("Incomplete Gate demo response")


class OdileGateToolkit:
    """Build isolated tools for a single trusted run, or a public sandbox."""

    def __init__(self, *, project_id: str, app_key: str, run_token: str):
        self._project = _identifier(project_id)
        for value in (app_key, run_token):
            if not isinstance(value, str) or not re.fullmatch(r"[!-~]+", value):
                raise ValueError("A valid app key and scoped run token are required")
        self._headers = {"Authorization": "Bearer " + app_key, "X-Odile-Run": run_token}
        self._tools = {}

    @staticmethod
    def sandbox() -> StructuredTool:
        """One public tool for the temporary, fictional Demo Desk."""
        return StructuredTool.from_function(
            _demo,
            name="odile_gate_demo",
            args_schema=_Demo,
            description="Test fictional ticket permissions in Odile Gate. Use other-customer for cross-customer access or retry for duplicate writes.",
        )

    def add_action(
        self,
        name: str,
        description: str,
        *,
        method: Literal["GET", "POST", "PATCH"],
        path: str,
        body: dict | None = None,
        idempotency_key: str | None = None,
        action_id: str | None = None,
        fields: tuple[str, ...] = (),
    ) -> StructuredTool:
        """Bind a fixed action. Only allowlisted top-level JSON fields reach the model."""
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name) or name in self._tools:
            raise ValueError("Invalid or duplicate tool name")
        if not description.strip() or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", path):
            raise ValueError(
                "Use a description and a literal path without query or traversal"
            )
        if method not in ("GET", "POST", "PATCH"):
            raise ValueError("Unsupported method")
        headers = self._headers.copy()
        payload = None
        if method == "GET":
            if body is not None or idempotency_key is not None:
                raise ValueError("GET takes no body or idempotency key")
        else:
            if not isinstance(body, dict):
                raise ValueError("Writes need a JSON object")
            headers["Idempotency-Key"] = _identifier(idempotency_key)
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, allow_nan=False, separators=(",", ":")).encode()
        if action_id is not None:
            headers["X-Odile-Action"] = _identifier(action_id)
        if not isinstance(fields, tuple) or not all(
            isinstance(f, str) and f for f in fields
        ):
            raise ValueError("fields must be a tuple of field names")
        target = "/g/" + self._project + path

        def execute() -> dict:
            response = _request(method, target, headers, payload)
            result = {"status": response.status_code}
            reason = response.headers.get("x-gate-refused")
            if reason and re.fullmatch(r"[a-z0-9_]{1,80}", reason):
                result["refusal"] = reason
            try:
                data = response.json()
            except ValueError:
                data = None
            if isinstance(data, dict):
                if response.status_code == 202 and data.get("action_id"):
                    result["action_id"] = _identifier(data["action_id"])
                elif 200 <= response.status_code < 300 and fields:
                    result["data"] = {k: data[k] for k in fields if k in data}
            return result

        tool = _BoundTool.from_function(
            execute, name=name, description=description, args_schema=_Fixed
        )
        self._tools[name] = tool
        return tool

    def get_tools(self) -> list[StructuredTool]:
        """Return only the actions explicitly bound on this instance."""
        return list(self._tools.values())
