# 立项规格书（01_SPEC · 冻结定稿版）：Track 1B — `H1` 回撤联动控仓版熊市黄金轮动洁净室认证

- **任务编号**：`20261222_track1b_h1_bear_gold`
- **立项日期**：`2026-12-22`
- **定稿依据**：已逐条吸纳第 1 轮设计文档审核报告 [01_DESIGN_REVIEW.md](01_DESIGN_REVIEW.md) 全部 5 项 `P0`（`P0-01..05`）、3 项 `P1`（`P1-01..03`）及 6 项 `P2`（`P2-01..06`）修订要求，现正式冻结。
- **研究溯源（修正自 `P1-03`）**：承接已双审归档的 [growth_frontier_cert_20261222.md](../../growth_frontier_cert_20261222.md)。前版 `T1_GOLD_EMA100` 在进攻轨中**仅通过红线 #6（高原 `8/11` 达标）**，而其余多项未过（`Q4_59 ΔMDD = +1.3553pp`、`PIT_59 ΔMDD = +0.3003pp`、`Q4` 赢家损伤 `5.6132%`、`Q4/PIT` 压力胜率 `77.90% / 68.76%`），并在 2001/2008 账户深水期触发新增 35% 熔断，且旧引擎先买 `QQQ` 后卖黄金导致深熊转强牛日资金闲置。本轮 `Track 1B` 提出**待验证假设**：在聚焦纯黄金的前提下，叠加 `H1_US` 回撤联动降档（`1.00 / 0.50 / 0.00`）、保守防御上限（`0.50`）与「先减黄金后买 `QQQ`」撮合顺序，能否显著改善回撤、熔断与赢家保护并跨越全部 7 条红线（注：隔夜跳空仍可能直接越过 35% 熔断线，不得假设必然零熔断）。
- **协同模式**：Neon + Astra 6.3 双系统五阶段闭环（Phase 1 纯只读洁净室研究，独立 Git Worktree `..\wt_track1b_h1_bear_gold`，分支 `feat/track1b-h1-bear-gold`；**零修改任何生产代码**）。

---

## 1. 数据基线与绝对禁改红线（采纳 `P0-04`, `P2-04`）

- **复用本地双审数据（严禁联网重抓）**：
  - `backtest/data/defensive_metals_27y/GOLD_27Y.csv`（6,608 条记录，起始日 `2000-08-30`，含 8 个交易日缺口，2000-01-01 至 2000-08-29 共 167 个美股交易日无黄金报价，维持现金）；
  - `backtest/data/defensive_metals_27y/raw_GLD.csv`（5,556 条记录，起始日 `2004-11-18`）；
  - `backtest/data/defensive_metals_27y/metadata.json`（运行与 `--verify` 时必须核验 `GOLD_27Y.csv` 与 `raw_GLD.csv` 的真实 SHA-256 与 `metadata.json` 一致）。
- **必须如实披露的数据边界（`P2-04`）**：报告中须明确披露 `2000-01-01 ~ 2000-08-29` 无黄金报价保持现金、早期 `GC=F` 存在 137 根 OHLC 异常（如 `open/close` 越界）以及 `PIT_TOP30` 仍基于固定 99 股母池的残余幸存者偏差。
- **绝对禁改红线**：严禁修改 `bot/`、`pine/`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/run_growth_frontier_cert.py`、`backups/`、`.env*`；禁止 `git push`、修改生产 VPS 或触发实盘下单；面向人的报告、交接单与 Markdown 表格统一使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 2. 独立开关接口与冻结三组基线对照（采纳 `P0-02`）

为杜绝与旧版 `Model.sweep` 混淆，新引擎必须采用三个显式布尔开关 `(a1_enabled: bool, use_t1b_order: bool, gold_enabled: bool)` 驱动策略路由：

1. **`BASE`** `=(False, False, False)`：1:1 复现 `cleanroom_core` 现网基准（逐日/逐4H/交易数/熔断/联合最大绝对误差严格 `== 0.0`）。
2. **`BASE_A1`** `=(True, False, False)`：1:1 复现已认证 `A1_US_150` 升级基线（误差严格 `== 0.0`，**7 条红线主对照**）。
3. **`BASE_A1_ORDER`** `=(True, True, False)`：**纯执行顺序归因对照**——开启 Track 1B 新开盘撮合分支，但关闭黄金交易（断言 `gold_trades == 0` 且实际经过新撮合分支），用于彻底分离「撮合顺序贡献」与「纯黄金配置贡献」。
4. **全部 3 个中心与 41 个非中心邻点（共 44 个网格点）**：均固定为 `(True, True, True)`（全部在 `A1_US_150` 基础上启用 Track 1B 撮合顺序与纯黄金轮动）。

---

## 3. 严格因果规则、开盘撮合顺序与 3 中心 / 44 点参数高原（采纳 `P0-03`, `P0-04`, `P1-01`, `P2-05`）

### 3.1 严格因果信号与缺报价规则（`P0-04`）
- **因果隔离**：交易日 `t` 开盘仅允许使用严格 `< t` 的黄金收盘价、`EMA_L`、波动率与宏观状态 `regime / sh_frac`；当日开盘价 `open_t` 仅用于当日开盘估值与开盘撮合成交，当日收盘价 `close_t` 仅用于收盘盯市估值，绝不参与当日开盘决策。
- **趋势过滤**：仅当黄金前一日（严格 `< t` 最近有效交易日）收盘 `prev_close > prev_ema` 时允许建仓/持有；若 `prev_close <= prev_ema`（含 `==`）或 `EMA_L` 尚未预热（有效收盘数 `< L`），趋势信号严格为 `False`。
- **波动率公式（`VOLCAP`）**：`gold_vol20_ann = pop_std(最近 20 个有效简单收益率) * sqrt(252)`（总体标准差 `ddof=0`），需至少 **21 个有效收盘价**方可计算；样本不足时回退 `vol_scale = 1.0`。
- **缺报价日处理**：若交易日 `t` 在黄金序列中无有效报价（如 `2000-01-01 ~ 2000-08-29` 或 8 个缺口日）：
  - 持仓市值按前一有效收盘价盯市估值；
  - **严禁虚构当日成交**（无论买入、减仓或强平均跳过，记录待强平状态）；
  - 待下一个恢复有效报价的交易日开盘时，立即按当时最新信号与强平规则执行成交。

### 3.2 开盘资金撮合顺序与死区/清仓优先级（`P0-03`, `P1-01`）
在 `use_t1b_order == True` 时，交易日 `t` 开盘严格按以下 **7 步顺序** 执行，全程保证 `cash >= 0`、`总市值 <= 1.0 × eq`、闲置现金生息绝不计入黄金市值：

1. **开盘净值与回撤快照**：按当日各标的开盘价（缺报价黄金按前一有效收盘价）计算总净值 `eq_open`（含现金、卫星、`QQQ`、黄金）及开盘回撤 `dd_open = 1.0 - eq_open / peak_eq`（基于截至 `t-1` 的 `peak_eq`）。
2. **35% 永久熔断检查**：若触发或已锁存 35% 熔断，立即清仓可交易黄金与 `QQQ`（**豁免 5% 死区**），按实收现金入账。
3. **旧卫星跳空止损**：按原引擎规则执行旧卫星开盘跳空止损，释放现金。
4. **新卫星建仓（卫星绝对优先）**：若当前现金不足以覆盖新卫星建仓（含买入费滑），**先卖出可交易黄金腾资（豁免 5% 死区）**，仍不足再卖出 `QQQ` 腾资（豁免 5% 死区）；若资金仍不足则按可用现金等比/上限截断。
5. **计算自由净值 `free_eq`、`H1` 黄金降档系数与先卖/先减黄金**：
   - `free_eq = max(0.0, eq_after_sat - sat_mv)`（死区分母统一为 `free_eq`，若 `free_eq <= 0` 则不买不卖，仅允许强制清仓）；
   - `def_h1_mult = 1.0 if dd_open < 0.15 else (0.5 if dd_open < 0.22 else 0.0)`；
   - **强制归零条件（豁免 5% 死区，目标黄金市值 `raw_gold_tgt = 0.0`）**：满足以下任一条件即强平可交易黄金——(a) 强牛 `regime == 2`（即使同时处于 H1）；(b) 35% 熔断锁存；(c) `H1` 二档 `dd_open >= 0.22`；(d) 黄金趋势失效（`prev_close <= prev_ema` 或未预热）；(e) `T1B_GOLD_H1_BEAR_ONLY` 退出深熊（`regime != -1`）。
   - **关键改进（先减黄金再买 `QQQ`）**：凡当日黄金目标市值 `raw_gold_tgt < current_gold_mv` 且黄金可交易时，**在 `QQQ` 调仓前先执行黄金卖出/减仓**，使释放的现金立即可供第 6 步买入 `QQQ`：
     - 若触发上述「强制归零条件」，**豁免 5% 死区**全额清仓；
     - 若为非强制减仓（如 `H1` 一档 `15% ≤ dd_open < 22%` 降档至 `0.50×`、或 `VOLCAP` 波动率抬升导致的下调），**遵循普通 5% 死区**（`|raw_gold_tgt - current_gold_mv| > 0.05 * free_eq` 时执行减仓，明确 `H1` 一档与 `VOLCAP` 减仓均不豁免 5% 死区，消除口径歧义 `P1-01`）。
6. **`QQQ` 核心底仓调仓**：使用第 5 步卖出黄金后的**实际到账现金**重新计算可用购买力，按现网 `QQQ` 目标比例与 5% 死区执行买入或卖出。
7. **黄金买入/加仓**：若 `raw_gold_tgt > current_gold_mv` 且黄金可交易，先将目标市值截断为 `capped_gold_tgt = min(raw_gold_tgt, max(0.0, free_eq - qqq_actual_mv))`；若 `capped_gold_tgt - current_gold_mv > 0.05 * free_eq`，按 `min(capped_gold_tgt - current_gold_mv, cash / (1.0 + fee + slip))` 执行买入。

> **交易成本与诊断统计（`P2-05`）**：常规单边成本 `5+5bp = 10bp`；高摩擦压测包含美股全腿 `5+15bp`、`10+10bp` 及黄金 `10+15bp`。引擎必须输出诊断字段：首次熔断日期（`first_trip_date`）、触发熔断时黄金市值（`gold_mv_at_trip`）、`H1` 一档降档次数、`H1` 二档强平次数及按原因分类的黄金卖出次数统计（`breaker / regime_bull / h1_tier2 / ema_exit / bear_exit / sat_funding / rebalance_trim`）。

### 3.3 3 个预注册中心候选与 44 点参数高原
1. **`T1B_GOLD_H1_TWO_STATE`**（两态早警+深熊 · H1 联动黄金）：
   - `regime <= 1` 且趋势有效时：`raw_gold_tgt = free_eq * (1.0 - sh_frac) * def_mult * def_h1_mult`；
   - **中心**：`(L=100, def_mult=0.50)`；
   - **高原（16 点，15 个非中心邻点，过关线 `10/15`）**：`L ∈ {50, 100, 150, 200} × def_mult ∈ {0.30, 0.40, 0.50, 0.60}`。
2. **`T1B_GOLD_H1_BEAR_ONLY`**（仅深熊 · H1 联动黄金）：
   - 仅 `regime == -1`（`sh_frac = 0.0`）且趋势有效时：`raw_gold_tgt = free_eq * def_mult * def_h1_mult`；
   - **中心**：`(L=100, def_mult=0.50)`；
   - **高原（16 点，15 个非中心邻点，过关线 `10/15`）**：`L ∈ {50, 100, 150, 200} × def_mult ∈ {0.30, 0.40, 0.50, 0.60}`。
3. **`T1B_GOLD_H1_VOLCAP`**（两态 · H1 联动 + 20 日波动率控仓黄金）：
   - 在 `T1B_GOLD_H1_TWO_STATE` 基础上叠加 `vol_scale = min(1.0, vol_tgt / max(gold_vol20_ann, 1e-6))`，`raw_gold_tgt = free_eq * (1.0 - sh_frac) * def_mult * vol_scale * def_h1_mult`；
   - **中心**：`(L=100, def_mult=0.50, vol_tgt=0.15)`；
   - **高原（12 点，11 个非中心邻点，过关线 `8/11`）**：`L ∈ {50, 100, 150, 200} × vol_tgt ∈ {0.12, 0.15, 0.18}`（固定 `def_mult=0.50`）。

---

## 4. 分腿拆分收益 5,000 次耦合块抽样协议（采纳 `P0-01`, `P2-03`）

为解决旧抽样器无法独立表达黄金 `1.00/0.50/0.00` 与非黄金 `1.00/0.65/0.35` 两套 `H1` 规则的问题，本轮冻结**分腿日收益拆分耦合抽样算法**：
1. **无预锁存 `raw=True` 独立起跑**：美股腿自 `2021-01-01` 独立建账起跑，关闭历史 `H1` 与 35% 熔断（`raw=True`），每日输出精确可加的两列收益：`r_us_non_gold`（卫星 + `QQQ` + 闲置现金贡献）与 `r_us_gold`（黄金持仓收益 + 黄金交易成本贡献），断言每日满足 `abs((r_us_non_gold + r_us_gold) - r_us_total) < 1e-12`；加密腿同步零差异、闲置生息为零（`P2-03`）。
2. **路径内独立分腿降档与再平衡**：使用与 `20261222_growth_frontier_cert` 相同的共享种子 `seed=20261213`、30 天块采样 1,825 天 × 5,000 条路径。在每条路径的每日 `d` 中，根据路径实时美股回撤 `dd_us`：
   - 若已触发 `dd_us >= 0.35`，锁存美股熔断（后续收益清零）；
   - 否则分别施加 `m_core = 1.0 if dd_us < 0.15 else (0.65 if dd_us < 0.22 else 0.35)` 于 `r_us_non_gold`，以及 `m_gold = 1.0 if dd_us < 0.15 else (0.50 if dd_us < 0.22 else 0.00)` 于 `r_us_gold`（即 `r_us_eff = m_core * r_us_non_gold + m_gold * r_us_gold`），并耦合加密腿 `H1a`（`18%/28%`）与 `H5b` `65/35 ±8%` 跨赛道再平衡。
3. **边界披露与人工路径单测**：报告必须如实披露该算法属于「日频分腿收益线性缩放近似」（不重算块边界处的跨日黄金腾资摩擦），不得夸大为逐笔撮合重放；单测必须人工构造跨越 `15% / 22% / 35%` 的合成路径，验证 `r_us_non_gold` 与 `r_us_gold` 各自独立降档、无重复降档且 35% 正确锁存。

---

## 5. 7 条预注册机械红线与双基线晋级布尔表达式（采纳 `P0-02`, `P0-05`）

> 所有判定均基于**未舍入原始浮点值**；任何缺失字段、空样本、重复邻点或 `NaN/Inf` **一律直接判 `FAIL`**（严禁缺字段默认 0 或跳过）。联合账户 `2018`（8.9Y）与 `2021`（5.9Y）独立建账，闲置现金生息仅作用于美股前一期闲置现金（加密生息为 `0`）。

| 红线 | 进攻型机械判据（相对 `BASE_A1`） | 防守型机械判据（相对 `BASE_A1`） |
| :--- | :--- | :--- |
| **#1 `65/35` 联合** | `Q4_59` 与 `PIT_59` 联合 `ΔCAGR ≥ +0.30pp` 且 `ΔMDD ≤ +0.20pp`；`Q4_89` 与 `PIT_89` 联合 `ΔCAGR ≥ 0.00pp`；且美股 `2%` 闲置生息口径下两池 `5.9Y` 均 `ΔCAGR > 0.00pp`；加密腿严格零差异（`max_abs_diff == 0.0`） | `Q4_59` 与 `PIT_59` 联合 `ΔMDD ≤ -1.00pp` 且 `ΔCAGR ≥ -0.30pp`；`Q4_89` 与 `PIT_89` 联合 `ΔMDD ≤ -0.50pp` 且 `ΔCAGR ≥ -0.30pp`；且美股 `2%` 闲置生息口径下两池 `5.9Y` 同标准达标；加密腿严格零差异 |
| **#2 长周期 `LEGACY_27Y`** | `LEGACY_27Y` 单腿 `ΔCAGR ≥ 0.00pp`、`ΔMDD ≤ +0.50pp` 且**实测美股腿熔断次数 `trips <= base_trips`**（严禁新增熔断） | `LEGACY_27Y` 单腿 `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp` 且 **`trips <= base_trips`** |
| **#3 高摩擦全组（6 组）** | 美股 `Q4/PIT` × (`5+15bp`、`10+10bp`、黄金 `10+15bp`) 共 6 组全部满足 `ΔCAGR > 0.00pp` 且 **`trips <= base_trips`** | 6 组全部满足 `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp` 且 **`trips <= base_trips`** |
| **#4 去偏差 `PIT` + 原生 `GLD`** | `PIT_TOP30_27Y` 单腿 `ΔCAGR > 0.00pp` 且 **`trips <= base_trips`**；`PIT_59` 联合过 #1；**原生 `GLD` 独立段（`2005-01-03 ~ 2026-12-07`，`Q4` 与 `PIT` 两池）均必须 `trips <= base_trips`（一票否决）** | `PIT_TOP30_27Y` 单腿 `ΔMDD ≤ -0.50pp`、`ΔCAGR ≥ -0.30pp` 且 **`trips <= base_trips`**；`PIT_59` 联合过 #1；**原生 `GLD` 两池均必须 `trips <= base_trips`（一票否决）** |
| **#5 前 5% 卫星大赢家保护** | 固定 `BASE_A1` 原生前 `K = max(1, ceil(0.05 * N))` 赢家窗口集合（按 `symbol/dir/engine` 聚合，漏单计 0），损伤率 `L_winner = 1 - Σg_X / Σg_B ≤ 5.0%`（`Q4` 与 `PIT` 均达标） | 同左（`L_winner ≤ 5.0%`） |
| **#6 参数高原** | 中心通过，且**不含中心点**的非中心邻点在两池 `5.9Y` 联合均 `ΔCAGR > 0.00pp` 的票数达到 **`10/15`**（`TWO_STATE` / `BEAR_ONLY`）或 **`8/11`**（`VOLCAP`）；禁止中心计票、禁止跨轨拼接 | 中心通过，且不含中心点的非中心邻点在两池 `5.9Y` 联合均 `ΔMDD < 0.00pp` 且 `ΔCAGR ≥ -0.50pp` 的票数达到 **`10/15`** 或 **`8/11`** |
| **#7 5,000 次耦合压测** | `Q4_59` 与 `PIT_59` 均满足 `p_win ≥ 85%`、`ΔP99_MDD ≤ 0.00pp`、`Δp_trip ≤ 0.00pp` | 两池均满足 `ΔP50_MDD ≤ -0.50pp`、`ΔP95_MDD ≤ -0.50pp`、`ΔP99_MDD ≤ -0.50pp`、`Δp_trip ≤ 0.00pp` 且中位年化损失 `≤ 0.30pp` |

### 唯一双基线最终晋级布尔表达式（`P0-02`）
- `offense_go = all(g1..g7_offense vs BASE_A1) and all(delta_cagr vs BASE_A1_ORDER > 0.0 across {Q4_59, PIT_59, Q4_89, PIT_89} × {cash_rate=0%, cash_rate=2%})`
- `defense_go = all(g1..g7_defense vs BASE_A1) and all(delta_mdd vs BASE_A1_ORDER < 0.0 and delta_cagr vs BASE_A1_ORDER >= -0.30pp across {Q4_59, PIT_59, Q4_89, PIT_89} × {cash_rate=0%, cash_rate=2%})`
- **`final_go = offense_go or defense_go`**（同时在报告中并列披露相对 `BASE`、`BASE_A1` 与 `BASE_A1_ORDER` 的全套增量）。

---

## 6. 交付物、结果 Schema、`--verify` 与验收命令（采纳 `P1-02`, `P2-01`, `P2-02`, `P2-06`）

### 6.1 单阶段交付清单（内部按「引擎+单测 → 正式矩阵 → `--verify` 独立复核」三步执行）
1. `backtest/run_track1b_h1_bear_gold.py`：完整研究引擎 + 正式结果生成 + `--verify` 只读完整性校验器。
   - **JSON Schema（`backtest/results_track1b_h1_bear_gold.json`）**：必须包含 `meta`（含 `GOLD_27Y.csv` / `raw_GLD.csv` SHA-256 与共享抽样索引指纹）、`baselines`（`BASE`, `BASE_A1`, `BASE_A1_ORDER`）、`centers`（3 个中心完整指标、6 组高摩擦、原生 `GLD` 段、`LEGACY_27Y`、`PIT_TOP30_27Y`、4 大危机切片、诊断统计、前 5% 赢家窗口、5,000 次分腿抽样摘要）、`plateau`（精确 41 个非中心邻点，零重复）、`verdicts`（每中心进攻/防守双轨 7 条红线布尔值、双基线归因检查、`offense_go`、`defense_go`、`final_go`）。
   - **`--verify` 校验要求**：独立校验数据文件 SHA-256、三基线齐全且 `BASE_A1_ORDER.gold_trades == 0`、41 个非中心邻点无遗漏无重复、全量数值有限、**独立重算**所有相对 `BASE_A1` / `BASE_A1_ORDER` 增量、高原票数与 `offense_go / defense_go / final_go` 并核对与 JSON 内记录严格一致。
2. `backtest/test_track1b_h1_bear_gold.py`：**严禁依赖预先存在的正式 JSON**（所有 `--verify` 拒绝测试使用临时合成 JSON），必须覆盖：
   - `BASE` 与 `BASE_A1` 零误差复现，以及 `BASE_A1_ORDER` 真实经过新撮合分支且 `gold_trades == 0`；
   - **4 截点物理截断防前瞻**（`2003-06-30`、`2005-06-30`、`2012-12-31`、`2022-06-30`：逐日净值、现金、黄金持仓与成交误差严格 `== 0.0`）；
   - **篡改当日收盘价不影响当日开盘决策**对抗测试；
   - **开盘撮合顺序测试**：深熊转强牛先卖黄金再买 `QQQ`（无半仓闲置）、同日新卫星抢资先卖黄金再卖 `QQQ`、现金耗尽与高摩擦资金守恒（`cash >= 0`）；
   - **边界与死区测试**：`dd_open` 位于 `15%`、`22%`、`35%` 精确等值及两侧边界；5% 死区精确等值及两侧边界（验证二档强平/强牛/熔断/EMA 跌破豁免死区，而一档降档与 `VOLCAP` 下调遵循 5% 死区）；`Close == EMA`、未预热、缺报价日盯市不虚构成交并在恢复报价首日强平；
   - **分腿耦合抽样测试**：`r_us_non_gold + r_us_gold == r_us_total`（`< 1e-12`），以及人工构造跨越 `15% / 22% / 35%` 的路径验证分腿独立降档无重复降档；
   - **`--verify` 拒绝测试**：删基线、篡改胜率、篡改熔断数、遗漏/重复邻点、伪造 `final_go=True` 均返回非零退出码。
3. `backtest/results_track1b_h1_bear_gold.json`：全量认证结果。
4. `docs/track1b_h1_bear_gold_cert_20261222.md`：全中文终审报告（含三基线拆解表、3 中心 7 红线逐条明表、4 大危机切片、原生 `GLD`、诊断统计、局限性披露与明确 `Go / No-Go` 裁决）。
5. `docs/dev_loop/20261222_track1b_h1_bear_gold/02_HANDOFF.md`：如实记录改动白名单、实测命令与逐命令退出码/输出摘要、遗留假设。

### 6.2 验收命令与新增文件白名单（`P2-06`）
在 Worktree 根目录（`d:\WORKING\wt_track1b_h1_bear_gold`）依次执行，**每条命令必须检查 `$LASTEXITCODE -eq 0`**：
```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_track1b_h1_bear_gold.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_track1b_h1_bear_gold.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_track1b_h1_bear_gold.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
**允许新增/修改的文件白名单**（除此之外不得改动任何仓库文件）：
- `backtest/run_track1b_h1_bear_gold.py`
- `backtest/test_track1b_h1_bear_gold.py`
- `backtest/results_track1b_h1_bear_gold.json`
- `docs/track1b_h1_bear_gold_cert_20261222.md`
- `docs/dev_loop/20261222_track1b_h1_bear_gold/02_HANDOFF.md`
