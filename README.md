# PlotCue

基于 Python 和 Streamlit 的科研绘图助手。输入一句绘图指令后，OpenAI 兼容模型提取图表参数，程序校验 CSV 列、单位和时间范围，用户确认后才生成图表。

## 运行

需要 Python 3.12 或更高版本。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
~~~

打开 http://127.0.0.1:8501/。

## 配置模型

在侧栏填写服务商的 Base URL 和 API Key，点击 获取模型列表 后选择模型。服务需要支持 OpenAI 兼容的 GET /models 和 POST /chat/completions 接口。

本地 Ollama 示例：

~~~text
Base URL: http://127.0.0.1:11434/v1
API Key: 留空
模型: qwen3:4b-instruct
~~~

## 使用

1. 可在侧栏点击 导入 CSV，导入包含 [96mtime_s[0m、[96msurface_C[0m、[96mcore_C[0m 和 [96mpower_W[0m 四列的 UTF-8 文件。
2. 输入绘图指令并点击 解析指令。
3. 核对确认卡里的数据列、原始单位、显示单位和时间范围。
4. 点击 确认并绘图。
5. 在数据区域点击 导出 CSV，下载当前数据。

示例指令：

~~~text
用折线图对比前 30 分钟的表面温度和核心温度，横轴用分钟，温度用摄氏度。
~~~

页面使用 data/thermal_cycle.csv 中的 61 个热循环采样点，支持表面温度、核心温度和加热功率。确认卡会显示实际命中的数据行，时间范围包含起止点。

## 测试

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

测试覆盖 CSV 校验、单位换算、时间筛选、模型接口、错误处理和 Streamlit 确认流程。
