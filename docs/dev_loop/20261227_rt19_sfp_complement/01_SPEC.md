# 立项规格书（01_SPEC · 终版冻结 v2）：修正版 `Rt19FSDQ`（SFP 插针假突破 + 基于真实主动成交量的套牢量代理）加密低 ADX 互补研究

- **任务编号**：`20261227_rt19_sfp_complement`
- **定稿日期**：`2026-12-27`（已全量采纳并闭环程序员 `Astra 6.3 High` R1 只读设计审核 [01_DESIGN_REVIEW.md](./01_DESIGN_REVIEW.md) 全部 **`2 P0 + 6 P1`**，正式冻结为 `v2`）
- **协同模式**：Neon + Astra 6.3 双系统五阶段闭环（第三阶段独立 Git Worktree `..\wt_rt19_sfp_complement`，分支 `feat/rt19-sfp-complement`；第四阶段架构师 + 老法师 `Astra 6.3 XHigh` 并行独立复核）
- **分支与隔离策略**：新 Worktree 自已双审放行的 **`feat/chan-complement-phase3 @ 4428019`** 拉出，**保持主仓 `main @ d86ed30` 与 Phase 1–3 三个旧 Worktree 零触碰**；第四阶段老法师复核基线 `-BaseRef feat/chan-complement-phase3`
- **解释器约定**：Worktree 内统一复用主仓虚拟环境 `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`

---

## 1. 立项背景、核心机制、前期审计硬伤修复与禁改红线

### 1.1 为什么接棒 Phase 3 Route B（取长补短定位）
Phase 3 纯缠论互补研究已双审收口（`P0=0, P1=0`，`267/267` 单测通过，`0 Complement-Go`），其中 **Route B（加密低 ADX 纯缠论补位）** 实证揭示：
1. `CORE6` 低 ADX（`Daily ADX14 < 25`）互补净贡献 `+2,972.93`，与原生加密腿日收益相关系数 `-0.0246`（`OOS6 +0.0389`），5,000 次抽样尾部回撤与熔断率均改善；
2. 致死缺陷为 `cap_chop=2` + `48` 根 4H 柱（8 天）长持仓在 `CORE6`/`OOS6` 分别挤掉 `37`/`28` 笔原生 `DC40` 单（可匹配机会成本 `+4,974`/`+5,296`），叠加 3 柱分型确认滞后与 `2.0×ATR` 宽止损，拖垮 `OOS6 -5.182pp`。

本课题源自开源 TradingView 脚本 `Smart Money Fakeout Detector [AlgoAlpha]`（`Rt19FSDQ`，Pine v6，129 行，无信号重绘），以「**取长补短、不要求单策略完胜现网、零改动现网主引擎逻辑**」为原则，使用**修正版 SFP 插针扫损 + 基于真实主动成交量的套牢量代理 + 紧止损 + 单槽短持有**直接针对 Route B 死因攻关。

### 1.2 核心机制与强制修复原脚本两项硬伤（闭合 `P0-02`, `P1-01`, `P1-03`）
1. **严格因果未触碰拐点与双向穿刺语义（闭合 `P1-01`）**：
   - 拐点定义采用**严格左右极值**：`pivot_high` 要求 `high[i] > high[j]` 对全部 `j ∈ [i-L, i+R] \ {i}` 严格成立（`pivot_low` 对称），**等高/等低不生成新拐点**；
   - 默认 `L = R = 5`（消融测 `4, 6`）；拐点 `pivot_idx` 仅在 **`confirm_idx = pivot_idx + R`** 收盘时才进入活跃未触碰拐点池（零重绘、零前瞻）；
   - **每根 K 线严格执行顺序**：① 先扫描此前已确认的活跃池 → ② 完成 SFP 触发判定与被严格穿越拐点清除 → ③ 再将当柱新确认拐点（`confirm_idx == bar.idx`）加入活跃池；
   - **严格穿越才失效（等值保留）**：`bar.high > L` 清除活跃前高，`bar.low < L` 清除活跃前低；价格恰好相等 `== L` 保留；
   - **Bug 1 修复（全量扫描与最近价位目标）**：严禁遇单个新拐点提前 `break`；全量扫描所有活跃未触碰拐点：
     - **看空 SFP（`direction = -1`）**：存在活跃前高满足 `bar.high > L` 且 `max(bar.open, bar.close) < L`，清除所有 `bar.high > L` 的活跃前高，选取被刺穿集合中**最小 `L`**（离实体最近）作为目标 `L*`；
     - **看多 SFP（`direction = +1`）**：存在活跃前低满足 `bar.low < L` 且 `min(bar.open, bar.close) > L`，清除所有 `bar.low < L` 的活跃前低，选取被刺穿集合中**最大 `L`**（离实体最近）作为目标 `L*`；
   - **双向同时穿刺**：若当柱同时满足看空 SFP 与看多 SFP，**跳过当柱交易**，但**双侧被严格穿越的所有活跃拐点均全部清除**，并记录原始双向事件供审计；
   - **活跃池不设人为长度上限**（彻底消除原脚本固定数组截断带来的路径依赖）。
2. **Bug 2 修复（相对均量归一化与严谨措辞，闭合 `P1-03`）**：
   - 全文与报告严谨表述为「**基于真实主动成交量的套牢量代理**」（显式披露 `5m` 子柱内主动成交量包含未越过 `L*` 价位部分）；
   - 相对均量归一化公式：
     $$\text{rel\_trap\_vol}_t = \frac{\text{trapped\_vol}_t}{\text{SMA}(\text{bar\_4h\_volume}, 20)_t}$$
     其中 `SMA(bar_4h_volume, 20)` **包含已收盘的信号柱 $t$**，分母非有限或 `<= 0` 时直接拒单；
   - 保留主网格 `vol_mult ∈ {0.00, 0.10, 0.20}`（`vol_mult = 0.00` 为无量能过滤对照但仍执行相同的数据完整性与异常隔离规则），冻结后独立披露真实 `rel_trap_vol` 分布与各门槛覆盖率，严禁事后调中心；
   - `causal_pct_rank` 消融组**替换**固定相对量门槛（不叠加）：按 `(market, symbol, direction, pivot_len)` 独立维护此前最多 `100` 个有效非异常单向 SFP 事件队列；先计算当次相对量在历史队列中的严格因果分位（并列按 `< x` 计数除以队列长度，不足 `100` 个事件时拒绝该消融组交易并披露预热损失），计算完成后再追加当次事件；
   - `signedVolume` 消融组（十字星规则固定）：看空累加 `m5.high > L*` 且严格阳线（`m5.close > m5.open`）的 `m5.volume`，看多累加 `m5.low < L*` 且严格阴线（`m5.close < m5.open`）的 `m5.volume`（十字星 `close == open` 不计入任一侧）；
   - 不同 `pivot_len ∈ {4, 5, 6}` 共享同一份 `5m` 原始窗口数据，但各自按自身 `L*` 独立计算套牢量代理。
3. **事件驱动 `5m` 窗口冻结与对账异常政策（闭合 `P0-02`）**：
   - 新增离线拉取与纯离线校验脚本 `backtest/fetch_crypto_sfp_5m_windows.py`：
     - 纯由本地离线 4H OHLCV 跑严格因果全量 `pivot(L, R)`（覆盖 `L=R ∈ {4, 5, 6}` 并集，含双向候选），提取 `CORE6`（2021-01-01 至 2026-12-03，`fapi/v1/klines`）与 `OOS6`（2018-01-01 至 2020-12-31，保留 2017 预热并严格剔除 `>= 2021-01-01 00:00 UTC`，`api/v3/klines`）全部候选 4H 柱（预计 `6,667` 窗 / `320,016` 根 `5m` 柱）；
     - 每窗保存 48 根 `5m` K 线：`bar_4h_ms, open_time, open, high, low, close, volume, taker_buy_base_volume, close_time`，统一 **UTF-8 无 BOM + LF 换行** 存至 `backtest/data/crypto_sfp_5m_windows/`，生成含完整指纹的 `manifest.json`；
   - **硬性阻断条件（零容忍，任一触发即退出非零并阻断认证）**：
     1. 窗口行数 `!= 48`、逐根间隔 `!= 300_000 ms`、首尾开收盘时间与 4H 柱不精确对齐；
     2. 任意 OHLCV 或 `taker_buy_base_volume` 非有限/为负，或 `taker_buy_base_volume > volume + 1e-12`；
     3. 存在缺失候选窗口（严禁静默补零、插值或跳过）；
     4. 对账异常窗口数（v2.4 修订）：`CORE6`（2021–2026 永续）单币 `> 0.5%`，`OOS6`（2018–2020 现货）单币 `> 3.0%`，或全池合计 `> 30` 窗；
   - **币安上游偶发存档级 OHLC/Volume 差异隔离政策（v2.2/v2.4 修订）**（针对已知如 `BTCUSDT 2024-10-28 20:00 UTC` 4H 存档 `69480.3 / vol 31542.185` vs `5m` 聚合 `69389.0 / vol 38839.086` 等上游缺分钟回补历史差异）：
     - 若某窗口通过上述全部时间与数值完整性检查（严格 48 根、`300_000 ms` 间隔、首尾对齐、全部 OHLCV 与 `taker_buy_base_volume` 有限非负且 `<= volume + 1e-12`），经单窗复抓确认后仍与本地 4H 存档存在超过 `max(1e-8, abs(ref) * 1e-8)` 的 OHLC 或成交量差异：**不设单窗 1% 价格 / 2% 成交量二次拦截**，绝不篡改原始 4H CSV，将该窗逐字段写入 `manifest.json` 的 `reconcile_anomalies` 审计明细，并在回测引擎中标记 **`anomaly_quarantined = True`（保守跳过该柱交易且绝不进入 `causal_pct_rank` 历史队列，单列 `anomaly_skipped_count` 披露）**；由硬性异常数量上限（`CORE6` 单币 `<= 0.5%`、`OOS6` 单币 `<= 3.0%`、全池 `<= 30` 窗）负责拦截系统性拉错币种/错时区/错接口；
   - **v2.1 补充裁决（交易所历史停机维护短柱隔离政策）**：
     - 原始 4H CSV 中满足 `open_time % 14_400_000 == 0` 且 `0 < (close_time - open_time + 1) < 14_400_000` 的候选 4H 柱（历史交易所停机/升级截断柱，物理上不存在 48 根连续 5m 柱），归类为 **`short_bar_quarantined`**；凡 `close_time < open_time`、跨度 `> 14_400_000` 或 `open_time % 14_400_000 != 0` 的非法时间戳，仍维持**零容忍阻断**；
     - **短柱独立硬上限**（与常规 48 柱 `reconcile_anomalies` 的 `<= 0.5% / <= 15` 上限分列）：`CORE6`（2021–2026 永续）严格 **`== 0`**（零容忍）；`OOS6`（2018–2020 现货）单币 **`<= 1.0%` 且 `<= 3` 窗**，全池 **`<= 10` 窗**（本次本地 4H 实测 6 窗，单币最高 `BNBUSDT 2/334 = 0.599%`）；
     - 处置与校验：不篡改原始 4H、不补零、不插值，跳过短柱的 5m HTTP 拉取，逐条写入 `manifest.json` 的 `short_bar_quarantined`（含 `market, symbol, bar_4h_ms, open_time, close_time, span_ms, reason="exchange_maintenance_short_4h_bar"`）；回测引擎同等按 `anomaly_quarantined = True` 处理（保守跳过该柱交易、严禁入 `causal_pct_rank` 队列、单列 `short_bar_skipped_count` 披露）；常规完整 4H 柱（跨度 `== 14_400_000 ms`，共 `6,661` 窗）继续维持严格 48 根 / `300_000 ms` 零容忍阻断；
   - **v2.3 补充裁决（仅限 `OOS6` 2018–2020 现货交易所历史停机恢复半截 5m 柱隔离）**：
     - **`CORE6`（2021–2026 永续）继续维持严格 48 根零容忍（`partial_5m_quarantined == 0`）**；
     - 仅限 **`OOS6`（2018–2020 历史现货）**：若常规完整 4H 柱经单窗复抓后，币安现货仅返回 `0 < n < 48` 根合法 `5m` 柱（均严格落在 `[bar_4h_ms, close_ms]` 内且对齐 `300_000 ms` 网格、严格递增无重复、OHLCV 与 `taker_buy_base_volume` 有限非负且 `<= volume + 1e-12`，如 `2018-11-14 08:00 UTC` 停机至 09:00 恢复仅 36 根），则将实际返回的 `n` 根 `5m` 行如实写入 CSV，并将该窗逐条登记至 `manifest.json["partial_5m_quarantined"]`（含 `market, symbol, bar_4h_ms, returned_rows, first_5m_ms, last_5m_ms, reason="exchange_maintenance_partial_5m_bar"`）；
     - **合并硬上限**：`OOS6` 的 `short_bar_quarantined + partial_5m_quarantined` 合并计算，单币严格 **`<= 2.5%`** 且 `OOS6` 全池严格 **`<= 30` 窗**；返回 `0` 根或时间戳非法仍零容忍阻断；
     - 回测引擎对 `partial_5m_quarantined` 一律按 `anomaly_quarantined = True` 隔离（保守跳过交易、严禁入 `causal_pct_rank` 队列、单列 `partial_5m_skipped_count` 披露）；
   - **纯离线全量校验**：`fetch_crypto_sfp_5m_windows.py --verify` 与认证 `--verify` 均纯离线从原始 4H CSV 独立重建常规 6,661 窗口集合与 `short_bar_quarantined` 集合，核验 `CORE6` 零半截柱、每个登记在 `partial_5m_quarantined` 的 `OOS6` 窗口在 CSV 中恰好有对应的 `0 < n < 48` 根合法行且与清单一致、未登记完整窗必须严格 48 根、`manifest.json` 与全部文件 SHA-256 一致（拒绝任何 0 行、48 行冒充、增删篡改或完整柱冒充短柱）。

### 1.3 双基线、绝对禁改红线与明确不做（Non-Goals）
- **双基线**：`BASE_A1`（官方签发主基准，`main @ d86ed30`）与 `BASE`（纯对照），六单腿与四联合窗逐日复现误差必须严格 **`== 0.0`**。
- **风险硬上限**：加密单笔名义风险严格 `<= 1.43% × H1a`、单笔名义额 `<= 0.714 × Equity`、全局槽位 `<= 3`、总杠杆 `<= 3.0×`（沿用入场名义额口径）。
- **明确封存（Non-Goals）**：严禁用假突破提前止盈或收紧原生 `DC40` 持仓；不做美股缺分钟线扫前低；`Market Cycle Textbook [Dow Theory]`（`oV7ifK09`）不立项。
- **绝对禁改红线**：严禁修改 `bot/`、`pine/`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/chan_fib_core.py`、`backtest/pure_chan_signals.py`、`backtest/chan_complement_engine.py`、`backtest/chan_complement_gates.py`、`backups/`、任何 `.env*`、以及主仓 `main @ d86ed30`；严禁 `git push`、合并 `main`、触碰 VPS 或实盘脚本；面向人报告与 Markdown 表格统一中文。

---

## 2. 方向 1（首选主赛道）：`RT19_CR_SFP_ADX`（`cr_only`，闭合 `P0-01`, `P1-02`）

### 2.1 独立 SFP 回放适配层与严格隔离边界（闭合 `P1-02`）
- 在 `backtest/rt19_sfp_engine.py` 实现独立加密 SFP 回放适配层（绝不复用 Phase 3 Route B 硬编码 `CHOP`/`cap=2`/`48` 路径），显式赋值 `source = "RT19_SFP_COMP"`、`eng = "SFP"`；
- **盲区双检**：信号柱 $t$ 与成交开盘柱 $t+1$ **均必须满足**：`math.isfinite(daily_adx14)` 且 `daily_adx14 < 25.0`（排除 `==25.0`/`NaN`）且非 UTC 周末（`utc_weekday < 5`）；缺失严格次根 4H 柱直接拒单不顺延；
- **原生绝对优先、同柱排序与独立冷却**：原生 `V6/DC40` 先选信号、排队、撮合；严禁同标的重复持仓；同柱多个互补候选竞争唯一槽位时固定按**标的代码升序**确定性排序；分离 `last_native` 与 `last_comp`（互补冷却 `4` 根 4H 柱，仅实成交更新）；
- **防挤槽容量与止损/止盈/时间止损**：
  - 中心 **`cap_comp = 1`**（嵌套 3 槽 / `3.0×` 杠杆 / `0.714×Equity` 单笔上限；`cap_comp = 2` 作单变量消融）；
  - 单笔风险：`r_sfp ∈ {0.0050, 0.0075}` × `C1_BTCVOL_HIGH` × `C3_SHORT_RISK_085` × `H1a`（严格 `<= 1.43% × H1a`）；
  - 紧贴插针尖端外侧止损：看多 `bar.low - sl_buf * ATR14_b`，看空 `bar.high + sl_buf * ATR14_b`（中心 `sl_buf = 0.25`），**维持原生 `[0.5, 5.0] × ATR14` 护栏不放宽**与跳空穿损拒单，**不继承原生 `3.5×ATR` 追踪止损**；
  - 止盈目标：主策略 `tp_r * fill_sd`（中心 `tp_r = 1.50`）；对侧拐点止盈消融组严格冻结信号柱收盘活跃池快照（禁止读成交柱高低价，若距入场 `< 0.5 * fill_sd` 回退 `tp_r * fill_sd`）；
  - 短时间止损：中心 **`max_hold_4h = 12`**（入场柱计 `1`，每根有效 4H 柱严格按 **`SL → TP → 第 max_hold_4h 根收盘市价平仓(TIME_STOP)`**）；`CORE6` 用真实 8H 资金费、`OOS6` 沿用 `0.0001/8h` 合成资金费，开盘跳空（含跳空穿止损与跳空穿止盈）按开盘时刻截止，盘中触价沿用收盘时间标签。

### 2.2 独立 `SfpParams`、18 点主高原网格与 10 点单变量消融（闭合 `P0-01`）
- **正式中心**：`SfpParams(pivot_len=5, r_sfp=0.0075, vol_mult=0.10, tp_r=1.50, max_hold_4h=12, sl_buf=0.25, cap_comp=1, tp_mode="FIXED_R", vol_mode="TAKER")`；
- **主高原网格（18 个唯一点 = 1 中心 + 17 唯一邻点，邻点通过门槛 `>= 12/17`，双基线 36 实例）**：
  - `r_sfp ∈ {0.0050, 0.0075}` × `vol_mult ∈ {0.00, 0.10, 0.20}` × `tp_r ∈ {1.25, 1.50, 2.00}`；
- **10 个独立单变量消融对照组（不入主邻点投票，双基线 20 实例，全量合计 56 实例）**：
  - `max_hold_4h ∈ {8, 16}`（2）、`sl_buf ∈ {0.15, 0.40}`（2）、`cap_comp = 2`（1）、`tp_mode = "OPPOSITE_PIVOT"`（1）、`pivot_len ∈ {4, 6}`（2）、`vol_mode = "SIGNED_VOL"`（1）、`vol_mode = "CAUSAL_PCT_RANK"`（1，阈值 `>= 0.50` 替换固定 `vol_mult`）。

---

## 3. 方向 2（次选只读归因）：`RT19_FAILED_FAKEOUT_ATTR`（闭合 `P1-04`）

- **纯只读分层，零改动任何仓位/滤网/止损**：
  - **样本映射**：加密 `CORE6` / `OOS6` 4H 取 `source == "NATIVE" and eng == "DC"`；美股 `Q4_NEW34` / `PIT_TOP30_27Y` / `LEGACY_27Y` / `CRASHED_50` 1D 取 `source == "NATIVE" and eng == "A"`；
  - **严格因果归因时刻**：绑定成交记录关联的 `signal_time`（禁止读取入场柱收盘信息）；全部使用纯价格 SFP 事件以保证美股与加密定义一致；
  - **拒绝区寿命与失效定义**：SFP 形成当柱不自我击穿；次柱起最多检查 **`M = 12`** 根有效柱，首次严格收盘击穿插针尖端（看空 SFP 被 `close > bar.high`、看多 SFP 被 `close < bar.low`）即触发一次同向 `Failed Fakeout` 并注销该拒绝区（显式注明 `0.25 × SMA(ATR14, 20)` 仅作记录/展示属性，不改变失效触发阈值）；
  - **回看与互斥优先级**：回看窗口 `[t - K + 1, t]`（`K ∈ {1, 3, 6}`）；互斥优先级：**同向 `Failed Fakeout` → 最近仍有效的同向或反向 SFP → 无事件**；
  - **统计口径**：已平仓净损益除以成交时实际初始止损风险（R），期末未平仓单列计数不混入 R 分布；前 5% 赢家固定使用 `BASE_A1` 全池原生已平仓母集；置换检验固定统计量 `mean_R(group) - mean_R(no_event)`、`5,000` 次、固定 `seed = 20261227`，任一组为空或零方差返回 `None` 标记不可检。

---

## 4. 独立 SFP 六门禁裁决、6 截点物理截断与全量重放 `--verify`（闭合 `P0-01`, `P1-05`）

- **独立裁决入口 `judge_sfp()`**：只读复用 `chan_complement_gates.py` 中参数无关的未舍入基础函数（`metrics` / `joint_gate` / `long_gate` / `sample_gate` / `path_gate` / `coupled_calmar` / `strict_json`），独立实现 18 点主网格裁决（固定 `17` 个唯一邻点、`12/17` 票通过，严禁混入消融点）；
- **6 条 `Complement-Go` 门禁（相对 `BASE_A1` 未舍入浮点）**：
  1. **门禁 #1**：`>= 3/4` 联合窗 `ΔCalmar > 0`、`4/4 >= -0.03`，`Q4_59` 与 `PIT_59` 双短窗均 `ΔCalmar > +0.02`、`ΔSharpe > 0`、`ΔCAGR >= -0.20pp`、`ΔMDD <= +0.20pp`；
  2. **门禁 #2**：`OOS6` `ΔCalmar >= 0`（或 `ΔCAGR >= -0.30pp` 且 `ΔMDD <= +0.50pp`），未受影响美股单腿误差 `== 0.0`；`CORE6` 低 ADX 逐日盯市净贡献 `> 0` 且与原生加密腿日收益相关系数 `< 0.35`（同步披露 `OOS6`、`2021` 单年拆分、原生挤槽次数与机会成本）；
  3. **门禁 #3**：加密两档高摩擦（止损 40bp；止损 20bp + 全退出加 10bp）均 `ΔCalmar > 0` 且零新增硬熔断；
  4. **门禁 #4**：固定 `BASE_A1` 原生前 5% 赢家窗口，全池损失 `<= 5.0%`；
  5. **门禁 #5**：`CORE6` 互补成交 `>= 20` 笔，且 `>= 12/17` 主邻点在 `Q4_59` 与 `PIT_59` 双短窗同时 `ΔCalmar > 0`；
  6. **门禁 #6（完整冻结抽样参数）**：`runs=5000, seed=20261213, block=30, horizon=1825, input_days=2159`（关闭降档与熔断的原始双腿日收益），`Q4_59` 与 `PIT_59` 双池均满足 `ΔP50_Calmar > 0`、`ΔP99_MDD <= 0`、`Δp_trip <= 0`、`p_calmar_win >= 65%`。
- **6 截点物理截断零前瞻（闭合 `P1-05`）**：加密 `CORE6` 3 截点（`2023-06-30 23:59`, `2024-12-31 23:59`, `2024-06-15 12:00 UTC`，`23:59` 含末毫秒、`12:00` 不含刚开盘 4H 柱）+ 新增 **`OOS6` 区间内截点 `2019-12-31 23:59 UTC`** + 美股 2 截点（`2012-12-31`, `2022-06-30`，比对方向 2 事件与分层标签），截断后独立重建全部指标、拐点池、拒绝区、量能历史、5m 窗口与订单队列，最大误差严格 **`== 0.0`**。
- **独立 Schema（`rt19_sfp_complement_v1`）与全量重放 `--verify`**：从原始 4H、`5m` 冻结窗口（校验 6,667 候选集合完整性、UTF-8/LF SHA-256 与 `reconcile_anomalies`）及资金费全量重放重建全部证据与裁决，并**独立不复用基线重跑未受影响美股单腿（修复 Phase 3 `P2-02`）**。

---

## 5. 分阶段交付计划与可执行验收命令（闭合 `P1-06`）

- **Stage 1（Codex 离线编码：检测器 + 拉取/离线校验脚本 + Stage 1 单测）**：
  - 交付 `backtest/rt19_sfp_detector.py`（纯价格严格极值拐点、Bug 1/2 修复、拒绝区/Failed Fakeout、候选超集提取器）、`backtest/fetch_crypto_sfp_5m_windows.py`（事件驱动拉取 + 对账异常隔离政策 + 纯离线 `--verify`）及 `backtest/test_rt19_sfp_complement.py`（第一批单测：Bug 1 修复对照、等值/双向穿刺、mock HTTP 异常对账与离线 `--verify` 防篡改、本地真实 4H 候选超集验证）；
  - **宿主离线冻结步骤（Stage 1 验收后立即由宿主机执行）**：在 Worktree 内执行 `fetch_crypto_sfp_5m_windows.py` 与 `fetch_crypto_sfp_5m_windows.py --verify`，冻结 `backtest/data/crypto_sfp_5m_windows/` 与 `manifest.json`。
- **Stage 2（Codex 离线编码 `-Resume`：回放引擎 + 归因 + 全量认证矩阵与 `--verify`）**：
  - 基于已冻结的离线 `5m` 数据，交付 `backtest/rt19_sfp_engine.py`（独立 SFP 回放适配层、`judge_sfp()`、方向 2 只读归因）、补齐 `backtest/test_rt19_sfp_complement.py`（双检 ADX/周末、原生优先、独立冷却、开盘跳空 SL/TP、缺次根拒单、`11/17` 拒与 `12/17` 过、6 截点物理截断与 `verify()` 防篡改），以及 `backtest/run_rt19_sfp_complement_cert.py` 与 `backtest/results_rt19_sfp_complement_cert.json`。
- **Stage 3（Codex 离线编码 `-Resume`：全中文终审研究报告与实测交付）**：
  - 交付 `docs/rt19_sfp_complement_cert_20261227.md`（全中文表格，显式披露 `reconcile_anomalies` 隔离清单、真实 `rel_trap_vol` 分布与门槛覆盖率、与 Phase 3 Route B 挤槽/机会成本对照、`signedVolume` vs 主动成交量代理消融、以及方向 2 只读归因），更新 `02_HANDOFF.md`。

### 可执行验收命令（Worktree 内执行）
```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py --verify
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status feat/chan-complement-phase3 HEAD
```
