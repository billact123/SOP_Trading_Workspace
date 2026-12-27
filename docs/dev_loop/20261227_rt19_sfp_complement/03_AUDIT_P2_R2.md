# Stage 2 第 2 轮审计单（03_AUDIT_P2_R2）— 12/12 币 5m 离线冻结与 `--verify` 全通关，放行进入 R3 全量认证

- **任务编号**：`20261227_rt19_sfp_complement`
- **实测确认**：
  - `pytest backtest/test_rt19_sfp_complement.py -v`：**`103 passed in 13.90s`**；
  - 宿主机 `fetch_crypto_sfp_5m_windows.py` 与纯离线 `fetch_crypto_sfp_5m_windows.py --verify` 均退出码 `0`：
    - **`完成 6661 窗，319704 根，对账异常 8 窗，短柱隔离 6 窗，半截窗隔离 2 窗`**（`CORE6` 0 短柱 / 0 半截 / 3 对账异常；`OOS6` 6 短柱 / 2 半截 / 5 对账异常；正式 `manifest.json` 已生成）。

## Stage 2 R3（本阶段收官轮）交付要求
现在全部 12 币离线 `5m` 数据已完整冻结并验证通过，请在本轮离线交付：
1. 补齐 6 截点物理截断单测（含 `OOS6 2019-12-31 23:59 UTC`、加密 3 截点与美股 2 截点）及 `run_rt19_sfp_complement_cert.py --verify` 防篡改单测；
2. 交付 `backtest/run_rt19_sfp_complement_cert.py` 与 `backtest/results_rt19_sfp_complement_cert.json`（`schema_version: "rt19_sfp_complement_v1"`）：完整运行双基线精确复现（误差 `0.0`）、18 点主高原网格 + 10 点单变量消融（双基线 56 实例）、真实 `rel_trap_vol` 分布与门槛覆盖率、2021 单年拆分、原生挤槽与机会成本、方向 2 只读归因（加密 4H + 美股 1D，置换检验 `seed=20261227`）、5,000 次卡尔玛耦合抽样、以及全量原始数据重放 `--verify`（含**独立不复用基线重跑未受影响美股单腿**校验误差 `== 0.0`）；
3. 跑通 `fetch_crypto_sfp_5m_windows.py --verify`、`run_rt19_sfp_complement_cert.py --verify` 与全套五文件 pytest，更新 `02_HANDOFF.md`。
