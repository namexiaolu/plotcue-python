import json
import re
from urllib.parse import urlsplit

from httpx import InvalidURL
from openai import APIConnectionError, APIError, APIStatusError, OpenAI

from plotting import Dataset


class ModelError(ValueError):
    pass


def _open_client(base_url: str, api_key: str) -> OpenAI:
    url = base_url.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
    except ValueError:
        valid = False
    if not valid or parts.username is not None or any(ch < " " or ch.isspace() or ch in "?#\\" for ch in url):
        raise ModelError("请填写 HTTP 或 HTTPS 的 API Base URL，例如 http://127.0.0.1:11434/v1。")
    if parts.path.endswith(("/models", "/chat/completions")):
        raise ModelError("请填写 API 根地址，例如末尾为 /v1 的地址。")
    if not parts.path:
        url += "/v1"
    key = api_key.strip()
    if any(not "!" <= char <= "~" for char in key):
        raise ModelError("API Key 包含无效字符，请检查输入。")
    try:
        return OpenAI(base_url=url, api_key=key or "plotcue-local", timeout=60, max_retries=0)
    except InvalidURL:
        raise ModelError("Base URL 无法解析，请核对服务商提供的地址。") from None


def _connection_error(error: APIError, action: str) -> ModelError:
    if isinstance(error, APIConnectionError):
        return ModelError(f"{action}失败。请检查 Base URL、网络连接或本地模型服务。")
    if isinstance(error, APIStatusError):
        if error.status_code in (401, 403):
            return ModelError(f"{action}失败。请核对 API Key 和模型访问权限。")
        if error.status_code == 404:
            return ModelError(f"{action}失败。请确认 API 路径正确，并检查服务是否支持此接口或模型。")
        if error.status_code == 429:
            return ModelError(f"{action}失败。模型服务限流或额度不足。")
        return ModelError(f"{action}失败（HTTP {error.status_code}）。请检查模型服务。")
    return ModelError(f"{action}失败。模型服务返回了无法读取的响应。")


def list_models(base_url: str, api_key: str) -> list[str]:
    try:
        with _open_client(base_url, api_key) as client:
            page = client.models.list()
    except APIError as error:
        raise _connection_error(error, "获取模型列表") from None

    data = getattr(page, "data", None)
    if not isinstance(data, list):
        raise ModelError("模型列表格式有误，请确认服务支持 OpenAI 格式的 GET /models。")
    ids = sorted({model.id for model in data if isinstance(getattr(model, "id", None), str) and model.id.strip()})
    if not ids:
        raise ModelError("服务没有返回可选模型，请确认它支持 GET /models 并已配置模型。")
    return ids


UNIT_SUFFIX_HINTS = {
    "s": "s", "min": "min", "h": "h", "C": "°C", "K": "K", "F": "°F",
    "W": "W", "kW": "kW", "pct": "%", "mg": "mg",
}


def _unit_hint(column: str) -> str:
    suffix = column.rsplit("_", 1)[-1] if "_" in column else ""
    return UNIT_SUFFIX_HINTS.get(suffix, "")


def _chat(client: OpenAI, model: str, prompt: str, instruction: str) -> object:
    completion = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": prompt}, {"role": "user", "content": instruction}],
        temperature=0,
    )
    choices = getattr(completion, "choices", None)
    message = getattr(choices[0], "message", None) if isinstance(choices, list) and choices else None
    content = getattr(message, "content", None)
    if not isinstance(content, str) or not content.strip():
        raise ModelError("模型没有返回绘图参数。请重新解析，或换一个支持对话的模型。")
    raw = re.sub(r"^<think>.*?</think>\s*", "", content.strip(), count=1, flags=re.DOTALL)
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.IGNORECASE | re.DOTALL)
    try:
        return json.loads(fence[1] if fence else raw)
    except (ValueError, RecursionError):
        raise ModelError("模型返回的内容无法作为 JSON 读取。请重试或更换模型。") from None


def _targets(
    client: OpenAI, model: str, instruction: str, data: Dataset
) -> list[tuple[str, list[tuple[str, str]]]]:
    numeric = [column for column in data.columns if data.is_numeric(column)]
    prompt = f"""只输出一个 JSON 对象。列出用户指令中要绘制成曲线的每个测量对象（纵轴），以及它在 CSV 中可能对应的所有数值列，并给每列一个简短中文名称。
格式：{{"targets":[{{"term":"指令里的对象","columns":[{{"name":"真实列名","label":"中文名称"}}]}}]}}
CSV 的数值列：{", ".join(numeric) or "（无）"}。
只使用这些真实列名。不要列出“前 30 分钟”“从某日到某日”这类横轴或时间条件，它们不是测量对象。指令明确要求对比多个对象时，把每个对象单独列为一个 target，每个 target 只给它对应的列。"""
    try:
        result = _chat(client, model, prompt, instruction)
    except ModelError:
        return []
    if not isinstance(result, dict) or not isinstance(result.get("targets"), list):
        return []
    targets = []
    for item in result["targets"]:
        if not isinstance(item, dict) or not isinstance(item.get("term"), str):
            continue
        columns = []
        raw_columns = item.get("columns")
        for column in raw_columns if isinstance(raw_columns, list) else []:
            if not isinstance(column, dict):
                continue
            name = column.get("name")
            if not isinstance(name, str) or name not in data.columns or not data.is_numeric(name):
                continue
            label = column.get("label")
            label = label.strip() if isinstance(label, str) and label.strip() else name
            if name not in [existing for existing, _ in columns]:
                columns.append((name, label))
        if columns:
            targets.append((item["term"].strip() or "该对象", columns))
    return targets


MULTI_SERIES_WORDS = ("对比", "比较", "两者", "都", "同时", "分别", "一起", "叠加", "和", "与")


def _common_suffix(words: list[str]) -> str:
    suffix = words[0] if words else ""
    for word in words[1:]:
        while suffix and not word.endswith(suffix):
            suffix = suffix[1:]
    return suffix


def _clarification(
    targets: list[tuple[str, list[tuple[str, str]]]], instruction: str
) -> dict | None:
    columns = []
    for _, candidates in targets:
        for name, label in candidates:
            if name not in [existing for existing, _ in columns]:
                columns.append((name, label))
    if len(columns) < 2 or any(word in instruction for word in MULTI_SERIES_WORDS):
        return None
    terms = [term.strip() for term, _ in targets if term.strip()]
    word = _common_suffix(terms) or _common_suffix([label for _, label in columns]) or "这个对象"
    options = [{"label": label, "y": [name]} for name, label in columns]
    options.append(
        {
            "label": "对比：" + "、".join(label for _, label in columns),
            "y": [name for name, _ in columns],
        }
    )
    return {"question": f"“{word}”可能对应多列，请选择要绘制的列。", "options": options}


def _apply_supplement(plan: object, instruction: str) -> object:
    match = re.search(r"补充选择 CSV 列\s*(\[[^\]]*\])", instruction)
    if not match or not isinstance(plan, dict) or not isinstance(plan.get("x"), str):
        return plan
    try:
        chosen = json.loads(match.group(1))
    except ValueError:
        return plan
    if not isinstance(chosen, list) or not chosen or not all(isinstance(c, str) for c in chosen):
        return plan
    selected = [plan["x"], *chosen]
    for field in ("labels", "source_units", "display_units"):
        value = plan.get(field)
        if not isinstance(value, dict) or not set(chosen) | {plan["x"]} <= set(value):
            return plan
        plan[field] = {column: value[column] for column in selected}
    plan["y"] = chosen
    return plan


def propose_plot(base_url: str, api_key: str, model: str, instruction: str, data: Dataset) -> object:
    sample = "\n".join(
        ",".join(str(row[column]) for column in data.columns) for row in data.preview(3)
    )
    x = data.columns[0]
    y = next((column for column in data.columns[1:] if data.is_numeric(column)), data.columns[1])
    selected = (x, y)
    example = {
        "chart": "line",
        "x": x,
        "y": [y],
        "labels": dict(zip(selected, ("横轴名称", "纵轴名称"))),
        "source_units": {column: _unit_hint(column) for column in selected},
        "display_units": {column: _unit_hint(column) for column in selected},
        "range": None,
    }
    prompt = f"""把用户的话转成绘图参数，只输出一个 JSON 对象；无法绘制时只输出 null。
CSV 共 {len(data.rows)} 行。列名与前 3 行样例：
{",".join(data.columns)}
{sample}

JSON 字段固定为 chart、x、y、labels、source_units、display_units、range：
- chart：line（折线图）或 scatter（散点图）。
- x：横轴列名，必须逐字使用 CSV 中真实存在的列名。
- y：纵轴列名数组，可含一个或多个数值列；不能与 x 重复，必须是 CSV 中存在且全部为数值的列。
- labels：对象，键正好是 x 和 y 用到的列，值为简短中文显示名称（不带单位）。
- source_units：对象，键同上；写该列在 CSV 中的实际原始单位（根据列名和数值判断）。不要因为用户指定了显示单位就把 source_units 留空；确实没有单位时才写 ""。
- display_units：对象，键同上；写显示单位，未指定时与 source_units 相同。只支持 s/min/h、°C/K/°F、W/kW 之间换算，其它列保持原单位。
- range：筛选横轴范围，null 表示不筛选；否则为 {{"start": 起点, "end": 终点}}，可以只写一端。
  - 数值横轴：用户说了单位时，端点写成 [数字, 单位]，例如 x=time_s、指令“前 30 分钟” → {{"start": [0, "min"], "end": [30, "min"]}}；没说单位时直接写数字（按横轴的显示单位）。
  - 日期或文本横轴：直接写原值字符串，例如 {{"start": "2026-12-01", "end": "2026-12-02"}}。
- 若用户消息含“补充选择 CSV 列 [...]”，y 必须正好等于方括号里的列，不能多加也不能少加；labels、source_units、display_units 必须为这些列都给出内容。

仅示意字段格式的示例（请按上面的规则填写真实列名、中文名和单位）：
{json.dumps(example, ensure_ascii=False)}
使用确切的 CSV 列名，不要编造列名；不要自行换算数据，程序会按 display_units 和范围单位换算。"""
    try:
        with _open_client(base_url, api_key) as client:
            clarification = None
            if "补充选择 CSV 列" not in instruction:
                clarification = _clarification(
                    _targets(client, model, instruction, data), instruction
                )
            if clarification is not None:
                return clarification
            return _apply_supplement(_chat(client, model, prompt, instruction), instruction)
    except APIError as error:
        raise _connection_error(error, "解析指令") from None
