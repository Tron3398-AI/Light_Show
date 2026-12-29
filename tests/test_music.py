import unittest

import numpy as np

from Lumos_Music import (
    Lumos_Music,
    _parse_keyframes,
    _request_gemini_creative_plan,
    _request_lm_studio_creative_plan,
    _request_openai_creative_plan,
)


class MusicAnalysisTests(unittest.TestCase):
    def test_silence_normalization_never_produces_nan(self):
        normalized = Lumos_Music._normalize(np.zeros((1, 4)))
        self.assertTrue(np.all(np.isfinite(normalized)))
        self.assertTrue(np.all(normalized == 0))

    def test_model_parser_rejects_truncated_json(self):
        with self.assertRaisesRegex(ValueError, "not complete JSON"):
            _parse_keyframes('{"sections": [{"start": 0}')

    def test_model_parser_accepts_json_code_fence(self):
        self.assertEqual(
            _parse_keyframes('```json\n{"sections": []}\n```'),
            {"sections": []},
        )

    def test_model_parser_extracts_json_surrounded_by_text(self):
        self.assertEqual(
            _parse_keyframes('Here is the plan:\n{"sections": []}\nHope you enjoy it!'),
            {"sections": []},
        )

    def test_openai_request_uses_gpt_terra(self):
        class Message:
            content = '{"sections": []}'

        class Choice:
            message = Message()

        class Response:
            choices = [Choice()]

        class Completions:
            def __init__(self):
                self.kwargs = None

            def create(self, **kwargs):
                self.kwargs = kwargs
                return Response()

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        client = Client()
        result = _request_openai_creative_plan(
            client, "gpt-5.6-terra", "make a plan", reasoning_effort="medium"
        )

        self.assertEqual(result, '{"sections": []}')
        self.assertEqual(client.chat.completions.kwargs["model"], "gpt-5.6-terra")
        self.assertEqual(client.chat.completions.kwargs["reasoning_effort"], "medium")
        self.assertEqual(
            client.chat.completions.kwargs["response_format"], {"type": "json_object"}
        )
        self.assertEqual(
            client.chat.completions.kwargs["messages"][1]["content"], "make a plan"
        )

    def test_lm_studio_request_uses_openai_chat_completions(self):
        class Message:
            content = '{"sections": []}'

        class Choice:
            message = Message()

        class Response:
            choices = [Choice()]

        class Completions:
            def __init__(self):
                self.kwargs = None

            def create(self, **kwargs):
                self.kwargs = kwargs
                return Response()

        class Chat:
            def __init__(self):
                self.completions = Completions()

        class Client:
            def __init__(self):
                self.chat = Chat()

        client = Client()
        result = _request_lm_studio_creative_plan(
            client, "google/gemma-4-e4b", "make a plan"
        )

        self.assertEqual(result, '{"sections": []}')
        self.assertEqual(client.chat.completions.kwargs["model"], "google/gemma-4-e4b")
        self.assertEqual(len(client.chat.completions.kwargs["messages"]), 2)
        self.assertEqual(
            client.chat.completions.kwargs["messages"][1]["content"], "make a plan"
        )

    def test_gemini_request_uses_gemini_flash_json_output(self):
        class Response:
            text = '{"sections": []}'

        class Models:
            def __init__(self):
                self.kwargs = None

            def generate_content(self, **kwargs):
                self.kwargs = kwargs
                return Response()

        class Client:
            def __init__(self):
                self.models = Models()

        client = Client()
        result = _request_gemini_creative_plan(
            client, "gemini-3.5-flash", "make a plan", "HIGH"
        )

        self.assertEqual(result, '{"sections": []}')
        self.assertEqual(client.models.kwargs["model"], "gemini-3.5-flash")
        self.assertEqual(client.models.kwargs["contents"], "make a plan")

    def test_user_prompt_addition_is_included_before_analysis(self):
        analyzer = Lumos_Music()
        analyzer.song = "example.m4a"
        analyzer.get_song_summary = lambda: {
            "duration": 10.0,
            "tempo": 120.0,
            "beats": [],
            "onsets": [],
            "drops": [],
            "timeline": [],
        }

        prompt = analyzer.generate_prompt("Use emerald green for every chorus.")

        marker = "USER PROMPT ADDITION (highest creative priority"
        self.assertIn(marker, prompt)
        self.assertIn("Use emerald green for every chorus.", prompt)
        self.assertLess(prompt.index(marker), prompt.index("MUSICAL ANALYSIS:"))
