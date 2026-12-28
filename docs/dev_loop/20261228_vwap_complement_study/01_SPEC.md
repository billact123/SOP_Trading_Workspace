# 立项规格书（01_SPEC · 终版冻结 v2）：双锚点 VWAP 机构成本均值回归互补研究与四合一纯 OHLCV 只读特征归因

- **任务编号**：`20261228_vwap_complement_study`
- **定稿日期**：`2026-12-28`（已全量采纳并闭环程序员 R1 全部 **`3 P0 + 5 P1`** 冻结为 `v2`；按老法师全局审查 R1 [03_GLOBAL_REVIEW_ELDER.md](./03_GLOBAL_REVIEW_ELDER.md) `P1-01` 增补 `v2.1`：授权向根目录 `.gitattributes` 追加 1 行 `backtest/results_vwap_complement_cert.json text eol=lf`，严禁改动既有 4 行）
- **协同模式**：Neon High（立项/架构设计/分阶段与全局验收） ↔ Astra 6.3 High（只读设计审核/分阶段 Worktree 编码与自测） ↔ Astra 6.3 XHigh（第四阶段洁净室独立并行复核）
- **隔离 Worktree 与分支策略**：
  - 隔离 Worktree：`D:\WORKING\wt_vwap_complement`
  - 研究分支：`feat/vwap-complement-study`（自 `origin/feat/rt19-sfp-complement @ 3440f6b` 拉出）
  - 保持主仓 `D:\WORKING\SOP_Trading_Workspace`（`main @ 1de7852`）、`bot/`、`pine/` 及全部已有回测引擎与历史认证结果零改动
  - 第四阶段老法师全局复核基线：`-BaseRef origin/feat/rt19-sfp-complement`
- **解释器与数据约定**：
  - 统一复用主仓虚拟环境 `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`
  - **本课题 VWAP 新研究、指标、单测与离线认证 100% 纯离线日线（美股 `1D`）与 `4H`（加密）OHLCV + 资金费率，零分钟线依赖，零外部网络请求**（历史兼容回归 `test_rt19_sfp_complement.py` 作为独立历史测试套单独核验，不在新研究路径中读取任何分钟线目录）

---

## 1. 背景、定位与不可违背红线

### 1.1 研究定位（承接前两期互补研究）
前两期互补研究（Phase 3 纯缠论互补 `docs/chan_complement_phase3_cert_20261227.md` 与 `Rt19FSDQ` 加密插针假突破互补 `docs/rt19_sfp_complement_cert_20261227.md`）均已完成双审闭环（`P0=0, P1=0`，均维持现网主基准 `BASE_A1` 不变），并沉淀了三项关键经验：
1. 互补研究坚持「**取长补短、零改动现网主引擎 `BASE_A1` 核心交易逻辑、只读复用 `backtest/chan_complement_engine.py` 与 `backtest/chan_complement_gates.py` 的 `Complement-Go` 六门禁与隔离协议**」；
2. 加密侧低 ADX 补位须防长持仓与双槽挤占原生 `DC40` 趋势大单（Phase 3 Route B `cap=2, hold=48` 在 `CORE6/OOS6` 分别阻挡 `37/28` 笔原生单；RT19 单槽短持仓虽少挤槽但纯价格插针本身负期望）；
3. 美股侧闲置现金补位（Route A）必须严格执行「原生优先 → 核心 `QQQ` 调仓 → 互补仅用剩现金且绝不卖 `QQQ` 融资」，并控制小风险预算防高摩擦下触发新增硬熔断。

本课题聚焦**纯日线 / 4H OHLCV 零重绘机构成本锚定回归**，同步完成一项低成本**四合一纯 OHLCV 只读特征体检**：
- **核心主任务**：双锚点 VWAP（日历锚定 vs 精简波段锚定）× 双触发模式（偏离带回归 vs 40 柱滚动 POC 回归）在美股 27 年与加密 6 年上的全套 `Complement-Go` 六门禁离线认证；
- **附带任务**：对现网 `BASE_A1` 原生信号及本轮 VWAP 回归互补信号做四合一零重绘只读特征归因（Liquidity Void、修复版有界 PVI/NVI、教科书 3 行严格因果 NR7、美股动态 PIT 等权 P&F 广度 BPI），并在控制既有动量/`RS63`/波动率后检验独立增量。

### 1.2 双基线、真实数据边界与禁改红线（闭合 `P0-02`, `P0-03`, `P1-05`）
- **双基线**：
  - `BASE_A1`（唯一官方签发主基准，含美股吊灯 `1.5×ATR` 封顶）；
  - `BASE`（纯配对对照，仅作敏感性参考，不签发门禁）；
  - 两者六条单腿（`Q4_NEW34`, `CRASHED_50`, `LEGACY_27Y`, `PIT_TOP30_27Y`, `CORE6`, `OOS6`）与四个联合窗（`Q4_59`, `PIT_59`, `Q4_89`, `PIT_89`，双基线合计 `20` 项校验）必须对照独立洁净室参考实现逐日复现，最大误差严格 **`== 0.0`**。
- **已实测核验的原始数据边界**：
  - 美股 1D：`Q4_NEW34` / `CRASHED_50`（`2017-01-03` 至 `2026-12-07`），`LEGACY_27Y` / `PIT_TOP30_27Y`（`2000-01-03` 至 `2026-12-07`；须显式披露 `PIT_TOP30_27Y` 仍存在 99 股母池残余幸存者偏差）；零量柱：`AMDUSDT`（1）、`TDOCUSDT`（1）、`GILDUSDT`（4）。
  - 加密 4H：
    - `CORE6`（`2021-01-01` 至 **`2026-12-03 03:59:59.999 UTC`** 最后实际收盘柱，**按原始资金费率 CSV 实际时间戳在区间 `(entry_ms, exit_ms]` 逐笔结算，取消固定 8H 假设**——实测 `SOLUSDT` 存在 `101` 次相邻资金费间隔 `< 6H`）；
    - `OOS6`（`2018-01-01` 至 `2020-12-31`，保留 2017 预热，沿用每 8H `0.01%` 合成资金费；实测研究期内含 `80` 根交易所停机非标准短柱，其中 `38` 根后紧跟准点次柱；零量柱：`BTCUSDT` 1、`ETHUSDT` 1）；
    - 加密排期与次柱准点检验统一采用 `t == o.time + d.H4`（`open_ms + 14_400_000`），信号归因严格绑定真实 `b.close_ms`；末日严格按最后实际收盘柱截止，绝不补齐不存在行情。
- **未受影响侧独立重跑硬性要求（闭合 `P0-03`）**：
  - 严禁直接复用基线账户、净值数组或账本对象来冒充误差 `0.0`；
  - 允许从原始数据独立重跑一次未受影响侧账户供同基线、同市场参数点共享，但必须强制断言 `trial_leg is not base_leg`、`trial_leg["_eq"] is not base_leg["_eq"]` 且 `max_error == 0.0`；单测须注入微小偏差（如 `1e-9`）验证门禁与认证立即报错失败。
- **明确不做（Non-Goals）**：
  - 绝不修改现网主引擎任何开仓信号、初始止损、吊灯封顶、`U1/U4/C1/C3/H1/H5b` 或 `QQQ` 核卫规则；
  - 四合一特征仅做**纯只读探索性归因体检**，严禁新增开仓腿、严禁修改原生或互补仓位与滤网，严禁将探索性显著性直接推导为实盘硬滤网；
  - 美股现货严禁做空；`BPI` 广度特征仅适用于美股 `1D`，加密侧显式标记跳过（`skipped_reason="us_only_breadth"`）。
- **绝对禁改红线**：
  - 严禁修改 `bot/`、`pine/`、`backups/`、任何 `.env*`、主仓 `main`、以及已有冻结源码：`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/chan_fib_core.py`、`backtest/pure_chan_signals.py`、`backtest/chan_complement_engine.py`、`backtest/chan_complement_gates.py`、`backtest/rt19_sfp_detector.py`、`backtest/rt19_sfp_engine.py`、`backtest/run_chan_complement_phase3_cert.py`、`backtest/run_rt19_sfp_complement_cert.py`；
  - 严禁执行 `git push`、合并 `main`、触碰 VPS 或触发实盘下单；
  - 面向人汇报文档与 Markdown 表格统一使用中文（标的代码、代码标识符与原始文件名除外），核心结论与术语配大白话说明并保留精确数字与口径。

---

## 2. 核心主任务技术规范：双锚点 VWAP 机构成本均值回归互补

### 2.1 真实累积成交量加权 VWAP 与标准差 $\sigma$（禁 EWMA 近似）
- **典型价**：$TP_t = (H_t + L_t + C_t) / 3$；
- **单柱有效成交量**：若 `math.isfinite(volume_t)` 且 `volume_t > 0` 则 $v_t = \text{volume}_t$，否则 $v_t = 0.0$；
- **数值稳定累积加权均价与方差（West/Welford 增量公式，严禁 EWMA 近似）**：
  对当前活跃锚定区间 $[a, t]$（含端点）：
  - 若 $v_j > 0$：
    $$V_j = V_{j-1} + v_j, \quad \delta = TP_j - \mu_{j-1}, \quad \mu_j = \mu_{j-1} + \frac{v_j}{V_j}\delta, \quad M2_j = M2_{j-1} + v_j \cdot \delta \cdot (TP_j - \mu_j)$$
    有量柱计数 `vol_bars += 1`；
  - 若 $v_j == 0$：$V_j, \mu_j, M2_j$ 与 `vol_bars` 均不变（零量死柱不得伪造预热柱数）；
  - 当 $V_t > 0$ 时：$\text{VWAP}_t = \mu_t$，$\sigma_t = \sqrt{\max(0.0, M2_t / V_t)}$；当 $V_t == 0$ 时两者均为 `NaN`。

### 2.2 两种严格因果锚定方式（闭合 `P1-02` `anchor_id` 口径）
- **`anchor_id` 唯一语义**：无活跃锚点时为 `-1`；首个锚点为 `0`；**同一锚定周期内每柱保持不变，仅在发生日历重置或波段方向翻转确认时严格 `+1`**。
1. **锚点 1：`CALENDAR`（日历锚定，源自 AlgoAlpha `djJpJ9BP` 修正版，禁 Session 日线每柱重置）**
   - **美股 `1D`**：
     - `QUARTER`（季度初首交易日重置：`(bar["year"], (bar["month"] - 1) // 3)` 相对前柱变化时 `anchor_id += 1`, `a = i`）；
     - `MONTH`（月初首交易日重置：`(bar["year"], bar["month"])` 变化时 `anchor_id += 1`, `a = i`）；
   - **加密 `4H`**：
     - `MONTH`（UTC 自然月首根 4H 柱重置：`(dt_utc.year, dt_utc.month)` 变化时 `anchor_id += 1`, `a = i`）；
     - `WEEK`（UTC ISO 自然周首根 4H 柱重置：`dt_utc.isocalendar()[:2]` 变化时 `anchor_id += 1`, `a = i`，周一 `00:00 UTC` 归新周）。
2. **锚点 2：`SWING`（精简波段锚定，源自 Zeiierman `K0dz3kws` 去参精华）**
   - 单一尺度参数 `swing_len`（美股 1D 中心 `20`，邻域 `{15, 20, 30}`；加密 4H 中心 `30`，邻域 `{20, 30, 42}`）；
   - **严格因果滚动极值翻转规则**（对应 `highestbars` / `lowestbars` 零重绘语义）：
     - `i < swing_len - 1` 时无活跃锚点（`anchor_id = -1`, `vwap = sigma = NaN`）；
     - `i >= swing_len - 1` 时，在已收盘窗口 $W_i = [i - L + 1, i]$ 内寻找最高价索引 `idx_hi` 与最低价索引 `idx_lo`（**并列极值取最近索引**，即最大索引）；
     - 瞬时方向判定：
       - 若 `high[i] == max_high(W_i)` 且 `low[i] > min_low(W_i)` → `cand_dir = +1`；
       - 若 `low[i] == min_low(W_i)` 且 `high[i] < max_high(W_i)` → `cand_dir = -1`；
       - 若同柱同时创 $L$ 柱新高与新低（外包吞没柱）或均未创新极值 → `cand_dir = 0`（保持原方向，不抖动）；
     - **首次确立与翻转确认**：
       - 若此前尚无方向且 `cand_dir != 0`，或 `cand_dir != 0 and cand_dir != cur_dir`：
         - 确立新方向 `cur_dir = cand_dir`，`anchor_id += 1`，`confirm_idx = i`；
         - 历史波段极值起点：`cur_dir == +1` 取 `a = idx_lo`；`cur_dir == -1` 取 `a = idx_hi`；
         - **仅在确认柱 `i` 及之后生效**：从 `a` 至 `i` 按 2.1 精确累积计算 `(V, mu, M2, vol_bars)` 得到确认柱 `i` 的 $\text{VWAP}_i, \sigma_i$；
         - **绝不回写历史**：索引 `< i` 的历史 `vwap/sigma/anchor_id` 与历史信号完全冻结不可变；
       - 若未翻转且已有活跃波段锚点：在当前锚点累积状态上增量并入第 `i` 柱 `(TP_i, v_i)`（`anchor_id` 不变）。

### 2.3 两条互补触发模式（收盘确认、次柱开盘成交，闭合 `P1-02` POC 细节）
1. **模式 A：`BAND`（偏离带回归）**
   - 干净网格：$k \in \{1.5, 2.0, 2.5\}$（中心 $k = 2.0$）；上带 $U_t = \text{VWAP}_t + k\sigma_t$，下带 $L_t = \text{VWAP}_t - k\sigma_t$；
   - **防跨锚假回归硬约束**：要求 $t \ge 1$、**`anchor_id[t] == anchor_id[t-1] >= 0`**，且第 $t-1$ 柱与第 $t$ 柱**均满足 2.4 锚点预热护栏**；
   - **做多触发（美股纯多 / 加密多头）**：$C_{t-1} < L_{t-1}$ 且 $L_t \le C_t < \text{VWAP}_t$；
   - **做空触发（仅加密对称做空）**：$C_{t-1} > U_{t-1}$ 且 $\text{VWAP}_t < C_t \le U_t$。
2. **模式 B：`POC`（滚动量价 POC 回归，源自 AlgoAlpha `2lxxivm3`）**
   - 滚动窗口：`poc_len`（中心 `40` 柱，邻域 `{30, 40, 60}`），等宽价格分箱数 `poc_bins = 24`（消融 `{16, 32}`）；
   - **确定性滚动 POC 唯一算法（窗口 $[t - \text{poc\_len} + 1, t]$）**：
     - 需 $t \ge \text{poc\_len} - 1$；
     - **零量柱隔离**：仅取窗口内有效有量柱（$v_j > 0$）计算价格极值 $P_{\min} = \min_{v_j > 0} L_j$、$P_{\max} = \max_{v_j > 0} H_j$；若无有量柱或 $P_{\max} \le P_{\min}$，则 $\text{POC}_t = \text{NaN}$；
     - 将 $[P_{\min}, P_{\max}]$ 均匀划分为 $B$ 个箱，箱宽 $\Delta = (P_{\max} - P_{\min}) / B$，箱边界 $b_m = P_{\min} + m\Delta$（$m = 0 \dots B$）；
     - 对每根有量柱 $j$：
       - 若 $H_j > L_j$：将 $v_j$ 按区间重叠比例 $\max(0.0, \min(H_j, b_{m+1}) - \max(L_j, b_m)) / (H_j - L_j)$ 分配至各箱 $m$；
       - 若 $H_j == L_j$（平价柱）：采用**左闭右开 $[b_m, b_{m+1})$、仅右端点 $P_{\max}$ 归入 $B-1$**，即 $m = \min(B - 1, \max(0, \lfloor (C_j - P_{\min}) / \Delta \rfloor))$，将全部 $v_j$ 归入箱 $m$；
     - 选累积量最大箱 $m^*$（浮点精确并列取箱中心最接近当前柱 $TP_t$ 者，仍并列取较小箱索引），$\text{POC}_t = P_{\min} + (m^* + 0.5)\Delta$；
   - **触发条件**：要求第 $t$ 柱满足 2.4 锚点预热护栏且 $\text{POC}_{t-1}, \text{POC}_t$ 均有限：
     - **做多触发（美股纯多 / 加密多头）**：$C_t < \text{VWAP}_t$ 且 $C_{t-1} \le \text{POC}_{t-1}$ 且 $C_t > \text{POC}_t$；
     - **做空触发（仅加密对称做空）**：$C_t > \text{VWAP}_t$ 且 $C_{t-1} \ge \text{POC}_{t-1}$ 且 $C_t < \text{POC}_t$。

### 2.4 必须前置闭合的 4 项工程护栏（闭合 `P1-01`）
1. **护栏 1 · 锚点预热与离散度**：
   - 锚定区间内有效有量柱数 `vol_bars_in_anchor >= min_warmup_bars`（美股 `1D` 中心 `5`、消融 `10`；加密 `4H` 中心 `10`、消融 `5`）；
   - 且 $\sigma_t > 0.25 \cdot \text{ATR14}_t$（要求 `ATR14_t` 有限且 `> 0`，`close_t > 0`）；
   - **美股互补标的池硬约束（闭合 `P1-01`）**：沿用现网原生 `us_signal()` 与 `d.pit_top30` 一致的正股池口径——要求 `i >= 200`、`ATR14_t / close_t >= 0.025`，**统一排除 `QQQUSDT`、`etf_inv` 与 `etf_pos`**（避免杠杆 ETF 损耗与 `QQQ` 核心仓重叠，保证 `Q4_NEW34` 与 `PIT_TOP30_27Y` 同质可比）。
2. **护栏 2 · 最小回归空间（信号柱 + 成交开盘双检）**：
   - 信号柱收盘距锚定 VWAP 同向空间：$\text{side} \cdot (\text{VWAP}_t - C_t) \ge 0.5 \cdot \text{ATR14}_t$；
   - 次柱开盘成交价 `ent` 复检剩余回归空间：$\text{side} \cdot (\text{VWAP}_t - \text{ent}) \ge 0.25 \cdot \text{ATR14}_t$（不满足按 `gap_past_vwap_tp` 拒单）；
   - 初始止损距离沿用 `[0.5, 5.0] × ATR14_t` 护栏及跳空穿损拒单。
3. **护栏 3 · 真实硬止损、固定信号时刻 VWAP 止盈与严格结算顺序**：
   - 初始硬止损：`sl = close_t - side * sl_atr * ATR14_t`（主网格 `sl_atr ∈ {1.5, 2.0}`，中心 `1.5`）；不继承原生 `3.5×ATR` 追踪止损；
   - 固定止盈目标：`tp_price = VWAP_t`（严格冻结信号柱收盘时刻值）；
   - 时间止损：`max_hold_bars`（美股 1D 中心 `15` 交易日，消融 `{10, 20}`；加密 4H 中心 `24` 根 4H 柱，消融 `{12, 36}`）；
   - **入场柱起逐柱严格结算顺序**：**① `SL_GAP`（开盘穿损按开盘价） → ② `SL_HIT`（盘中触损按 `cur_sl`） → ③ `TP`（开盘越过按开盘价，盘中触及按 `tp_price`） → ④ `TIME_STOP`（第 `max_hold_bars` 根有效柱收盘价平仓）**；
   - 特别澄清边界：若某柱开盘已越过止盈且盘中反抽打到止损（或同柱同时触损与触盈），按上述硬顺序先判开盘穿损 → 盘中触损 → 止盈（与 `prev.exit_price` 保持完全一致的保守止损优先原则）；
   - 加密资金费截止时刻：开盘跳空（`SL_GAP` 或开盘已越过 `TP`）按 `b.open_ms`，盘中触价与 `TIME_STOP` 按 `b.close_ms`。
4. **护栏 4 · 互补场景隔离、独立订单标识与冷却（闭合 `P1-01`）**：
   - **美股线（沿用 Phase 3 Route A 隔离协议）**：
     - 订单标识：**必须保留 `eng = "A"`**（确保底层 `d.settle()` 走美股现货结算分支），同时以独立 **`source = "VWAP_US_COMP"`** 区分原生仓；
     - 场景双检：信号日与成交开盘日均须满足 `prior_regime ∈ {-1, 1}`（默认 `BEAR_AND_WARN`；消融测 `BEAR_ONLY` 仅 `-1`）；
     - 严格撮合顺序：原生美股买单（保留原卖 QQQ 融资）→ 核心 `QQQ` 调仓（保留正常核心减仓，卖侧不扣减互补仓、买侧不超剩现金）→ 互补 VWAP 买单（**仅用剩余现金，绝不卖 `QQQ` 融资**）；
     - 独立互补槽位 `cap_comp_us = 2`（消融 `1`），不计入原生 4 槽与原生同行业计数；单笔风险 `r_comp ∈ {0.0050, 0.0075}` × `H1_US`（中心 `0.0050`，严格 `<= 1.75% × H1_US`）；硬断言 `cash >= 0.0` 且现货无杠杆；
     - **新增美股独立实成交冷却**：分离 `last_native` 与 `last_comp`，美股互补冷却 `3` 个交易日，**仅实成交更新，拒单不更新**；同日多候选按标的代码升序确定性竞争；
   - **加密线（沿用 Phase 3 Route B + RT19 防挤槽协议）**：
     - 订单标识：`source = "VWAP_CR_COMP"`, `eng = "VWAP"`；
     - 场景双检：信号柱 $t$ 与紧邻次根 4H 柱（`t_next == o.time + d.H4`）均须满足 `math.isfinite(day_adx14)` 且 `day_adx14 < 25.0` 且非 UTC 周末；缺准点次根直接拒单；
     - 严格让位原生 `DC40`/`V6`：原生先选、先排队、先撮合；严禁同标的重仓；
     - 防挤槽独立互补槽位：中心 **`cap_comp_cr = 1`**（消融测 `2`），嵌套在全局 3 槽 / `3.0×` 开仓名义杠杆 / `0.714×Equity` 单笔名义额上限内；单笔风险 `r_comp ∈ {0.0050, 0.0075}` × `C1_BTCVOL_HIGH` × `C3_SHORT_RISK_085` × `H1a`（中心 `0.0075`，严格 `<= 1.43% × H1a`）；独立冷却 `4` 根 4H 柱（仅实成交更新，拒单不更新）；同柱多候选按标的代码升序竞争。

### 2.5 8 个正式中心、240 主网格、44 消融与 `US_CR_COMBO`（闭合 `P0-01`）
在 `backtest/vwap_complement_engine.py` 新建独立 `VwapParams`、`VwapCombo`、`VWAP_CENTERS`、`vwap_neighbors()`、`select_vwap_combo()`（绝不修改旧 `CENTERS` 或冻结模块）：

| 正式中心编号 | 市场 | 锚定方式 | 触发模式 | 中心参数 | 主高原邻域网格（唯一点数 / 邻点数 / 通过门槛） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `VWAP_US_CAL_BAND` | 美股 1D | 日历 | 模式 A 偏离带 | `QUARTER, k=2.0, sl=1.5, r=0.50%` | `{MONTH, QUARTER} × {1.5, 2.0, 2.5} × {1.5, 2.0} × {0.50%, 0.75%}`（24 / 23 / `>=16`） |
| `VWAP_US_SWING_BAND` | 美股 1D | 精简波段 | 模式 A 偏离带 | `L=20, k=2.0, sl=1.5, r=0.50%` | `{15, 20, 30} × {1.5, 2.0, 2.5} × {1.5, 2.0} × {0.50%, 0.75%}`（36 / 35 / `>=24`） |
| `VWAP_US_CAL_POC` | 美股 1D | 日历 | 模式 B 滚动 POC | `QUARTER, poc=40, sl=1.5, r=0.50%` | `{MONTH, QUARTER} × {30, 40, 60} × {1.5, 2.0} × {0.50%, 0.75%}`（24 / 23 / `>=16`） |
| `VWAP_US_SWING_POC` | 美股 1D | 精简波段 | 模式 B 滚动 POC | `L=20, poc=40, sl=1.5, r=0.50%` | `{15, 20, 30} × {30, 40, 60} × {1.5, 2.0} × {0.50%, 0.75%}`（36 / 35 / `>=24`） |
| `VWAP_CR_CAL_BAND` | 加密 4H | 日历 | 模式 A 偏离带 | `MONTH, k=2.0, sl=1.5, r=0.75%` | `{WEEK, MONTH} × {1.5, 2.0, 2.5} × {1.5, 2.0} × {0.50%, 0.75%}`（24 / 23 / `>=16`） |
| `VWAP_CR_SWING_BAND` | 加密 4H | 精简波段 | 模式 A 偏离带 | `L=30, k=2.0, sl=1.5, r=0.75%` | `{20, 30, 42} × {1.5, 2.0, 2.5} × {1.5, 2.0} × {0.50%, 0.75%}`（36 / 35 / `>=24`） |
| `VWAP_CR_CAL_POC` | 加密 4H | 日历 | 模式 B 滚动 POC | `MONTH, poc=40, sl=1.5, r=0.75%` | `{WEEK, MONTH} × {30, 40, 60} × {1.5, 2.0} × {0.50%, 0.75%}`（24 / 23 / `>=16`） |
| `VWAP_CR_SWING_POC` | 加密 4H | 精简波段 | 模式 B 滚动 POC | `L=30, poc=40, sl=1.5, r=0.75%` | `{20, 30, 42} × {30, 40, 60} × {1.5, 2.0} × {0.50%, 0.75%}`（36 / 35 / `>=24`） |

- **主网格合计**：`4 × 24 + 4 × 36 = 240` 个唯一参数点（含 `8` 正式中心 + `232` 主邻点）；
- **日历副周期完整诊断（`4` 项，直接复用对应主网格点）**：美股 `MONTH`（`CAL_BAND` / `CAL_POC`）与加密 `WEEK`（`CAL_BAND` / `CAL_POC`）在其余参数保持中心值时，额外产出完整单腿与四联合窗诊断，实现「美股 Month vs Quarter、加密 Week vs Month、日历 vs 波段、偏离带 vs POC」全维同台对照；
- **单变量消融（合计 `44` 点，不入 Gate 5 邻点投票）**：
  - 美股 BAND 2 中心各 `5` 项（`min_warmup=10`、`max_hold ∈ {10, 20}`、`cap_comp=1`、`scope="BEAR_ONLY"`），美股 POC 2 中心再加 `poc_bins ∈ {16, 32}` 各 `7` 项（美股合计 `24`）；
  - 加密 BAND 2 中心各 `4` 项（`min_warmup=5`、`max_hold ∈ {12, 36}`、`cap_comp=2`），加密 POC 2 中心再加 `poc_bins ∈ {16, 32}` 各 `6` 项（加密合计 `20`）；
- **条件跨赛道组合 `US_CR_COMBO` 与唯一邻域构造（闭合 `P0-01`）**：
  - 仅当美股侧 `>= 1` 个正式中心**且**加密侧 `>= 1` 个正式中心各自通过全部 6 道门禁时触发；各侧按 `(-0.5*(Q4_59 + PIT_59), -mean_4w, -PIT_59, code)` 择优 1 个拼装 `US_CR_COMBO`；否则记录 `skipped_reason = "fewer_than_2_markets_passed"`；
  - 组合邻域沿用 Phase 3 单侧变化、另一侧固定的规则：
    - 日历 + 日历：`23 + 23 = 46` 邻点，最低通过 `ceil(2*46/3) = 31` 票；
    - 日历 + 波段：`23 + 35 = 58` 邻点，最低通过 `ceil(2*58/3) = 39` 票；
    - 波段 + 波段：`35 + 35 = 70` 邻点，最低通过 `ceil(2*70/3) = 47` 票；
  - 组合须同时通过两侧样本门槛、两侧盲区约束及全部 `6` 项高摩擦情景（美股 4 + 加密 2）。

### 2.6 `Complement-Go` 六门禁裁决（只读复用 `chan_complement_gates.py`）
通过适配对象 `SimpleNamespace(a=us_params, b=cr_params, c=None)` 只读调用 `chan_complement_gates.py` 的参数无关基础函数（`metrics` / `joint_gate` / `long_gate` / `sample_gate` / `path_gate` / `coupled_calmar` / `strict_json`），全部差值相对 **`BASE_A1`** 未舍入浮点判定：
1. **门禁 #1（联合表现）**：`>= 3/4` 联合窗 `ΔCalmar > 0`，`4/4 >= -0.03`；`Q4_59` 与 `PIT_59` 双短窗均 `ΔCalmar > +0.02`、`ΔSharpe > 0`、`ΔCAGR >= -0.20pp`、`ΔMDD <= +0.20pp`；
2. **门禁 #2（长期/样本外与盲区专项）**：
   - 美股中心：`LEGACY_27Y` 满足 `ΔCalmar >= 0`（或 `ΔCAGR >= -0.30pp` 且 `ΔMDD <= +0.50pp`），独立重跑加密两单腿误差 `== 0.0`；`Q4_NEW34` 与 `PIT_TOP30_27Y` 盲区逐日盯市净贡献均 `> 0`；
   - 加密中心：`OOS6` 满足 `ΔCalmar >= 0`（或 `ΔCAGR >= -0.30pp` 且 `ΔMDD <= +0.50pp`），独立重跑美股四单腿误差 `== 0.0`；`CORE6` 低 ADX 逐日盯市净贡献 `> 0` 且与原生加密腿日收益相关系数 `< 0.35`（同步披露 `OOS6`、`2021` 单年拆分、原生挤槽次数与可匹配机会成本）；
3. **门禁 #3（高摩擦与零新增硬熔断）**：美股四情景（`Q4/PIT × {5+15bp, 10+10bp}`）或加密两情景（`SL40`, `SL20+EX10`）均 `ΔCalmar > 0` 且零新增硬熔断；
4. **门禁 #4（原生前 5% 赢家保护）**：固定 `BASE_A1` 同池全部原生已平仓按 `net/equity` 排序的前 5% 赢家窗口，六池窗口损失率均 `<= 5.0%`；
5. **门禁 #5（样本量与邻域高原）**：美股 `Q4_NEW34 >= 20` 且 `PIT_TOP30_27Y >= 20` 笔互补成交；加密 `CORE6 >= 20` 笔互补成交；邻点完整无重复不混入消融点，且 `Q4_59` 与 `PIT_59` 双短窗同时 `ΔCalmar > 0` 的票数 `>= ceil(2 * N_neighbors / 3)`；
6. **门禁 #6（五年卡尔玛耦合块抽样）**：`runs=5000, seed=20261213, block=30, horizon=1825, input_days=2159`（关闭降档与熔断的原始双腿日收益），`Q4_59` 与 `PIT_59` 双池均满足 `ΔP50_Calmar > 0`、`ΔP99_MDD <= 0`、`Δp_trip <= 0`、`p_calmar_win >= 65%`、`invalid_zero_mdd_count == 0`。

---

## 3. 附带任务技术规范：四合一纯 OHLCV 只读特征归因（闭合 `P1-02`, `P1-03`）

### 3.1 归因样本账本与统计门槛唯一口径
- **组 1（现网 `BASE_A1` 原生信号）**：读取 `BASE_A1` 基线账本——美股四池 `source == "NATIVE" and eng == "A"`；加密两池按 `eng == "DC"`、`eng == "V6"` 与 `ALL_NATIVE` 分别体检；
- **组 2（本轮 VWAP 互补信号）**：读取对应正式中心在 **`BASE_A1` 配置下的试验账本**中 `source in ("VWAP_US_COMP", "VWAP_CR_COMP")` 的实成交订单；
- **收益 R 与赢家分离口径**：归因收益严格使用已平仓单的 `R = net / used`（`used > 0`）；期末未平仓单列 `open_count` 不混入 R 分布；特征预热缺失单列 `na_count` 不混入有效分母；原生组命中前 5% 赢家固定沿用 `BASE_A1` 全池原生已平仓按 `net / equity` 排序母集（互补组非原生，记 `top5_native_overlap = null`）；
- **门槛口径**：`>= 20` 笔归因报告门槛按**已平仓有效笔数（`closed_valid >= 20`）**判定（不足 20 笔仍披露计数并标 `below_min_closed_20`）；FWL 偏回归按 `closed_valid >= 30` 判定。

### 3.2 四项零重绘特征唯一公式
1. **特征 1 · Liquidity Void（Zeiierman `q1hXS0v6`，86 行纯净公式）**：
   - 防零量下限：$v_t = \max(\text{volume}_t, 10^{-12})$（非有限或 `<= 0` 亦钳位至 $10^{-12}$，单独披露 `vol_floored_count`）；
   - $vs_t = \ln(v_t) - \ln(\text{SMA}(v, 30)_t)$（`t < 29` 记 `NaN`）；$r_t = \ln(C_t / C_{t-1})$（`t < 1` 记 `NaN`）；
   - 60 柱滚动总体 Z-Score（`ddof=0`，标准差 `<= 1e-12` 记 `NaN`）：$z_{\text{vol}, t}$（自 `t >= 88` 起有效）、$z_{\text{ret}, t}$（自 `t >= 60` 起有效）；
   - 相对交易方向 `d ∈ {+1, -1}` 分层：`LV_SAME`（$z_{\text{vol}, t} \le -0.5$ 且 $d \cdot z_{\text{ret}, t} \ge +1.5$）、`LV_OPPOSITE`（$z_{\text{vol}, t} \le -0.5$ 且 $d \cdot z_{\text{ret}, t} \le -1.5$）、**参考组 `LV_NONE`**（其余有效柱）；连续归因变量：$f_{\text{LV}, t} = \mathbb{I}(z_{\text{vol}, t} \le -0.5) \cdot (d \cdot z_{\text{ret}, t})$（同步披露 $z_{\text{vol}, t}$）。
2. **特征 2 · 修复版有界 PVI/NVI 聪明钱量能分离（AlgoAlpha `WBJhew74`）**：
   - 递推公式：初值 `PVI[0] = NVI[0] = 1000.0`；有效量 $v_t = \text{volume}_t$ 若有限且 `> 0` 否则 `0.0`；对 $t \ge 1$（$C_{t-1}, C_t > 0$）：
     - 若 $v_t > v_{t-1}$：$\text{PVI}_t = \max(10^{-6}, \text{PVI}_{t-1} \cdot (C_t / C_{t-1}))$，$\text{NVI}_t = \text{NVI}_{t-1}$；
     - 若 $v_t < v_{t-1}$：$\text{NVI}_t = \max(10^{-6}, \text{NVI}_{t-1} \cdot (C_t / C_{t-1}))$，$\text{PVI}_t = \text{PVI}_{t-1}$；
     - 若 $v_t == v_{t-1}$（含连续零量）：两者均不变；
   - Wilder 14 周期 RMA RSI 唯一定义：索引 `0..13` 记 `NaN`；索引 `14` 种子 `avg_u = mean(u[1..14])`, `avg_d = mean(d[1..14])`；后续 `avg_u = (13*avg_u + u_t)/14`, `avg_d = (13*avg_d + d_t)/14`；`avg_u == 0 and avg_d == 0` 设 `50.0`，`avg_d == 0` 设 `100.0`，否则 `100 - 100/(1 + avg_u/avg_d)`；
   - **主有界形式**：$\text{SM\_DIFF}_t = (\text{srsi}_t - \text{drsi}_t)/100 \in [-1, +1]$；**对照有界形式**：$\text{SM\_RATIO}_t = (\text{srsi}_t + 10)/(\text{drsi}_t + 10) \in [10/110, 11.0]$；
   - 方向对齐分层：`SM_ALIGNED`（$d \cdot \text{SM\_DIFF}_t \ge +0.10$）、**参考组 `SM_NEUTRAL`**（$|d \cdot \text{SM\_DIFF}_t| < 0.10$）、`SM_ADVERSE`（$d \cdot \text{SM\_DIFF}_t \le -0.10$，并附 `SM_ALIGNED` vs `SM_ADVERSE` 头对头差）；连续变量：$d \cdot \text{SM\_DIFF}_t$（附 $d \cdot \ln(\text{SM\_RATIO}_t)$）。
3. **特征 3 · 教科书 3 行严格因果 NR7 缩波标记（严禁 `a8pEQinU` 同柱前瞻 Bug）**：
   - $\text{range}_t = H_t - L_t$；索引 `0..5` 记 `None/NaN`（排除有效分母）；
   - 索引 $t \ge 6$：零振幅柱（`range_t <= 0`）计入 `zero_range_count` 且 `NR7_t = False`；否则 `NR7_t = (range_t < min(range[t-6..t-1]))`（前提前 6 柱均 `> 0`，否则 `False`），同时记录平手 `range_t == min(...)` 次数；
   - `NR7_IN_3` 仅在 `t >= 8` 有效（`[t-2, t]` 三柱均已过预热），任一柱 `NR7 == True` 则为 `True`，`t < 8` 记 `None/NaN`；分层对比 `NR7` vs **参考组 `NON_NR7`**（及 `NR7_IN_3` vs `NON_NR7_IN_3`）。
4. **特征 4 · 美股动态 PIT 等权 P&F 广度 BPI（LonesomeTheBlue `Q36kvzsh`，仅限美股 `1D`）**：
   - **主广度池**：当日在池 `PIT_TOP30_27Y`（严格复用 `d.pit_top30(symbols, ds)`，每年首个 `QQQ` 交易日重平衡，成交额窗口 `[i-126, i)`）；**副对照池**：`Q4_NEW34` 正股成分（排除 `QQQUSDT`、`etf_inv`、`etf_pos`，与 `PIT_TOP30_27Y` 严格同质）；
   - **单股全历史 P&F 状态机（对数 `1.08%` 格 / `3` 格反转，不随换池重置）**：
     - $\delta = \ln(1.0108)$；从首根有效正收盘柱起设 `b0 = floor(ln(C_0)/δ)`，`b_min = b_max = b0`, `col = None`, `prev_x_top = None`, `prev_o_bot = None`, `bullish = None`（`bp_ready = False`）；
     - 待确立期：`g_up = floor(ln(C_t)/δ)`、`g_dn = ceil(ln(C_t)/δ)`；若 `g_up >= b_min + 3`（且 `g_up - b_min >= b_max - g_dn`）确立 `col = +1, col_ext = g_up`；否则若 `g_dn <= b_max - 3` 确立 `col = -1, col_ext = g_dn`；否则更新 `b_max = max(b_max, g_up)`、`b_min = min(b_min, g_dn)`；
     - 已确立期同向延伸优先于反转：`col == +1` 先判 `g_up > col_ext` 更新，否则判 `g_dn <= col_ext - 3` 反转为 `col = -1, prev_x_top = col_ext, col_ext = g_dn`；`col == -1` 对称；每柱更新后判双顶/双底：`col == +1 and prev_x_top is not None and col_ext > prev_x_top` → `bullish = True`；`col == -1 and prev_o_bot is not None and col_ext < prev_o_bot` → `bullish = False`；
   - **等权 Raw BPI 与 P&F BPI（`2.0` 格 / `3` 格即 `6.0%` 反转）**：
     - 缺行情成分股当日不计入有效分母 $U_d^*$（保留旧状态直至新收盘）；$|U_d^*| < 10$ 时当日 `raw_bpi = NaN`，且 P&F BPI 状态机保持冻结直至恢复有效日；
     - 对有效 `Raw_BPI` 序列运行线性 `2.0` 格 / `3` 格反转状态机，维护 `bpi_col ∈ {+1, -1}`、`last_o_min_raw`（最近 `O` 柱最低 `Raw_BPI`）与 `turn_age`（距最近 `O→X` 反转交易日数）；
   - **唯一互斥分层优先级（`20` 日窗口包含当柱 `[d-19, d]`）**：
     1. `BPI_PANIC_TURN`：`bpi_col == +1` 且 `last_o_min_raw <= 30.0` 且 `turn_age <= 5`；
     2. `BPI_TOP_DIV`：`QQQ_close[d] >= max(QQQ_close[d-19..d])` 且 `max(Raw_BPI[d-19..d]) >= 70.0` 且（`Raw_BPI[d] <= max(Raw_BPI[d-19..d]) - 6.0` 或 `bpi_col == -1`）；
     3. `BPI_LOW_30`：`Raw_BPI[d] <= 30.0`；
     4. `BPI_HIGH_70`：`Raw_BPI[d] >= 70.0`；
     5. **参考组 `BPI_MID`**：其余有效日（预热或有效股不足记 `WARMUP_NA`）；
   - **严格因果消费双口径**：主口径对应成交日 `entry_date` 消费昨日已收盘 `BPI_{signal_date}`；保守稳健口径消费 `BPI_{signal_date - 1}`（两口径均过物理截断 `0.0` 误差核验）。

### 3.3 控制既有因子后的独立增量检验唯一算法（闭合 `P1-03`）
1. **单变量分组置换检验**：统计量 `mean_R(group) - mean_R(reference)`，`runs = 5000, seed = 20261228`，`p_perm = (1 + hits) / 5001`（任一组为空或零方差返 `None`）；
2. **FWL 偏回归 + HC3 + Freedman-Lane 置换 + BH-FDR**：
   - 控制矩阵 $X_{\text{ctrl}}$（严格取信号柱 $t$ 收盘）：
     - 美股：`RS63_t = u.close[i]/u.close[i-63] - 1.0 - spy_r63[ds]`、`ATRP_t = u.atr14[i]/u.close[i]`、`trend_dist_t = (u.close[i] - u.ema50[i])/u.atr14[i]`；
     - 加密：`d * cd.rs63[i]`、`cd.atr14[i]/cd.b4h[i].close`、`btc_atrp[utc_key]`、`cd.day_adx14[i]`；
   - 样本量 `closed_valid < 30`、完整设计矩阵 $Z = [1, X_{\text{ctrl}}^{\text{std}}, f^{\text{std}}]$ 不满秩、$\max_i h_{ii} \ge 1 - 10^{-12}$ 或残差标准差 `<= 1e-12` 时返回 `status = "insufficient_sample"` 或 `"degenerate"` 并将检验值置 `null`；
   - **HC3 使用完整设计矩阵 $Z$ 的杠杆值 $h_{ii}$**，报告 `r_partial`、`beta_raw`、`beta_std`、`t_hc3`；
   - **Freedman-Lane 残差置换（`runs = 5000, seed = 20261228`）**：对 $e_R = (I - P_X) y$ 置换得 $y^* = \hat{y}_X + \pi(e_R)$，再投影得 $e_{y^*} = (I - P_X) y^*$，计算 `p_perm_partial = (1 + count(|r*| >= |r_partial|)) / 5001`；
   - **BH-FDR**：对组 1（原生）与组 2（VWAP 互补）两大家族的可检 FWL 主检验分别做标准 Benjamini-Hochberg 校正输出 `q_bh` 与检验族大小 `M`；
   - **同日相关性稳健性检查**：对可检样本额外按交易日（美股日 / 加密 UTC 日）聚合日均 R 后复跑 FWL，标注同日多标的重叠影响。

---

## 4. 6 截点物理截断、`vwap_complement_v1` Schema 与 `--verify`（闭合 `P0-02`, `P1-04`）

- **6 截点物理截断（24 组中心组合，误差严格 `== 0.0`）**：
  - 美股 2 截点：`2012-12-31`、`2022-06-30` × 4 个美股正式中心（`8` 组，在 `PIT_TOP30_27Y` 上重建净值、队列、冷却、持仓、剩余持有期、冻结 VWAP 止盈、流水及四合一特征含 PIT/Q4 BPI）；
  - 加密 `OOS6` 1 截点：`2019-12-31 23:59 UTC`（`+59_999 ms`）× 4 加密正式中心（`4` 组）；
  - 加密 `CORE6` 3 截点：`2023-06-30 23:59 UTC`（`+59_999 ms`）、`2024-06-15 12:00 UTC`（**`-1 ms` 排除新开柱与整点资金费**）、`2024-12-31 23:59 UTC`（`+59_999 ms`）× 4 加密正式中心（`12` 组）；
  - **独立缓存红线**：物理截断必须清空/隔离指标缓存并从截断后的原始 OHLCV 与资金费独立重建，严禁截取全量指标结果充当重建证据。
- **`vwap_complement_v1` Schema 完整性与防篡改硬契约（闭合 `P1-04`）**：
  - 顶级结构：`schema`（`"vwap_complement_v1"`）、`config`（源文件与 `125` 份原始输入文件 SHA-256、采样索引 SHA-256、全部参数配置）、`baselines`（`BASE_A1` 与 `BASE` 共 `20` 项单腿/联合窗 `0.0` 误差核验）、`trials`（`BASE_A1` 完整 `8` 中心 + `232` 主邻点 + `44` 消融 + `4` 日历副周期完整诊断；`BASE` 配对对照包含 `8` 中心完整单腿/联合窗 + `4` 日历副周期 + `232` 邻点短窗对比，不做高摩擦/抽样/截断）、`verdicts`（8 中心门禁裁决）、`combo`（`US_CR_COMBO` 裁决或 `skipped_reason`）、`truncations`（`24` 组 `0.0` 误差）、`attribution`（四合一分层、FWL/HC3/Freedman-Lane/BH-FDR/日聚合稳健性）；
  - 严格 JSON：`strict_json` 禁止重复键与非有限浮点，预热/奇异/不可检统一序列化为 `null` 并附原因字段；
  - `--verify` 从原始行情与资金费全量独立重放重建整份证据与裁决，并校验全部硬计数（`8 / 240 / 232 / 44 / 4 / 125 / 20 / 24`）及未受影响侧对象独立性，拒绝缺项、重复邻点、伪造裁决或篡改输入/重算摘要后的伪造。

---

## 5. 文件清单与细化分阶段交付计划（采纳阶段细分建议）

### 5.1 新增文件白名单（零改动已有文件）
| 文件路径 | 操作类型 | 核心职责 |
| :--- | :--- | :--- |
| `backtest/vwap_complement_indicators.py` | 新增 | 真实累积 Welford VWAP/σ（`CALENDAR`/`SWING`）、40 柱滚动 POC、四合一零重绘特征（含 PIT/Q4 P&F BPI）、隔离键缓存 |
| `backtest/vwap_complement_engine.py` | 新增 | 美股/加密 VWAP 互补回放引擎、8 中心/240 网格/44 消融、`judge_vwap()`/`select_vwap_combo()`、四合一 FWL/HC3/Freedman-Lane/BH-FDR 归因 |
| `backtest/run_vwap_complement_cert.py` | 新增 | 全量离线认证、`6` 截点 `24` 组物理截断、`--verify` 独立全量重放校验 |
| `backtest/test_vwap_complement.py` | 新增 | 单元、边界、因果截断、门禁与防篡改回归测试 |
| `backtest/results_vwap_complement_cert.json` | 新增 | 冻结离线认证产物（`vwap_complement_v1`） |
| `docs/vwap_complement_cert_20261228.md` | 新增 | 全中文终审研究报告（大白话结论 + 精确表格与口径） |
| `docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md` | 新增 | 各阶段实测交接单 |
| `.gitattributes` | 追加 1 行（v2.1 授权） | 仅追加 `backtest/results_vwap_complement_cert.json text eol=lf` 锁定跨平台 LF 检出，严禁改动既有 4 行 |

### 5.2 分阶段实施与验收节点
- **Stage 1（纯 OHLCV 指标模块 + 第一批单测）**：
  - 交付 `backtest/vwap_complement_indicators.py` 与 `backtest/test_vwap_complement.py`（第一批）：覆盖 Welford 精确对比暴力公式、同柱外包/并列极值/连续零量/跨锚假回归、`MONTH/QUARTER/WEEK` 重置、`SWING` 不回写、POC 平价柱内部边界与零量剔除、Liquidity Void `vol==0` 防 NaN、PVI/NVI 零除保护与 Wilder RSI、NR7 前 6 柱/零振幅/因果防前瞻、PIT BPI 单股全历史递推与 `t-1` 双口径及 `|U_d^*|<10` 状态冻结。
- **Stage 2A（回放引擎核心 + 隔离护栏 + 2A 单测）**：
  - 交付 `vwap_complement_engine.py` 回放核心：双基线 `0.0` 复现、未受影响侧独立对象重建与注入偏差报错测试、4 项工程护栏（含 `gap_past_vwap_tp` 拒单）、入场柱同触 SL/TP 与开盘越 TP 后反抽触 SL 优先级、美股 `eng="A"` / 绝不卖 QQQ / `cash>=0` / 排除 `etf_pos` / 跨年 PIT 换池 / 缺次日行情 / 3 日实成交冷却（拒单不更新）、加密真实短柱 / 周五跨周末 / 跨 UTC 日 ADX 变化 / 实际资金费 `(entry_ms, exit_ms]`。
- **Stage 2B（240 网格 / 44 消融 / 六门禁 / `US_CR_COMBO` / 6 截点物理截断 + 2B 单测）**：
  - 补全 `vwap_complement_engine.py` 矩阵与裁决层：8 中心、`judge_vwap()`、`select_vwap_combo()` 与组合邻域（46/58/70 通过与跳过双分支）、重复邻点/混入消融拦截、6 截点 `24` 组独立缓存重建 `0.0` 误差校验。
- **Stage 2C（四合一 FWL 归因 + 全量离线认证脚本与 `--verify` + 2C 单测）**：
  - 补全四合一分层、FWL/HC3/Freedman-Lane/BH-FDR/日聚合稳健性（含奇异矩阵与解析验算测试），交付 `run_vwap_complement_cert.py` 生成并 `--verify` 通过 `results_vwap_complement_cert.json`（含防篡改单测）。
- **Stage 3（全中文终审研究报告与实测封口）**：
  - 交付 `docs/vwap_complement_cert_20261228.md`（全中文大白话 + 精确表格：8 中心六门禁、美股 Month/Quarter 与加密 Week/Month 同台对照、日历 vs 波段与偏离带 vs POC 横评、盲区净贡献与原生挤槽/机会成本、四合一归因与控制既有因子后的 FWL/HC3/FDR/日聚合稳健性及全部边界披露），封口 `02_HANDOFF.md`。

---

## 6. 可执行验收命令与通过标准（Worktree 内执行，闭合 `P1-05`）

```powershell
# 1. 新研究纯离线单测与认证（零分钟线依赖）
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py --verify

# 2. 历史兼容全量回归（独立核验旧测试套无破坏）
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v

# 3. 边界与白名单审计（同时检查已提交、暂存、工作区及未跟踪文件）
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status origin/feat/rt19-sfp-complement
git diff --name-status origin/feat/rt19-sfp-complement HEAD
git ls-files --others --exclude-standard
```

- **通过判据**：
  1. 上述全部测试、认证生成与 `--verify` 退出码均为 `0`，旧测试套全绿无回归；
  2. 双基线 `20` 项与未受影响侧独立重跑误差严格 `== 0.0`，`6` 截点 `24` 组物理截断误差严格 `== 0.0`；
  3. 严守禁改红线：`git diff --name-status origin/feat/rt19-sfp-complement` 与 `git ls-files --others --exclude-standard` 仅包含第 5.1 节新增白名单与 `docs/dev_loop/20261228_vwap_complement_study/` 交接文件，零修改任何既有文件；
  4. 完工后如实更新 `02_HANDOFF.md`，报告全中文且每条结论均可逐项溯源复核。
