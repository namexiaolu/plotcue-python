import tempfile
import unittest
from pathlib import Path

from plotting import clarification_for, convert, export_csv, make_chart, read_csv, read_csv_bytes, validate_plan


SAMPLES = read_csv()
PROPOSAL = {
    "chart": "line",
    "x": "time_s",
    "y": ["surface_C", "core_C"],
    "x_unit": None,
    "y_unit": None,
    "time_range": {"first": [30, "min"]},
}


class PlottingTests(unittest.TestCase):
    def test_generic_temperature_instruction_requires_a_measurement_choice(self):
        self.assertIsNotNone(clarification_for("画前 30 分钟的温度变化"))
        self.assertIsNone(clarification_for("画前 30 分钟的表面温度变化"))
        self.assertIsNone(clarification_for("画前 30 分钟的 core_C"))

    def test_csv_fixture_and_inclusive_interval(self):
        self.assertEqual(len(SAMPLES), 61)
        plan = validate_plan(PROPOSAL, SAMPLES)
        self.assertEqual((plan.x_unit, plan.y_unit), ("min", "°C"))
        self.assertEqual(len(plan.samples), 31)
        self.assertEqual(plan.samples[0]["time_s"], 0)
        self.assertEqual(plan.samples[-1]["time_s"], 1800)
        self.assertEqual(plan.samples[-1]["core_C"], 58.33)

    def test_csv_accepts_reordered_headers_and_rejects_invalid_rows(self):
        header = "core_C,time_s,power_W,surface_C\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"
            path.write_text(header + '"22",0,85,23\n24,60,0,25\n', encoding="utf-8-sig")
            self.assertEqual(read_csv(path)[1]["core_C"], 24)
            cases = (
                ("wrong,headers\n1,2\n", "列名"),
                (header + "22,0,85,23\n", "两个采样点"),
                (header + "22,0,85\n", "列数"),
                (header + "22,0,85,23,1\n", "列数"),
                (header + "22,-1,85,23\n", "约束"),
                (header + "22,0,85,23\n24,0,0,25\n", "约束"),
                (header + "NaN,0,85,23\n", "约束"),
                (header + "-274,0,85,23\n", "约束"),
                (header + "22,0,-1,23\n", "约束"),
            )
            for content, message in cases:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        read_csv(path)

    def test_import_and_export_csv_bytes(self):
        content = b"\xef\xbb\xbftime_s,surface_C,core_C,power_W\r\n0,22.4,22.2,85\r\n60,35.56,22.33,85\r\n"
        imported = read_csv_bytes(content, "uploaded.csv")
        self.assertEqual(imported[1]["surface_C"], 35.56)
        exported = export_csv(imported).decode("utf-8")
        self.assertEqual(exported.splitlines(), [
            "time_s,surface_C,core_C,power_W",
            "0.0,22.4,22.2,85.0",
            "60.0,35.56,22.33,85.0",
        ])
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            read_csv_bytes("不是 UTF-8".encode("gbk"), "uploaded.csv")

    def test_line_chart_applies_units_to_points_and_axis(self):
        plan = validate_plan({**PROPOSAL, "x_unit": "s", "y_unit": "K"}, SAMPLES)
        figure = make_chart(plan)
        surface, core = figure.data
        self.assertEqual(surface.mode, "lines")
        self.assertEqual(surface.name, "表面温度")
        self.assertEqual(core.name, "核心温度")
        self.assertEqual(core.x[-1], 1800)
        self.assertAlmostEqual(core.y[-1], 331.48)
        self.assertEqual(tuple(figure.layout.xaxis.range), (0, 1800))
        self.assertEqual(figure.layout.xaxis.title.text, "时间（s）")
        self.assertIn("（K）", figure.layout.yaxis.title.text)

    def test_scatter_can_compare_different_measurements(self):
        plan = validate_plan(
            {**PROPOSAL, "chart": "scatter", "x": "power_W", "y": ["surface_C"], "x_unit": "kW"},
            SAMPLES,
        )
        figure = make_chart(plan)
        self.assertEqual(figure.data[0].mode, "markers")
        self.assertEqual(len(figure.data[0].x), 31)
        self.assertAlmostEqual(figure.data[0].x[0], 0.085)
        self.assertIsNone(figure.layout.xaxis.range)

    def test_absolute_relative_and_omitted_time_ranges(self):
        cases = (
            (None, (0, 3600)),
            ({"end": [2, "min"]}, (0, 120)),
            ({"start": [120, "s"], "end": None}, (120, 3600)),
            ({"start": [10, "min"], "end": [1800, "s"]}, (600, 1800)),
            ({"last": [0.5, "h"]}, (1800, 3600)),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                plan = validate_plan({**PROPOSAL, "time_range": value}, SAMPLES)
                self.assertEqual((plan.start_s, plan.end_s), expected)

    def test_scatter_accepts_bare_column_and_one_point(self):
        plan = validate_plan(
            {**PROPOSAL, "chart": "scatter", "y": "core_C", "time_range": {"start": [1, "min"], "end": [60, "s"]}},
            SAMPLES,
        )
        self.assertEqual(plan.y, ("core_C",))
        self.assertEqual(len(make_chart(plan).data[0].x), 1)

    def test_rejects_bad_model_proposals(self):
        cases = (
            (None, "未生成"),
            ({}, "格式"),
            ({**PROPOSAL, "chart": "histogram"}, "折线图和散点图"),
            ({**PROPOSAL, "x": "power_W"}, "横轴"),
            ({**PROPOSAL, "x": 7}, "横轴"),
            ({**PROPOSAL, "y": 3}, "纵轴"),
            ({**PROPOSAL, "y": []}, "纵轴"),
            ({**PROPOSAL, "y": ["surface_C", "surface_C"]}, "纵轴"),
            ({**PROPOSAL, "y": ["time_s"]}, "纵轴"),
            ({**PROPOSAL, "y": ["humidity"]}, "纵轴"),
            ({**PROPOSAL, "y": ["power_W", "surface_C"]}, "量纲"),
            ({**PROPOSAL, "x_unit": "kg"}, "单位"),
            ({**PROPOSAL, "y_unit": "kW"}, "单位"),
            ({**PROPOSAL, "time_range": []}, "时间范围格式"),
            ({**PROPOSAL, "time_range": {"first": [3, "min"], "last": [2, "min"]}}, "时间范围格式"),
            ({**PROPOSAL, "time_range": {"start": [1]}}, "数值和单位"),
            ({**PROPOSAL, "time_range": {"start": [1, "day"]}}, "支持秒、分钟和小时"),
            ({**PROPOSAL, "time_range": {"end": [3601, "s"]}}, "范围必须在"),
            ({**PROPOSAL, "time_range": {"first": [65, "min"]}}, "范围必须在"),
            ({**PROPOSAL, "time_range": {"start": [False, "min"]}}, "有限的非负数值"),
            ({**PROPOSAL, "time_range": {"end": [float("inf"), "s"]}}, "有限的非负数值"),
            ({**PROPOSAL, "time_range": {"start": [120, "s"], "end": [60, "s"]}}, "不能晚于"),
            ({**PROPOSAL, "time_range": {"start": [59, "s"], "end": [61, "s"]}}, "两个采样点"),
            (
                {**PROPOSAL, "chart": "scatter", "time_range": {"start": [1, "s"], "end": [59, "s"]}},
                "没有采样点",
            ),
        )
        for proposal, message in cases:
            with self.subTest(proposal=proposal):
                with self.assertRaisesRegex(ValueError, message):
                    validate_plan(proposal, SAMPLES)

    def test_unit_conversions(self):
        for value, unit, expected in ((60, "min", 1), (3600, "h", 1), (1800, "s", 1800),
                                      (20, "°C", 20), (20, "K", 293.15), (20, "°F", 68),
                                      (85, "W", 85), (85, "kW", 0.085)):
            with self.subTest(unit=unit):
                self.assertAlmostEqual(convert(value, unit), expected)
