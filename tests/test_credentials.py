import os
import unittest
from unittest.mock import patch

from Lumos_Music import provider_credentials, request_plan
from web_ui.server import redact


class CredentialsTests(unittest.TestCase):
    def test_missing_credentials_fail_closed(self):
        for provider in ("openai", "gemini", "local", "lm_studio", "compatible"):
            with self.subTest(provider=provider), patch.dict(
                os.environ, {"LLM_PROVIDER": provider}, clear=True
            ):
                with self.assertRaisesRegex(RuntimeError, "Set "):
                    provider_credentials()

    def test_providers_do_not_share_credentials(self):
        for provider, name in [
            ("openai", "OPENAI_API_KEY"),
            ("gemini", "GEMINI_API_KEY"),
            ("lm_studio", "LM_STUDIO_API_KEY"),
            ("compatible", "COMPATIBLE_API_KEY"),
        ]:
            with self.subTest(provider=provider), patch.dict(
                os.environ, {"LLM_PROVIDER": provider, "OPENAI_API_KEY": "other"}, clear=True
            ):
                if provider != "openai":
                    with self.assertRaises(RuntimeError):
                        provider_credentials()
                os.environ[name] = "fixture-value"
                self.assertEqual(provider_credentials(), (provider, "fixture-value"))
                self.assertEqual(redact("key=fixture-value"), "key=[redacted]")

    def test_typo_cannot_fall_back_to_openai(self):
        with patch.dict(os.environ, {"LLM_PROVIDER": "typo"}, clear=True):
            with self.assertRaises(ValueError):
                provider_credentials()

    def test_custom_endpoint_and_key(self):
        with patch.dict(os.environ, {
            "COMPATIBLE_BASE_URL": "https://example.invalid/v1",
            "COMPATIBLE_MODEL": "mock-model",
        }, clear=True), patch("openai.OpenAI") as client:
            completion = client.return_value.__enter__.return_value.chat.completions.create
            completion.return_value.choices = [unittest.mock.Mock()]
            completion.return_value.choices[0].message.content = "{}"
            self.assertEqual(request_plan("compatible", "fixture", "prompt"),
                             ("{}", "compatible:mock-model"))
            client.assert_called_once_with(base_url="https://example.invalid/v1", api_key="fixture")
