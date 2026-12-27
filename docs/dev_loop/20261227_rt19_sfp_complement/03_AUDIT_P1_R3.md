# Stage 1 阶段验收审计单（03_AUDIT_P1_R3）— 通过并放行进入 Stage 2（附 Stage 2A 指示）

- **任务编号**：`20261227_rt19_sfp_complement`
- **验收结论**：**通过（PASS，`P0 = 0, P1 = 0`）**，放行进入 Stage 2
- **Stage 1 R3 实测确认**：
  - `pytest backtest/test_rt19_sfp_complement.py -v`：**`65 passed in 9.40s`**，零触碰红线；
  - 宿主机真实拉取已完成 **全部 6 个 `CORE6` 币种（`4,675` 窗 / `224,400` 根 5m 柱，0 缺失 5m 柱）** 并落盘 `manifest.partial.json` 支持秒级断点复用；
  - 在 `OOS6_BTCUSDT 1542182400000`（`2018-11-14 08:00 UTC` 币安历史停机恢复柱）发现仅 36 根 5m 柱，架构师已于 `01_SPEC.md` 第 1.2 节补充冻结 **v2.3 `OOS6` 专属 `partial_5m_quarantined` 隔离条款**。

## Stage 2A（Stage 2 第 1 轮）精准任务边界
请在本轮（Stage 2 R1）依次完成以下两项离线工作（**先不运行依赖 `OOS6` 完整 5m 数据的全量认证脚本**，待本轮完成后由宿主机秒级复用 `CORE6` 断点并续拉 6 个 `OOS6` 币种完成冻结，再于 Stage 2 R2 生成全量认证 JSON 与 6 截点校验）：
1. **落实 `01_SPEC.md` v2.3**：在 `backtest/fetch_crypto_sfp_5m_windows.py` 补入仅限 `OOS6` 的 `partial_5m_quarantined` 隔离逻辑、合并硬上限（`short_bar + partial_5m <= 2.5%` 单币且 `<= 30` 全池，`CORE6 == 0`）、纯离线 `--verify` 核验与对应单测（保留现有 `CORE6` 6 币断点复用兼容）；
2. **交付 `backtest/rt19_sfp_engine.py` 与核心单测**：完成独立 SFP 加密低 ADX 回放适配层、`SfpParams` 18 点主网格 + 10 点单变量消融、`judge_sfp()`（`11/17` 拒、`12/17` 过、防混入消融）、方向 2 只读归因（美股 `eng="A"` / 加密 `eng="DC"`、`M=12`、置换检验 `seed=20261227`）及核心单测（双检 ADX/周末、原生优先、独立冷却、开盘跳空 SL/TP、缺次根拒单、异常/短柱/半截柱跳过计数等），跑通 `test_rt19_sfp_complement.py` 并更新 `02_HANDOFF.md`。
