import json
import re
from urllib.parse import urlsplit

from httpx import InvalidURL
from openai import APIConnectionError, APIError, APIStatusError, OpenAI

from plotting import COLUMNS, DISPLAY_UNITS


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


def propose_plot(base_url: str, api_key: str, model: str, instruction: str, time_bounds: tuple[float, float]) -> object:
    schema = "，".join(
        f"{key} = {label}，原始单位 {unit}，可显示为 {' / '.join(DISPLAY_UNITS[unit])}"
        for key, (label, unit) in COLUMNS.items()
    )
    low, high = time_bounds
    prompt = f"""把用户的话转成热循环实验的绘图参数，只输出 JSON 对象。无法绘制时只输出 null。
CSV 的列定义：{schema}。时间数据覆盖 {low:g} 到 {high:g} 秒。
JSON 字段固定为 chart、x、y、x_unit、y_unit、time_range。
chart 为 line（折线）或 scatter（散点）。x 为横轴列名，折线必须以 time_s 为横轴。
y 为纵轴列名数组。横轴和纵轴不能用同一列。多个纵轴列须同量纲。
x_unit 和 y_unit 是显示单位。按列匹配单位符号，未指定时填 null。
time_range 单独记录要筛选的时间，与横轴和显示单位无关。照录用户给出的数字和单位，无需换算或调整范围。
- “从第 8 分钟到第 23 分钟” → {{"start":[8,"min"],"end":[23,"min"]}}
- “前 12 分钟” → {{"first":[12,"min"]}}
- “最后半小时” → {{"last":[0.5,"h"]}}
- “从 240 秒开始” → {{"start":[240,"s"]}}
- 省略时间 → null。
示例指令“用散点图看加热功率和核心温度的关系，横轴是加热功率，纵轴温度用 K”：
{{"chart":"scatter","x":"power_W","y":["core_C"],"x_unit":null,"y_unit":"K","time_range":null}}
使用确切的 CSV 列名和可用单位。将用户要求的原始时间交给程序校验。"""
    try:
        with _open_client(base_url, api_key) as client:
            completion = client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": prompt}, {"role": "user", "content": instruction}],
            )
    except APIError as error:
        raise _connection_error(error, "解析指令") from None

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
