import unittest
import warnings

warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient`")
from fastapi.testclient import TestClient

import web_ui.server as server


class WebSafetyTests(unittest.TestCase):
    def setUp(self):
        with server._lock:
            server.state["phase"] = "idle"
            server.state["armed_until"] = 0
            server.state["error"] = None
        self.client = TestClient(server.app)

    def tearDown(self):
        self.client.close()

    def test_status_does_not_expose_internal_arm_deadline(self):
        payload = self.client.get("/api/status").json()
        self.assertNotIn("armed_until", payload)
        self.assertFalse(payload["armed"])

    def test_real_show_rejected_without_arm(self):
        response = self.client.post("/api/start_show")
        self.assertEqual(response.status_code, 409)
        self.assertIn("not armed", response.json()["error"])

    def test_arm_requires_exact_phrase(self):
        rejected = self.client.post("/api/arm", json={"phrase": "yes"})
        self.assertEqual(rejected.status_code, 400)
        accepted = self.client.post(
            "/api/arm",
            json={"phrase": "ARM REAL LIGHTS"},
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertTrue(self.client.get("/api/status").json()["armed"])

    def test_prompt_addition_has_a_safe_size_limit(self):
        self.assertEqual(
            server._read_prompt_addition({"prompt_addition": "  use blue  "}),
            "use blue",
        )
        with self.assertRaisesRegex(ValueError, "4000 characters or fewer"):
            server._read_prompt_addition(
                {"prompt_addition": "x" * (server.MAX_PROMPT_ADDITION_LENGTH + 1)}
            )
