# Neon 洁净室审计单（03_AUDIT_R2）

- **任务编号**：`20261216_crypto_xs_ls_research`
- **审计轮次**：`R2`（增量复审）
- **审计对象**：`feat/crypto-xs-ls-research` R2 交付（Codex `Session ID: 01a27f45-9fde-7a11-971e-05e74a2daf79`）
- **审计裁决**：**通过放行签发（`P0=0, P1=0, P2=0, P3=0`）**

---

## 一、 R1 打回项逐项复核

| 编号 | 复核对象 | 复核结论 | 实测依据 |
| :--- | :--- | :---: | :--- |
| `P1-1` | `backtest/run_crypto_xs_ls_research.py:98-100, 148-155` & `test_crypto_xs_ls_research.py:64-96` | **通过** | 已改用无量纲百分比真实波幅 `atrp = atr / prev.where(prev > 0)` 并过滤 `np.isfinite(atrp) & (atrp > 0)`，按 `1/atrp` 分侧归一；新增 `test_inverse_weights_ohlc_scale_invariance` 验证某币 `OHLC × 10,000` 后权重最大误差 `5.55e-17 < 1e-12`，`test_inverse_requires_positive_prev_and_atrp` 验证非正前收盘价与零波幅严格剔除。 |
| `P2-1` | `backtest/run_crypto_xs_ls_research.py:218-219` & `test_crypto_xs_ls_research.py:133-147` | **通过** | 调仓扣费写回前立即执行 `new[net <= 0] = 0` 与 `np.maximum(net, 0)`，消除高级索引副本残留仓位；新增 `test_rebalance_fee_exhaustion_is_immediate[1.0/1.1]` 验证费用等于或超出权益时即时归零清仓。 |

---

## 二、 洁净室独立全量验证

1. **独立单测复跑**：`bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_research.py -v` → **`17 passed in 2.86s`**（0 失败）。
2. **结构化结果核验**：读取 `backtest/results_crypto_xs_ls_phase1.json`，确认：
   - `2022-06-30`（546 天）与 `2024-06-30`（1,277 天）物理截断 `nav / weights / target` 最大绝对误差均为 `0.0`；
   - 两组合格配置：`MOM_VOLADJ_14D_K3_INV_1D_1x`（主段年化 `39.26%` / 最大回撤 `24.84%` / 夏普 `1.35` / 卡尔玛 `1.58`）与 `MOM_VOLADJ_14D_K3_INV_3D_1x`；
   - 四项硬门禁（`standalone` / `oos` / `correlation` / `joint`）全部为 `True`，`verdict = "Go"`。
3. **禁改红线**：`bot/`、`pine/`、`backups/`、`.agents/`、`GEMINI.md` 及全部既有 `backtest/run_*.py` 均 `0` 改动。
