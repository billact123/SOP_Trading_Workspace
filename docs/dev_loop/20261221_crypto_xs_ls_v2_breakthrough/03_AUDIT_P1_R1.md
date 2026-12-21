# Stage 1 验收审计单（`03_AUDIT_P1_R1`）

- **审计日期**：`2026-12-21`
- **审计方**：Neon High（架构师）
- **被审对象**：`feat/crypto-xs-ls-v2`（P1 未提交工作区：`backtest/run_crypto_xs_ls_v2.py`、`backtest/test_crypto_xs_ls_v2.py`、`docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md`）
- **审计结论**：**✅ 通过（PASS，放行进入 Stage 2）** —— `P0 = 0, P1 = 0, P2 = 0`。

## 1. 三不信原则核查

1. **白名单与 Git 状态**：`git diff --name-status main...HEAD`、`git diff --name-status HEAD`、`git ls-files --others --exclude-standard` 全部 100% 落在 `01_SPEC.md` §1.3 白名单内；无越界文件、无空白错误。
2. **宿主机官方虚拟环境实跑**（Python `3.12.15`）：
   - `bot\.venv\Scripts\python.exe -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider -m "not integration"` → **`31 passed in 18.97s`**（退出码 `0`）。
   - `bot\.venv\Scripts\python.exe -B backtest/run_crypto_xs_ls_v2.py` → 退出码 `0`；清单 34 币 / 68 份有效文件、Phase 1C 实时对齐误差全 `0.0`、`2022-06-30` 与 `2024-06-30` 内存物理截断误差全 `0.0`。

## 2. 规格裁定（回应交接单第 1 项）

- **`RMC` `march_active_days` 裁定**：经核实，`2020-03-31 00:00 UTC` 恰好有 8 币满足 `30 日滞后 Beta + 28 日残差窗`（`K=4` 最低门槛），因此在闭区间 `2020-03-01 .. 2020-03-31` 内 `RMC` 实测首次建仓日 `2020-03-31`、`march_active_days == 1`、`2020-03-12` 崩盘当日为空仓。**保持真实代码实测值 `1`，严禁人为延迟一天**；同步在 `01_SPEC.md` 与终审报告中明确表述为“3·12 当日空仓（首次建仓 `2020-03-31`，3 月末仅持仓 1 日，无 3·12 持仓敞口证据）”。
- **其余 3 项假设均确认合理**：按 manifest 全清单统计资金费间隔并严格截断交易面板、MC 随机冲击沿用首柱 + `20 bps` 强平费、P2 编排全期 1,000 路径。

## 3. Stage 2 放行指令

授权使用 `-Resume` 复用当前 Astra 6.3 High 会话继续完成 **Stage 2**：
1. 在 `backtest/run_crypto_xs_ls_v2.py` 中补全模块 5（`UNIFIED_CRYPTO` + `single_crypto_account` + `THREE_SUBACCOUNT` + `unified_scalar()` 验证）、模块 6（7 条铁血门禁机械判定 + `decide()` 唯一决选 + `validate()` JSON Schema 校验）及 `main()` 全量编排产出 `backtest/results_crypto_xs_ls_v2.json`（`schema_version = "crypto_xs_ls_v2.v1"`）。
2. 在 `backtest/test_crypto_xs_ls_v2.py` 中补充标量-向量化 `< 1e-10`（真实前 64 条路径 + 人工边界样例）、同引擎 `65/35` 苹果对苹果校验、7 门禁精确边界、非有限/零分母失败、禁晋级校验及 `@pytest.mark.integration` 的 JSON Schema 测试。
3. 撰写全中文终审报告 `docs/crypto_xs_ls_v2_breakthrough_cert_20261221.md`（必须包含：核心结论与 7 门禁明细、Phase 1C vs v2 正面对决表、2025–2026 多空归因与修正后 IC 改善表、双核加密合体单账号 vs 纯 `Crypto_v7` 对比表、双核合体 `65/35` vs 现网 `65/35` 与独立三子账号对比表、`RMC` 3·12 空仓诚实披露与最终处置）。
4. 更新 `docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md`。
