import csv
import io
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

import plotly.graph_objects as go


CSV_PATH = Path(__file__).parent / "data" / "thermal_cycle.csv"
CHART_NAMES = {"line": "折线图", "scatter": "散点图"}
UNIT_GROUPS = (
    ("s", "min", "h"),
    ("°C", "K", "°F"),
    ("W", "kW"),
)
PALETTE = ("#CE621B", "#2155B7", "#138071", "#52647F", "#8B4A9B", "#B23A48")
PLAN_FIELDS = {"chart", "x", "y", "labels", "source_units", "display_units", "range"}


@dataclass(frozen=True)
class Dataset:
    columns: tuple[str, ...]
    rows: tuple[dict[str, float | str], ...]

    def is_numeric(self, column: str) -> bool:
        return all(isinstance(row[column], float) for row in self.rows)

    def preview(self, count: int = 3) -> tuple[dict[str, float | str], ...]:
        return self.rows[:count]


@dataclass(frozen=True)
class PlotPlan:
    chart: str
    x: str
    y: tuple[str, ...]
    labels: dict[str, str]
    source_units: dict[str, str]
    display_units: dict[str, str]
    start: float | str | None
    end: float | str | None
    rows: tuple[dict[str, float | str], ...]


@dataclass(frozen=True)
class Clarification:
    question: str
    options: tuple[tuple[str, tuple[str, ...]], ...]


def _parse_cell(raw: str, source_name: str, line: int, column: str) -> float | str:
    text = raw.strip()
    if not text:
        raise ValueError(f"{source_name} 第 {line} 行的 {column} 列为空。")
    try:
        value = float(text)
    except ValueError:
        return text
    if not isfinite(value):
        raise ValueError(f"{source_name} 第 {line} 行的 {column} 列不是有限数值。")
    return value


def _read_csv(source: io.TextIOBase, source_name: str) -> Dataset:
    reader = csv.DictReader(source)
    headers = reader.fieldnames or []
    if not headers or any(not header.strip() for header in headers) or len(set(headers)) != len(headers):
        raise ValueError(f"{source_name} 的表头为空，或存在重复、空白列名。")

    rows = []
    for row in reader:
        if None in row or any(row[column] is None for column in headers):
            raise ValueError(f"{source_name} 第 {reader.line_num} 行的列数与表头不一致。")
        rows.append(
            {column: _parse_cell(row[column], source_name, reader.line_num, column) for column in headers}
        )
    if len(rows) < 2:
        raise ValueError(f"{source_name} 至少需要两行数据。")
    return Dataset(tuple(headers), tuple(rows))


def read_csv(path: Path = CSV_PATH) -> Dataset:
    try:
        content = path.read_bytes()
    except OSError as error:
        raise ValueError(f"无法读取 {path.name}。") from error
    return read_csv_bytes(content, path.name)


def read_csv_bytes(content: bytes, source_name: str = "CSV 文件") -> Dataset:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"{source_name} 必须使用 UTF-8 编码。") from error
    return _read_csv(io.StringIO(text, newline=""), source_name)


def export_csv(data: Dataset) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=data.columns, lineterminator="\n")
    writer.writeheader()
    for row in data.rows:
        writer.writerow({column: row[column] for column in data.columns})
    return output.getvalue().encode("utf-8")


def _unit_group(unit: str) -> tuple[str, ...] | None:
    return next((group for group in UNIT_GROUPS if unit in group), None)


def can_convert(source: str, target: str) -> bool:
    if source == target:
        return True
    group = _unit_group(source)
    return group is not None and target in group


def convert(value: float, source: str, target: str) -> float:
    if source == target:
        return value
    if not can_convert(source, target):
        raise ValueError(f"不支持从 {source or '无单位'} 换算到 {target or '无单位'}。")
    if source in ("s", "min", "h"):
        return value * {"s": 1, "min": 60, "h": 3600}[source] / {"s": 1, "min": 60, "h": 3600}[target]
    if source in ("°C", "K", "°F"):
        celsius = value - 273.15 if source == "K" else (value - 32) / 1.8 if source == "°F" else value
        return celsius + 273.15 if target == "K" else celsius * 1.8 + 32 if target == "°F" else celsius
    return value * {"W": 1, "kW": 1000}[source] / {"W": 1, "kW": 1000}[target]


def _labels(value: object, columns: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(value, dict) or set(value) != set(columns):
        raise ValueError("模型返回的显示名称与所选列不一致，请重新解析。")
    labels = {}
    for column in columns:
        label = value[column]
        if not isinstance(label, str) or not label.strip():
            raise ValueError("每个所选列都需要非空显示名称。")
        labels[column] = label.strip()
    return labels


def _units(value: object, columns: tuple[str, ...]) -> dict[str, str | None]:
    if not isinstance(value, dict) or set(value) != set(columns):
        raise ValueError("模型返回的单位字段与所选列不一致，请重新解析。")
    units = {}
    for column in columns:
        unit = value[column]
        if unit is not None and not isinstance(unit, str):
            raise ValueError("单位必须是文本；没有单位时请留空字符串。")
        units[column] = None if unit is None else unit.strip()
    return units


def _plan_units(
    proposal: dict, columns: tuple[str, ...]
) -> tuple[dict[str, str], dict[str, str]]:
    source = _units(proposal["source_units"], columns)
    if any(unit is None for unit in source.values()):
        raise ValueError("原始单位必须是文本；没有单位时请留空字符串。")
    raw_display = _units(proposal["display_units"], columns)
    display = {}
    for column in columns:
        unit = source[column] if raw_display[column] is None else raw_display[column]
        if not can_convert(source[column], unit):
            raise ValueError(
                f"不支持把 {column} 从 {source[column] or '无单位'} 换算为 {unit or '无单位'}。"
            )
        display[column] = unit
    return source, display


def _numeric_bound(bound: object, display_unit: str) -> float:
    if type(bound) in (int, float):
        if not isfinite(bound):
            raise ValueError("范围端点必须是有限数字。")
        return float(bound)
    if isinstance(bound, list) and len(bound) == 2:
        amount, unit = bound
        if type(amount) not in (int, float) or not isfinite(amount):
            raise ValueError("范围端点的数值必须是有限数字，例如 [30, \"min\"]。")
        if not isinstance(unit, str) or not unit.strip():
            raise ValueError("范围端点必须写明单位，例如 [30, \"min\"]。")
        unit = unit.strip()
        if not can_convert(unit, display_unit):
            raise ValueError(f"范围单位 {unit} 与横轴显示单位 {display_unit or '无单位'} 不兼容。")
        return convert(float(amount), unit, display_unit)
    raise ValueError("数值横轴的范围端点应是数字，或 [数字, 单位]。")


def _range_bounds(value: object, numeric: bool, display_unit: str) -> tuple[object, object]:
    if not isinstance(value, dict) or not value or not set(value) <= {"start", "end"}:
        raise ValueError("范围应为 null 或只含 start、end 的对象。")
    bounds = []
    for key in ("start", "end"):
        bound = value.get(key)
        if bound is None:
            bounds.append(None)
            continue
        if numeric:
            bounds.append(_numeric_bound(bound, display_unit))
        else:
            if not isinstance(bound, str) or not bound.strip():
                raise ValueError("文本横轴的范围端点必须是非空文本。")
            bounds.append(bound.strip())
    if bounds[0] is None and bounds[1] is None:
        raise ValueError("范围需要至少填写 start 或 end。")
    if bounds[0] is not None and bounds[1] is not None and bounds[0] > bounds[1]:
        raise ValueError("范围起点不能晚于终点。")
    return bounds[0], bounds[1]


def validate_plan(proposal: object, data: Dataset) -> PlotPlan:
    if proposal is None:
        raise ValueError("模型未生成可用的绘图参数。请核对原句里的数据列、单位和范围描述。")
    if not isinstance(proposal, dict) or set(proposal) != PLAN_FIELDS:
        raise ValueError("模型返回的绘图参数格式不完整，请重新解析。")

    chart, x, y = proposal["chart"], proposal["x"], proposal["y"]
    if chart not in CHART_NAMES:
        raise ValueError("支持折线图和散点图，请修改原句。")
    if not isinstance(x, str) or x not in data.columns:
        raise ValueError(f"横轴必须是 CSV 中存在的列：{'、'.join(data.columns)}。")
    if isinstance(y, str):
        y = [y]
    if (
        not isinstance(y, list)
        or not y
        or any(
            not isinstance(column, str) or column not in data.columns or column == x
            for column in y
        )
        or len(set(y)) != len(y)
    ):
        raise ValueError("纵轴需要使用 CSV 中存在的不同列，且不能与横轴重复。")
    y = tuple(y)
    if any(not data.is_numeric(column) for column in y):
        raise ValueError(f"纵轴列必须全部是数值列：{'、'.join(y)}。")

    selected = (x, *y)
    labels = _labels(proposal["labels"], selected)
    source_units, display_units = _plan_units(proposal, selected)
    if len({display_units[column] for column in y}) > 1:
        raise ValueError("同一张图的纵轴只能使用同一显示单位。")

    x_numeric = data.is_numeric(x)
    if not x_numeric and not all(isinstance(row[x], str) for row in data.rows):
        raise ValueError("横轴列不能混有数值和文本。")
    start, end = (
        (None, None)
        if proposal["range"] is None
        else _range_bounds(proposal["range"], x_numeric, display_units[x])
    )

    rows = []
    for row in data.rows:
        value = convert(row[x], source_units[x], display_units[x]) if x_numeric else row[x]
        if (start is None or value >= start) and (end is None or value <= end):
            rows.append(row)
    if not rows:
        raise ValueError("所选范围内没有数据行。")
    if chart == "line" and len(rows) < 2:
        raise ValueError("所选范围内至少需要两行数据来绘制折线。")
    return PlotPlan(chart, x, y, labels, source_units, display_units, start, end, tuple(rows))


def validate_clarification(proposal: object, data: Dataset) -> Clarification:
    if not isinstance(proposal, dict) or set(proposal) != {"question", "options"}:
        raise ValueError("模型返回的追问格式有误，请重新解析。")
    question = proposal["question"]
    if not isinstance(question, str) or not question.strip():
        raise ValueError("模型返回的追问缺少问题文本。")
    options = proposal["options"]
    if not isinstance(options, list) or len(options) < 2:
        raise ValueError("追问至少需要两个候选选项。")

    parsed = []
    for option in options:
        if not isinstance(option, dict) or set(option) != {"label", "y"}:
            raise ValueError("追问选项格式有误，请重新解析。")
        label, y = option["label"], option["y"]
        if isinstance(y, str):
            y = [y]
        if (
            not isinstance(label, str)
            or not label.strip()
            or not isinstance(y, list)
            or not y
            or len(set(y)) != len(y)
            or any(
                not isinstance(column, str) or column not in data.columns or not data.is_numeric(column)
                for column in y
            )
        ):
            raise ValueError("追问选项必须给出非空名称和 CSV 中存在的数值列。")
        parsed.append((label.strip(), tuple(y)))
    if len({label for label, _ in parsed}) != len(parsed):
        raise ValueError("追问选项名称不能重复。")
    return Clarification(question.strip(), tuple(parsed))


def make_chart(plan: PlotPlan) -> go.Figure:
    x_values = [
        convert(row[plan.x], plan.source_units[plan.x], plan.display_units[plan.x])
        if isinstance(row[plan.x], float)
        else row[plan.x]
        for row in plan.rows
    ]
    x_label = plan.labels[plan.x]
    x_unit = plan.display_units[plan.x]
    y_unit = plan.display_units[plan.y[0]]
    y_labels = [plan.labels[column] for column in plan.y]
    x_hover = f"%{{x:.4g}} {x_unit}".strip() if isinstance(x_values[0], float) else "%{x}"

    figure = go.Figure()
    for index, (column, label) in enumerate(zip(plan.y, y_labels)):
        color = PALETTE[index % len(PALETTE)]
        y_values = [
            convert(row[column], plan.source_units[column], plan.display_units[column]) for row in plan.rows
        ]
        y_hover = f"%{{y:.4g}} {y_unit}".strip()
        figure.add_scatter(
            x=x_values,
            y=y_values,
            name=label,
            mode="lines" if plan.chart == "line" else "markers",
            line={"color": color, "width": 2.5},
            marker={"color": color, "size": 7},
            hovertemplate=f"{x_label} {x_hover}<br>{label} {y_hover}<extra></extra>",
        )

    y_axis_title = " / ".join(y_labels) + (f"（{y_unit}）" if y_unit else "")
    figure.update_layout(
        title=f"{' / '.join(y_labels)}与{x_label}",
        xaxis_title=f"{x_label}（{x_unit}）" if x_unit else x_label,
        yaxis_title=y_axis_title,
        legend={"orientation": "h", "y": 1.05, "yanchor": "bottom"},
        margin={"l": 16, "r": 14, "t": 110, "b": 12},
        height=440,
    )
    return figure
