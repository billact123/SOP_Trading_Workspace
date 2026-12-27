# Stage 2 第 1 轮审计单（03_AUDIT_P2_R1）— 落实 SPEC v2.4 上限并续拉最后 3 币，定向进入 R2

- **R1 已确认通过项**：`rt19_sfp_engine.py` 与 `99/99` 专项单测全绿；宿主机已完成 **9/12 币种**（全部 `CORE6` 6 币 4,675 窗仅 3 异常、0 半截 + `OOS6` BTC/ETH/BNB 1,040 窗 0 异常、2 半截）并落盘 `manifest.partial.json`。
- **R2 唯一靶向要求**（请阅读 `01_SPEC.md` 第 1.2 节 `v2.4 修订`）：
  1. 在 `backtest/fetch_crypto_sfp_5m_windows.py` 将 `reconcile_anomalies` 数量硬上限更新为：`CORE6` 单币 `<= 0.5%`、`OOS6` 单币 `<= 3.0%`、全池 `<= 30` 窗（保持已有 9 币断点无缝复用）；
  2. 更新 `backtest/test_rt19_sfp_complement.py` 中对应的异常上限边界单测并跑通 `test_rt19_sfp_complement.py`；
  3. 本轮**暂不运行**依赖完整 12 币数据的全量认证脚本（留给 R3），更新 `02_HANDOFF.md` 后立即由宿主机完成最后 3 币（`OOS6` LINK/ADA/XRP）续拉与正式 `--verify`。
