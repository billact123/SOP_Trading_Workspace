# Stage 2A 分阶段验收审计单（03_AUDIT_P2_R1）

- **任务编号**：`20261228_vwap_complement_study`
- **审计阶段**：Stage 2A（回放引擎核心 + 隔离护栏 + 2A 单测）· 第 1 轮
- **审计角色**：架构师（Neon High）
- **验收结论**：**放行（`P0 = 0, P1 = 0, P2 = 1`；`P2-01` 纳入 Stage 2B 首项顺手闭合）**

## 1. 核验范围与实测证据
- **文件边界**：仅新增 `backtest/vwap_complement_engine.py`（617 行）、扩充 `backtest/test_vwap_complement.py` 与更新 `02_HANDOFF.md`；零修改任何既有冻结文件，主仓 `main @ 1de7852` / `bot/` / `pine/` 零改动。
- **架构师独立复跑**：
  - `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v` → **`76 passed in 24.81s`**（退出码 `0`）；
  - 全部 12 组真实行情双基线（`Q4_NEW34/CRASHED_50/LEGACY_27Y/PIT_TOP30_27Y/CORE6/OOS6 × BASE_A1/BASE`）逐日误差 `== 0.0`；全部 8 个正式中心在真实行情实跑均有互补成交。

## 2. 逐项源码审计核对
| 核对维度 | 审计结论 | 源码位置 |
| :--- | :--- | :--- |
| 独立参数模型与 8 中心注册表 | 通过：`VwapParams` / `VwapCombo` / `VWAP_CENTERS` 完整且独立于旧注册表 | `vwap_complement_engine.py:24-75` |
| 4 项工程护栏（预热/离散度、信号+开盘空间、SL→TP→TIME_STOP、场景隔离） | 通过：`gap_past_vwap_tp` 双检、固定信号 VWAP 止盈、保守 SL 优先、美股 `eng="A"` + 排除 `QQQ/etf_inv/etf_pos` + 3 日实成交冷却、加密双检 ADX/周末 + 单槽 + 4 根冷却 | `vwap_complement_engine.py:92-455` |
| 加密真实资金费 `(entry_ms, exit_ms]` 与非标准短柱排期 | 通过：排期用 `open_ms + H4`、归因用真实 `close_ms`、跳空按 `open_ms` 截止、缺柱估值按当柱实际 `bar_end` | `vwap_complement_engine.py:485-535` |
| 未受影响侧独立重跑与防对象复用 | 通过：`check_unaffected` 强制校验 5 项对象 `is not` + 逐日 `0.0` 误差，单测注入 `1e-9` 拦截 | `vwap_complement_engine.py:591-617` |

## 3. 分级缺陷列表
- **P0 / P1**：无。
- **P2-01（纳入 Stage 2B 首项顺手修复）**：`us_run_vwap`（`vwap_complement_engine.py:259`）写为 `if reproduce and (frac <= 0 or latched) and core > 0: sell_core(core)`。建议与 `chan_complement_engine.py:319` 保持完全一致的无条件 `if (frac <= 0 or latched) and core > 0: sell_core(core)`，确保在深熊切换日（`frac == 0`）或熔断日 `dd_throttle` 始终基于清仓后真实权益计算，从而保证零成交试验曲线与 `BASE_A1` 逐位一致；正常半配减仓（`frac = 0.5`）仍位于原生撮合之后、互补买单之前。

## 4. 放行决定
Stage 2A 核心回放引擎与隔离护栏均已高质量闭环并通过 76/76 实测，**正式放行，进入 Stage 2B（240 网格 / 44 消融 / 六门禁 / `US_CR_COMBO` / 6 截点物理截断）**，并在 Stage 2B 顺手闭合 `P2-01`。
