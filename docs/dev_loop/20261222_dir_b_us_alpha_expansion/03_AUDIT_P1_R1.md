# 阶段审计单（P1 通过 → P2 一次性收口交付全部剩余规格）

- **P1 宿主机验收结论**：🟢 **通过**（`36/36 passed`，`--verify` 退出码 0，三池双基线、八组联合账户及加密腿最大绝对误差严格 `0.0`）。
- **Stage 2 交付指令（一次性收口，不再拆 P3）**：请在 Stage 2 内一次性完成 `01_SPEC.md` 全部剩余交付物：
  1. 实现 `B1A_US_PB_TRAIL`、`B1B_US_PB_SWING`、`B2_US_EP_GAP`、`B3_US_PIT_QMOM` 全部 4 个中心 + 32 个非中心邻点（含 `B1A` 括号、`B1B` 止损优先、`B3` 严格 `< rebal_date` 缓冲选池与 `Q4` 零差异断言）；
  2. 实现 7 条未舍入双轨机械红线、高摩擦、前 5% 引擎 A 赢家保护与跨引擎归因、5,000 次耦合块抽样（`seed=20261213`）及完整原始数据重算 `--verify`；
  3. 补齐 `01_SPEC.md` 第 5 节全部对抗单测，生成完整 `backtest/results_dir_b_us_alpha_expansion.json` 与全中文终审报告 `docs/dir_b_us_alpha_expansion_cert_20261222.md`，更新 `02_HANDOFF.md`。
