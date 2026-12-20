# 阶段验收审计单（03_AUDIT_P1_R1）：方向 3 Phase 1 — Stage 1

- **验收人**：Neon（架构师 High）
- **验收日期**：`2026-12-21`
- **验收结论**：✅ **放行进入 Stage 2**（`P0 = 0`, `P1 = 0`, 1 项 `P2` 桥接要求并入 Stage 2 执行）

## 1. 独立复跑与红线核查（三不信原则）

| 核查项 | 执行命令 / 证据 | 结果 |
| :--- | :--- | :---: |
| 全套单测复跑 | `bot\.venv\Scripts\python.exe -m pytest backtest/test_dir3_cta_cert.py -v` | **`53 passed in 40.73s`** |
| 生产代码零改动 | `git status --short; git diff --stat` | 仅新增 `backtest/*dir3*` 与 `docs/dev_loop/20261220_dir3_cta_architecture/`，已跟踪文件零改动 |
| 兼容性零误差 | `test_us_compat` (4池×`BASE`/`A1_US_150`) + `test_crypto_compat` (主段/OOS) | 全部最大误差 **`== 0.0`** |
| 物理截断零前瞻 | 美股 `2012-12-31`/`2022-06-30`、加密 `2023-06-30`/`2024-12-31` | 全部最大误差 **`== 0.0`** |
| 标量 vs 向量抽样 | `test_T17_scalar_vs_vector_all_paths`（5,000 × 1,825 全路径） | 逐路径完全一致 |
| 计时外推 | 行情载入 `4.86s`、`independent_59` `0.26–0.42s`、`coupled` `0.49s` | 可控 |

## 2. 备忘要求（并入 Stage 2）

- **`P2-BRIDGE`**：`02_HANDOFF.md` 如实披露了严格时序（先判旧仓跳空止损再入场）与兼容回放（先入场再判旧仓）在无削峰/无分档时的净值差异（`Q4_NEW34: 239 vs 238, $1902.76`；`PIT: 352 vs 353, $5443.58`；`CORE6: 862 vs 863, $987.50`；`OOS6: 403 vs 403, $7.06`）。Stage 2 **必须在结果 JSON 与中文报告中同时单列 `STRICT_BASE`（严格时序、关闭 3A/3B）与 `BASE`（兼容回放）两行桥接对照**，避免将时序差异误归因为 `3A/3B` 的策略 Alpha。
