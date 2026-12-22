# 立项规格书（01_SPEC · 冻结定稿版）：方向 C — 加密盘结构性扩容（`v7` 动态 `PIT` 扩池 & `v7 + 3D` 横截面多空正交融合）洁净室认证

- **任务编号**：`20261222_dir_c_crypto_pit_expansion`
- **立项日期**：`2026-12-22`
- **定稿依据**：已逐条吸纳第 1 轮设计审核报告 [01_DESIGN_REVIEW.md](01_DESIGN_REVIEW.md) 全部 7 项 `P0`（`P0-1..7`）、1 项 `P1`（`P1-8`）及可选优化建议，现正式冻结。
- **协同模式**：Phase 1 纯只读洁净室研究，独立 Worktree `..\wt_dir_c_crypto_pit_expansion`，分支 `feat/dir-c-crypto-pit-expansion`；**零修改任何生产代码与既有认证脚本**。

---

## 1. 数据清单、统一日历与绝对禁改红线（采纳 `P0-2`, `P0-3`, `P0-6`）

- **100% 复用本地既有数据（严禁联网抓取）**：
  - **主段（`2021-01-01 ~ 2026-12-02` UTC，`2020-01-01 ~ 2020-12-31` 仅作预热）**：`backtest/data/crypto_xs_25_pit/`（34 只币安 U 本位永续真实 4H K 线 + 真实资金费率，`manifest.json` 核验）；
  - **样本外 `OOS18`（`2018-01-01 ~ 2020-12-31` UTC）**：`backtest/data/crypto_v8_audit/oos18_*_4h.csv`（10 只主流币**现货代理 4H K 线** + 合成 `1bp / 8H` 资金费，与 `cleanroom_core` `OOS6` 完全同口径）；
  - **原版基线与美股曲线**：`backtest/data/v6_longterm/`（用于 `BASE / BASE_A1` 原生 `0.0` 误差复现）与 `cleanroom_core` 美股 `BASE_A1` 曲线（美股腿严格零差异 `max_abs_diff == 0.0`）。
- **统一日历边界（`P0-3`）**：
  - 原生双基线零误差认证沿用 `v6_longterm`（`<= 2026-12-03 03:59:59 UTC`）；
  - 全部候选与基线的配对比较（主段、`5.9Y`、`8.9Y` 联合与 `5,000` 次耦合压测）统一冻结至**共同完整 UTC 交易日终点 `2026-12-02 23:59:59 UTC`**（避开 `12-03` 单根残柱）；
  - **`8.9Y` 拼接口径**：`2018-01-01 ~ 2020-12-31` 使用 `OOS18` 段，`2021-01-01` 切换至主段永续（2020 年永续数据仅作主段指标预热）；同时在报告中单列披露 `crypto_xs_25_pit` 6 币 2020 预热相对 `v6_longterm` 的微小预热差异。
- **数据边界披露**：须如实披露 34 币母池残余幸存者偏差、`OOS18` 为 10 币现货代理且池宽退化（`10 vs 34`），以及 `TONUSDT` 自 `2026-06-23 12:00 UTC` 起的 **1,056 根零量占位柱**。
- **绝对禁改红线**：严禁修改 `bot/`、`pine/`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/run_dir3_cta_cert.py`、`backtest/run_growth_frontier_cert.py`、`backups/`、`.env*`；禁止 `git push`、VPS 或实盘下单；报告与表格统一中文。

---

## 2. 严格因果、可变间隔资金费与异常柱规则（采纳 `P0-5`, `P0-6`）

- **完整 UTC 日定义（`P0-5`）**：1 个完整 UTC 日必须同时满足——包含 `00:00 / 04:00 / 08:00 / 12:00 / 16:00 / 20:00` **6 根连续足时 4H 柱**、全部 OHLC 有限且合法（`high >= max(open, close) >= min(open, close) >= low > 0`）、且**每根柱 `volume > 0`**（自动剔除上市首日残柱与零量占位柱）。
- **严格因果与预热**：任意 4H 柱决策仅使用严格 `< bar_day_key` 的完整 UTC 日线；新上市币须累计满 **`>= 64` 个有效完整 UTC 日**且具备 30 个有效完整 UTC 日成交额方可入选 `PIT`；日均成交额 `DV30 = mean(Σ_{6柱} close * volume)`（平手按 `symbol` 升序）。
- **可变间隔真实资金费（`P0-6`）**：本地 34 币存在 `1H / 2H / 4H / 8H` 多种真实结算间隔；主段严禁硬编码 8H，必须按每条真实 `fundingTime` 匹配 `(bar_open_time, bar_close_time]`（容许 `±60s` 毫秒抖动，整点 `00:00` 结算归属刚结束的旧柱持仓、绝不在调仓/开仓时重复扣费）；`OOS18` 代理段使用合成 `1bp / 8H` 资金费。
- **零量占位柱处理（含 `TONUSDT` 1,056 根零量柱）**：零量柱严禁产生新开仓信号、严禁计入完整日指标或成交额、**严禁依据未来停牌/零量日期提前排除标的**；若已有持仓遇到零量占位柱，按最后有效收盘价盯市估值，待恢复有效成交量柱时正常处理止损/止盈/调仓。

---

## 3. 3 个预注册中心、槽位联动与耦合单账户协议（采纳 `P0-1`, `P0-4`）

1. **`C1A_V7_PIT12_CORE`（`SOP_Crypto_v7` 动态 `PIT` 流动性 `Top 12` 扩池）**：
   - 独立可配置 4H 引擎（解除 `cleanroom_core` 硬编码 `max_slots=3 / max_same_dir=3 / dc_max_slots=3`）：`BASE / BASE_A1` 保持 `(3, 3, 3)` 严格 `0.0` 误差；`C1A / C1B` 对 `max_slots ∈ {4, 6, 8}` 冻结联动 **`max_same_dir = max(3, ceil(0.75 * max_slots))`**（`4→3, 6→5, 8→6`）与 **`dc_max_slots = max_slots`**，完整保留单币 `0.714×` 与总名义 `3.0×` 杠杆上限；
   - `PIT` 换池频率冻结为**每月 UTC 1 日 `00:00`**；调出池的存量仓位继续持有至原止损/止盈平仓且禁止加仓；
   - **中心**：`(K=12, max_slots=6, risk_scale=1.00)`；**高原（12 点，11 非中心邻点，过关线 `8/11`）**：`K ∈ {8, 10, 12, 15} × max_slots ∈ {4, 6, 8}`；`OOS18` 在 10 币池上按 `K_eff = min(K, eligible)` 机械运行（`eligible < 1` 保持现金）。
2. **`C1B_V7_PIT12_RISKNORM`（等风险敞口归一化 `PIT` 扩池）**：
   - 与 `C1A` 同一 `PIT` 与槽位联动规则，按 `risk_scale` 缩放单笔基础风险，并输出平均/P95 在险敞口、实际并发槽位、总名义杠杆与方向集中度诊断；
   - **中心**：`(K=12, max_slots=8, risk_scale=0.75)`；**高原（12 点，11 非中心邻点，过关线 `8/11`）**：`K ∈ {8, 10, 12, 15} × risk_scale ∈ {0.65, 0.75, 0.85}`。
3. **`C2_CRYPTO_V7_XS3D`（加密 35% 预算内统一 4H 耦合单账户：`70% v7 + 30% 3D PIT 横截面多空`，`P0-4`）**：
   - **统一 4H 耦合单账户循环（严禁事后拼接净值曲线）**：
     * 每根 4H 柱末同步计算总加密权益 `E_t = E_v7 + E_xs`、`peak_E = max(peak_E, E_t)`、`dd_t = (peak_E - E_t) / peak_E`；
     * **共享 `H1a`（`18% / 28% → 0.65× / 0.35×`）**：同时作用于 `v7` 新开仓风险预算与 `XS_3D` 到期批次的新建名义杠杆（`gross_eff = 0.75 * h1_mult`，未到期存量批次按原 3 日错峰节奏持有）；
     * **共享 `40%` 永久锁存熔断**：一旦 `dd_t >= 0.40`，当柱收盘立即强平全部 `v7` 持仓与全部 `XS_3D` 批次（计出场成本），永久禁开新仓；
     * **内部子腿再平衡**：每月 UTC 1 日 `00:00` 检查，若 `|E_xs / E_t - w_xs| >= 0.05` 且未熔断，按闲置保证金无划转费内部调拨对齐目标权重 `w_xs`；
     * **`XS_3D` 细则**：34 币 `PIT Top 15`（`OOS18` 为 10 币 `min(15, eligible)`，若 `eligible < 2 * side_n` 则 `XS` 空仓）、`MOM_VOLADJ_14D` 排序、多前 `side_n` / 空后 `side_n`、逆百分比波幅权重、`0.75×` 基准名义、3 日分批错峰调仓、逐笔真实资金费、常规单边 `7.5bp`；
     * **盘中最低权益审计（硬门禁 `> 20%`）**：每根 4H 柱将 `XS` 多头按柱内 `low`、空头按柱内 `high` 估值，分别核算 `XS` 子腿及合并加密账户相对前一根柱末权益的最低权益比例与单柱最大浮亏；
     * **赢家检查（#5）**：对 `C2` 中的 `v7` 子腿在共享 `H1a` 下执行真实 `winner_check`（`L_winner ≤ 5.0%`），并额外报告合并加密腿前 5% 高收益月份保留率。
   - **中心**：`(w_xs=0.30, side_n=3, rebal_days=3, top_k=15, gross=0.75)`；**高原（12 点，11 非中心邻点，过关线 `8/11`）**：`w_xs ∈ {0.15, 0.25, 0.30, 0.40} × side_n ∈ {2, 3, 4}`；另附 `rebal_days ∈ {1, 3, 5}` 敏感性与相关性矩阵（`XS / v7 / BTC / US`）。

---

## 4. 7 条预注册机械红线（采纳 `P0-7`）

> 所有判定基于**未舍入原始浮点值**；缺失字段、空样本、重复邻点、`NaN/Inf` 或日历不一致一律判 `FAIL`。仅单一轨道 7 条全通相对 `BASE_A1` 方获 `Go`（美股腿严格 `0.0` 误差）。

| 红线 | 进攻型机械判据（相对 `BASE_A1`） | 防守型机械判据（相对 `BASE_A1`） |
| :--- | :--- | :--- |
| **#1 `65/35` 联合** | `Q4_59` 与 `PIT_59` `ΔCAGR ≥ +0.30pp` 且 `ΔMDD ≤ +0.20pp`；`Q4_89` 与 `PIT_89` `ΔCAGR ≥ 0.00pp`；美股腿严格 `0.0` 误差 | `Q4_59` 与 `PIT_59` `ΔMDD ≤ -1.00pp` 且 `ΔCAGR ≥ -0.30pp`；`Q4_89` 与 `PIT_89` `ΔMDD ≤ -0.50pp` 且 `ΔCAGR ≥ -0.30pp`；美股腿严格 `0.0` 误差 |
| **#2 `OOS18`（10 币）** | `OOS18 (2018–2020)` 单腿 `ΔCAGR ≥ 0.00pp`、`ΔMDD ≤ +0.50pp` 且 **`trips <= base_trips`** | `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp` 且 **`trips <= base_trips`** |
| **#3 高摩擦压测** | `C1`：`{SL40, SL20+EX10}` 全组 `ΔCAGR > 0.00pp` 且 `trips <= base_trips`；`C2`：`2×2` 全 4 组 `{v7: SL40, SL20+EX10} × {XS: 15bp, 25bp}` 全部 `ΔCAGR > 0.00pp`、`trips <= base_trips` 且**盘中最低权益 `> 20%`** | 同组全员 `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp`、`trips <= base_trips`（`C2` 须盘中最低权益 `> 20%`） |
| **#4 主段一致性** | 加密主段（`2021–2026-12-02`）单腿 `ΔCAGR > 0.00pp`、**`trips <= base_trips`** 且 `PIT_59` 过 #1 | 单腿 `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp`、**`trips <= base_trips`** 且 `PIT_59` 过 #1 |
| **#5 前 5% 赢家保护** | `v7` 腿 `L_winner ≤ 5.0%`（`C2` 在共享 `H1a` 下实测 `v7` 子腿，并附合并高收益月保留率） | 同左（`L_winner ≤ 5.0%`） |
| **#6 参数高原** | 中心通过，且不含中心的 11 个邻点至少 **`8/11`** 在两池 `5.9Y` 联合 `ΔCAGR > 0.00pp`（禁中心计票与跨轨拼接） | 中心通过，且至少 **`8/11`** 邻点在两池 `5.9Y` 联合 `ΔMDD < 0.00pp` 且 `ΔCAGR ≥ -0.50pp` |
| **#7 5,000 次耦合压测** | `raw=True`（关闭历史 `H1a` 与熔断防重复施加）独立 2021 起跑、30D 块 1,825 天、共享 `seed=20261213`；两池 `p_win ≥ 85%`、`ΔP99_MDD ≤ 0.00pp`、`Δp_trip ≤ 0.00pp` | 两池 `ΔP50_MDD / ΔP95_MDD / ΔP99_MDD` 均 `≤ -0.50pp`、`Δp_trip ≤ 0.00pp`、中位年化损失 `≤ 0.30pp` |

---

## 5. 交付物、独立 `--verify` 与验收命令（采纳 `P1-8`）

- **交付白名单（仅允许新增这 5 个文件）**：
  1. `backtest/run_dir_c_crypto_pit_expansion.py`（独立 Schema + 指纹；`--verify` 从本地原始数据完整重算并核对与既有 JSON 一致，且不覆盖原文件）
  2. `backtest/test_dir_c_crypto_pit_expansion.py`（独立临时夹具篡改测试；覆盖双基线 0.0 误差、4H 物理截断 `2023-06-30 / 2024-12-31` 含价格与资金费同步截断、`63/64` 日边界与 `TONUSDT` 零量柱测试、`C1` 第 4/6/8 槽位实开与超限拒单、`C2` 资金守恒/共享降档/40% 锁存/盘中最低权益、红线临界值与标量/向量抽样一致）
  3. `backtest/results_dir_c_crypto_pit_expansion.json`
  4. `docs/dir_c_crypto_pit_expansion_cert_20261222.md`（全中文终审报告）
  5. `docs/dev_loop/20261222_dir_c_crypto_pit_expansion/02_HANDOFF.md`

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_c_crypto_pit_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
