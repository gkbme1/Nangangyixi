# 裂解炉投料导航 Demo

设计文档：[`docs/投料导航Demo开发说明_v0.2.md`](../docs/投料导航Demo开发说明_v0.2.md)。按说明书 §14 的顺序分步实现。

## 进度

| 步骤 | 内容 | 状态 |
|---|---|---|
| 1 | 模拟器 + 联锁 + 报警；命令行跑一次投料并画图 | ✅ |
| 2 | 模拟操作员（风格/剧本）+ 12 个历史批次 + 存储（SQLite/Parquet）+ 真值 | ✅ |
| 3 | 轻量本体（类型、模板实例化、关系、版本）+ 本体浏览 | ✅ |
| 4 | 表达式引擎 + SFC + 离线批次识别（对照真值） | ✅ |
| 5 | 离线页面：批次总览、详情（色带 / 日志时间窗 / 标注 / 边界修正）、跨批次对比 | ✅ |
| 6 | 经验提取、经验库（编辑 / 确认 / 驳回）、回放验证并发布 | ✅ |
| 7–8 | 在线导航、预测、约束面板、模拟 DCS | 待做 |

## 经验提取与发布（步骤 6）

```bash
cd demo
python -m backend.offline.experience extract    # 提取为草稿（也可在经验库页面点“一键提取”）
python -m backend.offline.validate              # 回放验证（只出报告）
python -m backend.offline.validate --publish    # 验证通过且有已确认条目时发布新本体版本
```

页面：`/experiences`（经验库）。流程：一键提取 → 逐条查看五部分（条件 / 骨架 / 参数 / 效果 / 证据）、
可改参数与文本 → 确认或驳回 → “回放验证并发布”。证据里的轮次可直接跳到批次详情并定位到该轮。

- **先比骨架、再看参数**（§8.5）：同一循环块内，轮内动作符号去重后的序列相同为一类做法；
  风门、调 DS 这类伴随动作不单独成类（`config/offline.yaml` 的 `optional_symbols`），出现过半时写在骨架末尾。
  批次最多的一类为“推荐做法”，其他为“另一种做法”。
- **按热值分层**：某热值层样本够（≥ 2 个批次、≥ 4 轮）就单独成经验；不够的热值合并统计并在文本里注明。
  12 个历史批次里 3 个“先提燃料”批次热值各不相同，所以“另一种做法”是不分热值的。
- **参数**取同类中效果前 50% 的轮次（按 COT 最大跌幅、回稳时间排序）的中位数和 P25～P75；
  效果、证据用全部同类轮次。
- **风险经验**：停车 / 异常批次的问题轮、标为“过量 / 不足”的轮不参与统计；若其提量超过正常做法的最大值，
  生成风险经验，触发条件形如 `proposed.feed_step > 3.05`，在线把建议幅度代入判断。
  提量按“只计提量”统计，返工时的减量不抵消。
- **在线匹配**（§7.5）写在 `backend/engine/advice.py`，回放验证和步骤 7 的在线导航共用。
- **回放验证**（§8.6）：用待发布版本（定义文件 + 已发布经验 + 已确认经验）重新识别全部批次（4 进程并行，约 25 s），
  报告：边界偏差（有人工边界用人工，否则用剧本真值）、轮数是否一致、与已存识别结果的差异；
  每个历史正常轮按候选 / 当前版本给出的建议幅度与实际幅度的偏差；风险经验对历史问题轮的命中。
  边界平均偏差 < 60 s 且有已确认（或待撤回）条目才发布；发布后识别结果改记新版本号。
- **撤回**：已发布的经验可以“驳回”，下一次发布的版本不再携带。
- 观察：推荐值取效果最好的一半轮次，提量偏小；回放报告里 A 的“建议 − 实际”偏差并不比默认规则小。
  这是规则本身的取向（偏保守），报告如实列出，供工艺工程师确认时判断。

## 离线页面（步骤 5）

```bash
cd demo
python -m backend.offline.recognize            # 先识别（步骤 4），写入分段
cd frontend && npm install && npm run build && cd ..
uvicorn backend.api.main:app --port 8000       # 打开 http://127.0.0.1:8000/batches
```

开发时也可以 `cd frontend && npm run dev`（5173 端口，/api 代理到 8000）。

- **批次总览** `/batches`：按结果 / 自动识别策略 / 热值筛选；步骤甘特图（点击进入详情）；表格含总时长、轮数、
  COT 最低、原料压力余量、标注进度；勾选批次进入对比。
- **批次详情** `/batches/:id`：
  - 步骤条与每个循环块的轮次按钮；选中段在趋势图上高亮并缩放到“段前后时间窗”。
  - 趋势分组（进料 / COT / 底部燃料 / DS / 氧 / 约束余量）共用时间轴，联动缩放；分组与信号写在
    `config/ui.yaml`，用本体导航表达式（`h.feed_pv`、`h.coils.coil_ds`），不写位号。
  - 日志按时间窗筛选（段前 / 段后分钟可调）；与当前步 / 循环块相关的回路（由本体关系推出）置顶并加左侧标记，
    其他单元的无关日志照样出现在窗口里；鼠标移到某条日志 / 报警，趋势图上出现对应时刻竖线。
  - 标注：日志四类（直接操作 / 响应调整 / 无关 / 不确定），轮三类（正常 / 过量 / 不足）；
    “加载预置标注”按动作符号与本体关系一键给出初始标签（演示用，可再修改）。
  - 边界修正：“调整边界”后在趋势图上拖出新范围，“保存为人工边界”；人工结果另存一条，
    重新识别不会覆盖，可“恢复自动结果”。
- **跨批次对比** `/compare`：同一循环块的各轮按轮起点对齐叠加（进料 / QIC / COT / 燃料气压力，相对轮起点），
  颜色跟随批次；动作骨架归类（点击只看这一类）；每轮参数与效果表（提量、燃料、燃料/提量比、跟进延时、回稳、
  轮后等待、COT 最大跌幅、燃料气压力余量、热值、标注）。这张表就是步骤 6 经验提取的输入。

## 表达式引擎与离线批次识别（步骤 4）

```bash
cd demo
python -m backend.offline.recognize          # 识别全部批次、写 segment 表与日志动作符号，并对照真值
```

- `backend/engine/expr.py`：安全表达式引擎。表达式只解析一次（ast），逐节点解释执行，白名单语法与函数，
  禁止任意属性访问 / 调用。导航（`h.feed_pv`、`furnace.hearths.coils.coil_ds`、`FeedHeader.pressure`、
  派生量、参数）经本体解析成位号。`hold` 等有状态函数按“调用点 + 炉膛绑定”保存状态；
  判据返回值带 `since`（条件本次开始成立的时刻），供 §7.2 的边界口径使用。
- `backend/engine/sfc.py`：SFC 运行器。每秒：先送入本秒操作日志（按本体回路类型映射成动作符号），
  再 `engine.tick()` 计算全部派生量和判据，最后 `runner.tick()` 推进步 / 循环块 / 轮。
  **离线识别与在线导航用的是同一对类、同一套本体判据**（测试里两种用法都跑过）。
- 口径（§7.2）：步的终点 = 完成判据开始成立的时刻（不早于本步起点）；轮从稳态后的第一个主导动作开始，
  到下一次稳态开始成立为止；轮内动作归入本轮，稳态后、下一主导动作前的动作记为轮间微调；
  循环块第 1 轮也须在稳态后开始（通料后的跟燃料不算第 1 轮）；全炉停车 / 部分停车时中止。
- 外操步 18：离线用历史现场日志（全部燃烧器点燃）作为“外操确认”；在线由“外操确认”按钮给出，
  未确认时按 `done_inferred`（喷枪阀开、压力建立、检测到下一循环块主导动作）推断并标注。
- 结果：12 个批次边界平均偏差 0.15 s（要求 < 60 s），轮数全部一致，3 个“先提燃料”批次被自动识别。
  注意：真值来自模拟操作员，口径与引擎一致，所以接近完美；真实数据会差得多，届时需要人工边界修正。

## 轻量本体与本体浏览（步骤 3）

```bash
cd demo
python -m backend.ontology check                 # 校验 config/ontology（未定义的角色 / 函数 / 名字直接报错）
python -m backend.ontology publish --note "说明"  # 有变化才生成新版本 vN，记录与上一版的差异
cd frontend && npm install && npm run build && cd ..
uvicorn backend.api.main:app --port 8000         # 打开 http://localhost:8000/ontology
```

开发前端时可另开 `cd frontend && npm run dev`（5173 端口，/api 代理到 8000）。

- `config/ontology/`：`types.yaml`、`templates/gas_furnace.yaml`（F-001 由模板按 pfx=01 实例化）、
  `instances.yaml`（公用系统、F-002、派生量）、`process/{sfc,constraints,rules,sources}.yaml`。
- 加载后是 networkx 对象图：231 个对象、458 条关系。`uses` 关系**由表达式自动解析**（ast），
  步 / 循环块的“相关回路与信号”、信号被谁使用、跨炉约束的受影响炉，都由关系推出，没有手写清单。
- 版本存 SQLite（`onto_object` / `onto_relation` / `onto_version`）。离线经验先以 `working` 存放，
  `confirmed` 的随下一次发布进入新版本并变为 `published`；旧版本不受影响（在线会话锁定版本用）。
- 本体浏览页：对象 / 关系图（按类型筛选、悬停高亮相邻）、SFC 条、步 / 循环块详情（判据、规则、
  经验、约束、自动推出的相关回路与信号）、信号反查、版本差异表。

## 生成历史批次（步骤 2）

```bash
cd demo
python -m backend.tools.gen_history          # 约 10 秒
```

按 `config/scenarios.yaml` 生成 12 个批次（8 正常、2 低热值、1 调过头、1 联锁停车；3 个先提燃料），
分布在过去 2 年，前后各 30 分钟热备 / 满负荷段：

- `data/demo.db`：SQLite，§5.2 全部表已建；本步写入 `batch`、`op_log`、`alarm`、`trip_event`、
  `truth_segment`（剧本真值，步骤 4 识别验收用）。
- `data/ts/<批次>.parquet`：长表 `ts | tag | value | quality`，`read_wide()` 按位号 / 时间筛选转宽表。
- `data/history_overview.png`：批次总览（色带 = 步 / 循环块，竖线 = 轮起点）。

操作日志里除了投料操作，还有步序 1–12 确认、外操现场点枪（source=现场）、报警确认（ACK）、
其他单元的无关操作，用于后续的筛选与“不相关”标注演示。

## 单次运行（步骤 1）

```bash
cd demo
pip install -r requirements.txt
python -m backend.tools.run_once --out out/normal                       # 正常投料
python -m backend.tools.run_once --hv 0.9 --out out/lowhv               # 低热值
python -m backend.tools.run_once --strategy fuel_first --out out/ff     # 先提燃料
python -m backend.tools.run_once --mistake 3 --fuel-delay 90 --out out/mistake   # 调过头 → COT < 760 → 返工
python -m backend.tools.run_once --header 0.45 --qic-mode 0 --mistake 2 --mistake-factor 3 --out out/trip  # 原料压力 LL → 全炉停车
python -m pytest
```

输出目录：`trend.png`（阶段色带 + 轮次虚线）、`timeseries.parquet`、`op_log.csv`、`alarms.csv`、
`truth.json`（模拟操作员记录的真实步/轮边界，供后续识别验收）、`summary.json`。

## 结构

```
demo/
├─ config/sim.yaml        模拟器参数、位号模板、联锁、报警（代码中不写位号）
├─ config/operator.yaml   模拟操作员习惯与风格范围
├─ backend/sim/           炉子动态、三取二联锁、报警、记录
├─ backend/operator_bot/  按 SFC 推进的模拟操作员，记录真值边界
├─ config/scenarios.yaml  历史批次剧本 + 在线场景 S1–S4
├─ backend/store/         SQLite 表结构与写入、Parquet 长表读写
├─ config/ontology/       轻量本体定义态
├─ backend/ontology/      加载、对象图查询、表达式引用解析、版本与发布
├─ backend/engine/        表达式引擎 + SFC 运行器 + 规则 / 经验匹配（离线、在线共用）
├─ backend/offline/       批次识别、分段 / 轮特征、经验提取、回放验证与发布
├─ config/ui.yaml         趋势分组、日志时间窗、对比曲线（用本体导航表达式）
├─ config/offline.yaml    经验提取与回放验证的阈值、文本模板
├─ backend/api/           FastAPI（目前：本体只读接口）
├─ frontend/              React + TS + Vite + ECharts
├─ backend/tools/run_once.py      单次运行 + 趋势图
├─ backend/tools/gen_history.py   一条命令生成历史批次
└─ tests/
```

## 与说明书不同或待确认的地方

- **投料时长**：按说明书参数（COT τ=120 s、纯滞后 20 s、稳态需持续 90 s），每轮约 5–6 分钟，
  一次投料约 2 小时模拟时间，而不是“约 30 分钟”。在线演示若要约 3 分钟，需要约 40× 倍速，
  或缩短 τ / 稳态持续时间。
- **COT H 报警**：说明书写 >810 ℃，但循环块 D 设计 COT 835 ℃ 会持续报警，暂放到 845（可改）。
- **原料总管耦合**：`dP` 公式解释为一阶动态，增益已标定到说明书两个校核点（0.55→0.50；0.45 提 6 t/h → <0.35）。
- **循环块 D 的稀释比**：`ds_ratio = ΣDS/(进料×1000)` 到 0.3 需要每组 DS≈1500 kg/h，
  因此 D 中包含 DS 2000→1500 的调整。
- **轮间 COT 修正**：模拟操作员在每轮“跟燃料”时顺带修正 COT 累积偏差（不额外产生主导动作，
  不影响轮次切分）；否则燃料比例偏低的风格会一路漂到 750 ℃ 以下。
- **调过头批次**：为保证 COT 跌破 760 ℃，该批次提量倍数用 2.8（说明书 2.5），可在剧本中改。
- **本体 v0.2 样例的小调整**：模式用数值（0 热备 / 1 运行 / 2 停车）代替字符串“运行”；回路 id 补全
  （风门 `HV01-A/B`、TDIC、注氨）；表达式里的 `furnace.mode == '运行'` 写成 `== 1`。
- **步 21 完成判据**加了 `hold(…, 30)` 防噪声；A/B 退出用 `load_pct >= 69.5 / 89.5`（进料测量噪声容差）；
  新增 `abort` 判据（全炉停车或两炉膛进料阀均关）。
- **热备注氨**：热备时 NOx 正好在 30 附近，模拟器默认热备已注氨（NOx≈25），操作员在轮间按需加注氨。
