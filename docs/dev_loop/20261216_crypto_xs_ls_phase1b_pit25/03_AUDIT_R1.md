# Neon 洁净室审计单（03_AUDIT_R1）

- **任务编号**：`20261216_crypto_xs_ls_phase1b_pit25`
- **审计轮次**：`R1`
- **审计对象**：`feat/crypto-xs-ls-phase1b-pit25` R1 交付（Codex `Session ID: 01a27f63-6af1-7080-9b9e-eab0b12c9d2b`）
- **审计裁决**：**一次通过放行签发（`P0=0, P1=0, P2=0, P3=1`）**

---

## 一、 洁净室独立核验项

1. **禁改红线**：`git status --short` 确认 `bot/`、`pine/`、`backups/`、`.agents/`、`GEMINI.md`、Phase 1A 产物及全部既有 `backtest/run_*.py` 均 `0` 改动。
2. **独立单测复跑**：`bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_phase1b.py -v` 实测 **`15 passed in 6.27s`**（覆盖 68 个原始 CSV 字节级物理截断、1H/2H/4H/8H 不规则资金费率分桶、`OHLC × 10,000` 逆波幅量纲不变性、缓冲带逻辑、TON 零量柱事后结清、4H 柱内同步极值审计、向量化耦合抽样器与原引擎 1:1 对齐等）。
3. **因果与结构化结果核验**：
   - `2022-06-30`（546 天，68 份 CSV）与 `2024-06-30`（1,277 天，68 份 CSV）物理截断 `nav / weights / target` 最大绝对误差严格为 `0.0`；
   - 135 组全矩阵均使用 100% 真实币安资金费率（无合成费率），`daily` 与 `slow` 两组均严格通过五项硬门禁，`verdict = "Go"`。

---

## 二、 非阻断观察（P3）

| 编号 | 级别 | 说明与后续建议 |
| :--- | :---: | :--- |
| `P3-1` | `P3` | 对照表中 `PIT_TOP15 + MOM14_CARRY` 在 `1×` 下跑出夏普 `2.00`（回撤 `24.96%`），未来若扩展因子研究可补测其 `0.75×` 与 `3D` 组合；另进入实盘前仍需评估 34 币名单之外已彻底下架合约的极端尾部风险与真实盘口冲击。 |
