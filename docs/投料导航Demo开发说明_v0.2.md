# 裂解炉投料导航 Demo 开发说明 v0.2

> v0.2 变更：新增轻量本体（第 6 节）；新增阶段边界与“轮”的统一定义（7.2）；新增规则、经验、风险经验的存储样例与在线匹配（7.5）；经验增加“发布”环节；新增本体浏览页。

> 用途：交给 AI 编程工具（或开发人员）实现一个**不依赖现场数据、能自己转起来**的演示程序。
> 设计依据：《裂解炉自动投料导航概要设计》v0.2。本文件只约定 Demo 的范围、数据、规则、界面与验收，凡标注【假设】的数值都只为让演示合理，不代表现场真实值，统一放在配置文件中可修改。

---

## 0. 已定决策（可改）

| 项 | 决策 |
|---|---|
| 范围 | 离线、在线两条主线都做；支线（投后清单、复杂异常处理、F-002 导航）不做或只做占位 |
| 数据 | 全部由内置**裂解炉模拟器**生成：历史批次、操作日志、报警、在线实时数据 |
| 对象 | 只模拟 F-001，A/B 两个炉膛；导航以“炉”为单位，A/B 同步操作，判据要求两个炉膛同时满足 |
| 技术栈 | 后端 Python 3.11 + FastAPI；前端 React + TypeScript + Vite + ECharts；存储 SQLite + Parquet；单机运行 |
| 本体 | 轻量本体：YAML 定义对象类型、模板与实例、关系、判据、约束、规则；加载为内存对象图并存 SQLite；自研表达式引擎执行；带版本与发布。后续叠加对象与关系，最终替换为本体平台 |
| 时序预测 | 用简化的 FOPDT 模型占位（与模拟器同结构、参数故意有偏差） |
| 大模型 | 不接入；经验文本用模板生成，预留接口 |
| 时间 | 模拟器支持加速（默认 10×），一次完整投料约 30 分钟模拟时间，演示 3 分钟左右 |

---

## 1. Demo 目标与范围

### 1.1 要演示的东西
**离线主线**
1. 历史上投过多少次料，每次分成哪些步（13～21）和多少轮循环。
2. 打开一次投料，左边看趋势（阶段色带），右边看操作日志；框选一段时间，按前后影响窗口筛出日志。
3. 给日志打标签（直接影响 / 响应操作 / 不相关 / 不确定）。
4. 跨批次对比：同一循环块在多个批次中按轮次对齐叠加。
5. 一键提取经验：先比骨架、再看参数，生成文本经验；人工确认、回放验证后发布进本体。

**在线主线**
1. 启动导航 → 简化许可核对 → 进入 SFC。
2. SFC 实时高亮当前步/循环块/轮次；稳态前等待，稳态后给建议＋预测。
3. 预测越界时建议卡明确标红“该建议预测越界”。
4. 用户在**模拟 DCS 面板**上手动操作（导航界面无执行按钮），系统识别执行、等稳态、进入下一轮或下一步。
5. 外操步（投二级喷枪）：可点“外操确认”；不确认时系统按特征推断并标注。
6. 约束面板实时显示联锁余量；原料压力 LL 后果随底部热量控制手/自动动态变化。
7. 离线确认并发布的经验能改变在线建议（建议卡显示“依据：经验 EXP-xxx vN”，可逐层追溯）。
8. 本体浏览：看到对象、关系、挂在步上的判据/规则/经验，以及版本。

### 1.2 不做
真实数据接入、XBase、DCS 二进制文件解析、真实本体平台、真实时序模型训练、退料、F-002 导航、权限与多用户、部署工程化。

---

## 2. 总体架构与目录

```
demo/
├─ config/
│  ├─ sim.yaml            # 模拟器参数【假设】
│  ├─ scenarios.yaml      # 历史批次生成剧本、在线演示场景
│  └─ ontology/           # 轻量本体定义态（第 6 节）：类型、模板、实例、SFC、约束、规则、来源
├─ backend/
│  ├─ sim/                # 模拟器：炉子动态 + 联锁 + 报警
│  ├─ operator_bot/       # 模拟操作员（生成历史批次；在线“自动演示”模式）
│  ├─ store/              # SQLite（日志/报警/批次/标注/经验/建议）+ Parquet（时序）
│  ├─ ontology/           # 本体加载、对象图、关系查询、版本与发布、依据追溯
│  ├─ engine/             # 表达式引擎 + SFC 运行器（离线识别与在线共用）
│  ├─ offline/            # 批次识别、日志筛选、标注、对比、经验提取、回放
│  ├─ online/             # 导航会话、建议生成、预测、约束监视、执行识别
│  ├─ predictor/          # FOPDT 预测
│  └─ api/                # FastAPI 路由 + WebSocket 实时推送
└─ frontend/              # React 页面
```

关键约束：**离线批次识别与在线导航必须调用同一个 `engine`、读取同一个本体版本**；代码中不得写死位号、阈值和规则。

---

## 3. 模拟器（backend/sim）

### 3.1 时间与运行
- 步长 1 s（模拟时间）；可按倍速运行；支持“生成历史”模式（尽快跑完，不实时）与“在线”模式（按倍速实时推进，WebSocket 推送）。
- 每个信号带质量位（默认 good；可注入坏值用于演示）。

### 3.2 炉膛模型（A/B 各一份，结构相同）【全部参数为假设】
单位：进料 t/h，DS kg/h，燃料输出 %，压力 kPa/MPa，温度 ℃。

| 量 | 模型 |
|---|---|
| 进料设定 `FEED_SP` | 操作员设定（每炉膛 0～20 t/h，100% 负荷 = 20 t/h） |
| 实际进料 `FEED_PV` | 一阶惯性，τ = 20 s；平均分到 4 组（A：COIL1–4，B：COIL5–8），每组加 ±1.5% 随机偏差 |
| DS 每组 | 设定值一阶跟随，τ = 15 s；热备时 2880 |
| 底部燃料输出 `QIC_OP` | 操作员设定（%） |
| 底部燃料气压力 `FG_P` | `FG_P = 2.0 × QIC_OP`，一阶 τ = 10 s（kPa）；`QIC_OP=30%` → 60 kPa |
| 燃料气热值 `HV` | 默认 1.00（相对值）；场景可设 0.90～1.08 或阶跃扰动 |
| 二级喷枪 | 24 个/炉膛，逐个点燃；每个提供相当于底部输出 0.6% 的热量；`HZSO_01084A` 开后 `PI01085A` 从 0 升到 60 kPa（τ = 20 s） |
| 有效热量 `Q` | `Q = HV × (QIC_OP + 0.6 × 已点燃二级喷枪数)` |
| 所需热量 `Q_req` | `Q_req = 30 + 2.4 × FEED_PV + 0.002 × (DS_total − 11520)`（热备时约 30） |
| COT 稳态值 | `COT_ss = 790 + 6.0 × (Q − Q_req)`；热备时约 790 ℃；升 COT（循环块 D）通过继续加大燃料实现 |
| COT 动态 | FOPDT：纯滞后 20 s，τ = 120 s；噪声 σ = 0.5 ℃；各组 COT = 平均值 ± 组偏差（随机 0～6 ℃，可由 TDIC 调整缩小） |
| 氧含量 `O2` | `O2 = 2.5 + 0.08 × (DAMPER − DAMPER_req)`，`DAMPER_req = 20 + 0.5 × Q`；τ = 30 s |
| 炉膛负压 `DRAFT` | `−35 − 0.4 × (DAMPER − 50)`（Pa），τ = 10 s |
| 原料总管压力 `HEADER_P` | 基准 0.55 MPa；与 F-001 进料变化率耦合：`dP = −0.006 × d(FEED_PV_A+FEED_PV_B)/dt`（MPa，变化率单位 t/h/min），回复 τ = 60 s。校核：基准 0.55 MPa、每炉膛提 2 t/h 时约降到 0.50；基准 0.45、每炉膛提 6 t/h 时可降到 0.35 以下 |
| 炉膛原料压力 `PZT01010A/B/C` | 进料切断阀开后 = `HEADER_P − 0.01 × FEED_PV/20`，三个变送器各加小噪声 |
| F-002 原料压力 | 运行中，= `HEADER_P − 0.02`；用于演示跨炉风险 |
| 超高压蒸汽温度 `VHS` | 稳态 `505 + 0.25 × Q`；风门变化率 > 5 %/min 时额外 +8 ℃ 冲高，τ = 90 s |
| 汽包液位 | 50% ± 噪声；负荷快速变化时短时波动 ±5% |
| SCR 床层温度 | `250 + 1.2 × Q`，τ = 300 s |
| NOx | `25 + 0.15 × Q − 0.8 × NH3_FLOW`（mg/Nm³），注氨 `FIC01951` 由操作员调；SCR < 200 ℃ 时注氨被切断 |

### 3.3 联锁（在模拟器内实现，三取二）
| 联锁 | 值 | 动作 |
|---|---|---|
| 原料总管压力 `PZT01010*`/`PZT01040*` | ≤ 0.35 MPa，延时 7 s | 底部热量控制（`QZY01081`）自动：部分停车（切断进料、关二级喷枪）；手动：全炉停车 |
| 底部燃料气压力 `PZT01084A*/B*` | ≤ 12 kPa | 全炉停车 |
| 超高压蒸汽温度 `TZT01094*` | ≥ 535 ℃ | 全炉停车 |
| 汽包液位 `LZT01090～92` | ≤ 12% | 全炉停车 |
| SCR 床层温度 `TZT01180*` | ≤ 200 ℃，延时 5 s | 切断注氨 |

全炉停车：进料、二级喷枪、底部燃料全部切断，记录首出 `FRIST_TRIP_NUM01`。

### 3.4 报警（生成报警记录）
H/L 报警示例：COT < 775 或 > 810；`FG_P` < 25 kPa（L）；原料压力 < 0.42 MPa（L）；VHS > 528 ℃（H）；NOx > 30（H）；O2 < 1.0 或 > 4.0。报警记录：发生、恢复。

---

## 4. 模拟操作员（backend/operator_bot）

用途：①生成历史批次；②在线“自动演示”模式下代替人操作。

### 4.1 行为
按 SFC 推进：热备 → 步序 1～12（瞬时完成，写日志）→ 13 开阀通料 → 循环块 A → 17 → 18（外操逐个点燃二级喷枪，每 15～30 s 一个）→ 循环块 B → 19 → 循环块 C → 循环块 D → 21。
每轮循环的动作序列与参数由“风格”决定，操作写入操作日志。

### 4.2 风格参数（每个批次随机或按剧本指定）
| 参数 | 含义 | 取值范围【假设】 |
|---|---|---|
| `strategy` | `feed_first`（先提量后补燃料） / `fuel_first`（先提燃料再提量） | 两种 |
| `feed_step` | 每轮提量（每炉膛 t/h） | 1.0～3.0 |
| `fuel_ratio` | 燃料跟进量 / 提量 | 1.8～3.0 %/(t/h) |
| `fuel_delay` | 提量后多久跟燃料（feed_first） | 20～90 s |
| `wait_extra` | 稳态后额外等待 | 0～120 s |
| `damper_policy` | 每轮是否微调风门 | 0/1 |
| `mistake` | 本批次是否出现一次“调过头”（某轮提量 ×2.5） | 概率 0.15 |

### 4.3 历史批次剧本（scenarios.yaml）
生成 **12 个批次**，时间分布在过去 2 年；每个批次前后各保留 30 分钟热备/满负荷段。
- 8 个正常批次：风格随机，`HV` 在 0.95～1.05。
- 2 个低热值批次：`HV = 0.90`（燃料需求更大）。
- 1 个调过头批次：COT 跌破 760 ℃，有返工操作。
- 1 个联锁停车批次：原料总管基准压力偏低（0.45 MPa）+ 大步提量（单轮 ×3），原料压力三取二 ≤ 0.35 MPa；此时 `QZY01081` 为手动，触发**全炉停车**（首出为原料压力低低）。
- 其中 3 个批次使用 `fuel_first` 策略，其余 `feed_first`（用于演示“不同策略”的识别）。

### 4.4 操作日志与外操
- 每次设定值/输出/阀门/模式变化写一条日志：时间、位号、动作类型（SP/OP/MODE/OPEN/CLOSE）、旧值、新值、操作员（内操/外操）、来源（DCS/现场）。
- 外操点燃二级喷枪写“现场”日志（历史中存在；在线模式下系统看不到现场日志，只能看 `HZSO`、`PI01085A`、COT 变化）。
- 每个批次额外插入少量**无关日志**（其他单元操作、报警确认），用于演示筛选与“不相关”标注。

---

## 5. 数据结构（backend/store）

### 5.1 时序（Parquet，按批次/日期分文件）
`ts (datetime, 1 s) | tag (str) | value (float) | quality (int, 0=good)`（长表；前端取数时按需转宽表）

### 5.2 SQLite 表（字段为最小集）
| 表 | 字段 |
|---|---|
| `op_log` | id, ts, tag, action, old_value, new_value, actor(内操/外操), source(DCS/现场), batch_id(nullable), loop_ref(本体回路 id), symbol(动作符号，见 7.2), suggestion_id(nullable) |
| `alarm` | id, ts_on, ts_off, tag, type(H/L/HH/LL), value |
| `batch` | id, furnace, start_ts, end_ts, result(normal/trip/abnormal), trip_cause, hv_level, strategy_label(人工/自动), stats_json |
| `segment` | id, batch_id, kind(step/loop/round), code(如 13、A、A#3), start_ts, end_ts, auto_or_manual, instance_of(本体对象 id), onto_version |
| `annotation` | id, op_log_id 或 segment_id, label(direct/response/irrelevant/unsure/normal/over/under), note, user, ts |
| `onto_object` / `onto_relation` / `onto_version` | 本体对象（含经验、风险经验）、关系、版本（见第 6 节） |
| `nav_session` | id, start_ts, end_ts, result, onto_version |
| `suggestion` | id, session_id, ts, step_code, round_no, actions_json, generated_by, checked_by_json, risk_hits_json, prediction_json, violation_json, status(shown/executed/deviated/ignored) |
| `event` | id, session_id, ts, kind(stage_change/exec_detected/inferred/trip/alarm), payload_json |

---

## 6. 轻量本体（config/ontology + backend/ontology）

### 6.1 定位与原则
- 本体是 Demo 中**唯一的定义来源**：设备、信号、步、循环块、判据、约束、规则、经验都在本体中定义，离线识别、在线导航、界面展示都从本体读取，不在代码里写死位号和规则。
- 实现方式：定义态用 YAML 文件编写 → 启动时加载为内存对象图（建议 `networkx`）并持久化到 SQLite（`onto_object`、`onto_relation`、`onto_version` 三张表）；运行态对象存在 SQLite 业务表中，通过引用字段指向定义态对象。
- 判据与规则以可执行表达式写在本体对象上，由第 7 节的表达式引擎执行。
- 本体有版本。在线会话启动时锁定当前发布版本；离线识别结果也记录所用版本。
- 本节只做“够 Demo 用”的最小集合，后续可逐步叠加对象类型与关系；最终替换为真实本体平台时，只替换存储与执行层。

### 6.2 文件组织
```
config/ontology/
├─ types.yaml               # 对象类型与属性
├─ templates/gas_furnace.yaml  # 气体裂解炉模板（炉膛、炉管组、燃烧器、回路、信号角色）
├─ instances.yaml           # F-001 实例；原料总管、燃料气系统等公用对象；F-002（受影响对象）
└─ process/
   ├─ sfc.yaml              # 步、循环块、判据（第 7.3 节）
   ├─ constraints.yaml      # 约束与联锁（第 7.4 节）
   ├─ rules.yaml            # 默认操作规则（第 7.5 节）
   └─ sources.yaml          # 来源：规程条款、SIS 画面、访谈
```
操作经验与风险经验由离线工具产生，存于 SQLite（`onto_object` 中 type = Experience / RiskPattern），发布时一并计入版本。

### 6.3 对象类型
| 类别 | 类型 | 主要属性 |
|---|---|---|
| 设备 | `Furnace` 炉 | 炉号、位号前缀、全炉模式信号 |
| | `Hearth` 炉膛 | A/B、下游去向（A→C-102，B→C-101）、信号角色表 |
| | `Coil` 炉管组 | 组号、信号角色表 |
| | `Burner` 燃烧器 | 编号、点火顺序（Demo 中无单支信号） |
| | `ControlLoop` 回路 | 位号、类型（流量/热值/压力/温度）、PV/SP/OP/模式信号 |
| | `Valve` 阀门 | 位号、开/关回讯信号 |
| | `SharedSystem` 公用系统 | 原料总管、燃料气系统 |
| | `Signal` 信号 | 位号、角色、单位、冗余组（三取二） |
| 知识 | `Step` 步 / `LoopBlock` 循环块 | 编号、名称、执行角色（内操/外操）、判据、主导动作、标准用时 |
| | `Criterion` 判据 | 表达式、用途（进入/完成/跳出/稳态/门控） |
| | `Constraint` 约束 / `Interlock` 联锁 | 表决、限值、延时、后果表达式、预警分级 |
| | `Rule` 默认规则 | 动作骨架、参数、适用条件 |
| | `Experience` 操作经验 / `RiskPattern` 风险经验 | 见 7.5 |
| | `Source` 来源 | 类型（规程/SIS 画面/访谈/历史批次）、引用位置 |
| 运行 | `Batch`、`StepInstance`、`Round`、`Suggestion`、`OpEvent`、`AlarmEvent`、`TripEvent`、`Confirmation`、`Annotation` | 存业务表，带引用字段（6.6） |

### 6.4 关系
| 关系 | 起点 → 终点 | 用途 |
|---|---|---|
| `contains` | Furnace → Hearth → Coil / Burner | 导航“该炉膛所有炉管组” |
| `measures` | Signal → 设备 | 信号属于哪个设备 |
| `has_signal` | ControlLoop / Valve → Signal | 回路的 PV/SP/OP/模式 |
| `controls` | ControlLoop → 设备 | 回路作用在哪 |
| `supplies` | SharedSystem → Furnace | **跨炉影响**：原料总管供给 F-001、F-002 |
| `next` | Step / LoopBlock → Step / LoopBlock | SFC 顺序 |
| `has_criterion` | Step / LoopBlock → Criterion | 判据挂在步上 |
| `uses` | Criterion / Rule / Constraint → Signal 或 ControlLoop | 自动推出“与某步相关的位号” |
| `acts_on` | Rule / Experience → ControlLoop | 建议作用在哪个回路 |
| `bound_to` | Rule / Experience / RiskPattern → Step / LoopBlock | 规则绑定到步 |
| `protects` | Interlock → 设备；`input` Interlock → Signal | 约束与设备、信号的联系 |
| `derived_from` | Experience / Constraint / Rule → Source 或 Batch | 依据追溯 |

### 6.5 模板与实例（示例）
```yaml
# templates/gas_furnace.yaml
template: GasFurnace
params: [pfx]                  # "01" → F-001
furnace:
  id: "F-0{pfx}"
  roles: {mode: "HZS{pfx}001", trip_first: "FRIST_TRIP_NUM{pfx}"}
  hearths:
    A: {coils: [1,2,3,4], downstream: C-102, damper: ["HV{pfx}080","HV{pfx}081"], feed_p: ["PZT{pfx}010A","PZT{pfx}010B","PZT{pfx}010C"]}
    B: {coils: [5,6,7,8], downstream: C-101, damper: ["HV{pfx}082","HV{pfx}083"], feed_p: ["PZT{pfx}040A","PZT{pfx}040B","PZT{pfx}040C"]}
hearth_roles:                  # {h} = A/B
  feed_sp: "FIC{pfx}000{h}.SP"
  feed_pv: "FIC{pfx}000{h}.PV"
  cot_avg: "TIC{pfx}000{h}.PV"
  qic_op:  "QIC{pfx}081{h}.OP"
  qic_mode: "QZY{pfx}081{h}"
  fg_p:    ["PZT{pfx}084{h}A","PZT{pfx}084{h}B","PZT{pfx}084{h}C"]
  sec_valve: "HZSO_{pfx}084{h}"
  sec_p:   "PI{pfx}085{h}"
  feed_valve: "XZSO_{pfx}010{h}"
coil_roles:                    # {c} = 1..8
  coil_feed: "FIC{pfx}01{c}.PV"
  coil_ds:   "FIC{pfx}04{c}.PV"
  coil_cot:  "TY{pfx}01{c}.PV"
loops:
  - {id: "FIC{pfx}000{h}", kind: feed,   pv: feed_pv, sp: feed_sp}
  - {id: "QIC{pfx}081{h}", kind: heat,   op: qic_op, mode: qic_mode}
  - {id: "FIC{pfx}04{c}",  kind: ds,     pv: coil_ds}
  - {id: "HV{pfx}08x",     kind: damper}
  - {id: "HIC{pfx}084{h}", kind: secondary_burner}
burners: {per_hearth: 24}
furnace_roles: {o2: "AI{pfx}101O", draft: "PIC{pfx}000.PV", nox: "AI{pfx}101N", nh3: "FIC{pfx}951.PV",
                vhs: ["TZT{pfx}094A","TZT{pfx}094B","TZT{pfx}094C"], drum: ["LZT{pfx}090","LZT{pfx}091","LZT{pfx}092"],
                scr: ["TZT{pfx}180A","TZT{pfx}180B","TZT{pfx}180C"]}
```
```yaml
# instances.yaml
furnaces:
  - {template: GasFurnace, pfx: "01"}                  # F-001，全量建模
affected_furnaces:
  - {id: F-002, roles: {feed_p: ["PZT02010A","PZT02010B","PZT02010C"], mode: "HZS02001"}}   # 只作为受影响对象
shared:
  - {id: FeedHeader, name: 原料总管,   roles: {pressure: "PIC00010.PV"}, supplies: [F-001, F-002]}
  - {id: FuelGas,    name: 燃料气系统, roles: {hv: "AI93001"},           supplies: [F-001, F-002]}
derived:                                              # 派生量也是本体对象
  load_pct:   "sum(furnace.hearths.feed_pv) / furnace.design_feed * 100"   # design_feed = 40 t/h【假设】
  fg_p_vote:  "vote(h.fg_p, 'low')"
  feed_p_vote: "vote(h.feed_p, 'low')"
  ds_ratio:   "sum(h.coils.coil_ds) / (h.feed_pv * 1000)"
```

### 6.6 运行态对象与依据链
运行态记录都带引用字段，指向定义态对象及其版本：
| 运行态对象 | 引用 |
|---|---|
| `StepInstance` | `instance_of` → Step/LoopBlock；`onto_version` |
| `Round` | `of` → LoopBlock；`suggestion_id`（在线） |
| `Suggestion` | `generated_by` → Rule 或 Experience（含版本）；`checked_by` → Constraint 列表；`risk_hits` → RiskPattern 列表 |
| `OpEvent` | `on` → ControlLoop；`symbol`（动作符号，见 7.2）；`executes` → Suggestion |
| `TripEvent` | `interlock` → Interlock；首出 |

提供依据追溯接口：从一条建议出发，返回 “建议 → 经验 EXP-A-001 v3 → 证据批次与轮次 → 来源” 和 “检查过的约束 → 联锁 → 来源（SIS 画面）” 两条链，前端在建议卡上逐层展开。

### 6.7 版本与发布
- 定义态整体有版本号 `onto_version`。
- 经验状态：`draft` → `confirmed`（人工确认）→ `published`（回放验证通过后随新版本发布）；`rejected` 保留不用。
- 在线会话启动时锁定当前发布版本，记录到 `nav_session.onto_version`；会话中发布新版本不影响进行中的会话。

### 6.8 本体浏览页
- 图视图：对象为节点、关系为边，可按类型筛选（设备 / 知识 / 运行）。
- 点击一个步或循环块：显示判据表达式、绑定的规则、经验、风险经验，以及由 `uses`/`acts_on` 推出的相关回路与信号。
- 点击一个信号：显示哪些判据、约束、规则用到了它。
- 版本列表：各版本的差异（新增/修改/删除的对象）。

---

## 7. 表达式引擎、阶段与规则（backend/engine）

### 7.1 语法
安全的 Python 表达式子集（只允许白名单函数，禁止任意属性访问与调用），变量通过本体导航取得。

**导航**
| 写法 | 含义 |
|---|---|
| `furnace` / `h` / `c` | 当前炉 / 当前炉膛（对 A、B 各求一次） / 当前炉管组 |
| `h.feed_pv` | 炉膛的信号角色 |
| `h.coils.coil_ds` | 该炉膛下所有炉管组的 DS（列表） |
| `furnace.hearths.feed_pv` | 两个炉膛的进料（列表） |
| `rel(FeedHeader, 'supplies')` | 原料总管供给的所有炉 |
| `others(FeedHeader)` | 原料总管供给的、除当前炉以外的炉 |
| `self` | 判据或规则所绑定的步/循环块的运行实例 |
| `proposed.*` | 候选建议的参数（仅规则/风险经验中可用） |

**函数**
| 函数 | 含义 |
|---|---|
| `v(x)` | 当前值 |
| `slope(x, s)` / `std(x, s)` | 最近 s 秒斜率（每分钟） / 标准差 |
| `hold(cond, s)` | 条件已连续成立 ≥ s 秒 |
| `since(cond)` | 条件本次开始连续成立的时刻（用于确定边界时刻） |
| `vote(list, 'low'/'high')` | 三取二表决值 |
| `count_beyond(list, limit, 'le'/'ge')` | 越限测点数 |
| `both(expr)` | 对 A、B 炉膛各求一次，都为真 |
| `sum/min/max/all/any(list)` | 聚合 |
| `stage()` / `round_no()` / `stage_elapsed()` | 引用运行态 |
| `predict(actions, horizon_s)` | 调用预测器 |

同一引擎两种用法：**离线识别**（按时间回放历史数据逐秒求值，输出 StepInstance/Round）和**在线运行**（每秒求值，输出运行态变化、建议、事件）。

### 7.2 阶段边界与“轮”的定义（离线、在线统一口径）
**边界时刻**
- 任何“持续成立 N 秒”的判据，边界时刻取**条件本次开始成立的时刻**（`since(cond)`），不取满 N 秒的时刻。离线切分直接用该时刻；在线因为要等 N 秒才能确认，界面显示“已确认进入”，但记录的边界时刻同样回填为开始成立时刻。

**步 13 与循环块 A 的分界**
- 步 13 = 从第一组进料调节阀开启，到 8 组均有流量（各组 > 0.1 t/h）为止。
- 此后第一次主导动作，是循环块 A 第 1 轮的起点。

**动作符号**（由操作日志 + 本体回路类型映射，不写死位号）
| 日志 | 回路类型 | 符号 |
|---|---|---|
| 进料设定值增加 | feed | `FEED_UP`（减少为 `FEED_DOWN`） |
| QIC 输出增加 | heat | `FUEL_UP`（减少为 `FUEL_DOWN`） |
| 风门开度变化 | damper | `DAMPER` |
| DS 设定值变化 | ds | `DS_ADJ` |
| 二级喷枪切断阀打开 | secondary_burner | `SEC_OPEN` |
| 循环块 D 中 QIC 输出增加或 COT 设定提高 | heat | `COT_UP` |

**轮**
- 一轮 = 从“上一次稳态成立之后的**第一个主导动作**”开始，到“下一次稳态成立（取开始成立时刻）”为止。
- 主导动作按循环块定义：A/B/C 为 `FEED_UP` 或 `FUEL_UP`（谁先发生都算，兼容“先提量”和“先提燃料”两种策略）；D 为 `COT_UP`。
- 合并窗口：起点后 60 s 内的动作，以及稳态成立前的所有动作，都归入同一轮。
- 稳态成立后、下一个主导动作前的动作记为“轮间微调”，不开新的一轮。
- 在线与离线用同一定义；在线的轮额外关联到触发它的建议编号（若内操未按建议也照常开轮，记录偏差）。

**操作归属与回退**
- DS、风门、TDIC 等操作归入当时所在的步或循环块，不单独切段；只有本体中定义为“步”的动作（17 维持 DS、19 降 DS、18 投二级喷枪）形成独立的步。
- 回退：负荷低于当前循环块下限且持续 60 s，回到上一个循环块；记录回退事件。

### 7.3 SFC 定义（process/sfc.yaml，草稿）
```yaml
steady:
  expr: >-
    both(hold(abs(slope(h.cot_avg,60)) < 1.0 and std(h.cot_avg,120) < 2.0
         and abs(slope(h.feed_pv,60)) < 0.3 and abs(slope(h.fg_p_vote,60)) < 2.0, 90))
  source: 规程5.1.3.8.2（“平稳后”）；阈值【假设】
steps:
  - id: PREP
    name: 投料准备完成（步序1–12）
    done: v(furnace.mode) == '运行' and both(v(h.feed_valve) == 1)
  - id: "13"
    name: 开进料阀通料
    done: all(v(furnace.hearths.coils.coil_feed) > 0.1)
  - id: A
    type: loop
    name: 提量·跟燃料·调风门（步序13–15）
    leading: [FEED_UP, FUEL_UP]
    range: {load_min: 0, load_max: 70}
    exit: steady and load_pct >= 70
  - id: "17"
    name: 维持DS 2880
    done: all(abs(v(furnace.hearths.coils.coil_ds) - 2880) < 100) and hold(abs(slope(FeedHeader.pressure,60)) < 0.005, 60)
  - id: "18"
    name: 投用二级喷枪（外操）
    actor: field
    gate: v(furnace.mode) == '运行'
    done_manual: confirmed('EXT-01')
    done_inferred: both(v(h.sec_valve) == 1 and v(h.sec_p) > 40) and (slope(h.cot_avg,120) > 0.5 or next_leading_detected())
  - id: B
    type: loop
    name: 提量·跟燃料（目标90%）
    leading: [FEED_UP, FUEL_UP]
    range: {load_min: 70, load_max: 90}
    exit: steady and load_pct >= 90
  - id: "19"
    name: DS降至2000
    done: all(abs(v(furnace.hearths.coils.coil_ds) - 2000) < 100)
  - id: C
    type: loop
    name: 提量·跟燃料（目标100%）
    leading: [FEED_UP, FUEL_UP]
    range: {load_min: 90, load_max: 100}
    exit: steady and load_pct >= 99.5
  - id: D
    type: loop
    name: 调稀释比·升COT（步序20）
    leading: [COT_UP]
    exit: steady and both(v(h.cot_avg) >= cot_design - 2 and abs(h.ds_ratio - 0.3) < 0.03)
  - id: "21"
    name: 调偏差·控NOx
    done: max(v(furnace.hearths.coils.coil_cot)) - min(v(furnace.hearths.coils.coil_cot)) < 8 and v(furnace.nox) <= 30
params:
  cot_design: 835      # 【假设】
```
每个步/循环块的“相关回路与信号”不手写，由引擎从其判据、绑定规则、约束的 `uses`/`acts_on` 关系自动推出，用于日志相关性排序（8.3）和本体浏览（6.8）。

### 7.4 约束（process/constraints.yaml）
每条约束：`{id, interlock, input(信号角色), vote, op, limit, delay_s, consequence_expr, warn, source}`。示例：
```yaml
- id: LIMIT-02
  name: 原料压力低低
  input: h.feed_p
  vote: low
  op: le
  limit: 0.35          # MPa
  delay_s: 7
  consequence_expr: "'部分停车' if both(v(h.qic_mode) == 1) else '全炉停车'"
  warn: {yellow: 0.08, red: 0.03}     # 余量，MPa【假设】
  source: SIS画面“F-001部分停车联锁/全部停车联锁一”
- id: CROSS-01
  name: 其他炉原料压力余量（跨炉）
  for_each: others(FeedHeader)        # 由 supplies 关系推出 F-002
  input: k.feed_p
  vote: low
  op: le
  limit: 0.35
  warn: {yellow: 0.08, red: 0.03}
  source: 规程5.1.3.8.1“充压要缓慢……严重时触发其他炉原料压力低低联锁”
```
其余按 3.3 联锁表编写；另含规程限值：循环块 A/B/C 期间 COT 780～800 ℃、NOx ≤ 30 mg/Nm³、O2 1%～3%。
约束监视输出：表决值、余量、越限测点数、按 `slope` 外推的预计触发时间。
预警分级【假设】：原料压力余量 < 0.08 MPa 为黄、< 0.03 MPa 为红；底部燃料气压力余量 < 15 kPa 为黄；其余联锁余量 < 限值的 5% 为黄、< 2% 为红；已有 1 个测点越限直接为红。预测越界判定 = 预测轨迹进入红区或触及联锁值，或超出规程限值。

### 7.5 规则与经验的存储
**默认规则**（process/rules.yaml，人工编写，经验不足时使用）
```yaml
- id: RULE-A
  bind_to: A
  acts_on: [feed, heat, damper]
  skeleton: [FEED_UP, FUEL_UP, DAMPER]
  params: {feed_step: 2.0, fuel_ratio: 2.4, fuel_delay_s: 30, wait_min: 3}   # 【假设】
  damper_rule: "O2 < 2.0 → 风门 +3%；O2 > 3.0 → 风门 −3%"
  source: 规程5.1.3.8.2；访谈
- {id: RULE-B,  bind_to: B,    skeleton: [FEED_UP, FUEL_UP], params: {feed_step: 2.0, fuel_ratio: 2.4, fuel_delay_s: 30, wait_min: 3}}
- {id: RULE-C,  bind_to: C,    skeleton: [FEED_UP, FUEL_UP], params: {feed_step: 1.0, fuel_ratio: 2.4, fuel_delay_s: 30, wait_min: 3}}
- {id: RULE-D,  bind_to: D,    skeleton: [COT_UP, DS_ADJ],   params: {cot_step: 5, wait_min: 4}}
- {id: RULE-17, bind_to: "17", action: "各组DS维持2880 kg/h"}
- {id: RULE-18, bind_to: "18", action: "打开HIC-01084A/B；通知外操按点火顺序投用二级喷枪", hint: "随喷枪投用逐步减小QIC输出"}
- {id: RULE-19, bind_to: "19", action: "各组DS降至2000 kg/h"}
- {id: RULE-21, bind_to: "21", action: "调整TDIC缩小COT组间偏差；调注氨使NOx≤30"}
```
**操作经验**（离线提取并确认后写入）
```yaml
- id: EXP-A-001
  type: Experience
  bind_to: A
  acts_on: [feed, heat, damper]
  conditions: "hv_level == '正常' and 0 <= load_pct < 70"
  skeleton: [FEED_UP, FUEL_UP, DAMPER]
  params:
    feed_step:    {median: 1.8, p25: 1.5, p75: 2.2, unit: "t/h/炉膛"}
    fuel_ratio:   {median: 2.5, p25: 2.3, p75: 2.7, unit: "%/(t/h)"}
    fuel_delay_s: {median: 40,  p25: 25,  p75: 60}
    wait_min:     {median: 3.5, p25: 3.0, p75: 4.5}
  effect: {cot_drop_max: 9.0, settle_min: 3.2, rounds: 23, batches: 6}
  evidence: [{batch: B-2025-07, rounds: [2,3,4]}, {batch: B-2026-01, rounds: [1,2]}]
  text: "热值正常时，每轮每炉膛提量约 1.8 t/h（1.5～2.2），提量后约 40 s 内燃料跟进 2.5%/(t/h)，约 3.5 分钟回稳。"
  status: published      # draft / confirmed / published / rejected
  version: 3
  confirmed_by: 工艺工程师
```
**风险经验**
```yaml
- id: RISK-A-001
  type: RiskPattern
  bind_to: A
  trigger: "hv_level == '低' and proposed.feed_step > 2.5"
  message: "低热值时单轮提量超过 2.5 t/h，历史上出现过 COT 跌破 760 ℃ 并返工"
  evidence: [{batch: B-2025-11, rounds: [3]}]
  status: published
```
**在线匹配**
1. 取当前步/循环块上 `bind_to` 的、状态为 `published` 的经验，筛选 `conditions` 成立者；
2. 多条匹配时，取 `effect.batches` 多、`effect.cot_drop_max` 小的一条；
3. 无匹配时用默认规则；
4. 建议幅度取经验 `median`，同时显示 `p25～p75`；
5. 生成候选建议后，用 `proposed.*` 代入所有绑定的风险经验的 `trigger`，命中的显示在建议卡“历史提示”层。

---

## 8. 离线功能（backend/offline + 前端）

### 8.1 批次识别
- 起点：`feed_valve` 由 0 变 1 且模式 = 运行且 `feed_pv` 从 < 0.5 开始上升；终点：`load_pct ≥ 99.5` 且 `steady` 持续 5 分钟，或发生停车。
- 用 `engine` 回放切出 step / loop / round 三级 segment，边界与轮的口径严格按 7.2；每个 segment 记录 `instance_of` 与所用 `onto_version`。
- 结果写 `batch`、`segment`；统计：总用时、各步用时、轮数、COT 最大跌幅、最小约束余量。
- 支持人工调整 segment 边界（拖动），保存为 manual。

### 8.2 批次总览页
时间轴列表：每批次一条横带（按步着色、轮次分隔线），列：炉号、开始时间、总用时、轮数、结果、热值、标注进度。

### 8.3 批次详情页
- 左：多轴趋势（分组：进料、DS、COT、燃料、炉膛、约束余量），背景叠加 segment 色带；可框选。
- 右：日志＋报警列表，与游标联动。
- 选中 segment 或框选区间 → 日志区只显示 `[start − pre, end + post]`，`pre/post` 默认 10 分钟，可在页面上修改。
- 排序：与当前 segment 所对应步/循环块相关的回路和信号（由本体 `uses`/`acts_on` 关系自动推出，见 7.3）的日志置顶，其余折叠。
- 每条日志可打标签；segment 也可打“正常/过量/不足”。

### 8.4 跨批次对比页
选一个循环块（如 A），选多个批次 → 按轮次对齐（每轮起点对齐到 0），叠加 `feed_pv`、`qic_op`、`cot_avg`、`fg_p`；下方列出各批次每轮的动作序列（如 `提量→燃料→风门`）与参数。

### 8.5 经验提取（按“先比骨架、再看参数”）
输入：某循环块下、标签为 `direct`/`response` 的日志。
1. **骨架**：每轮动作按时间排序并归一为符号序列（`FEED_UP`、`FUEL_UP`、`DAMPER`），去重连续项。
2. **聚类**：骨架完全相同为一类；不同骨架形成不同策略。
3. **参数**：每类计算 `feed_step`、`fuel_ratio`、`fuel_delay`、`wait`（稳态后到下一轮）的中位数与 P25～P75；按 `hv_level`（低/正常/高）分层。
4. **效果**：每轮的 COT 最大跌幅、回稳时间、最小 `fg_p` 余量；同类中取效果前 50% 的轮次参数作为推荐值。
5. **异常**：`result != normal` 或 segment 标为“过量”的轮次不参与统计，生成风险经验（如“单轮提量 > X 且热值偏低时，底部燃料气压力余量不足”）。
6. **文本**：模板生成，例如
   “循环块 A（热值正常）：推荐做法‘提量→燃料跟进→风门微调’，每轮每炉膛提量 {median} t/h（常见 {p25}～{p75}），提量后 {delay} s 内 QIC 跟进 {ratio}%/(t/h)，约 {wait} 分钟回稳；依据 {n} 个批次 {m} 轮。另有 {k} 个批次采用‘先提燃料’做法。”
7. **确认与发布**：经验按 7.5 结构写入本体（`status=draft`）；经验库页可编辑参数与文本并确认/驳回（`confirmed`/`rejected`）；点击“回放验证并发布”执行 8.6，通过后生成新本体版本，经验变为 `published`，新开的在线会话即可使用。

### 8.6 回放验证（简化）
对全部批次用待发布版本重新识别，报告：自动边界与人工边界（或剧本真值）的平均偏差（秒）；若用待发布规则，建议的提量与历史实际提量的偏差分布；与上一版本的结果对比。达标（边界平均偏差 < 60 s）才允许发布。

---

## 9. 在线功能（backend/online + 前端）

### 9.1 场景（scenarios.yaml）
- `S1 正常`：`HV = 1.00`。
- `S2 低热值`：`HV = 0.90`。默认燃料跟进比例不足，每轮 COT 累积下降约 3 ℃，第 2～3 轮建议会被预测为 COT 跌破 780 ℃ → 用于演示越界标注。
- `S4 总管压力偏低`：`HEADER_P` 基准 0.45 MPa。较大的提量建议会被预测为原料压力余量不足（后果：全炉停车）→ 用于演示跨炉/联锁类越界。
- `S3 热值扰动`：投料中途 `HV` 阶跃 −5%。
启动导航时选择场景；模拟器从热备状态开始。

### 9.2 导航会话
1. **许可核对**（简化）：自动项（模式、切断阀、联锁无动作、旁路无）＋人工勾选项（阀体温度、排凝、根部阀、盲板、查漏），全部满足才能“进入主流程”。用户在模拟 DCS 面板切模式、开切断阀。
2. **SFC 推进**：会话锁定当前发布的本体版本；每秒执行其中的 SFC 判据；左侧 SFC 图高亮当前元素与轮次；边界与轮按 7.2 记录。
3. **循环块逻辑**：
   ```
   loop:
     wait until steady            # 未稳：显示“等待稳态（已稳定 xx/90 s）”，不出建议
     if exit: goto next step
     sug = build_suggestion()     # 9.3
     pred = predictor.run(state, sug.actions, 300 s)
     sug.violation = check(pred, constraints)
     show(sug, pred)
     wait until exec_detected     # 9.5；超时提示“已停留 xx 分钟”
     record deviation
   ```
4. 稳态前检测到操作：记录事件“未稳态操作”，重新计时。

### 9.3 建议生成（本体中的规则与已发布经验）
按 7.5 的“在线匹配”选出规则或经验，生成本轮建议：
- 动作按选中项的 `skeleton` 顺序展开，作用回路由 `acts_on` 在本体中解析为具体位号（A、B 炉膛各一行）；
- 提量不超过当前循环块的目标负荷；燃料跟进量 = `feed_step × fuel_ratio`；风门按 `damper_rule`；
- 记录 `generated_by`（规则或经验 id 及版本）、`checked_by`（检查过的约束）、`risk_hits`（命中的风险经验）。

**建议卡内容**：动作清单（目标值、调整量，A/B 各一行）、依据（三层分开：约束 / 规则或经验编号 / 历史风险提示；每层可点开，按 6.6 的依据链逐层展开）、预测曲线（COT、`fg_p`、原料压力，5 分钟）、预计回稳时间、越界提示（越界项、边界值、预计时刻，红色“该建议预测越界”）。越界时按类型给出备选建议并再预测一次：预测 COT 偏低 → 提高燃料跟进比例（按偏差折算，`ΔQIC = ΔCOT / (6 × HV)`）；预测原料压力或燃料气压力余量不足 → 提量幅度 ×0.5 并分两步执行。

### 9.4 预测器（backend/predictor）
与模拟器同结构的 FOPDT，但参数故意偏差（增益 ±10%，τ ±20%），输入当前状态与候选动作序列（含 `fuel_delay`），输出 300 s 轨迹；越界判定使用本体约束（7.4）中的联锁值与规程限值。

### 9.5 执行识别
- 内操：订阅模拟器的操作日志（模拟“实时操作日志”）；把日志映射到当前循环块的动作符号（`FEED_UP` 等），与建议对比，记录偏差（幅度差、顺序差、遗漏）。
- 外操（步 18）：导航页有“外操确认”按钮（这是确认，不是执行）；若未确认但满足 `done_inferred`，自动推进并标注“系统推断，未人工确认”。

### 9.6 约束面板
列出 3.3 各联锁：表决值、限值、余量条（绿/黄/红）、越限测点数、预计触发时间；原料压力 LL 一行显示当前后果（随 `QZY01081` 手/自动变化）；跨炉约束 CROSS-01 按本体 `supplies` 关系自动列出受影响的炉（Demo 中为 F-002）。

### 9.7 模拟 DCS 面板（独立页面，扮演 DCS）
可操作：全炉模式、进料切断阀、`FIC01000A/B` 设定值、`QIC01081A/B` 手/自动与输出、各组 DS 设定、风门、`HIC01084A/B`、注氨、TDIC 偏差调整；外操区：逐个点燃二级喷枪（模拟现场）。
另有“自动演示”开关：由模拟操作员按建议执行（可设偏差/延迟），用于无人值守演示。

---

## 10. 前端页面清单

| 页面 | 要素 |
|---|---|
| 首页 | 进入离线 / 在线；模拟器状态、倍速 |
| 离线-批次总览 | 时间轴横带、批次列表、筛选 |
| 离线-批次详情 | 趋势（segment 色带、框选）、日志/报警（窗口筛选、相关性排序、标注）、segment 边界调整 |
| 离线-跨批次对比 | 循环块选择、批次多选、按轮次叠加曲线、动作序列表 |
| 离线-经验库 | 提取按钮、经验列表（草稿/已确认/已发布/驳回）、详情（结构五部分、证据跳转）、编辑与确认、“回放验证并发布” |
| 本体浏览 | 对象与关系图、按类型筛选、步/循环块详情（判据、规则、经验、相关回路）、信号反查、版本差异（见 6.8） |
| 在线-导航 | 左 SFC（当前元素与轮次高亮）；中 建议卡 + 预测图；右 约束面板；下 关键趋势与事件流 |
| 在线-模拟 DCS | 9.7 所列操作控件；外操区 |
| 设置 | 场景选择、倍速、影响窗口默认值（稳态阈值等本体参数在本体浏览页修改并走发布） |

导航页**不得**出现任何“执行”按钮；只有“已阅”“不采纳（原因）”“外操确认”。

---

## 11. 演示剧本

**离线（约 5 分钟）**
1. 总览页：看到 12 个批次，1 个停车（红）、1 个异常（橙）。
2. 打开一个正常批次：趋势上看到 13～21 色带与循环轮次；点循环块 A 第 2 轮 → 日志区筛出前后 10 分钟日志，无关日志折叠。
3. 标注几条日志（已有预置标注可一键加载）。
4. 对比页：选循环块 A、5 个批次 → 看到两种骨架（先提量 / 先提燃料）与不同提量幅度。
5. 经验库：一键提取 → 生成“推荐做法 + 另一种做法 + 风险经验（来自停车批次）”；确认其中两条 → 回放验证并发布，生成新本体版本。
6. 本体浏览：点循环块 A，看到判据、默认规则、刚发布的经验与相关回路；点“原料总管”，看到它供给 F-001、F-002。

**在线（约 5 分钟，10× 倍速）**
1. 选场景 S2（低热值）启动导航 → 许可核对（在 DCS 面板切运行、开切断阀，勾选人工项）。
2. 进入 13 → 循环块 A：等待稳态 → 建议卡出现，依据显示“经验 EXP-xxx（已发布 vN）”；点开依据，逐层展开到证据批次与轮次。
3. 某轮建议预测 COT 跌破 780 ℃ → 红色标注 + “提高燃料跟进”备选；在 DCS 面板按备选执行 → 系统识别执行 → 等稳态 → 下一轮。（可另选 S4 场景演示原料压力类越界）
4. 故意在未稳态时提量 → 事件流出现“未稳态操作”。
5. 步 18：不点外操确认，直接在外操区点燃喷枪并继续提量 → 系统推断推进并标注。
6. 打开“自动演示”跑完 B、19、C、D、21；约束面板全程显示余量；最后进入投后，生成复盘摘要（用时、采纳率、偏差、最紧余量）。

---

## 12. 验收清单

- [ ] 一条命令生成 12 个历史批次（含日志与报警），离线页面可浏览。
- [ ] 批次识别结果与生成剧本中的真实步/轮次边界平均偏差 < 60 s。
- [ ] 区间筛选按可配置窗口生效；相关日志置顶。
- [ ] 跨批次对比能区分两种骨架；经验提取产出分层参数与文本，可确认并被在线使用。
- [ ] 在线导航能从热备跑到满负荷，SFC 高亮与轮次正确。
- [ ] 稳态前不出建议；稳态后出建议与 5 分钟预测。
- [ ] S2 场景至少出现一次 COT 类“预测越界”标注；S4 场景至少出现一次原料压力类“预测越界”标注。
- [ ] 内操操作被识别并与建议对比；外操未确认时能推断推进。
- [ ] 约束面板余量与后果（部分/全炉停车）正确随状态变化。
- [ ] 导航界面无执行按钮；所有操作只能在模拟 DCS 面板完成。
- [ ] 离线识别与在线导航使用同一 `engine` 与同一本体版本；代码中无写死的位号、阈值和规则。
- [ ] F-001 由模板实例化；日志相关性排序和跨炉约束由本体关系推出，无手写清单。
- [ ] 一条建议可追溯到规则/经验、证据批次与来源；约束可追溯到联锁与来源。
- [ ] 经验经 草稿 → 确认 → 回放验证 → 发布 后才在线可用；在线会话锁定版本。
- [ ] 循环轮次切分对“先提量”和“先提燃料”两种策略都正确（对照剧本真值）。

---

## 13. 后续替换点（Demo 中预留接口）

| Demo 实现 | 后续替换为 |
|---|---|
| 模拟器生成的 Parquet/SQLite | DCS 历史文件适配器（二进制解析插件） |
| 模拟器实时数据与操作日志 | XBase REST 适配器（配置地址） |
| 轻量本体（YAML + 内存对象图 + SQLite）与自研表达式引擎 | 本体平台（对象、关系、可执行表达式、版本）；对象类型与关系可先在轻量本体中逐步叠加 |
| FOPDT 预测器 | 离线训练的时序模型推理服务 |
| 模板生成经验文本 | 大模型组织文本（数值仍来自统计） |
| 全部【假设】参数 | 现场数据统计值与工艺确认值 |

---

## 14. 建议的开发顺序

1. 模拟器 + 联锁 + 报警（命令行跑一次投料并画图检查曲线合理）。
2. 模拟操作员 + 历史批次生成 + 存储（剧本输出每批次的真实步/轮边界，作为识别真值）。
3. 轻量本体：类型、模板实例化、关系、版本；本体浏览页（只读）。
4. 表达式引擎（含导航与 `since`）+ SFC + 7.2 口径的离线批次识别（对照真值验证）。
5. 离线页面：总览、详情（筛选与标注）、对比。
6. 经验提取、经验库、回放验证与发布。
7. 在线：导航会话、约束监视、建议生成与依据链、预测器、执行识别、WebSocket 推送。
8. 在线页面：导航页、模拟 DCS 面板、自动演示。
9. 按第 11 节剧本走查，按第 12 节验收。
