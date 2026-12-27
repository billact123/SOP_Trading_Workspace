# 立项规格书（01_SPEC · 终版冻结 v2）：纯缠论理论“取长补短”互补研究 Phase 3（Route A + B + C）

- **任务编号**：`20261227_chan_complement_research`
- **定稿日期**：`2026-12-27`（已全量采纳并闭环程序员 `Astra 6.3 High` R1 只读设计审核 [01_DESIGN_REVIEW.md](./01_DESIGN_REVIEW.md) 全部 **`4 P0 + 5 P1`**，正式冻结为 `v2`）
- **协同模式**：Neon + Astra 6.3 双系统五阶段闭环（第三阶段独立 Git Worktree `..\wt_chan_complement`，分支 `feat/chan-complement-phase3`；第四阶段架构师 + 老法师 `Astra 6.3 XHigh` 并行独立复核）
- **分支策略**：新 Worktree 自已双审放行的 **`feat/pure-chan-phase2 @ fcdd5d5`** 拉出，**保持主仓 `main @ d86ed30` 零触碰**；第四阶段老法师复核基线 `-BaseRef feat/pure-chan-phase2`
- **解释器约定**：Worktree 内统一复用主仓虚拟环境 `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`

---

## 1. 立项背景、互补定位与绝对禁改红线

### 1.1 研究目标（从“单挑完胜”转向“取长补短”）
Phase 1（斐波那契 + 缠论）与 Phase 2（纯缠论）均已完成双审（`P0=0, P1=0`），在“单轨完胜现网”门禁下全为 `No-Go`。复盘全量实证后，本轮 Phase 3 聚焦三项纯缠论互补路线：
1. **Route A（`CHAN_US_BEAR_IDLE`，`us_only`）**：解锁美股弱市/深熊趋势滤网，仅利用原生与 `QQQ` 核卫分配后的真实闲置现金做纯缠论一买/二买补位；
2. **Route B（`CHAN_CR_CHOP_ADX`，`cr_only`）**：针对 `Daily ADX14 < 25` 期间原生 `V6+ADX25` 明确休眠的震荡盲区，在严格让位于原生 `DC40` 的前提下以纯缠论双向一买/二买填补低相关收益缺口；
3. **Route C（`CHAN_US_OH_SYN`，`us_only`）**：验证 Phase 2 美股头顶中枢反压（四联合窗同时提收益+降回撤）及其与支撑侧 `ZG` 结构止损的两段式显式协同（`C1/C2/C3`），并在满足条件时做机械化组合 `ABC_COMBO`。

### 1.2 双基线、硬上限与绝对禁改红线
- **双基线（六单腿与四联合窗逐日复现误差必须严格 `== 0.0`）**：
  - `BASE_A1`（官方签发主基准，`main @ d86ed30`）：`Q4_59 31.38%/17.61%`、`PIT_59 33.59%/15.99%`、`Q4_89 38.89%/19.04%`、`PIT_89 41.72%/15.99%`；
  - `BASE`（纯对照基准，仅作报告对照，不作为主签发依据）。
- **零斐波那契**：本轮全部路线与组合均为 100% 纯缠论，严禁引入任何斐波那契比率。
- **风险硬上限**：美股单笔名义风险严格 `<= 1.75% × H1_US`、现货总杠杆 `<= 1.0×`；加密单笔名义风险严格 `<= 1.43% × H1a`、全局槽位 `<= 3`、单笔名义额上限 `<= 0.714 × Equity`、总杠杆严格 `<= 3.0×`。
- **封存已证伪方向（严禁重测）**：斐波那契比率、`A_ZS_TILT`、`C_TRAIL_GUARD`、`B_FIB_3BUY`、`MTF`、`CHAN_MACRO_3SELL`。
- **绝对禁改红线**：
  - 严禁修改：`bot/`、`pine/`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/chan_fib_core.py`、`backtest/pure_chan_signals.py`、`backups/`、任何 `.env*`、以及主仓 `main @ d86ed30`；
  - 严禁执行：`git push`、合并进 `main`、触碰东京 VPS 或任何实盘脚本；
  - 面向人的汇报文档与全部 Markdown 表格统一使用中文（标的代码、代码标识符、分支名与原始文件名除外）。

---

## 2. Route A：`CHAN_US_BEAR_IDLE`（`us_only`，闭合 `P0-01`, `P1-01`）

### 2.1 美股每日 5 步严格撮合顺序与跨日资金隔离（闭合 `P0-01`）
**绝对禁止将当日止损/移损前置至开盘撮合之前**（会引入未来函数并破坏双基线复现）。每个有效交易日必须严格按以下 5 步执行：
1. **开盘前宏观结算（前一交易日已收盘 `Regime_{t-1}`）**：更新 `H1_US` / 35% 硬熔断状态，并在 `Regime_{t-1} == -1`（或触发熔断）时执行必要 `QQQ` 清仓（无视 5% 死区）；
2. **开盘撮合原生 Engine A 待执行订单**：完整保留原生 Engine A 的 4 槽位、同行业动态阶梯 `U1_SECSCALE_80`、`U4_RS_TILT_MILD`、以及原生“卖出 `QQQ` 腾挪现金”权限；
3. **开盘执行 `QQQ` 核卫调仓（防跨日资金挤占）**：
   - 设开盘时 `native_mv` 为原生 Engine A 持仓市值、`comp_mv` 为存量 `CHAN_BEAR_COMP` 持仓市值、`qqq_mv` 为存量 `QQQ` 市值、`equity = cash + native_mv + comp_mv + qqq_mv`；
   - 定义原生未挤占目标 `raw_target = max(0.0, equity - native_mv) * effective_share`；
   - **买侧上限**：`qqq_target_buy = min(raw_target, max(0.0, equity - native_mv - comp_mv))`；当 `qqq_target_buy > qqq_mv` 且触发原有 `5%` 调仓死区时，`qqq_buy = min(qqq_target_buy - qqq_mv, cash / (1.0 + fee))`；
   - **卖侧基准**：当 `effective_share == 0.0` 时清零 `QQQ`；当 `effective_share > 0.0` 时，**仅当 `raw_target < qqq_mv` 且超过 `5%` 死区才调减 `QQQ` 至 `raw_target`，绝不因 `comp_mv` 占用空间而被动卖出存量 `QQQ`**；
4. **开盘撮合 `CHAN_BEAR_COMP` 互补待执行订单（仅用剩余闲置现金）**：
   - 仅当**信号生成日前一日宏观与成交日前一日宏观**均满足 `scope`（`BEAR_ONLY`: `Regime == -1`；`BEAR_AND_WARN`: `Regime <= 1`；`Regime == 2` 严格关闭）且未触发熔断时允许成交；
   - **严禁调用任何卖出 `QQQ` 逻辑**；
   - 单笔买入名义额上限 `min(sized_notional, cash / (1.0 + fee), max(0.0, equity - native_mv - qqq_mv - comp_mv))`，确保含手续费现金 `>= 0` 且总持仓市值严格 `<= 1.0 × Equity`（现货零杠杆）；
   - 原生槽位（`<= 4`）与行业计数仅计 `source == "NATIVE"`；互补槽位（`<= 2`）独立计 `source == "CHAN_BEAR_COMP"`；
5. **盘中与收盘结算**：
   - 盘中对原生持仓沿用原生既有规则（跳过入场日盘中止损、其余交易日按当日最低价判 SL）；
   - 盘中对互补持仓（**含入场日当天**）严格按 **`SL → TP → 到期`** 顺序结算：
     - `max_hold = 20`：入场有效交易日计为 `hold_days = 1`，之后每个有有效 OHLC 数据的交易日递增 `1`（缺失行情日不递增且严禁虚构成交）；当 `hold_days == 20` 且盘中未触发 SL/TP 时，以当日**收盘价**市价平仓（计入真实滑点与手续费，标记 `exit_reason = "TIME_STOP"`）；
   - 收盘盯市、仅对原生持仓更新追踪止损（含 `A1_US_150` 封顶；**互补仓严禁继承原生 `3.5×ATR` 追踪止损**）、判定 35% 账户硬熔断、生成下一交易日开盘原生与互补待执行信号队列。

### 2.2 标的准入、信号生命周期与同标的/存量仓冲突规则（闭合 `P0-01`, `P1-01`）
- **准入护栏（保留基础流动性/波动率护栏，仅解除趋势滤网）**：
  - 保留 `ATR14 / Close >= 2.5%`、最低预热期、最小名义额限制，严格排除 `QQQUSDT` 与所有反向 ETF；
  - 解除原生趋势滤网（不要求 `close > EMA100`、`RS63 >= SPY`、唐奇安突破或放量门槛）。
- **纯缠论信号与独立互补生命周期**：
  - 零改动复用 `ChanFibEngine` + `PureChanTracker`，消费严格因果多头 `PureOneBuy`（确认分型取 `sig.f1`）与 `PureTwoBuy`（确认分型取 `sig.f2`），同柱同标的按 `2BUY > 1BUY` 优先，同日多标的按确定性排序；
  - 互补仓入场即冻结独立字段：`source="CHAN_BEAR_COMP"`、`signal_bar_zs`、`confirm_fractal`、`init_sl`、`fill_sd`、`tp_price`、`max_hold_bars=20`、`hold_bars=0`；
  - 初始止损：`sl = min(close_b - 1.5 * ATR14_b, F.price - 0.5 * ATR14_b)`，次日开盘执行原生 `[0.5, 5.0] × ATR14` 护栏与跳空穿损拒单；
  - 止盈目标：优先取信号柱活跃中枢中轴 `0.5 * (ZS.zd + ZS.zg)`；若无活跃中枢或中轴 `<= entry + 0.5 * fill_sd`，回退为 `entry + tp_r * fill_sd`（`tp_r = 2.0`）；
  - 单笔风险：`r_comp ∈ {0.0050, 0.0075}` × `H1_US`（严格 `<= 1.75% × H1_US`）。
- **同标的与存量仓冲突显式规则**：
  - 同标的禁止同时持有 `NATIVE` 与 `CHAN_BEAR_COMP`（标的已有 `NATIVE` 持仓或原生同日已排队时，互补信号直接跳过）；
  - `Regime` 切回 `2` 时，存量 `CHAN_BEAR_COMP` 不强平，按既定 SL / TP / 第 20 日收盘自然离场（同时严守 35% 账户硬熔断）；
  - 若存量互补仓占用同标的或现金导致后续原生订单被拒、跳过或缩仓，**如实执行并纳入联合净值与门禁 #4 核算**，同时在专项诊断中显式输出 `comp_blocked_native_count`、`comp_resized_native_count` 及机会成本估算。

### 2.3 中心与参数高原网格（8 点）
- **正式中心**：`(min_bi_delta=4, scope=BEAR_AND_WARN, r_comp=0.0075, tp_r=2.0)`；
- **高原网格（8 个唯一参数点 = 1 中心 + 7 邻点，邻点通过门槛 `>= 5/7`）**：
  - `min_bi_delta ∈ {3, 4}` × `scope ∈ {BEAR_ONLY, BEAR_AND_WARN}` × `r_comp ∈ {0.0050, 0.0075}`（固定 `tp_r = 2.0`）。

---

## 3. Route B：`CHAN_CR_CHOP_ADX`（`cr_only`，闭合 `P0-02`, `P1-01`）

### 3.1 低 ADX 激活、原生 DC40 优先、跨日双检与独立冷却（闭合 `P0-02`）
- **明确定位（已核实 `DC40` 在低 ADX 下仍活跃）**：`cleanroom_core.py` 中日线 `ADX14` 已严格因果（`daily.utc_key < bar.utc_key`），无须二次右移。`Daily ADX14 < 25.0` 仅关闭原生 `V6+ADX25`，原生 `DC40`（`dc_min_adx=0`）仍可正常开仓。因此 Route B 精准定位为：**在 `Daily ADX14 < 25.0` 期间填补 `V6` 休眠缺口，并严格让位于原生 `DC40`**。
- **信号柱与成交柱双检（闭合跨 UTC 日边界）**：
  - 信号生成柱 $t$ 与次根成交开盘柱 $t+1$ **均必须满足**：`math.isfinite(daily_adx14)` 且 **`daily_adx14 < 25.0`**（严格排除 `ADX == 25.0` 与 `NaN`）且**非 UTC 周末**（`utc_weekday < 5`）；任一不满足即取消入队或取消成交。
- **原生绝对优先、同标的隔离与独立冷却**：
  - 每根 4H 柱先完成原生 `V6/DC40` 的信号筛选、排队与开盘撮合，再在剩余全局槽位与杠杆预算内处理 `CHAN_CHOP_COMP`；
  - 严禁同标的重复持仓（若同标的已有原生仓、互补仓，或原生同柱已排队，互补信号直接跳过）；
  - 彻底分离原生冷却字典 `last_native` 与互补冷却字典 `last_comp`，互不污染；互补冷却长度固定 `4` 根 4H 柱，**仅实际成交开仓时记录冷却，拒单/过滤不消耗冷却**。
- **风控、单笔上限、3.0× 杠杆口径与独立生命周期**：
  - 消费 `PureChanTracker` 4H 严格因果双向 `PureOneBuy`（`sig.f1`）与 `PureTwoBuy`（`sig.f2`），多空完全对称（同柱同标的 `2BUY > 1BUY`），解除 `Daily EMA10/34` 与 `4H EMA200` 滞后顺势过滤；
  - 互补槽位 `cap_chop = 2`，严格嵌套在全局 `<= 3` 槽位内；
  - 单笔风险：`r_chop ∈ {0.0075, 0.0100}` × `C1_BTCVOL_HIGH`（已收盘 BTC 日线 `ATR14/Close > 6.0%` 乘 `0.70×`）× `C3_SHORT_RISK_085`（空头 `0.85×`）× `H1a`（严格 `<= 1.43% × H1a`）；
  - **继承原生单笔名义额上限 `<= 0.714 × Equity`**；
  - **`3.0×` 总杠杆口径冻结**：直接复用 `cleanroom_core.py` 加密引擎既有同一总杠杆校验口径，严禁混用两套口径，并在 JSON 与报告中显式写明所用口径；
  - 独立互补仓字段（**严禁继承原生 `3.5×ATR` 追踪止损**）：初始止损 `2.0 × ATR14`（次根 4H 开盘按原生 `[0.5, 5.0]×ATR` 护栏与跳空穿损拒单）；止盈优先取信号柱活跃中枢中轴 `0.5 * (ZS.zd + ZS.zg)`（须位于顺势盈利侧且距入场 `>= 0.5 * fill_sd`，否则回退 `tp_r * fill_sd`）；
  - 时间止损：`max_hold_4h = 48`（入场 4H 柱计 `1`，每根有效 4H 柱递增 `1`）；每柱（含入场柱）严格按 **`SL → TP → 第 48 根 4H 收盘市价平仓(TIME_STOP)`** 顺序结算，8H 资金费准确核算至实际退出时刻；
  - 专项诊断必出：2021 单年拆分、`Daily ADX14 < 25` vs `>= 25` 盲区逐日盯市净贡献、互补腿与原生加密腿逐日收益相关系数，以及 `comp_blocked_native_count` / `comp_resized_native_count` 与机会成本。

### 3.2 中心与参数高原网格（12 点）
- **正式中心**：`(min_bi_delta=4, r_chop=0.0100, tp_r=1.50)`；
- **高原网格（12 个唯一参数点 = 1 中心 + 11 邻点，邻点通过门槛 `>= 8/11`）**：
  - `min_bi_delta ∈ {3, 4}` × `r_chop ∈ {0.0075, 0.0100}` × `tp_r ∈ {1.25, 1.50, 2.00}`。

---

## 4. Route C：`CHAN_US_OH_SYN`（`us_only`，闭合 `P0-04`, `P1-02`）与条件性 `ABC_COMBO`

### 4.1 三个正式中心（共 22 个唯一参数点 = 3 中心 + 19 邻点）

| 中心编号 | 机制定义（仅作用于美股原生 Engine A `source == "NATIVE"`） | 正式中心参数 | 唯一网格（点数 / 邻点门槛） | 专项附加与样本口径 |
| :--- | :--- | :--- | :--- | :--- |
| `C1_US_OH_FILTER` | 头顶中枢反压硬过滤：存在活跃中枢且多头 `close_b <= ZS.zg + pad * ATR14_b` 时跳过 | `(delta=4, pad=0.0)` | `delta ∈ {3, 4} × pad ∈ {-0.5, 0.0}`（4 点，需 `>= 2/3`） | 样本计 `BASE_A1` 真实成交中被过滤的独立生命周期数；输出 `Q4` 单笔最大贡献占比、Leave-One-Out 敏感性与年度集中度 |
| `C2_US_OH_TILT` | 头顶中枢反压温和降权（`pad=0.0`）：满足 `close_b <= ZS.zg` 时风险乘 `w_oh` | `(delta=4, w_oh=0.50)` | `delta ∈ {3, 4} × w_oh ∈ {0.40, 0.50, 0.65}`（6 点，需 `>= 4/5`） | 样本计实际数量变化生命周期数；必配固定缩放对照组 `{0.75×, 0.85×, 0.95×, 1.00×}`；输出 `Q4` 集中度与 Leave-One-Out |
| `C3_US_OH_PLUS_ZGSL` | 两段式严格互斥协同：存在活跃中枢时，若 `close_b <= ZS.zg` 执行反压分支（`FILTER` 或 `TILT50`）；若 `close_b > ZS.zg` 执行纯净支撑侧结构止损 `sl_cand = ZS.zg - beta * ATR14_b`（严格满足 `orig_sl < sl_cand <= close_b - 0.5 * ATR14_b`） | `(delta=4, mode=FILTER, beta=0.50)` | `delta ∈ {3, 4} × mode ∈ {FILTER, TILT50} × beta ∈ {0.25, 0.50, 0.75}`（12 点，需 `>= 8/11`） | ① `FIXED_QTY` 保持同过滤/降权/支撑止损条件仅支撑分支用 `orig_sd` 算仓位，四项归因之和严格等于净值差（`< 1e-6`），过滤项归 `path_residual` 并单列 `filtered_counterfactual_pnl_delta`（禁归入 `gap_reject`）；② 样本计过滤/降权/有效止损变更三者并集去重，**并强制分列 `overhead_branch_count` 与 `support_sl_branch_count`**；③ 输出相对单独 C1/C2/ZG 止损增量与 `Q4` Leave-One-Out |

### 4.2 条件性联合组合 `ABC_COMBO` 机械化裁决规则（闭合 `P0-04`）
**仅当** Route A、Route B、Route C 中有 **`>= 2`** 条路线（每条路线以至少有 1 个正式中心通过全部 6 条 `Complement-Go` 门禁计）过关时触发 `ABC_COMBO`，支持 `A+B / A+C / B+C / A+B+C` 全部 4 种形态；不足 2 条则写 `skipped_reason: "fewer_than_2_routes_passed"`：
1. **单路线选优与并列决胜（零二次调参）**：若某路线（如 Route C）有多个中心过关，取双短窗未舍入 `0.5 * (ΔCalmar_Q4_59 + ΔCalmar_PIT_59)` 最高者；若完全并列，依次按四联合窗 `ΔCalmar` 均值 → `PIT_59 ΔCalmar` → 中心名字典序决胜；
2. **A + C 美股共存严格隔离**：C（头顶中枢过滤/降权/支撑止损）**严格仅作用于原生 Engine A（`source == "NATIVE"`），严禁作用于 Route A 的 `CHAN_BEAR_COMP` 互补订单**；
3. **门禁 #2（组合多路线）**：必须同时满足全部入选路线各自的门禁 #2 专项要求；
4. **门禁 #5（组合单因子一阶邻域）**：冻结所有入选路线的正式中心，每次仅将 1 个入选路线替换为该路线自身网格中的 1 个邻点（其余入选路线保持正式中心不变），总组合邻点数 `N_combo = sum(N_neighbor_i)`，要求至少 `ceil(2 * N_combo / 3)` 个组合邻点在 `Q4_59` 与 `PIT_59` 双短窗同时满足 `ΔCalmar > 0`；
5. **完整复核**：完整执行双基线配对、受影响侧全部高摩擦压测（门禁 #3）、原生前 5% 赢家保护（门禁 #4）、5,000 次卡尔玛耦合抽样（门禁 #6），并单列相对最佳单路线的增量贡献。

---

## 5. 六条机械化 `Complement-Go` 门禁、精确数学口径与防篡改校验（闭合 `P0-03`, `P1-03`, `P1-04`）

### 5.1 统一未舍入浮点指标口径（闭合 `P1-03`）
**严禁直接读取 `cleanroom_core.summarize_curve()` 舍入后的 Sharpe / Calmar**，统一由 Phase 3 Stage 1 纯指标函数直接基于逐日净值曲线计算未舍入双精度浮点：
- `CAGR`：沿用现有 `d.metrics()` 未舍入结果；
- 年化因子：美股单腿 `252.0`，加密单腿与联合账户 `365.25`；
- `Sharpe`：日简单收益、无风险利率 `0.0`、总体标准差 **`ddof=0`**；零方差返回 `None` 并标记无有效统计证据（禁自动通过）；
- `Calmar`：未舍入 `CAGR_pct / MDD_pct`（`MDD_pct > 0`）；零回撤返回 `None` 标记无有效统计证据（禁自动通过）；
- 盲区逐日盯市损益与相关性：基于真实扣费/滑点/8H 资金费后的逐日盯市损益序列，无持仓日补 `0.0`，跨区间持仓的完整生命周期逐日损益归属其开仓触发时的盲区标签。

### 5.2 六条机械化 `Complement-Go` 门禁（未舍入浮点相对 `BASE_A1`）

| 门禁编号 | 核验维度 | 机械通过标准（相对 `BASE_A1`） |
| :--- | :--- | :--- |
| **门禁 #1** | 联合风险收益比（卡尔玛 / 夏普） | `>= 3/4` 联合窗（`Q4_59, PIT_59, Q4_89, PIT_89`）`ΔCalmar > 0`；`4/4` 联合窗 `ΔCalmar >= -0.03`；且 `Q4_59` 与 `PIT_59` 双短窗均严格满足 `ΔCalmar > +0.02`、`ΔSharpe > 0`、`ΔCAGR >= -0.20pp`、`ΔMDD <= +0.20pp` |
| **门禁 #2** | 长周期 / 样本外与盲区补位 | ① 受影响侧长周期/样本外（美股 `LEGACY_27Y`、加密 `OOS6`）满足 `ΔCalmar >= 0`（或同时 `ΔCAGR >= -0.30pp` 且 `ΔMDD <= +0.50pp`），未受影响侧单腿误差严格 `== 0.0`；② 盲区补位：Route A 须在 `Q4_NEW34` 与 `PIT_TOP30_27Y` 双池均满足 `Regime -1/1` 累计净贡献 `> 0`；Route B 须在 `CORE6` 满足 `ADX < 25` 净贡献 `> 0` 且与原生加密腿逐日收益相关系数 `< 0.35`（同步披露 `OOS6`）；Route C 须在 `LEGACY_27Y` 与 `PIT_TOP30_27Y` 均满足四大历史危机（2000–2002、2008、2020、2022）四窗等权平均回撤不恶化（`ΔAvg_Crisis_MDD <= 0`，缺窗报错） |
| **门禁 #3** | 高摩擦压测与熔断安全 | 受影响侧全部高摩擦场景（美股 4 场景、加密 2 场景）逐场景满足 `ΔCalmar > 0`，且新增硬熔断触发次数 `== 0` |
| **门禁 #4** | 原生主引擎保护 | 固定使用 `BASE_A1` 原生成交窗口（生命周期初始净值归一化），原生 `source == "NATIVE"` 前 5% 赢家总收益损失 `<= 5.0%` |
| **门禁 #5** | 样本门槛与邻域高原 | ① 样本数：Route A 在 `Q4` 与 `PIT` 均 `>= 20` 笔成交；Route B 在 `CORE6` `>= 20` 笔成交；Route C 须同时满足 `Q4 >= 10`、`PIT >= 20`、`LEGACY_27Y >= 20`（显式披露 `Q4` 小样本与 Leave-One-Out 敏感性）；② 邻域高原：至少 `ceil(2 * N_neighbor / 3)` 个邻点在 `Q4_59` 与 `PIT_59` 双短窗同时满足 `ΔCalmar > 0`（A `>= 5/7`、B `>= 8/11`、C1 `>= 2/3`、C2 `>= 4/5`、C3 `>= 8/11`） |
| **门禁 #6** | 5,000 次卡尔玛耦合块抽样（闭合 `P0-03`） | 新建专用 `compare_paths_calmar()`（`runs=5000, seed=20261213, block=30, horizon=1825`，2,159 日双腿无降档/无熔断原始日收益，共享抽样索引）：逐路径未舍入 `Calmar = CAGR_pct / MDD_pct`，零回撤/非有限路径记入 `invalid_zero_mdd_count`（禁除零/禁缩小分母 `5000`）；`Q4_59` 与 `PIT_59` 双池均满足 `ΔP50_Calmar > 0`、`ΔP99_MDD <= 0`（下标 `int(0.99*N)`）、`Δp_trip <= 0`（`mean(us_trip \| cr_trip)`）、`p_calmar_win = mean(Calmar_trial > Calmar_base) >= 65%`（单列 `p_tie`） |

### 5.3 五截点物理截断零前瞻与全量重放 `--verify`（闭合 `P1-04`）
- **5 截点原始输入物理截断**：美股 `2012-12-31` / `2022-06-30`、加密 `2023-06-30 23:59` / `2024-12-31 23:59` / `2024-06-15 12:00 UTC`，截断末柱严禁强平，断言截断前后净值、互补待执行队列、独立冷却、剩余持有期、冻结 TP、盲区流水最大误差严格 **`== 0.0`**。
- **独立 Schema（`schema_version: "chan_complement_phase3_v1"`）**：完整记录配置指纹、125 项原始数据与资金费指纹、42 个唯一网格点（已含 5 中心 + 37 邻点，双基线 84 实例 + 固定缩放对照组去重）、全部盲区/危机/赢家/归因/抽样与裁决明细。**`--verify` 必须从原始行情与资金费文件重新回放并独立重建证据与裁决**，逐项比对 JSON，拒绝缺项、重复键、非有限数或同步篡改。

---

## 6. 分阶段交付计划与可执行验收命令（闭合 `P1-05`）

### 6.1 分阶段交付边界
- **Stage 1（互补引擎 + 纯指标/卡尔玛抽样/6门禁裁决器 + 专项单测）**：
  - 交付 `backtest/chan_complement_engine.py`（或模块化拆分）与 `backtest/test_chan_complement_phase3.py`；
  - 将纯未舍入指标计算、`compare_paths_calmar()` 与 `Complement-Go` 6 门禁机械裁决器前移至 Stage 1；
  - 专项单测必须覆盖：`BASE_A1`/`BASE` 逐日误差 `== 0.0`、5 截点物理截断零前瞻、Route A 连续警戒日 `QQQ` 调仓与跨日不挤占/绝不卖 `QQQ`/杠杆 `<=1.0×`/同标的冲突/第 20 日 `SL→TP→TIME_STOP`、Route B 跨 UTC 日切换/`ADX == 25.0`/非有限 ADX/独立冷却隔离/原生 `DC40` 优先/第 48 根 `SL→TP→TIME_STOP`、Route C `C3` 互斥与 `FIXED_QTY` 四项恒等式、零回撤/零方差/空样本/非法 JSON、以及 `ABC_COMBO` 四种组合形态机械裁决。
- **Stage 2（全量矩阵认证脚本与 `--verify`）**：
  - 交付 `backtest/run_chan_complement_phase3_cert.py` 与 `backtest/results_chan_complement_phase3_cert.json`（`chan_complement_phase3_v1`）；
  - 完成 42 个唯一参数点双基线配对（84 实例去重）+ 固定缩放对照组 + 盲区/2021/四危机/Leave-One-Out/原生拒单机会成本诊断 + 条件性 `ABC_COMBO` + 5,000 次卡尔玛耦合抽样 + 全量原始行情重放 `--verify`。
- **Stage 3（全中文研究报告与实测交付）**：
  - 交付全中文终审报告 `docs/chan_complement_phase3_cert_20261227.md`（全部表格严格中文，显式披露 `Q4` 小样本、Leave-One-Out 敏感性与 `PIT_TOP30_27Y` 母池残余幸存者边界），并更新 `02_HANDOFF.md` 附全部实测命令与真实输出。

### 6.2 可执行验收命令（Worktree 内执行，闭合 `P1-05`）
```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py -v
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py --verify
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status fcdd5d5 HEAD
```
