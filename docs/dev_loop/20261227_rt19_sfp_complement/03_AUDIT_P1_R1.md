# Stage 1 第 1 轮审计单（03_AUDIT_P1_R1）— 补充 v2.1 历史维护短柱条款，定向打回 R2

- **验收状态**：**定向返工（R2 仅落实 `01_SPEC.md` v2.1 短柱隔离条款）**
- **R1 已确认通过项**：`backtest/rt19_sfp_detector.py`、`backtest/fetch_crypto_sfp_5m_windows.py` 与 `46/46` 专项单测（零触碰红线）均实现高质量落地，且预检精准拦截了 OOS6 的 6 根币安历史停机维护短柱。
- **R2 唯一靶向要求**（请阅读更新后的 `01_SPEC.md` 第 1.2 节 `v2.1 补充裁决`）：
  1. 在 `fetch_crypto_sfp_5m_windows.py` 中对 `open_time % 14_400_000 == 0` 且 `0 < (close_time - open_time + 1) < 14_400_000` 的候选 4H 柱归入 `short_bar_quarantined`（跳过 5m HTTP 拉取，写入 `manifest.json` 明细）；
  2. 实施短柱独立硬上限：`CORE6 == 0`，`OOS6` 单币 `<= 1.0%` 且 `<= 3` 窗、全池 `<= 10` 窗；非法时间戳仍零容忍阻断；常规 6,661 完整柱维持严格 48 根 / `300_000 ms` 零容忍阻断；
  3. `--verify` 独立重建常规 6,661 窗与 `short_bar_quarantined` 集合，拒绝伪造/漏记短柱；
  4. 补充对应单测（`CORE6` 出现短柱阻断、`OOS6` 超上限阻断、`--verify` 拒绝伪造/漏记短柱）并跑通 `test_rt19_sfp_complement.py`，更新 `02_HANDOFF.md`。完成后由宿主机执行真实 `5m` 拉取与 `--verify`。
