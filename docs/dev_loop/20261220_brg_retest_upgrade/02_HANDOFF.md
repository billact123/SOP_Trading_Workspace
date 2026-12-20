# 交接单（02_HANDOFF）：BRG Phase 1 全量只读洁净室认证

- **任务编号**：`20261220_brg_retest_upgrade`
- **完工日期**：`2026-12-20`
- **执行范围**：Phase 1 纯只读洁净室研究认证（**零修改生产代码**）
- **终审结论**：**8 大独立 BRG 模块无一通过 7 条预注册红线（`4` 个 `No-Go`、`4` 个 `证据不足`），暂不进入 Phase 2 生产开发；独立对照的 `A1_US_150` 保持唯一强 `Go` 地位。**

---

## 1. 新增与修订文件清单

| 文件路径 | 操作类型 | 说明 |
| :--- | :--- | :--- |
| [01_SPEC.md](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/dev_loop/20261220_brg_retest_upgrade/01_SPEC.md) | 修订 | 按用户拍板纳入 `S1`（美股/加密顺势回踩 `+0.5R` 加仓）、修复 `S2` 扫损后 `WAIT_RECLAIM` 自杀矛盾并冻结 `S2A`/`S2B` 并排对照与 `MISS`（含加密周末错失 `MISSED_WKND`） |
| [run_brg_phase1_cert.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/backtest/run_brg_phase1_cert.py) | 新增 | 复用 `cleanroom_core.py`，实现 8 大模块、组合与 `A1_US_150` 交互、9 组参数高原网格、高摩擦、四大危机复盘、NumPy 向量化 5,000 次配对耦合块抽样及 7 条红线判定 |
| [test_brg_phase1_cert.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/backtest/test_brg_phase1_cert.py) | 新增 | 覆盖基线与 `A1_US_150` 零误差复现、合成 K 线全分支状态机（`S1` / `S2A` vs `S2B` / `MISS` / 加密空头镜像与 `V6` 隔离）、双截点物理截断零前瞻误差 `== 0.0` |
| [results_brg_phase1_cert.json](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/backtest/results_brg_phase1_cert.json) | 新增 | 全量机器可读实证数据 |
| [brg_phase1_research_cert_20261220.md](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/brg_phase1_research_cert_20261220.md) | 新增 | 全中文终审认证报告 |

---

## 2. 实测命令与真实输出

1. **单测验证**：
   - 命令：`bot\.venv\Scripts\python.exe -m pytest backtest/test_brg_phase1_cert.py -v`
   - 输出：`6 passed in 25.32s`（含基线 1:1 误差 `0.0`、`A1_US_150` 误差 `0.0`、合成 K 线全分支及美股/加密双截点 `2A`/`2B` 物理截断误差 `0.0`）。
2. **全量认证**：
   - 命令：`bot\.venv\Scripts\python.exe -u backtest/run_brg_phase1_cert.py`
   - 输出：退出码 `0`，耗时 `120.3s`，核心汇总：
     - `US_S1`: 样本 `28`, 通过 `1/7`, `Q4联合 31.18%(-0.82)/17.89%(-0.13)`, `PIT联合 32.45%(-0.86)/17.76%(+0.01)`, 裁决 **`No-Go`**
     - `US_S2A`: 样本 `14`, 通过 `3/7`, `Q4联合 31.09%(-0.91)/19.55%(+1.53)`, `PIT联合 34.85%(+1.54)/17.26%(-0.49)`, 裁决 **`证据不足`**
     - `US_S2B`: 样本 `4`, 通过 `2/7`, `Q4联合 31.90%(-0.10)/18.02%(+0.00)`, `PIT联合 33.20%(-0.11)/18.31%(+0.56)`, 裁决 **`证据不足`**
     - `US_MISS`: 样本 `4`, 通过 `1/7`, `Q4联合 31.92%(-0.08)/18.02%(+0.00)`, `PIT联合 33.38%(+0.07)/17.75%(+0.00)`, 裁决 **`证据不足`**
     - `CR_S1`: 样本 `83`, 通过 `0/7`, `Q4联合 31.21%(-0.79)/20.22%(+2.20)`, `PIT联合 33.10%(-0.21)/18.64%(+0.89)`, 裁决 **`No-Go`**
     - `CR_S2A`: 样本 `37`, 通过 `0/7`, `Q4联合 30.74%(-1.26)/19.44%(+1.42)`, `PIT联合 33.53%(+0.22)/17.38%(-0.37)`, 裁决 **`No-Go`**
     - `CR_S2B`: 样本 `20`, 通过 `0/7`, `Q4联合 31.86%(-0.14)/18.12%(+0.10)`, `PIT联合 34.65%(+1.34)/17.14%(-0.61)`, 裁决 **`No-Go`**
     - `CR_MISS`: 样本 `9`, 通过 `3/7`, `Q4联合 32.25%(+0.25)/18.10%(+0.08)`, `PIT联合 34.86%(+1.55)/17.13%(-0.62)`, 裁决 **`证据不足`**

---

## 3. 遗留假设与后续说明

1. `PIT_TOP30_27Y` 在关闭 `H1` 降档（`dd_throttle=False`, 起点 `2000-01-01`）的 2000–2002 熊市会触 `35%` 锁存熔断，导致其 2003–2026 美股腿净值恒平，故 `bootstrap_5000` 中 `PIT_59` 的 `US_*` 配对胜率显示 `0.0%`（平局）；该现象不影响开启 `H1` 降档的历史联合评估及 `Q4_5.9Y` 5,000 次耦合块抽样。
2. `A1_US_150` 保持唯一强 `Go`，未与 `BRG` 混包，待用户确认是否正式立项进入 Phase 2 生产开发。
