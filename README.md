# PlotCue

基于 Python 和 Streamlit 的科研绘图助手。输入一句绘图指令后，OpenAI 兼容模型按 CSV 的真实列名识别横纵轴、中文显示名、单位和范围，程序校验后交给用户确认，确认后才生成图表。

CSV 的列名没有写死：程序把表头和前 3 行样例交给模型，由模型判断哪一列对应指令里的含义。换一份列名、单位、数值范围都不同的 CSV，不需要改代码。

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

默认 Base URL 已填 DeepSeek，也可改成任意 OpenAI 兼容服务。

DeepSeek 示例：

~~~text
Base URL: https://api.deepseek.com/v1
API Key: 你的 DeepSeek API Key
模型: deepseek-v4.1-flash-1214
~~~

本地 Ollama 示例：

~~~text
Base URL: http://127.0.0.1:11434/v1
API Key: 留空
模型: qwen3:4b
~~~

## 使用

1. 默认使用 data/thermal_cycle.csv；也可以在侧栏点击 导入 CSV 换成自己的 UTF-8 表格。data/ 下还带一份 data/climate_daily.csv，包含中文表头、日期横轴、湿度温度与备注文本，可用于试用导入。
2. 输入绘图指令并点击 解析指令。
3. 核对确认卡里的 CSV 列、显示名称、原始单位、显示单位和横轴范围。
4. 点击 确认并绘图。
5. 在数据区域点击 导出 CSV，下载当前数据。

CSV 要求：首行为表头，列名不重复也不为空，至少两行数据，每行与表头列数一致，单元格不能为空。数值列会被识别为数字，其余内容按文本保留。纵轴必须选数值列；横轴可以是数值列，也可以是日期/文本列。

显示单位只支持 s/min/h、°C/K/°F、W/kW 之间的换算，其它列保持原单位。原始单位由模型根据列名和样例判断，并显示在确认卡里供用户核对；程序只按确认的原始单位和显示单位做换算。

示例指令（默认热循环数据）：

~~~text
用折线图对比前 30 分钟的表面温度和核心温度，横轴用分钟，温度用摄氏度。
~~~

换成任意表头的 CSV 也可以直接描述，例如导入 data/climate_daily.csv（含 记录日期、室内湿度(%)、室外湿度(%) 等列）后：

~~~text
按记录日期用折线图对比室内和室外湿度，从 2026-12-05 到 2026-12-15。
~~~

确认卡会显示实际命中的数据行，范围包含两端。

## 演示

- 录屏：[examples/demo.mp4](examples/demo.mp4)
- 确认卡截图：[examples/confirmation.png](examples/confirmation.png)
- 绘图结果截图：[examples/result.png](examples/result.png)

## 测试

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

测试覆盖通用 CSV 解析与校验、单位换算、数值/文本横轴筛选、模型提示词与接口、歧义追问校验和 Streamlit 确认流程。

## 歧义指令的修正

演示时可以先输入：

~~~text
画前 30 分钟的温度变化
~~~

CSV 同时有表面温度 surface_C 和核心温度 core_C，所以“温度”不能直接对应到唯一的数据列。模型看到歧义时不会猜，也不会直接给出绘图参数，而是返回一句追问和若干候选列组合（例如 表面温度 / 核心温度 / 两者对比）。

选择核心温度后，指令会被补成：

~~~text
画前 30 分钟的温度变化。补充选择 CSV 列 ["core_C"]。
~~~

重新解析后，程序按方括号里的列约束纵轴，模型保留已经明确的“前 30 分钟”，确认卡显示 core_C、°C 和 0–30 min，用户点击确认才生成图表。选择“对比：表面温度、核心温度”时补成 `["surface_C", "core_C"]`。

处理原则是保留已经理解的约束，只追问存在多个候选的列。解析分两步：模型先列出指令中每个对象可能对应的 CSV 数值列，程序在候选多于一个且用户没有明确要求对比时生成追问；列唯一时再由模型生成结构化绘图参数或 null，Python 校验真实列名、数值列、单位和范围，最后由用户确认执行，避免把歧义静默猜成某一列。

## 许可

本项目采用 [MITNC-1.1（MIT + No Capture License）](https://github.com/the-shop/mitnc/tree/main)，许可证全文见 [LICENSE](LICENSE)。
