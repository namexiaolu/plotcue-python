import hashlib
import json
from pathlib import Path

import streamlit as st

from model_client import ModelError, list_models, propose_plot
from plotting import (
    CHART_NAMES,
    CSV_PATH,
    export_csv,
    make_chart,
    read_csv,
    read_csv_bytes,
    validate_clarification,
    validate_plan,
)


def _clear_plot() -> None:
    st.session_state.pop("plot_plan", None)
    st.session_state.pop("plot_confirmed", None)
    st.session_state.pop("clarification", None)


def _clear_connection() -> None:
    st.session_state.pop("model_ids", None)
    st.session_state.pop("model_id", None)
    _clear_plot()


def _apply_clarification() -> None:
    clarification = st.session_state.get("clarification")
    choice = st.session_state.get("clarification_choice")
    if clarification is None or choice is None:
        return
    selected = next((columns for label, columns in clarification.options if label == choice), None)
    if selected is None:
        return
    instruction = st.session_state.get("instruction", "")
    st.session_state.instruction = (
        f"{instruction.rstrip('。')}。补充选择 CSV 列 {json.dumps(list(selected), ensure_ascii=False)}。"
    )
    st.session_state.pop("clarification_choice", None)
    _clear_plot()


def _range_text(plan) -> str:
    if (plan.start, plan.end) == (None, None):
        return "全部数据"
    start = f"{plan.start:g}" if isinstance(plan.start, float) else plan.start
    end = f"{plan.end:g}" if isinstance(plan.end, float) else plan.end
    if start is not None and end is not None:
        text = f"{start}–{end}"
    elif start is not None:
        text = f"≥ {start}"
    else:
        text = f"≤ {end}"
    return f"{text} {plan.display_units[plan.x]}".strip()


st.set_page_config(page_title="PlotCue · 科研绘图助手", layout="wide")

with st.sidebar:
    st.header("数据文件")
    uploaded_csv = st.file_uploader("导入 CSV", type=["csv"], key="csv_upload")
    if uploaded_csv is None:
        if st.session_state.pop("csv_signature", None) is not None:
            st.session_state.pop("csv_dataset", None)
            st.session_state.pop("csv_name", None)
            _clear_plot()
    else:
        csv_content = uploaded_csv.getvalue()
        csv_signature = (uploaded_csv.name, hashlib.sha256(csv_content).hexdigest())
        if st.session_state.get("csv_signature") != csv_signature:
            try:
                st.session_state.csv_dataset = read_csv_bytes(csv_content, uploaded_csv.name)
                st.session_state.csv_name = Path(uploaded_csv.name).name
                st.session_state.csv_signature = csv_signature
                _clear_plot()
            except ValueError as error:
                st.session_state.pop("csv_dataset", None)
                st.session_state.pop("csv_name", None)
                st.session_state.pop("csv_signature", None)
                _clear_plot()
                st.error(str(error))

    st.header("模型连接")
    base_url = st.text_input(
        "Base URL", value="https://api.deepseek.com/v1", key="api_base_url", on_change=_clear_connection
    )
    api_key = st.text_input("API Key", type="password", key="api_key", on_change=_clear_connection)
    st.caption("DeepSeek 等服务需要填写 API Key；本地 Ollama 等无需鉴权的服务可留空。")

    if st.button("获取模型列表", key="load_models"):
        _clear_connection()
        try:
            with st.spinner("正在获取模型列表…"):
                st.session_state.model_ids = list_models(base_url, api_key)
        except ModelError as error:
            st.error(str(error))

    model = None
    if model_ids := st.session_state.get("model_ids"):
        model = st.selectbox(
            "模型", model_ids, index=None, placeholder="选择一个对话模型", key="model_id", on_change=_clear_plot
        )

try:
    data = st.session_state.get("csv_dataset") or read_csv()
except (OSError, ValueError):
    st.error("无法读取默认 CSV。请确认 data/thermal_cycle.csv 存在，且是 UTF-8 编码的有效表格。")
    st.stop()

data_name = st.session_state.get("csv_name", CSV_PATH.name)

st.title("PlotCue · 科研绘图助手")
st.caption(f"CSV 数据 · {data_name} · {len(data.columns)} 列 · {len(data.rows)} 行")
controls, data_column = st.columns([5, 6], gap="large")

with controls:
    st.subheader("用一句话绘图")
    instruction = st.text_area(
        "绘图指令",
        value="用折线图对比前 30 分钟的表面温度和核心温度，横轴用分钟，温度用摄氏度。",
        key="instruction",
        on_change=_clear_plot,
    )
    if st.button("解析指令", type="primary", disabled=not (model and instruction.strip()), key="parse"):
        _clear_plot()
        try:
            with st.spinner("模型正在解析绘图指令…"):
                proposal = propose_plot(base_url, api_key, model, instruction.strip(), data)
                if isinstance(proposal, dict) and "question" in proposal:
                    st.session_state.clarification = validate_clarification(proposal, data)
                else:
                    st.session_state.plot_plan = validate_plan(proposal, data)
        except ValueError as error:
            st.error(str(error))

    if not model:
        st.caption("在左侧获取模型列表并选择对话模型。")

    if clarification := st.session_state.get("clarification"):
        with st.container(border=True):
            st.warning(clarification.question)
            st.radio(
                "候选列",
                [label for label, _ in clarification.options],
                key="clarification_choice",
                horizontal=True,
            )
            st.button("补全指令", key="apply_clarification", on_click=_apply_clarification)

    plan = st.session_state.get("plot_plan")
    if plan is not None:
        with st.container(border=True):
            st.subheader("确认绘图参数")
            st.caption(f"图表类型 · {CHART_NAMES[plan.chart]}")
            columns = [("横轴", plan.x), *[("纵轴", column) for column in plan.y]]
            details = [
                "| 轴 | CSV 列 | 显示名称 | 原始单位 | 显示单位 |",
                "| --- | --- | --- | --- | --- |",
            ]
            for axis, column in columns:
                details.append(
                    f"| {axis} | `{column}` | {plan.labels[column]} "
                    f"| {plan.source_units[column] or '—'} | {plan.display_units[column] or '—'} |"
                )
            st.markdown("\n".join(details))

            st.markdown(
                f"横轴范围 **{_range_text(plan)}** · 命中 **{len(plan.rows)} / {len(data.rows)}** 行（含两端）"
            )

            if st.session_state.get("plot_confirmed"):
                st.success("参数已确认")
            elif st.button("确认并绘图", type="primary", key="confirm"):
                st.session_state.plot_confirmed = True
                st.rerun()
            else:
                st.caption("需要调整时，修改原句并重新解析。")

with data_column:
    confirmed = plan is not None and st.session_state.get("plot_confirmed")
    if confirmed:
        st.subheader("绘图结果")
        st.plotly_chart(make_chart(plan), width="stretch", config={"displaylogo": False})

    with st.expander(f"数据 CSV · {data_name}", expanded=not confirmed):
        st.caption(f"{data_name} · {len(data.rows)} 行 · {len(data.columns)} 列")
        st.dataframe(data.rows, width="stretch", height=290, hide_index=True)
        st.download_button(
            "导出 CSV", export_csv(data), file_name=data_name, mime="text/csv", on_click="ignore", key="download_csv"
        )
