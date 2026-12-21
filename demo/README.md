# 裂解炉投料导航 Demo

设计文档：[`docs/投料导航Demo开发说明_v0.2.md`](../docs/投料导航Demo开发说明_v0.2.md)。按说明书 §14 的顺序分步实现。

## 进度

| 步骤 | 内容 | 状态 |
|---|---|---|
| 1 | 模拟器 + 联锁 + 报警；命令行跑一次投料并画图 | ✅ |
| 2 | 模拟操作员（风格/剧本）+ 12 个历史批次 + 存储（SQLite/Parquet）+ 真值 | 部分（操作员已可用，剧本与存储待做） |
| 3 | 轻量本体（类型、模板实例化、关系、版本）+ 本体浏览 | 待做 |
| 4 | 表达式引擎 + SFC + 离线批次识别（对照真值） | 待做 |
| 5–6 | 离线页面、经验提取与发布 | 待做 |
| 7–8 | 在线导航、预测、约束面板、模拟 DCS | 待做 |

## 运行（步骤 1）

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
├─ backend/tools/run_once.py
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
- **热备注氨**：热备时 NOx 正好在 30 附近，模拟器默认热备已注氨（NOx≈25），操作员在轮间按需加注氨。
