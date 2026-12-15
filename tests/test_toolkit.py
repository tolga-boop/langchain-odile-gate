import asyncio
import unittest
from unittest.mock import patch

import httpx
from langchain_core.tools import ToolException
from pydantic import ValidationError

from langchain_odile_gate import OdileGateToolkit


class ToolkitTest(unittest.TestCase):
    def setUp(self):
        self.g = OdileGateToolkit(
            project_id="demo", app_key="fictional-app", run_token="fictional-run"
        )
        p = patch("httpx.Client.request")
        self.send = p.start()
        self.addCleanup(p.stop)
        self.read = self.g.add_action(
            "read_ticket",
            "Read ticket",
            method="GET",
            path="/tickets/1",
            fields=("writes",),
        )

    def test_scoped(self):
        self.send.return_value = httpx.Response(
            200, json={"writes": 0, "private": "hidden"}
        )
        self.assertEqual(self.read.invoke({}), {"status": 200, "data": {"writes": 0}})
        self.assertEqual(
            self.send.call_args.args,
            ("GET", "https://gate.odilelabs.com/g/demo/tickets/1"),
        )
        self.assertEqual(
            self.send.call_args.kwargs["headers"],
            {"Authorization": "Bearer fictional-app", "X-Odile-Run": "fictional-run"},
        )
        self.assertEqual(self.g.get_tools(), [self.read])

    def test_leaks(self):
        for value in (
            str(self.read),
            repr(self.g),
            str(self.read.tool_call_schema),
            str(self.read.model_dump()),
        ):
            self.assertNotIn("fictional-", value)

    def test_override(self):
        for key in (
            "path",
            "body",
            "method",
            "headers",
            "action_id",
            "app_key",
            "run_token",
        ):
            with self.assertRaises(ValidationError):
                self.read.invoke({key: "other"})
        self.send.assert_not_called()

    def test_path(self):
        for path in (
            "/a/../b",
            "/a%2fb",
            "//other",
            "/a?b",
            "https://example.org",
            "/a#b",
            "/a\\b",
        ):
            with self.assertRaises(ValueError):
                self.g.add_action("test", "Example", method="GET", path=path)

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            self.g.add_action(
                "read_ticket", "Read ticket", method="GET", path="/tickets/2"
            )

    def test_write(self):
        body = {"x": 1}
        t = self.g.add_action(
            "patch_ticket",
            "Patch",
            method="PATCH",
            path="/tickets/1",
            body=body,
            idempotency_key="once",
            action_id="approved",
        )
        body["x"] = 2
        self.send.return_value = httpx.Response(
            409, headers={"x-gate-refused": "already_executed"}
        )
        self.assertEqual(
            asyncio.run(t.ainvoke({})), {"status": 409, "refusal": "already_executed"}
        )
        kw = self.send.call_args.kwargs
        self.assertEqual(kw["content"], b'{"x":1}')
        self.assertEqual(kw["headers"]["Idempotency-Key"], "once")
        self.assertEqual(kw["headers"]["X-Odile-Action"], "approved")

    def test_approval(self):
        t = self.g.add_action(
            "create_ticket",
            "Create",
            method="POST",
            path="/tickets",
            body={},
            idempotency_key="once",
        )
        self.send.return_value = httpx.Response(
            202, json={"action_id": "pending", "extra": 1}
        )
        self.assertEqual(t.invoke({}), {"status": 202, "action_id": "pending"})

    def test_missing_key(self):
        with self.assertRaises(ValueError):
            self.g.add_action("write", "write", method="POST", path="/tickets", body={})

    def test_missing_run(self):
        with self.assertRaises(ValueError):
            OdileGateToolkit(project_id="demo", app_key="x", run_token="")

    def test_timeout(self):
        self.send.side_effect = httpx.ReadTimeout("fictional-app")
        with self.assertRaises(ToolException) as e:
            self.read.invoke({})
        self.assertNotIn("fictional", str(e.exception))
        self.send.assert_called_once()

    def test_redirect(self):
        self.send.return_value = httpx.Response(
            302, headers={"location": "https://example.com"}
        )
        self.assertEqual(self.read.invoke({}), {"status": 302})
        self.send.assert_called_once()

    def test_sandbox(self):
        with self.assertRaises(ValidationError):
            self.g.sandbox().invoke({"scenario": "unlisted"})
        self.send.return_value = httpx.Response(429)
        with self.assertRaises(ToolException):
            self.g.sandbox().invoke({"scenario": "loop"})
