import json
import unittest
from unittest.mock import patch

import httpx
from openai import OpenAI

from model_client import ModelError, list_models, propose_plot


BASE = "https://provider.example/api/v1"
KEY = "test-credential"


def mock_service(handler):
    return patch("model_client.OpenAI", side_effect=lambda **settings: OpenAI(
        **settings, http_client=httpx.Client(transport=httpx.MockTransport(handler))
    ))


class ModelClientTests(unittest.TestCase):
    def test_models_use_configured_endpoint_and_authentication(self):
        def respond(request):
            self.assertEqual((request.method, request.url.path), ("GET", "/api/v1/models"))
            self.assertEqual(request.headers["authorization"], f"Bearer {KEY}")
            data = [{"id": name} for name in ("model-b", "model-a", "model-a", "")]
            return httpx.Response(200, json={"data": data})

        with mock_service(respond):
            self.assertEqual(list_models(BASE + "/", KEY), ["model-a", "model-b"])

    def test_local_service_can_use_an_empty_key_and_default_path(self):
        def respond(request):
            self.assertEqual(str(request.url), "http://127.0.0.1:11434/v1/models")
            return httpx.Response(200, json={"data": [{"id": "local-model"}]})

        with mock_service(respond):
            self.assertEqual(list_models("http://127.0.0.1:11434", ""), ["local-model"])

    def test_models_reject_empty_and_malformed_lists(self):
        for response, message in (({"data": []}, "没有返回"), ({"data": "wrong"}, "格式有误")):
            with self.subTest(response=response), mock_service(lambda request: httpx.Response(200, json=response)):
                with self.assertRaisesRegex(ModelError, message):
                    list_models(BASE, KEY)

    def test_invalid_connection_settings_are_rejected(self):
        cases = (
            ("", KEY, "Base URL"),
            ("ftp://provider.example/v1", KEY, "Base URL"),
            ("https://user@provider.example/v1", KEY, "Base URL"),
            ("https://provider.example:abc/v1", KEY, "Base URL"),
            (BASE + "?key=abc", KEY, "Base URL"),
            (BASE + "/models", KEY, "API 根地址"),
            (BASE, "invalid key", "API Key"),
        )
        for url, key, error in cases:
            with self.subTest(url=url), self.assertRaisesRegex(ModelError, error):
                list_models(url, key)

    def test_api_errors_do_not_expose_response_body(self):
        cases = ((401, "API Key"), (403, "权限"), (404, "路径"), (429, "限流"), (500, "HTTP 500"))
        for status, message in cases:
            with self.subTest(status=status), mock_service(
                lambda request: httpx.Response(status, json={"error": {"message": KEY}})
            ):
                with self.assertRaisesRegex(ModelError, message) as error:
                    list_models(BASE, KEY)
                self.assertNotIn(KEY, str(error.exception))

    def test_network_failure_gives_connection_message(self):
        def respond(request):
            raise httpx.ConnectError("connection failed", request=request)

        with mock_service(respond), self.assertRaisesRegex(ModelError, "网络连接"):
            propose_plot(BASE, KEY, "model-a", "画核心温度", (0, 3600))

    def test_chat_uses_metadata_and_parses_fenced_json(self):
        instruction = "画前 30 分钟的核心温度"
        proposal = {"chart": "line", "x": "time_s", "y": ["core_C"], "x_unit": None,
                    "y_unit": None, "time_range": {"first": [30, "min"]}}

        def respond(request):
            self.assertEqual((request.method, request.url.path), ("POST", "/api/v1/chat/completions"))
            body = json.loads(request.content)
            self.assertEqual(body["model"], "model-a")
            system_message, user_message = body["messages"]
            self.assertEqual(user_message, {"role": "user", "content": instruction})
            self.assertIn("core_C", system_message["content"])
            self.assertIn("0 到 3600 秒", system_message["content"])
            self.assertNotIn("22.40", system_message["content"])
            self.assertNotIn(KEY, request.content.decode())
            content = "<think>分析</think>\n```json\n" + json.dumps(proposal) + "\n```"
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        with mock_service(respond):
            self.assertEqual(propose_plot(BASE, KEY, "model-a", instruction, (0, 3600)), proposal)

    def test_chat_rejects_empty_and_non_json_responses(self):
        cases = (({"choices": []}, "没有返回"),
                 ({"choices": [{"message": {"content": "无法生成"}}]}, "无法作为 JSON"))
        for response, message in cases:
            with self.subTest(response=response), mock_service(lambda request: httpx.Response(200, json=response)):
                with self.assertRaisesRegex(ModelError, message):
                    propose_plot(BASE, KEY, "model-a", "画核心温度", (0, 3600))
