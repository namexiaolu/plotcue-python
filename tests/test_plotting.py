import tempfile
import unittest
from pathlib import Path

from plotting import (
    can_convert,
    convert,
    export_csv,
    make_chart,
    read_csv,
    read_csv_bytes,
    validate_clarification,
    validate_plan,
)


SAMPLES = read_csv()
PROPOSAL = {
    "chart": "line",
    "x": "time_s",
    "y": ["surface_C", "core_C"],
    "labels": {"time_s": "时间", "surface_C": "表面温度", "core_C": "核心温度"},
    "source_units": {"time_s": "s", "surface_C": "°C", "core_C": "°C"},
    "display_units": {"time_s": "min", "surface_C": "°C", "core_C": "°C"},
    "range": {"start": 0, "end": 30},
}
CLIMATE = read_csv_bytes(
    (
        "recorded_on,indoor_humidity_pct,outdoor_humidity_pct,备注\n"
        "2026-12-01,45,65,甲\n"
        "2026-12-02,49,61,乙\n"
        "2026-12-03,52,59,丙\n"
    ).encode(),
    "climate.csv",
)
CLIMATE_PLAN = {
    "chart": "line",
    "x": "recorded_on",
    "y": ["indoor_humidity_pct", "outdoor_humidity_pct"],
    "labels": {
        "recorded_on": "记录日期",
        "indoor_humidity_pct": "室内湿度",
        "outdoor_humidity_pct": "室外湿度",
    },
    "source_units": {
        "recorded_on": "",
        "indoor_humidity_pct": "%",
        "outdoor_humidity_pct": "%",
    },
    "display_units": {
        "recorded_on": "",
        "indoor_humidity_pct": "%",
        "outdoor_humidity_pct": "%",
    },
    "range": {"start": "2026-12-01", "end": "2026-12-02"},
}


class PlottingTests(unittest.TestCase):
    def test_default_csv_and_inclusive_time_interval(self):
        self.assertEqual(len(SAMPLES.rows), 61)
        self.assertEqual(
            SAMPLES.columns, ("time_s", "surface_C", "core_C", "power_W")
        )
        plan = validate_plan(PROPOSAL, SAMPLES)
        self.assertEqual(len(plan.rows), 31)
        self.assertEqual(float(plan.rows[0]["time_s"]), 0)
        self.assertEqual(float(plan.rows[-1]["time_s"]), 1800)
        self.assertEqual(plan.rows[-1]["core_C"], 58.33)
        self.assertEqual((plan.start, plan.end), (0.0, 30.0))

    def test_generic_csv_with_arbitrary_headers_dates_and_text(self):
        self.assertEqual(CLIMATE.columns[0], "recorded_on")
        self.assertFalse(CLIMATE.is_numeric("recorded_on"))
        self.assertFalse(CLIMATE.is_numeric("备注"))
        self.assertTrue(CLIMATE.is_numeric("indoor_humidity_pct"))

        plan = validate_plan(CLIMATE_PLAN, CLIMATE)
        self.assertEqual(len(plan.rows), 2)
        self.assertEqual((plan.start, plan.end), ("2026-12-01", "2026-12-02"))
        figure = make_chart(plan)
        self.assertEqual(figure.data[0].x, ("2026-12-01", "2026-12-02"))
        self.assertEqual(figure.data[0].name, "室内湿度")
        self.assertEqual(figure.data[1].name, "室外湿度")
        self.assertEqual(figure.data[1].y, (65.0, 61.0))
        self.assertEqual(figure.layout.xaxis.title.text, "记录日期")
        self.assertEqual(figure.layout.yaxis.title.text, "室内湿度 / 室外湿度（%）")

    def test_csv_rejects_invalid_tables(self):
        cases = (
            ("\n", "表头"),
            ("a,a\n1,2\n", "表头"),
            ("a, \n1,2\n", "表头"),
            ("a,b\n1\n", "列数"),
            ("a,b\n1,2,3\n", "列数"),
            ("a,b\n1,\n", "为空"),
            ("a,b\nNaN,1\n", "有限数值"),
            ("a\n1\n", "两行数据"),
        )
        for content, message in cases:
            with self.subTest(content=content):
                with self.assertRaisesRegex(ValueError, message):
                    read_csv_bytes(content.encode(), "bad.csv")
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            read_csv_bytes("不是 UTF-8".encode("gbk"), "bad.csv")

    def test_import_and_export_keep_headers_and_values(self):
        content = (
            "\ufeffrecorded_on,indoor_humidity_pct,备注\r\n"
            "2026-12-01,45,甲\r\n"
            "2026-12-02,49,乙\r\n"
        ).encode("utf-8")
        imported = read_csv_bytes(content, "uploaded.csv")
        self.assertEqual(imported.columns, ("recorded_on", "indoor_humidity_pct", "备注"))
        self.assertEqual(imported.rows[0]["备注"], "甲")
        exported = export_csv(imported).decode("utf-8")
        self.assertEqual(
            exported.splitlines(),
            [
                "recorded_on,indoor_humidity_pct,备注",
                "2026-12-01,45.0,甲",
                "2026-12-02,49.0,乙",
            ],
        )

    def test_chart_applies_filters_labels_and_unit_conversion(self):
        plan = validate_plan(
            {
                **PROPOSAL,
                "display_units": {"time_s": "s", "surface_C": "K", "core_C": "K"},
                "range": {"end": 1800},
            },
            SAMPLES,
        )
        self.assertEqual((plan.start, plan.end), (None, 1800.0))
        self.assertEqual(len(plan.rows), 31)
        figure = make_chart(plan)
        surface, core = figure.data
        self.assertEqual(surface.mode, "lines")
        self.assertEqual(surface.name, "表面温度")
        self.assertEqual(core.name, "核心温度")
        self.assertEqual(core.x[-1], 1800)
        self.assertAlmostEqual(core.y[-1], 331.48)
        self.assertEqual(figure.layout.xaxis.title.text, "时间（s）")
        self.assertEqual(figure.layout.yaxis.title.text, "表面温度 / 核心温度（K）")

    def test_scatter_uses_any_numeric_axes_and_single_row(self):
        plan = validate_plan(
            {
                **PROPOSAL,
                "chart": "scatter",
                "x": "power_W",
                "y": ["surface_C"],
                "labels": {"power_W": "功率", "surface_C": "表面温度"},
                "source_units": {"power_W": "W", "surface_C": "°C"},
                "display_units": {"power_W": "kW", "surface_C": "°C"},
                "range": None,
            },
            SAMPLES,
        )
        figure = make_chart(plan)
        self.assertEqual(len(plan.rows), 61)
        self.assertEqual(figure.data[0].mode, "markers")
        self.assertAlmostEqual(figure.data[0].x[0], 0.085)
        self.assertEqual(figure.data[0].name, "表面温度")

        single = validate_plan(
            {
                **PROPOSAL,
                "chart": "scatter",
                "y": ["core_C"],
                "labels": {"time_s": "时间", "core_C": "核心温度"},
                "source_units": {"time_s": "s", "core_C": "°C"},
                "display_units": {"time_s": "min", "core_C": "°C"},
                "range": {"start": 1, "end": 1},
            },
            SAMPLES,
        )
        self.assertEqual(len(single.rows), 1)
        self.assertEqual(len(make_chart(single).data[0].x), 1)

    def test_text_and_numeric_x_reject_mixed_rows(self):
        mixed = read_csv_bytes(b"x,y\n1,2\nabc,3\n", "mixed.csv")
        self.assertFalse(mixed.is_numeric("x"))
        with self.assertRaisesRegex(ValueError, "不能混有"):
            validate_plan(
                {
                    **CLIMATE_PLAN,
                    "x": "x",
                    "y": ["y"],
                    "labels": {"x": "横轴", "y": "纵轴"},
                    "source_units": {"x": "", "y": ""},
                    "display_units": {"x": "", "y": ""},
                    "range": None,
                },
                mixed,
            )

    def test_rejects_bad_model_proposals(self):
        cases = (
            (None, "未生成"),
            ({}, "格式"),
            ({**PROPOSAL, "chart": "histogram"}, "折线图和散点图"),
            ({**PROPOSAL, "x": "temp"}, "横轴必须是"),
            ({**PROPOSAL, "x": 7}, "横轴必须是"),
            ({**PROPOSAL, "y": 3}, "纵轴"),
            ({**PROPOSAL, "y": []}, "纵轴"),
            ({**PROPOSAL, "y": ["surface_C", "surface_C"]}, "纵轴"),
            ({**PROPOSAL, "y": ["time_s"]}, "纵轴"),
            ({**PROPOSAL, "y": ["humidity"]}, "纵轴"),
            (CLIMATE_PLAN | {"y": ["备注"]}, "数值列"),
            (CLIMATE_PLAN | {"labels": {"recorded_on": "记录日期"}}, "显示名称"),
            (
                CLIMATE_PLAN
                | {"labels": {**CLIMATE_PLAN["labels"], "recorded_on": " "}},
                "非空显示名称",
            ),
            (
                CLIMATE_PLAN
                | {"source_units": {"recorded_on": "", "indoor_humidity_pct": "%"}},
                "单位字段",
            ),
            (
                CLIMATE_PLAN | {"source_units": {**CLIMATE_PLAN["source_units"], "recorded_on": 1}},
                "单位必须",
            ),
            (
                CLIMATE_PLAN
                | {"display_units": {**CLIMATE_PLAN["display_units"], "indoor_humidity_pct": "kg"}},
                "不支持把",
            ),
            (
                PROPOSAL
                | {"display_units": {"time_s": "min", "surface_C": "K", "core_C": "°C"}},
                "同一显示单位",
            ),
            ({**PROPOSAL, "range": []}, "范围"),
            ({**PROPOSAL, "range": {"middle": 1}}, "范围"),
            ({**PROPOSAL, "range": {"start": None, "end": None}}, "至少填写"),
            ({**PROPOSAL, "range": {"start": "0"}}, "范围端点"),
            ({**PROPOSAL, "range": {"start": [30]}}, "范围端点"),
            ({**PROPOSAL, "range": {"start": [30, "kg"]}}, "不兼容"),
            ({**PROPOSAL, "range": {"start": [30, ""]}}, "写明单位"),
            ({**PROPOSAL, "range": {"start": [True, "min"]}}, "有限数字"),
            ({**PROPOSAL, "range": {"start": [float("inf"), "min"]}}, "有限数字"),
            ({**PROPOSAL, "range": {"start": [30, "min"], "end": [20, "min"]}}, "不能晚于"),
            ({**PROPOSAL, "range": {"start": 30, "end": 20}}, "不能晚于"),
            ({**PROPOSAL, "range": {"start": 30, "end": 30}}, "两行数据"),
            ({**PROPOSAL, "range": {"start": 60.1, "end": 61}}, "没有数据行"),
            (CLIMATE_PLAN | {"range": {"start": 20261201}}, "非空文本"),
            (CLIMATE_PLAN | {"range": {"start": "2026-12-03", "end": "2026-12-01"}}, "不能晚于"),
        )
        for proposal, message in cases:
            data = CLIMATE if isinstance(proposal, dict) and proposal.get("x") == "recorded_on" else SAMPLES
            with self.subTest(proposal=proposal):
                with self.assertRaisesRegex(ValueError, message):
                    validate_plan(proposal, data)

    def test_clarification_is_validated_against_csv(self):
        proposal = {
            "question": "“湿度”对应室内和室外两列，请选择要绘制的列。",
            "options": [
                {"label": "室内湿度", "y": ["indoor_humidity_pct"]},
                {"label": "室外湿度", "y": "outdoor_humidity_pct"},
                {"label": "两者对比", "y": ["indoor_humidity_pct", "outdoor_humidity_pct"]},
            ],
        }
        clarification = validate_clarification(proposal, CLIMATE)
        self.assertIn("湿度", clarification.question)
        self.assertEqual(
            clarification.options,
            (
                ("室内湿度", ("indoor_humidity_pct",)),
                ("室外湿度", ("outdoor_humidity_pct",)),
                ("两者对比", ("indoor_humidity_pct", "outdoor_humidity_pct")),
            ),
        )

        cases = (
            ({"question": "选哪列"}, "格式"),
            ({"question": " ", "options": proposal["options"]}, "问题文本"),
            ({"question": "选哪列", "options": [proposal["options"][0]]}, "两个候选"),
            (
                {
                    "question": "选哪列",
                    "options": [
                        {"label": "同一", "y": ["indoor_humidity_pct"]},
                        {"label": "同一", "y": ["outdoor_humidity_pct"]},
                    ],
                },
                "不能重复",
            ),
            (
                {
                    "question": "选哪列",
                    "options": [
                        {"label": "室内", "y": ["missing"]},
                        {"label": "室外", "y": ["outdoor_humidity_pct"]},
                    ],
                },
                "数值列",
            ),
            (
                {
                    "question": "选哪列",
                    "options": [
                        {"label": "备注", "y": ["备注"]},
                        {"label": "室外", "y": ["outdoor_humidity_pct"]},
                    ],
                },
                "数值列",
            ),
            (
                {
                    "question": "选哪列",
                    "options": [
                        {"label": "室内", "y": ["indoor_humidity_pct"], "extra": 1},
                        {"label": "室外", "y": ["outdoor_humidity_pct"]},
                    ],
                },
                "格式",
            ),
        )
        for bad, message in cases:
            with self.subTest(proposal=bad):
                with self.assertRaisesRegex(ValueError, message):
                    validate_clarification(bad, CLIMATE)

    def test_unit_conversions(self):
        for value, source, target, expected in (
            (60, "s", "min", 1),
            (3600, "s", "h", 1),
            (2, "h", "s", 7200),
            (20, "°C", "K", 293.15),
            (293.15, "K", "°C", 20),
            (20, "°C", "°F", 68),
            (68, "°F", "°C", 20),
            (85, "W", "kW", 0.085),
            (0.085, "kW", "W", 85),
            (5, "kg", "kg", 5),
            (5, "", "", 5),
        ):
            with self.subTest(source=source, target=target):
                self.assertAlmostEqual(convert(value, source, target), expected)
        self.assertFalse(can_convert("s", "W"))
        self.assertFalse(can_convert("kg", "g"))
        with self.assertRaisesRegex(ValueError, "不支持从"):
            convert(1, "s", "W")

    def test_display_unit_null_falls_back_to_source_unit(self):
        proposal = PROPOSAL | {
            "display_units": {"time_s": None, "surface_C": "°C", "core_C": None},
            "range": {"start": 0, "end": 1800},
        }
        plan = validate_plan(proposal, SAMPLES)
        self.assertEqual(plan.display_units, {"time_s": "s", "surface_C": "°C", "core_C": "°C"})
        self.assertEqual(len(plan.rows), 31)

    def test_range_units_are_converted_to_the_display_unit(self):
        plan = validate_plan(
            {**PROPOSAL, "range": {"start": [0, "s"], "end": [1800, "s"]}},
            SAMPLES,
        )
        self.assertEqual((plan.start, plan.end), (0.0, 30.0))
        self.assertEqual(len(plan.rows), 31)

        tail = validate_plan({**PROPOSAL, "range": {"start": [30, "min"]}}, SAMPLES)
        self.assertEqual((tail.start, tail.end), (30.0, None))
        self.assertEqual(len(tail.rows), 31)

    def test_read_csv_reports_unreadable_path(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "无法读取"):
                read_csv(Path(directory) / "missing.csv")

