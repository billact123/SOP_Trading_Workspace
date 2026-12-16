# Neon 洁净室审计单（03_AUDIT_R1）

- **任务编号**：`20261216_crypto_xs_ls_research`
- **审计轮次**：`R1`
- **审计对象**：`feat/crypto-xs-ls-research` R1 交付（Codex `Session ID: 01a27f45-9fde-7a11-971e-05e74a2daf79`）
- **审计裁决**：**打回返工（`P0=0, P1=1, P2=1, P3=0`）**

---

## 一、 洁净室核验通过项

1. **禁改红线**：`git diff --name-only main..HEAD` 与 `git status --short` 确认 `bot/`、`pine/`、`backups/`、`.agents/`、`GEMINI.md` 及全部既有 `backtest/run_*.py` 均 `0` 改动。
2. **独立单测复跑**：`bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_research.py -v` 实测 `13 passed in 2.80s`。
3. **因果与基准对齐**：`2022-06-30` 与 `2024-06-30` 物理截断误差严格为 `0.0`；`00:00 UTC` 先结算旧仓资金费率再调仓；多空严格互斥；`a96ebae` 双池基准与 5,000 次耦合块抽样对齐严谨。

---

## 二、 必须修复缺陷清单

| 编号 | 级别 | 文件与行号 | 问题描述与风险 | 期望改法 |
| :--- | :---: | :--- | :--- | :--- |
| `P1-1` | `P1` | `backtest/run_crypto_xs_ls_research.py:97-98, 153` | **逆波幅加权量纲错误**：`atr = tr.shift().rolling(14).mean()` 为美元原价单位（如 BTC 约 `$2,500` vs DOGE 约 `$0.008`），第 153 行直接按 `1.0 / atr` 分侧归一分配名义权重，导致低单价山寨币占去 99.9%+ 单边权重、高单价主流币权重几乎归零，使全部 96 组 `INV` 逆波幅配置结果严重失真（报告中甚至出现 `55.75%` 畸高回撤）。 | 改为无量纲百分比真实波幅 **`atrp = atr / prev`**（即 `ATR14 / prev_close`，要求 `prev > 0` 且 `atrp > 0`），按 `1.0 / atrp` 分侧归一计算目标名义权重；在 `backtest/test_crypto_xs_ls_research.py` 新增**币价量纲不变性单测**（将某币种 `OHLC` 同比例乘以 `10,000` 后，逆波幅目标名义权重误差 `< 1e-12`）；全量重跑 `run_crypto_xs_ls_research.py` 并更新 `results_crypto_xs_ls_phase1.json`、`docs/crypto_xs_ls_phase1_research_20261216.md`（移除“原价单位受币价尺度影响”旧表述，按真实 `1/ATR%` 重新汇总并重新裁决 Go/No-Go）与 `02_HANDOFF.md`。 |
| `P2-1` | `P2` | `backtest/run_crypto_xs_ls_research.py:212-215` | **调仓扣费归零未即时截断**：`trade()` 返回 `net = equity - amount * fees` 后，若极端高费率/高换手导致 `net <= 0`，未在调仓瞬间立即将 `equity[idx]` 截断为 `0` 并清零 `qty[idx]`，会延迟到下一个 4H 柱才处理。 | 在写入 `qty[idx], equity[idx] = new, net` 后立即对 `equity[idx] <= 0` 执行归零与清仓（`qty[idx][equity[idx] <= 0] = 0`，`equity[idx] = np.maximum(equity[idx], 0)`），并在 `test_crypto_xs_ls_research.py` 补充边界单测。 |
