import json
import unittest
from unittest.mock import patch

import httpx
from openai import OpenAI

from model_client import ModelError, list_models, propose_plot
from plotting import read_csv, read_csv_bytes


BASE = "https://provider.example/api/v1"
KEY = "test-credential"
DATA = read_csv()
CLIMATE = read_csv_bytes(
    (
        "recorded_on,indoor_humidity_pct,outdoor_humidity_pct,备注\n"
        "2026-12-01,45,65,甲\n"
        "2026-12-02,49,61,乙\n"
    ).encode(),
    "climate.csv",
)
PROPOSAL = {
    "chart": "line",
    "x": "time_s",
    "y": ["core_C"],
    "labels": {"time_s": "时间", "core_C": "核心温度"},
    "source_units": {"time_s": "s", "core_C": "°C"},
    "display_units": {"time_s": "min", "core_C": "°C"},
    "range": {"start": 0, "end": 30},
}


def mock_service(handler):
    return patch(
        "model_client.OpenAI",
        side_effect=lambda **settings: OpenAI(
            **settings, http_client=httpx.Client(transport=httpx.MockTransport(handler))
        ),
    )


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
            propose_plot(BASE, KEY, "model-a", "画核心温度", DATA)

    def test_chat_prompt_is_built_from_actual_csv_and_parses_fenced_json(self):
        instruction = "画前 30 分钟的核心温度"
        requests = []

        def respond(request):
            body = json.loads(request.content)
            requests.append(body)
            prompt = body["messages"][0]["content"]
            self.assertEqual(body["model"], "model-a")
            self.assertEqual(body["temperature"], 0)
            self.assertEqual((request.method, request.url.path), ("POST", "/api/v1/chat/completions"))
            if '"targets"' in prompt:
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": '{"targets": []}'}}]},
                )
            system_message, user_message = body["messages"]
            self.assertEqual(user_message, {"role": "user", "content": instruction})
            prompt = system_message["content"]
            self.assertIn("time_s,surface_C,core_C,power_W", prompt)
            self.assertIn("61 行", prompt)
            self.assertIn("22.4", prompt)
            self.assertIn("source_units", prompt)
            self.assertIn("[数字, 单位]", prompt)
            self.assertIn("补充选择 CSV 列", prompt)
            self.assertNotIn(KEY, request.content.decode())
            content = "<think>分析</think>\n```json\n" + json.dumps(PROPOSAL) + "\n```"
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        with mock_service(respond):
            self.assertEqual(propose_plot(BASE, KEY, "model-a", instruction, DATA), PROPOSAL)
        self.assertEqual(len(requests), 2)

    def test_chat_prompt_uses_columns_of_other_csv(self):
        def respond(request):
            prompt = json.loads(request.content)["messages"][0]["content"]
            if '"targets"' in prompt:
                self.assertIn("indoor_humidity_pct", prompt)
                self.assertNotIn("surface_C", prompt)
                return httpx.Response(
                    200, json={"choices": [{"message": {"content": '{"targets": []}'}}]}
                )
            self.assertIn("recorded_on,indoor_humidity_pct,outdoor_humidity_pct,备注", prompt)
            self.assertIn("2026-12-01", prompt)
            self.assertNotIn("surface_C", prompt)
            return httpx.Response(200, json={"choices": [{"message": {"content": "null"}}]})

        with mock_service(respond):
            self.assertIsNone(propose_plot(BASE, KEY, "model-a", "画湿度", CLIMATE))

    def test_multiple_candidate_columns_return_clarification_without_planning(self):
        requests = []
        targets = {
            "targets": [
                {
                    "term": "温度",
                    "columns": [
                        {"name": "surface_C", "label": "表面温度"},
                        {"name": "core_C", "label": "核心温度"},
                        {"name": "missing", "label": "不存在"},
                    ],
                }
            ]
        }

        def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(targets)}}]}
            )

        with mock_service(respond):
            result = propose_plot(BASE, KEY, "model-a", "画前 30 分钟的温度变化", DATA)
        self.assertEqual(len(requests), 1)
        self.assertEqual(result["question"], "“温度”可能对应多列，请选择要绘制的列。")
        self.assertEqual(
            result["options"],
            [
                {"label": "表面温度", "y": ["surface_C"]},
                {"label": "核心温度", "y": ["core_C"]},
                {"label": "对比：表面温度、核心温度", "y": ["surface_C", "core_C"]},
            ],
        )

    def test_multi_series_instruction_skips_clarification(self):
        targets = {
            "targets": [
                {"term": "表面温度", "columns": [{"name": "surface_C", "label": "表面温度"}]},
                {"term": "核心温度", "columns": [{"name": "core_C", "label": "核心温度"}]},
            ]
        }

        def respond(request):
            prompt = json.loads(request.content)["messages"][0]["content"]
            if '"targets"' in prompt:
                return httpx.Response(
                    200, json={"choices": [{"message": {"content": json.dumps(targets)}}]}
                )
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(PROPOSAL)}}]}
            )

        with mock_service(respond):
            result = propose_plot(BASE, KEY, "model-a", "用折线图对比表面温度和核心温度", DATA)
        self.assertEqual(result, PROPOSAL)

    def test_supplement_instruction_skips_target_call(self):
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(PROPOSAL)}}]}
            )

        with mock_service(respond):
            result = propose_plot(
                BASE, KEY, "model-a", '画前 30 分钟的温度变化。补充选择 CSV 列 ["core_C"]。', DATA
            )
        self.assertEqual(len(requests), 1)
        self.assertEqual(result, PROPOSAL)

    def test_supplement_columns_override_the_model_selection(self):
        extra = {
            "chart": "line",
            "x": "time_s",
            "y": ["surface_C", "core_C"],
            "labels": {"time_s": "时间", "surface_C": "表面温度", "core_C": "核心温度"},
            "source_units": {"time_s": "s", "surface_C": "°C", "core_C": "°C"},
            "display_units": {"time_s": "min", "surface_C": "°C", "core_C": "°C"},
            "range": {"start": [0, "min"], "end": [30, "min"]},
        }

        def respond(request):
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(extra)}}]}
            )

        with mock_service(respond):
            result = propose_plot(
                BASE, KEY, "model-a", '画前 30 分钟的温度变化。补充选择 CSV 列 ["core_C"]。', DATA
            )
        self.assertEqual(result["y"], ["core_C"])
        for field in ("labels", "source_units", "display_units"):
            self.assertEqual(set(result[field]), {"time_s", "core_C"})

    def test_chat_rejects_empty_and_non_json_responses(self):
        cases = (
            ({"choices": []}, "没有返回"),
            ({"choices": [{"message": {"content": "无法生成"}}]}, "无法作为 JSON"),
        )
        for response, message in cases:
            with self.subTest(response=response), mock_service(lambda request: httpx.Response(200, json=response)):
                with self.assertRaisesRegex(ModelError, message):
                    propose_plot(BASE, KEY, "model-a", "画核心温度", DATA)

