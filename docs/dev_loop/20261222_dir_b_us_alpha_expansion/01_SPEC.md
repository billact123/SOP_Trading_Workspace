# 立项规格书（01_SPEC · 冻结定稿版）：方向 B — 美股多头结构扩容与高频 `PIT` 动态选池洁净室认证

- **任务编号**：`20261222_dir_b_us_alpha_expansion`
- **立项日期**：`2026-12-22`
- **定稿依据**：已逐条吸纳第 1 轮设计审核报告 [01_DESIGN_REVIEW.md](01_DESIGN_REVIEW.md) 全部 6 项 `P0`（`P0-1..6`）、2 项 `P1`（`P1-1..2`）及可选优化建议，现正式冻结。
- **协同模式**：Phase 1 纯只读洁净室研究，独立 Worktree `..\wt_dir_b_us_alpha_expansion`，分支 `feat/dir-b-us-alpha-expansion`；**零修改任何生产代码与既有认证脚本**。

---

## 1. 数据清单、边界披露与绝对禁改红线（采纳 `P0-5`, `P0-6`）

- **100% 复用本地既有数据（严禁联网抓取）**：
  - 美股：`backtest/data/us_27y_audit/` 目录共 **109 个文件**（108 个 CSV + `meta_27y.json`）；按既有加载规则实际纳入 **106 只标的**（`meta_27y.json` 登记 102 只 + 补充 4 只），其中 **`PIT` 宽池为 99 只正股**（`ROKU / WBD` 因原始抓取失败未纳入），另含 `Q4_NEW34` 与 `LEGACY_27Y`；
  - 加密：`backtest/data/v6_longterm/`（`CORE6`）与 `backtest/data/crypto_v8_audit/`（`OOS6` + 资金费率），用于完整复现 `5.9Y (2021)` 与 `8.9Y (2018)` `OOS6 + CORE6` 拼接联合账户；加密腿必须严格零差异（逐日净值、4H 净值、闲置比例、时间轴 `max_abs_diff == 0.0`）。
- **必须如实披露的数据边界**：`2000–2016` 定义为「独立历史检验段」（非未经触碰的纯样本外），且须如实披露固定 99 股母池仍存在残余幸存者偏差。
- **绝对禁改红线**：严禁修改 `bot/`、`pine/`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/run_dir3_cta_cert.py`、`backtest/run_growth_frontier_cert.py`、`backups/`、`.env*`；禁止 `git push`、VPS 或实盘下单；报告与表格统一中文。

---

## 2. 冻结双基线与独立解耦引擎架构（采纳 `P0-1`, `P0-6`）

1. **`BASE`**：1:1 复现 `cleanroom_core.run_clean_us()`（误差 `== 0.0`）。
2. **`BASE_A1`**：1:1 复现 `run_us_a1_h1(a1_cap_mult=1.5)` 升级基线（误差 `== 0.0`，**7 条红线唯一主对照**）。
3. **联合账户口径**：`5.9Y` 自 `2021` 独立建账、`8.9Y` 自 `2018` 独立建账，联合截止共同日历终点 `2026-12-03`。
4. **解耦架构（`P0-1`）**：新脚本 `backtest/run_dir_b_us_alpha_expansion.py` 独立实现美股结算、追踪止损、注册表与赢家归因，**严禁使用 `p.eng == "A"` 判断市场类型**；引擎标识分别为 `"A"`（原突破）、`"B1A"`、`"B1B"`、`"B2"`。

---

## 3. 4 个预注册正交中心、精确撮合时序与 32 点高原（采纳 `P0-3`, `P0-4`）

### 3.1 统一因果、撮合与风控硬纪律（`P0-3`）
- **因果与入场**：所有信号严格基于 `t-1`（及更早）已收盘日线，次日 `t` 开盘价 `open * (1 + slip)` 成交；共享现有 `max_slots_a = 4` 卫星槽位、总杠杆 `≤ 1.0×`、复用现有 `U1_SECSCALE_80` / `U4_RS_TILT_MILD` / `H1_US (15%/22%)` / `35%` 熔断 / 跨引擎共享 `3` 日同标冷却；同日同标同时触发引擎 A 与第二引擎时，**引擎 A 优先，绝不重复建仓**。
- **初始止损与风险过滤**：全部第二引擎统一 `initial_sl = signal_close - 2.0 * atr14_signal`，并沿用现有 `0.5 * atr <= entry - initial_sl <= 5.0 * atr` 风险距离过滤。
- **入场日对称规则**：与引擎 A 一致，入场当日（`i <= entry_i`）**不执行盘中止损，亦不执行盘中止盈**。
- **`B1B` 固定盈亏比止盈与双触发优先级**：`B1B` 仅使用固定硬止损（`cur_sl = initial_sl`，**不启用吊灯追踪**）+ 固定止盈 `tp_price = entry + tp_r * (entry - initial_sl)`。对任意 `i > entry_i`：
  1. 先查开盘跳空：若 `open <= cur_sl`，按 `open` 止损出场（`SL_GAP`，扣单边滑点与费率）；否则若 `open >= tp_price`，按 `open` 止盈出场（`TP_GAP`，扣单边滑点与费率）；
  2. 再查盘中极值：若同柱同时满足 `low <= cur_sl` 与 `high >= tp_price`，采用**保守止损优先**（按 `cur_sl` 触发 `SL_HIT`，扣滑点与费率）；否则单一触发 `low <= cur_sl`（`SL_HIT`）或 `high >= tp_price`（`TP_HIT`，按 `tp_price` 扣滑点与费率）。
- **`B1A` & `B2` 吊灯更新**：沿用 `A1_US_150` 封顶吊灯（`eff_atr = min(atr14, 1.5 * entry_atr)`），先执行当日旧 `cur_sl` 止损检查，收盘后再更新次日生效的新 `cur_sl`。

### 3.2 4 个预注册中心与参数高原
1. **`B1A_US_PB_TRAIL`（强牛龙头回踩延续 · `A1` 吊灯）**：
   - 严格括号条件：`regime == 2 and atrp >= 0.025 and close > ema50 and ema_fast > ema50 and rs63 > 0 and ((low <= ema_fast) or (prev_close < ema_fast)) and (close > ema_fast) and (close > open)`；
   - 风险缩放：`risk_scale × 引擎 A 风险`；
   - **中心**：`(ema_fast=20, risk_scale=0.75)`；**高原（9 点，8 非中心邻点，过关线 `6/8`）**：`ema_fast ∈ {15, 20, 30} × risk_scale ∈ {0.50, 0.75, 1.00}`。
2. **`B1B_US_PB_SWING`（强牛龙头回踩波段 · 固定 `R` 止盈）**：
   - 入场同 `B1A`（固定 `ema_fast=20`），采用 3.1 节固定止损 + 固定 `tp_r` 止盈；
   - **中心**：`(tp_r=2.5, risk_scale=0.75)`；**高原（9 点，8 非中心邻点，过关线 `6/8`）**：`tp_r ∈ {2.0, 2.5, 3.0} × risk_scale ∈ {0.50, 0.75, 1.00}`。
3. **`B2_US_EP_GAP`（强放量跳空动量 `PEAD`-Proxy · `A1` 吊灯）**：
   - 条件：`regime >= 1`（`regime == 1` 须 `RS63 >= +15%`）、`atrp >= 0.025`、`close > ema50`、`rs63 > 0`、`open / prev_close - 1 >= gap_thr`、`volume >= vol_mult * vol_ma20`、`(close - low) / max(high - low, 1e-9) >= 0.50`；`risk_scale = 0.75`；
   - **中心**：`(gap_thr=0.05, vol_mult=2.5)`；**高原（9 点，8 非中心邻点，过关线 `6/8`）**：`gap_thr ∈ {0.04, 0.05, 0.06} × vol_mult ∈ {2.0, 2.5, 3.0}`。
4. **`B3_US_PIT_QMOM`（美股高频 `PIT` 动量+流动性动态换血，`P0-4`）**：
   - 换池日：按 `QQQ` 交易日历取每月（`M`）、每季（`Q`：1/4/7/10 月）或每半年（`SA`：1/7 月）首个交易日；
   - 严格因果打分：仅使用严格 `< rebal_date` 的已收盘历史（**不依赖换池日当日个股是否有柱**）；`DV63` = 最近 63 根有效柱 `close * volume` 算术均值（不足 63 根无资格）；`RS63` = 相对 `SPY` 63 日超额收益（缺失无资格）；`pct_rank` 为 `[0, 1]` 升序百分位（并列取平均，最终平手按 `symbol` 升序）；`score = (1 - w_mom) * pct_rank(DV63) + w_mom * pct_rank(RS63)` 降序；
   - 缓冲 `+5` 选 30：先保留排名前 35 的原成分，再按排名补足至 30（候选不足 30 时取全部有效候选，严禁引入未来数据）；
   - 换池边界：换池日开盘对 `t-1` 挂单按新成分重检资格；新增成分最早于换池日收盘产生信号；调出持仓保持原有 `A1_US_150` 止损、35% 熔断与盯市估值；
   - **中心**：`(freq="Q", w_mom=0.50)`；**高原（9 点，8 非中心邻点，过关线 `6/8`）**：`freq ∈ {M, Q, SA} × w_mom ∈ {0.25, 0.50, 0.75}`。

---

## 4. 7 条预注册机械红线与适用矩阵（采纳 `P0-2`, `P1-1`）

> 所有判定基于**未舍入原始浮点值**；缺失字段、空样本、重复邻点或 `NaN/Inf` 一律判 `FAIL`。仅单一轨道 7 条全通相对 `BASE_A1` 方获 `Go`。
> - **`B1A / B1B / B2` 适用池**：双池（`Q4 + PIT`）及 `LEGACY_27Y`；
> - **`B3` 适用池**：额外断言 `Q4` 单腿与 `Q4_59 / Q4_89` 严格 `0.0` 差异，7 条红线全部在 `PIT` 体系下判定（#2 使用 `2000–2016 PIT` 独立历史段，#6/#7 使用 `PIT_59`）。

| 红线 | 进攻型机械判据（相对 `BASE_A1`） | 防守型机械判据（相对 `BASE_A1`） |
| :--- | :--- | :--- |
| **#1 `65/35` 联合** | 适用池 `5.9Y` `ΔCAGR ≥ +0.30pp` 且 `ΔMDD ≤ +0.20pp`；`8.9Y` `ΔCAGR ≥ 0.00pp`；加密腿严格 `0.0` 误差 | 适用池 `5.9Y` `ΔMDD ≤ -1.00pp` 且 `ΔCAGR ≥ -0.30pp`；`8.9Y` `ΔMDD ≤ -0.50pp` 且 `ΔCAGR ≥ -0.30pp`；加密腿严格 `0.0` 误差 |
| **#2 长周期检验** | `LEGACY_27Y`（`B3` 为 `2000–2016 PIT`）`ΔCAGR ≥ 0.00pp`、`ΔMDD ≤ +0.50pp` 且 **`trips <= base_trips`** | `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp` 且 **`trips <= base_trips`** |
| **#3 高摩擦压测** | 适用池 × `{5+15bp, 10+10bp}` 全组 `ΔCAGR > 0.00pp` 且 **`trips <= base_trips`** | 全组 `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp` 且 **`trips <= base_trips`** |
| **#4 `PIT_TOP30_27Y`** | `PIT_TOP30_27Y` 单腿 `ΔCAGR > 0.00pp`、**`trips <= base_trips`** 且 `PIT_59` 过 #1 | 单腿 `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp`、**`trips <= base_trips`** 且 `PIT_59` 过 #1 |
| **#5 前 5% 赢家保护** | 固定 `BASE_A1` 原生引擎 `"A"` 前 `K=max(1, ceil(0.05*N))` 赢家窗口，按 `(symbol, dir, engine="A")` 匹配，适用池 `L_winner ≤ 5.0%`（另附跨引擎归因诊断） | 同左（`L_winner ≤ 5.0%`） |
| **#6 参数高原** | 中心通过，且不含中心的 8 个邻点至少 **`6/8`** 在适用池 `5.9Y` 联合 `ΔCAGR > 0.00pp`（禁中心计票与跨轨拼接） | 中心通过，且至少 **`6/8`** 邻点在适用池 `5.9Y` 联合 `ΔMDD < 0.00pp` 且 `ΔCAGR ≥ -0.50pp` |
| **#7 5,000 次耦合压测** | `raw=True` 独立 2021 起跑、30D 块 1,825 天、共享 `seed=20261213`；适用池 `p_win ≥ 85%`、`ΔP99_MDD ≤ 0.00pp`、`Δp_trip ≤ 0.00pp` | 适用池 `ΔP50_MDD / ΔP95_MDD / ΔP99_MDD` 均 `≤ -0.50pp`、`Δp_trip ≤ 0.00pp`、中位年化损失 `≤ 0.30pp` |

---

## 5. 交付物、JSON Schema、`--verify` 与验收命令（采纳 `P1-2`）

- **交付白名单（仅允许新增这 5 个文件）**：
  1. `backtest/run_dir_b_us_alpha_expansion.py`（JSON 必含 `metadata / baselines / cases / delta_legs / delta_joint / friction / winners / neighbors / stress / gates / diagnostics / sampling`；`--verify` 必须从本地原始数据独立重算并核对与既有 JSON 一致，且**不覆盖**原文件）
  2. `backtest/test_dir_b_us_alpha_expansion.py`（所有 `--verify` 篡改拒绝测试使用独立临时夹具，不依赖预先存在的正式 JSON；覆盖双基线 0.0 误差、4 截点物理截断 `2003-06-30 / 2005-06-30 / 2012-12-31 / 2022-06-30`、`B1A/B1B/B2` 撮合/双触发/跳空/冲突/冷却、`B3` 排名并列/缓冲/跨期挂单/调出持仓、红线临界值与共享抽样一致）
  3. `backtest/results_dir_b_us_alpha_expansion.json`
  4. `docs/dir_b_us_alpha_expansion_cert_20261222.md`（全中文终审报告，含信号数/成交率/槽位挤占/平均并发风险/`B3` 换手与留存率诊断）
  5. `docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md`

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_b_us_alpha_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
