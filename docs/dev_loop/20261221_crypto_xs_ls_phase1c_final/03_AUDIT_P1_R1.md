# 架构师阶段验收审计单（03_AUDIT_P1_R1）

- **任务编号**：`20261221_crypto_xs_ls_phase1c_final`
- **验收阶段**：Stage 1（核心引擎与模块 1–4）
- **审核人**：Neon High（架构师）
- **实测环境**：主工作区真实虚拟环境 `c:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`（Python `3.12.15`, pytest `9.2.0`）
- **验收结论**：**有条件放行进入 Stage 2（`P0 = 0`，`P1 = 2` 项小口径补全，合并至 Stage 2 一次性闭环，免额外单轮返工）**

---

## 1. 三不信核验实录

1. **真实 venv 单测复跑**：`pytest backtest/test_crypto_xs_ls_phase1c.py -v` → **`27 passed in 17.88s`**（退出码 `0`）。
2. **基线对齐与物理截断**：Phase 1B `INDEP` 逐批次逐日 `nav/weights/target/turnover/paid/intraday` 与 `P=1` `NET_FIXED` 对齐误差严格 `0.0`；`2022-06-30` 与 `2024-06-30` 68 份原始 CSV 物理截断重叠因果前缀误差严格 `0.0`。
3. **关键逻辑逐行复核**：
   - `04:00` 首秒 2,308 笔真实资金费率精确归属旧仓、6 个 UTC 错峰左闭右开日线、`NET_FIXED / NET_DRIFT` 槽位与零量柱处理、连续账户年度切换换仓计费、权益金额年度归因（最大绝对残差 `2.21e-14 < 1e-9`）、确定性逐柱冲击与 1,000 次蒙特卡洛逐路径重演均严格满足 `01_SPEC.md`。
4. **变更白名单**：仅新增 `backtest/run_crypto_xs_ls_phase1c.py`、`backtest/test_crypto_xs_ls_phase1c.py`、`docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/02_HANDOFF.md`，生产代码与既有回测文件 0 改动。

---

## 2. Stage 2 必须顺带补齐的 2 项遗留与 1 项口径冻结

| 编号 | 级别 | 位置 | 要求（须在 Stage 2 一并闭环） |
| :--- | :---: | :--- | :--- |
| **`P1-S1-1`** | `P1` | `plateau(m, c)`（`run_crypto_xs_ls_phase1c.py:480-491`） | 补齐 SPEC §3.2 要求的 **`15.0 bps`** 邻点统计（`NET_FIXED` 全邻点及 `C_3D_K3` 的 `INDEP` 诊断均同时输出 `7.5` 与 `15.0` 两档指标，门禁 #2 仍严格按 `7.5 bps` 判定）。 |
| **`P1-S1-2`** | `P1` | `research()`（`run_crypto_xs_ls_phase1c.py:766-771`） | 补齐 `C_3D_K3_INDEP` 与 `C_3D_K3_NET_DRIFT` 在全部 5 档 `COSTS`（`7.5 / 15 / 25 / TIER_1X / TIER_2X`）下的指标，并补齐 SPEC §3.4 要求的 `C_3D_K3_INDEP` 盈亏平衡扫描（`SCAN` 曲线与 `Sharpe=1.0 / 0.8 / CAGR=0%` 临界值）。 |
| **口径冻结** | `说明` | 门禁 #3 ②（Walk-Forward OOS） | 为杜绝事后挑口径，门禁 #3 ② 明确要求 `main_15.0`（8 组主网格按 `15.0 bps` 训练集夏普择优）在**同口径 `15.0 bps` 测试费率**下 `2023-01-01 ~ 2026-12-07` 纯 OOS 净夏普 `>= 0.80`；同时在 JSON 与中文报告中并列如实披露 `7.5 bps` 与 `TIER_1X` 测试结果。 |

---

## 3. Stage 2 明确交付指令（传给 Codex `-Stage 2 -Resume`）

1. 先修完上述 `P1-S1-1` 与 `P1-S1-2`，并按上述口径冻结门禁 #3 ②。
2. 完成 SPEC §3.5（模块 5：双池 `Q4_NEW34 / PIT_TOP30_27Y` × 双基线 `BASE / A1_US_150` 归档校验 + `2021-01-01` 独立起跑 + 统一日历 `2021-01-04 ~ 2026-12-02` + 三腿硬熔断锁存与再平衡标量参考实现 + NumPy 向量化 5,000 次耦合块抽样，复用 `run_dir3_cta_cert.block_indices`）与 SPEC §4（模块 6：7 条预注册硬门禁机械判定、唯一胜者与 `Go / Conditional-Go / No-Go` 机械裁决，禁止对照项与邻点晋级）。
3. 将 `run_crypto_xs_ls_phase1c.py` 入口升级为写入结构化 JSON `backtest/results_crypto_xs_ls_phase1c.json`（含 `schema_version`、数据边界、随机种子、唯一执行口径、全部门禁未舍入原值与失败原因、以及所有模块结果，禁止 `NaN/Inf`）。
4. 扩展 `backtest/test_crypto_xs_ls_phase1c.py`，新增：三腿标量-向量化 `< 1e-10` 逐路径对齐（含触发锁存与再平衡）、美股/加密基线归档校验、JSON `schema_version` 与全有限数值检查、7 门禁边界与唯一胜者/平手/`Conditional-Go`/`No-Go` 分界及禁止对照项晋级测试。
5. 全量运行 `run_crypto_xs_ls_phase1c.py` 与 `pytest`，基于实跑 JSON 数据撰写全中文终审报告 `docs/crypto_xs_ls_phase1c_final_cert_20261221.md`（诚实客观呈现全部结果，特别是暴雷/轧空冲击、2025–2026 归因、`EQ/CARRY` 对照发现、以及最终裁决），并更新 `02_HANDOFF.md`。
