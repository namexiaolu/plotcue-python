import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from model_client import ModelError
from plotting import CSV_PATH, read_csv


APP = Path(__file__).resolve().parents[1] / "app.py"
PROPOSAL = {
    "chart": "line",
    "x": "time_s",
    "y": ["core_C"],
    "labels": {"time_s": "时间", "core_C": "核心温度"},
    "source_units": {"time_s": "s", "core_C": "°C"},
    "display_units": {"time_s": "min", "core_C": "°C"},
    "range": {"start": 0, "end": 30},
}
CLARIFY = {
    "question": "“温度”对应表面温度和核心温度两列，请选择要绘制的列。",
    "options": [
        {"label": "表面温度", "y": ["surface_C"]},
        {"label": "核心温度", "y": ["core_C"]},
        {"label": "两者对比", "y": ["surface_C", "core_C"]},
    ],
}
CLIMATE_CSV = (
    "recorded_on,indoor_humidity_pct,outdoor_humidity_pct,备注\n"
    "2026-12-01,45,65,甲\n"
    "2026-12-02,49,61,乙\n"
    "2026-12-03,52,59,丙\n"
).encode()


class AppTests(unittest.TestCase):
    def test_model_clarification_is_shown_instead_of_a_chart(self):
        with patch("model_client.list_models", return_value=["model-a"]), patch(
            "model_client.propose_plot", side_effect=[CLARIFY, PROPOSAL]
        ) as propose:
            app = AppTest.from_file(str(APP), default_timeout=15).run()
            app.button(key="load_models").click().run()
            app.selectbox(key="model_id").select("model-a").run()
            app.text_area(key="instruction").set_value("画前 30 分钟的温度变化")
            app.button(key="parse").click().run()
            self.assertIn("表面温度和核心温度", app.warning[0].value)
            self.assertEqual(app.radio(key="clarification_choice").options, ["表面温度", "核心温度", "两者对比"])
            self.assertFalse(app.get("plotly_chart"))
            self.assertNotIn("confirm", [button.key for button in app.button])

            app.radio(key="clarification_choice").set_value("核心温度").run()
            app.button(key="apply_clarification").click().run()
            self.assertIn('补充选择 CSV 列 ["core_C"]', app.text_area(key="instruction").value)
            self.assertNotIn("clarification_choice", [widget.key for widget in app.radio])
            self.assertEqual(propose.call_count, 1)

            app.button(key="parse").click().run()
            self.assertEqual(propose.call_count, 2)
            self.assertNotIn("clarification_choice", [widget.key for widget in app.radio])
            self.assertIn("confirm", [button.key for button in app.button])
            self.assertFalse(app.exception)

    def test_imported_csv_with_any_headers_is_used_and_can_be_exported(self):
        with patch("model_client.list_models", return_value=["model-a"]):
            app = AppTest.from_file(str(APP), default_timeout=15).run()
            app.file_uploader(key="csv_upload").set_value(("climate.csv", CLIMATE_CSV, "text/csv")).run()
            captions = "\n".join(element.value for element in app.caption)
            self.assertIn("climate.csv", captions)
            self.assertIn("4 列", captions)
            self.assertIn("3 行", captions)
            self.assertEqual(len(app.dataframe), 1)
            self.assertEqual(app.download_button(key="download_csv").label, "导出 CSV")

            app.file_uploader(key="csv_upload").set_value(
                ("bad.csv", b"a,b\n1\n", "text/csv")
            ).run()
            self.assertIn("列数", app.error[0].value)
            self.assertIn("thermal_cycle.csv", "\n".join(element.value for element in app.caption))
            self.assertFalse(app.exception)

            app.file_uploader(key="csv_upload").set_value(None).run()
            self.assertIn("thermal_cycle.csv", "\n".join(element.value for element in app.caption))

    def test_connect_parse_confirm_and_invalidate(self):
        with patch("model_client.list_models", return_value=["model-a", "model-b"]) as models, patch(
            "model_client.propose_plot", return_value=PROPOSAL
        ) as propose:
            app = AppTest.from_file(str(APP), default_timeout=15).run()
            self.assertTrue(app.button(key="parse").disabled)
            self.assertFalse(app.get("plotly_chart"))
            self.assertEqual(app.text_input(key="api_base_url").value, "https://api.deepseek.com/v1")

            app.text_input(key="api_base_url").set_value("https://provider.example/v1")
            app.text_input(key="api_key").set_value("test-credential")
            app.button(key="load_models").click().run()
            models.assert_called_once_with("https://provider.example/v1", "test-credential")
            self.assertEqual(app.selectbox(key="model_id").options, ["model-a", "model-b"])

            app.selectbox(key="model_id").select("model-b").run()
            app.text_area(key="instruction").set_value("画前 30 分钟的核心温度")
            app.button(key="parse").click().run()
            propose.assert_called_once_with(
                "https://provider.example/v1",
                "test-credential",
                "model-b",
                "画前 30 分钟的核心温度",
                read_csv(),
            )
            self.assertFalse(app.get("plotly_chart"))
            parameter_text = "\n".join(element.value for element in app.markdown)
            for expected in ("time_s", "core_C", "核心温度", "°C", "0–30 min", "31 / 61"):
                self.assertIn(expected, parameter_text)

            app.button(key="confirm").click().run()
            self.assertEqual(len(app.get("plotly_chart")), 1)
            self.assertFalse(app.exception)
            self.assertEqual(propose.call_count, 1)

            app.text_area(key="instruction").set_value("画表面温度").run()
            self.assertFalse(app.get("plotly_chart"))
            self.assertNotIn("confirm", [button.key for button in app.button])

            app.button(key="parse").click().run()
            app.selectbox(key="model_id").select("model-a").run()
            self.assertNotIn("confirm", [button.key for button in app.button])
            app.text_input(key="api_key").set_value("new-key").run()
            self.assertFalse(app.selectbox)
            self.assertTrue(app.button(key="parse").disabled)
            self.assertFalse(app.exception)

    def test_failed_parse_clears_an_old_chart_and_cannot_be_confirmed(self):
        with patch("model_client.list_models", return_value=["model-a"]), patch(
            "model_client.propose_plot", side_effect=[PROPOSAL, PROPOSAL | {"range": {"start": 30, "end": 20}}]
        ):
            app = AppTest.from_file(str(APP), default_timeout=15).run()
            app.button(key="load_models").click().run()
            app.selectbox(key="model_id").select("model-a").run()
            app.button(key="parse").click().run()
            app.button(key="confirm").click().run()
            self.assertTrue(app.get("plotly_chart"))
            app.button(key="parse").click().run()
            self.assertIn("不能晚于", app.error[0].value)
            self.assertFalse(app.get("plotly_chart"))
            self.assertNotIn("confirm", [button.key for button in app.button])
            self.assertFalse(app.exception)

    def test_model_list_error_and_missing_csv_have_friendly_messages(self):
        with patch("model_client.list_models", side_effect=ModelError("请核对 API Key")):
            app = AppTest.from_file(str(APP), default_timeout=15).run()
            app.button(key="load_models").click().run()
            self.assertIn("请核对 API Key", app.error[0].value)
            self.assertTrue(app.button(key="parse").disabled)
            self.assertFalse(app.exception)

        with patch("plotting.read_csv", side_effect=OSError):
            app = AppTest.from_file(str(APP), default_timeout=15).run()
            self.assertIn("无法读取默认 CSV", app.error[0].value)
            self.assertFalse(app.exception)

