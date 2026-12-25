import csv
import io
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

import plotly.graph_objects as go


CSV_PATH = Path(__file__).parent / "data" / "thermal_cycle.csv"
COLUMNS = {
    "time_s": ("时间", "s"),
    "surface_C": ("表面温度", "°C"),
    "core_C": ("核心温度", "°C"),
    "power_W": ("加热功率", "W"),
}
DISPLAY_UNITS = {"s": ("min", "s", "h"), "°C": ("°C", "K", "°F"), "W": ("W", "kW")}
SECONDS_PER_UNIT = {"s": 1, "min": 60, "h": 3600}
CHART_NAMES = {"line": "折线图", "scatter": "散点图"}
COLORS = {"time_s": "#52647F", "surface_C": "#CE621B", "core_C": "#2155B7", "power_W": "#138071"}
AMBIGUOUS_TEMPERATURE_MESSAGE = "“温度”对应表面温度和核心温度两个测点，请选择要绘制的测量列。"


@dataclass(frozen=True)
class PlotPlan:
    chart: str
    x: str
    y: tuple[str, ...]
    x_unit: str
    y_unit: str
    start_s: float
    end_s: float
    samples: tuple[dict[str, float], ...]


def clarification_for(instruction: str) -> str | None:
    normalized = instruction.casefold()
    mentions_temperature = "温度" in normalized or "temperature" in normalized
    mentions_surface = "表面" in normalized or "surface_c" in normalized
    mentions_core = "核心" in normalized or "core_c" in normalized
    if mentions_temperature and not mentions_surface and not mentions_core:
        return AMBIGUOUS_TEMPERATURE_MESSAGE
    return None


def _read_csv(source: io.TextIOBase, source_name: str) -> tuple[dict[str, float], ...]:
    reader = csv.DictReader(source)
    headers = reader.fieldnames or []
    if len(headers) != len(COLUMNS) or set(headers) != set(COLUMNS):
        raise ValueError(f"{source_name} 的列名与热循环数据定义不一致。")

    samples = []
    previous_time = -1.0
    for row in reader:
        try:
            if None in row:
                raise ValueError
            sample = {column: float(row[column]) for column in COLUMNS}
        except (TypeError, ValueError) as error:
            raise ValueError(f"{source_name} 第 {reader.line_num} 行的列数或数值有误。") from error
        if (
            not all(isfinite(value) for value in sample.values())
            or sample["time_s"] < 0
            or sample["time_s"] <= previous_time
            or min(sample["surface_C"], sample["core_C"]) < -273.15
            or sample["power_W"] < 0
        ):
            raise ValueError(f"{source_name} 第 {reader.line_num} 行不符合温度、功率或采样时间约束。")
        samples.append(sample)
        previous_time = sample["time_s"]

    if len(samples) < 2:
        raise ValueError(f"{source_name} 至少需要两个采样点。")
    return tuple(samples)


def read_csv(path: Path = CSV_PATH) -> tuple[dict[str, float], ...]:
    try:
        content = path.read_bytes()
    except OSError as error:
        raise ValueError(f"无法读取 {path.name}。") from error
    return read_csv_bytes(content, path.name)


def read_csv_bytes(content: bytes, source_name: str = "CSV 文件") -> tuple[dict[str, float], ...]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"{source_name} 必须使用 UTF-8 编码。") from error
    return _read_csv(io.StringIO(text, newline=""), source_name)


def export_csv(samples: tuple[dict[str, float], ...]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows({column: row[column] for column in COLUMNS} for row in samples)
    return output.getvalue().encode("utf-8")


def _seconds(bound: object) -> float:
    if not isinstance(bound, list) or len(bound) != 2:
        raise ValueError("时间端点或时长应写明数值和单位。")
    amount, unit = bound
    if type(amount) not in (int, float) or not 0 <= amount < float("inf"):
        raise ValueError("时间端点和时长必须是有限的非负数值。")
    if not isinstance(unit, str) or unit not in SECONDS_PER_UNIT:
        raise ValueError("时间范围支持秒、分钟和小时。")
    return amount * SECONDS_PER_UNIT[unit]


def _time_interval(window: object, first: float, last: float) -> tuple[float, float]:
    if window is None:
        return first, last
    invalid_bounds = f"时间范围必须在 CSV 的 {first:g}–{last:g} 秒内。"
    if not isinstance(window, dict) or not window:
        raise ValueError("模型返回的时间范围格式有误，请核对原句后重新解析。")
    if window.keys() <= {"start", "end"}:
        lower, upper = window.get("start"), window.get("end")
        start = first if lower is None else _seconds(lower)
        end = last if upper is None else _seconds(upper)
        if not (first <= start <= last and first <= end <= last):
            raise ValueError(invalid_bounds)
        if start > end:
            raise ValueError("起始时间不能晚于结束时间。")
        return start, end
    if window.keys() in ({"first"}, {"last"}):
        edge, bound = next(iter(window.items()))
        length = _seconds(bound)
        if length > last - first:
            raise ValueError(invalid_bounds)
        return (first, first + length) if edge == "first" else (last - length, last)
    raise ValueError("模型返回的时间范围格式有误，请核对原句后重新解析。")


def validate_plan(proposal: object, samples: tuple[dict[str, float], ...]) -> PlotPlan:
    if proposal is None:
        raise ValueError("模型未生成可用的绘图参数。请核对原句里的数据列、单位和时间描述。")
    if not isinstance(proposal, dict) or set(proposal) != {"chart", "x", "y", "x_unit", "y_unit", "time_range"}:
        raise ValueError("模型返回的绘图参数格式不完整，请重新解析。")

    chart, x, y = proposal["chart"], proposal["x"], proposal["y"]
    if chart not in ("line", "scatter"):
        raise ValueError("支持折线图和散点图，请修改原句。")
    if not isinstance(x, str) or x not in COLUMNS or (chart == "line" and x != "time_s"):
        raise ValueError("横轴必须是 CSV 中的数据列，折线图的横轴应为时间。")
    if isinstance(y, str):
        y = [y]
    if (
        not isinstance(y, list)
        or not y
        or any(not isinstance(column, str) or column not in COLUMNS or column == x for column in y)
        or len(set(y)) != len(y)
    ):
        raise ValueError("纵轴需要使用 CSV 中存在的不同数据列，且不能与横轴重复。")

    y_source_unit = COLUMNS[y[0]][1]
    if any(COLUMNS[column][1] != y_source_unit for column in y):
        raise ValueError("同一张图的纵轴只能使用同一量纲，例如同时绘制两列温度。")

    x_choices = DISPLAY_UNITS[COLUMNS[x][1]]
    y_choices = DISPLAY_UNITS[y_source_unit]
    x_unit = x_choices[0] if proposal["x_unit"] is None else proposal["x_unit"]
    y_unit = y_choices[0] if proposal["y_unit"] is None else proposal["y_unit"]
    if x_unit not in x_choices or y_unit not in y_choices:
        raise ValueError(f"单位与数据列不匹配。横轴支持 {'、'.join(x_choices)}，纵轴支持 {'、'.join(y_choices)}。")

    first, last = samples[0]["time_s"], samples[-1]["time_s"]
    start, end = _time_interval(proposal["time_range"], first, last)

    selected = tuple(row for row in samples if start <= row["time_s"] <= end)
    if chart == "line" and len(selected) < 2:
        raise ValueError("所选时间范围内至少需要两个采样点来绘制折线。")
    if not selected:
        raise ValueError("所选时间范围内没有采样点。")
    return PlotPlan(chart, x, tuple(y), x_unit, y_unit, start, end, selected)


def convert(value: float, unit: str) -> float:
    if unit in SECONDS_PER_UNIT:
        return value / SECONDS_PER_UNIT[unit]
    if unit == "K":
        return value + 273.15
    if unit == "°F":
        return value * 1.8 + 32
    if unit == "kW":
        return value / 1000
    return value


def make_chart(plan: PlotPlan) -> go.Figure:
    x_label = COLUMNS[plan.x][0]
    x_values = [convert(row[plan.x], plan.x_unit) for row in plan.samples]
    y_labels = [COLUMNS[column][0] for column in plan.y]
    figure = go.Figure()
    for column, label in zip(plan.y, y_labels):
        figure.add_scatter(
            x=x_values,
            y=[convert(row[column], plan.y_unit) for row in plan.samples],
            name=label,
            mode="lines" if plan.chart == "line" else "markers",
            line={"color": COLORS[column], "width": 2.5},
            marker={"color": COLORS[column], "size": 7},
            hovertemplate=f"{x_label} %{{x:.4g}} {plan.x_unit}<br>{label} %{{y:.4g}} {plan.y_unit}<extra></extra>",
        )
    figure.update_layout(
        title=f"{' / '.join(y_labels)}与{x_label}",
        xaxis_title=f"{x_label}（{plan.x_unit}）",
        yaxis_title=f"{' / '.join(y_labels)}（{plan.y_unit}）",
        legend={"orientation": "h", "y": 1.05, "yanchor": "bottom"},
        margin={"l": 16, "r": 14, "t": 110, "b": 12},
        height=440,
    )
    if plan.x == "time_s" and plan.start_s < plan.end_s:
        figure.update_xaxes(range=[convert(plan.start_s, plan.x_unit), convert(plan.end_s, plan.x_unit)])
    return figure
