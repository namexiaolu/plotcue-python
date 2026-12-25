import hashlib
from pathlib import Path

import streamlit as st

from model_client import ModelError, list_models, propose_plot
from plotting import (
    CHART_NAMES,
    COLUMNS,
    CSV_PATH,
    clarification_for,
    convert,
    export_csv,
    make_chart,
    read_csv,
    read_csv_bytes,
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
    choice = st.session_state.get("clarification_choice", "核心温度")
    selected = "表面温度" if choice == "表面温度" else "核心温度" if choice == "核心温度" else "表面温度和核心温度"
    instruction = st.session_state.get("instruction", "")
    st.session_state.instruction = f"{instruction.rstrip('。')}，选择{selected}。"
    st.session_state.pop("clarification_choice", None)
    _clear_plot()


st.set_page_config(page_title="PlotCue · 科研绘图助手", layout="wide")

with st.sidebar:
    st.header("数据文件")
    uploaded_csv = st.file_uploader("导入 CSV", type=["csv"], key="csv_upload")
    if uploaded_csv is None:
        if st.session_state.pop("csv_signature", None) is not None:
            st.session_state.pop("csv_samples", None)
            st.session_state.pop("csv_name", None)
            _clear_plot()
    else:
        csv_content = uploaded_csv.getvalue()
        csv_signature = (uploaded_csv.name, hashlib.sha256(csv_content).hexdigest())
        if st.session_state.get("csv_signature") != csv_signature:
            try:
                st.session_state.csv_samples = read_csv_bytes(csv_content, uploaded_csv.name)
                st.session_state.csv_name = Path(uploaded_csv.name).name
                st.session_state.csv_signature = csv_signature
                _clear_plot()
            except ValueError as error:
                st.error(str(error))

    st.header("模型连接")
    base_url = st.text_input(
        "Base URL", value="http://127.0.0.1:11434/v1", key="api_base_url", on_change=_clear_connection
    )
    api_key = st.text_input("API Key", type="password", key="api_key", on_change=_clear_connection)
    st.caption("本地模型服务无需鉴权时，API Key 可以留空。")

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
    samples = st.session_state.get("csv_samples") or read_csv()
except (OSError, ValueError):
    st.error("无法读取模拟 CSV。请确认 data/thermal_cycle.csv 存在，且数据格式与示例一致。")
    st.stop()

data_name = st.session_state.get("csv_name", CSV_PATH.name)

time_bounds = samples[0]["time_s"], samples[-1]["time_s"]
st.title("PlotCue · 科研绘图助手")
st.caption(f"CSV 数据 · {data_name} · 表面与核心温度、加热功率")
controls, data = st.columns([5, 6], gap="large")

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
        clarification = clarification_for(instruction)
        if clarification:
            st.session_state.clarification = clarification
        else:
            try:
                with st.spinner("模型正在解析绘图指令…"):
                    proposal = propose_plot(base_url, api_key, model, instruction.strip(), time_bounds)
                    st.session_state.plot_plan = validate_plan(proposal, samples)
            except ValueError as error:
                st.error(str(error))

    if not model:
        st.caption("在左侧获取模型列表并选择对话模型。")

    if clarification := st.session_state.get("clarification"):
        with st.container(border=True):
            st.warning(clarification)
            choice = st.radio(
                "测量列",
                ["表面温度", "核心温度", "两者对比"],
                key="clarification_choice",
                horizontal=True,
            )
            st.button("补全指令", key="apply_clarification", on_click=_apply_clarification)

    plan = st.session_state.get("plot_plan")
    if plan is not None:
        with st.container(border=True):
            st.subheader("确认绘图参数")
            st.caption(f"图表类型 · {CHART_NAMES[plan.chart]}")
            columns = [("横轴", plan.x, plan.x_unit)]
            columns.extend(("纵轴", column, plan.y_unit) for column in plan.y)
            details = ["| 轴 | CSV 列 | 原始单位 | 显示单位 |", "| --- | --- | --- | --- |"]
            for axis, column, unit in columns:
                label, original = COLUMNS[column]
                details.append(f"| {axis} | `{column}` · {label} | {original} | {unit} |")
            st.markdown("\n".join(details))

            time_unit = plan.x_unit if plan.x == "time_s" else "min"
            start = convert(plan.start_s, time_unit)
            end = convert(plan.end_s, time_unit)
            st.markdown(
                f"时间范围 **{start:g}–{end:g} {time_unit}** · 命中 **{len(plan.samples)} / {len(samples)}** 行（含两端）"
            )

            if st.session_state.get("plot_confirmed"):
                st.success("参数已确认")
            elif st.button("确认并绘图", type="primary", key="confirm"):
                st.session_state.plot_confirmed = True
                st.rerun()
            else:
                st.caption("需要调整时，修改原句并重新解析。")

with data:
    confirmed = plan is not None and st.session_state.get("plot_confirmed")
    if confirmed:
        st.subheader("绘图结果")
        st.plotly_chart(make_chart(plan), width="stretch", config={"displaylogo": False})

    with st.expander(f"数据 CSV · {data_name}", expanded=not confirmed):
        low, high = (convert(bound, "min") for bound in time_bounds)
        st.caption(f"{data_name} · {len(samples)} 行 · {low:g}–{high:g} min")
        st.dataframe(samples, width="stretch", height=290, hide_index=True)
        st.download_button(
            "导出 CSV", export_csv(samples), file_name=data_name, mime="text/csv", on_click="ignore", key="download_csv"
        )
