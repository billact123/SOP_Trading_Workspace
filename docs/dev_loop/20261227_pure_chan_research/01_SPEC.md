# 立项规格书（01_SPEC · 终版冻结 v2）：纯缠论理论融入现网双引擎系统 Phase 2 只读洁净室研究（选项 A）

- **任务编号**：`20261227_pure_chan_research`
- **定稿日期**：`2026-12-27`（已全量采纳并闭环 Astra 6.3 High R1 只读设计审核 [01_DESIGN_REVIEW.md](./01_DESIGN_REVIEW.md) 全部 **`7 P0 + 2 P1`**）
- **协同模式**：Neon + Astra 6.3 双系统五阶段闭环（第三阶段独立 Git Worktree `..\wt_pure_chan_research`，分支 `feat/pure-chan-phase2`；第四阶段架构师 + 老法师 `Astra 6.3 XHigh` 并行独立复核）
- **分支策略**：新 Worktree 自已双审放行的 **`feat/fib-chan-phase1 @ 6b2bb47`** 拉出，**保持主仓 `main @ d86ed30` 零触碰**；第四阶段老法师复核基线 `-BaseRef feat/fib-chan-phase1`
- **解释器约定**：Worktree 内统一复用主仓虚拟环境 `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`

---

## 1. 背景、历史归因修正与绝对禁改红线

### 1.1 复用零死锁核心与历史归因修正（闭合 `P0-02`）
1. **零改动复用 `backtest/chan_fib_core.py`**：直接复用 Phase 1 经老法师 R2 核验（1,700,388 柱 / 156,495 笔终结、四池新老笔 **0 死锁**、82/82 单测全绿）的 `ChanFibEngine`。本轮**严禁修改 `chan_fib_core.py` 既有公共语义**，确保原有 82 项核心单测持续全绿。
2. **完全剥离斐波那契数列**：本轮全部 4 条正式赛道与 1 项独立摸底诊断**零斐波那契比例**。
3. **Phase 1 历史拒单口径修正（采纳 `P0-02`）**：
   - Phase 1 老笔（`min_bi_delta=4`）美股 `A_ZS_SL` 在四联合窗呈现 `+0.57 / +2.56 / +0.03 / +1.65pp` 年化与 `-0.82 ~ -0.99pp` 回撤，加密 `CORE6` 老笔 `+7.63pp` 但 `OOS6 -21.79pp`；
   - 精确拒单口径为：**新笔 `3`** 在 `CORE6` 反号/基线成交拒单为 `71/88`、`OOS6` 为 `29/35`；**老笔 `4`** 在 `CORE6` 为 `68/94`、`OOS6` 为 `38/46`。旧版多头止损反号的精确条件为 `close <= ZG - 0.5*ATR`（空头 `close >= ZD + 0.5*ATR`）。本轮 Track 2 检验更完整的反压假设（`close <= ZG + pad*ATR`），并**单列旧版精确反号条件的纯诊断统计**以对齐历史归因。
4. **封存已证伪方向**：中枢扩展降权（`A_ZS_TILT`）、背驰收紧追踪（`C_TRAIL_GUARD`）、三买抢现网槽位（`B_FIB_3BUY`）、跨周期区间套（`MTF`）均不再重测。

### 1.2 双基线、硬上限与绝对禁改红线
- **双基线**：`BASE_A1`（官方签发主基准）与 `BASE`（纯对照），六单腿与四联合窗口逐日复现误差必须严格 **`== 0.0`**。
- **风险硬上限**：美股 `1.75% × throttle_mult`、加密 `1.43% × throttle_mult`；所有风险降权乘数严格 `<= 1.00×`；固定缩放对照组 `{0.75×, 0.85×, 0.95×, 1.00×}` 覆盖 `CHAN_OH_TILT`、`CHAN_V6_ZS_POS` 与 `CHAN_V6_FRACTAL`。
- **Phase 1 `P2-01` / `P2-03` 固化**：单项回放接口与全量矩阵**统一固定使用 `BASE_A1` 原生赢家窗口**；全部美股独立策略严格排除核心仓 `QQQUSDT` 与反向 ETF；报告显式披露 `PIT_TOP30_27Y` 固定 99 股候选母池继承的残余幸存者研究边界。
- **绝对禁改红线**：`bot/`、`pine/`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/chan_fib_core.py`、`backups/`、任何 `.env*`；禁止 `git push`、合并 `main`、触碰 VPS 或实盘脚本。

---

## 2. 独立纯缠论状态追踪模块：`backtest/pure_chan_signals.py`（闭合 `P0-05`, `P0-06`, `P0-07`）

- **硬性隔离红线（`P0-06`）**：**绝对禁止**读取 `chan_fib_core.py` 的 `snap.three_buy` 或 `dep.consumed_3buy`！
- `PureChanTracker` 仅消费 `ChanFibEngine.update(bar)` 产出的纯结构不可变字段（`bar, fractal, active_bi, finalized_stroke, zhongshu, divergence`），返回不可变 `PureChanSnapshot(dataclass(frozen=True))`：
  1. **独立无斐波那契脱离与纯三买/三卖**：
     - 维护独立不可变 `PureDepartureState(dep_id, zs_id, direction, extreme_price, extreme_idx)` 与已消费集合 `consumed_3b: frozenset[tuple[int, int, int]]`（键为 `(zs_id, dep_id, direction)`）；
     - 活跃中枢 `ZS` 延伸或更换新中枢时清除旧 `PureDepartureState`；当柱新终结笔或新确认在途笔突破中枢外沿（多头 `end.price > ZS.zg`，空头 `end.price < ZS.zd`）建立新脱离态；同柱或后续击穿反向边界（多头 `bar.low < ZS.zd`，空头 `bar.high > ZS.zg`）立即销毁；
     - 脱离态有效且未消费、当柱确认反向分型 `F`（`F.confirm_idx == bar.idx` 且 `F.extreme_idx > dep.extreme_idx`）：
       - **纯三买**：多头 `BOTTOM` 分型严格满足 **`F.price > ZS.zg`**；
       - **纯三卖**：空头 `TOP` 分型严格满足 **`F.price < ZS.zd`**；
       - 确认即发射 `PureThreeBuy(zs_id, dep_id, direction, pullback=F, confirm_idx=bar.idx)` 并立即将 `(zs_id, dep_id, direction)` 加入已消费集合（即使下游满槽/跳空拒单也不重复发射）。
  2. **独立纯一买/一卖（`PureOneBuy`）**：
     - 当柱存在活跃 `ZS` 且 `snap.divergence` 确认（`div.confirm_idx == bar.idx`）：
       - **纯一买（`direction = +1`）**：`div.direction == -1`（下跌笔背驰底分型 `F = snap.fractal`）且 `F.price < ZS.zd`；
       - **纯一卖（`direction = -1`）**：`div.direction == +1`（上涨笔背驰顶分型 `F = snap.fractal`）且 `F.price > ZS.zg`；
     - 按 `(zs_id, div.stroke_in_id, direction)` 唯一去重，确认即消费。
  3. **独立纯二买/二卖（`PureTwoBuy`，闭合 `P0-07`）**：
     - **唯一仅允许**由已确认的 `PureOneBuy` 极值分型 `F_1` 启动（严禁使用任意下跌终结笔）；
     - 状态机（多头为例，空头完全对称镜像）：
       - `WAIT_REBOUND(F_1)`：收到后续确认 `TOP` 分型 `F_up`（`F_up.m_idx > F_1.m_idx` 且 `F_up.price > F_1.price`）→ 转入 `WAIT_2BUY(F_1, F_up)`；若期间收到 `BOTTOM` 分型创新低（`price <= F_1.price`）或 `m_idx - F_1.m_idx > 40` → 失效清空；
       - `WAIT_2BUY(F_1, F_up)`：收到后续确认 `BOTTOM` 分型 `F_2`（`F_2.confirm_idx == bar.idx` 且 `F_2.m_idx > F_up.m_idx`）：
         - 若 `F_2.price <= F_1.price` 或 `F_2.m_idx - F_1.m_idx > 40` → 失效清空；
         - 若 `F_2.price > F_1.price` 且 `F_2.m_idx - F_1.m_idx <= 40` → 发射 `PureTwoBuy(f1=F_1, rebound=F_up, f2=F_2, direction=+1, confirm_idx=bar.idx)` 并立即清空消费（同一 `F_1` 最多触发 1 次）。
  4. **严格防前瞻铁律**：终结笔仅在 `>= finalize_idx` 时可读，绝不以 `extreme_end_idx` 提前回填；支持全前缀独立重算完全相等断言。

---

## 3. 四条正式纯缠论认证赛道（16 个中心、141 参数点，双基线配对 282 组）

### 3.1 Track 1：`CHAN_ZS_SL_PURE`（纯净中枢支撑结构止损，严格互斥 Track 2，闭合 `P0-01`, `P0-03`）
- **严格支撑侧互斥条件**：仅当活跃中枢存在且突破收盘价已站出活跃中枢顺势外沿、且加缓冲后的候选止损 $sl_{\text{cand}} = Z_{\text{anchor}} - d \cdot \beta \cdot \text{ATR}_{14,b}$ 严格落在 `(orig_sl, close_b - 0.5*ATR)`（空头对称）区间内时替换止损：
  - 多头：**`close_b > ZS.zg`** 且 `orig_sl < sl_cand <= close_b - 0.5 * atr14_b`；
  - 空头：**`close_b < ZS.zd`** 且 `close_b + 0.5 * atr14_b <= sl_cand < orig_sl`；
  - 否则保留 `orig_sl` 不变。次根开盘仍执行 `[0.5, 5.0]×ATR` 护栏与跳空穿损拒单。
- **两个锚点族（各展开 `us_only / cr_only / both`，共 6 中心、54 参数点）**：
  - `CHAN_ZS_SL_ZG`（多头 `ZS.zg` / 空头 `ZS.zd`）与 `CHAN_ZS_SL_ZD`（多头 `ZS.zd` / 空头 `ZS.zg`）；
  - 中心：**`(min_bi_delta=4, beta=0.50)`**；高原（9 点，8 邻点需 `6/8`）：`min_bi_delta ∈ {3, 4, 5} × beta ∈ {0.25, 0.50, 0.75}`；若深锚有效干预 `< 20` 笔，如实判「证据不足」。
- **强制 `FIXED_QTY` 四项完整归因（闭合 `P0-03`）**：对全部 6 个中心运行固定数量对照，按 `(symbol, direction, engine, signal_time, entry_time)` 配对（净扣摩擦与资金费），输出：
  - `gap_reject_pnl_delta`、`early_stop_pnl_delta`、`sizing_pnl_delta`、`path_residual_delta`；
  - 四类拒单计数：`gap_through`、`sd_too_tight`、`sd_too_wide`、`below_min_notional`。

### 3.2 Track 2：`CHAN_ZS_OVERHEAD`（缠论头顶上方中枢反压识别，闭合 `P0-01`, `P0-02`）
- **严格互补反压条件**：活跃中枢存在且多头 **`close_b <= ZS.zg + pad * atr14_b`**（空头 **`close_b >= ZS.zd - pad * atr14_b`**）。在 `pad = 0.0` 中心与 Track 1 **100% 严格互斥**（`pad = +0.5` 邻点单列披露与 Track 1 的交集笔数）。
- **两个实验族（各展开 `us_only / cr_only / both`，共 6 中心、54 参数点）**：
  - `CHAN_OH_FILTER`（硬过滤 `w_oh = 0.0`）：中心 `(min_bi_delta=4, pad=0.0)`，高原 `min_bi_delta ∈ {3, 4, 5} × pad ∈ {-0.5, 0.0, +0.5}`（9 点，需 `6/8`）；
  - `CHAN_OH_TILT`（温和降权，`pad = 0.0`）：中心 `(min_bi_delta=4, w_oh=0.60)`，高原 `min_bi_delta ∈ {3, 4, 5} × w_oh ∈ {0.40, 0.60, 0.75}`（9 点，需 `6/8`）。
- **旧版精确反号诊断**：单列多头 `close_b <= ZS.zg - 0.5*ATR14`（空头镜像）的过滤对照诊断，直接核对 Phase 1 历史归因。

### 3.3 Track 3：`CHAN_MACRO_QQQ`（美股大盘 `QQQ` 缠论中枢增强宏观三态护盾，`us_only`，闭合 `P0-04`, `P0-05`）
- **独立 `QQQ` 预热与同柱五步顺序（闭合 `P0-05`）**：无论静态池还是 `PIT_TOP30_27Y`（母池不含 QQQ），均单独构建全历史预热的 `QQQ` `ChanFibEngine + PureChanTracker`：
  1. `QQQ` 日线收盘推进因果结构快照；
  2. 若 `zs_id` 变更（新中枢诞生）或 `QQQ.close_t > ZS.zg`，清除旧 `qqq_chan_warn` / `qqq_3sell_active`；
  3. **允许新中枢诞生当柱按新中枢边界立即重新判断触发**：
     - `CHAN_MACRO_BREAK`：`QQQ.close_t < ZS.zd - m_buf * ATR14_q,t` → 置 `qqq_chan_warn = True`；
     - `CHAN_MACRO_3SELL`：`PureChanTracker` 当柱发射 `PureThreeBuy(direction=-1)`（纯缠论日线三卖，零斐波那契）→ 置 `qqq_3sell_active = True`；
  4. 计算原生宏观 `Regime_t`（`EMA50/200 + VIX`），再叠加缠论防守降档（只收紧、绝不放宽）：
     - `CHAN_MACRO_BREAK`：`Regime_t == 2` 且 `qqq_chan_warn` → 降为 `Regime 1`（`QQQ` 核卫 `50%`，卫星 A 需 `RS63 >= +15%`）；
     - `CHAN_MACRO_3SELL`：`Regime_t >= 1` 且 `qqq_3sell_active` → `cap_level=0.50` 时压为 `Regime 1`，`cap_level=0.00` 时压为 `Regime -1`（`QQQ` 目标 `0%` 立即清零优先于 5% 死区，并暂停新卫星开仓）；
  5. 当日有效宏观决定**下一交易日开盘**卫星开仓资格与 `QQQ` 核卫目标，继续服从 `H1_US` 降档、35% 熔断与既有死区规则。
- **两个中心（`us_only`，共 2 中心、15 参数点）**：
  - `CHAN_MACRO_BREAK`：中心 `(min_bi_delta=4, m_buf=0.50)`，高原 `min_bi_delta ∈ {3, 4, 5} × m_buf ∈ {0.0, 0.50, 1.00}`（9 点，需 `6/8`）；
  - `CHAN_MACRO_3SELL`：中心 `(min_bi_delta=4, cap_level=0.00)`，高原 `min_bi_delta ∈ {3, 4, 5} × cap_level ∈ {0.50, 0.00}`（6 点，需 `4/5`）。
- **四大历史危机复盘**：复用 `run_a1_h1_cert.py` 四危机窗口（2000–2002、2008 仅对长历史池报告，2020、2022 覆盖全美股池），披露回撤/收益与宏观切换次数。

### 3.4 Track 4：`CHAN_V6_ZS`（加密 `V6` 纯缠论中枢/分型增强，`cr_only`，闭合 `P1-01`）
- 仅修改 `V6` 信号评估与直接风险乘数（`DC40` 信号与直接风险不变，共享槽位与现金如实交互）；**当 `V6` 被零权重过滤时禁止同柱回退尝试 `DC40` 且不消耗冷却**；保留原生 `1.15R` 止盈与止损优先：
  1. **`CHAN_V6_ZS_POS`**：多头 `close_t > ZG` 取 `1.00×`、`ZD <= close_t <= ZG` 取 `w_mid`、`close_t < ZD` 取 `w_bad`、无中枢 `1.00×`（空头镜像）；中心 `(min_bi_delta=4, w_mid=0.85, w_bad=0.50)`，高原 `min_bi_delta ∈ {3, 4, 5} × (w_mid, w_bad) ∈ {(1.00,0.60), (0.85,0.50), (1.00,0.00)}`（9 点，需 `6/8`）；
  2. **`CHAN_V6_FRACTAL`**：严格按**原始 4H 柱 `confirm_idx ∈ [t - L_f + 1, t]`**（严禁使用 `extreme_idx`！）存在已确认同向分型取 `1.00×`，否则取 `w_nof`；中心 `(L_f=2, w_nof=0.50)`，高原 `L_f ∈ {1, 2, 3} × w_nof ∈ {0.0, 0.50, 0.70}`（9 点，需 `6/8`）。

---

## 4. 第五项独立摸底诊断：`CHAN_123_STANDALONE`（不入正式签发矩阵，闭合 `P0-07`）

- 分别运行 **4 个完全独立单腿账本**：`CHAN_1BUY`、`CHAN_2BUY`、`CHAN_3BUY` 及 `CHAN_123_COMBO`（同柱同标的优先级 `3BUY > 2BUY > 1BUY`），默认老笔 `min_bi_delta=4`（附新笔 `3` 敏感性对照）。
- 沿用同市场真实摩擦、单笔风险（美股 `1.5%` / 加密 `1.43%`）、槽位上限（美股 4 槽、严格排除 `QQQUSDT` 与反向 ETF、遵守 `Regime >= 1`；加密 3 槽、因果日线顺势 + 周末盾）、初始止损 `2.0×ATR`、追踪 `3.5×ATR`（美股继承 `A1_US_150` 封顶）。
- 报告 `Q4_NEW34`、`PIT_TOP30_27Y`、`LEGACY_27Y`、`CORE6`、`OOS6` 的独立年化、最大回撤、夏普、卡尔玛、笔数、胜率、盈亏比、前 5% 集中度，及**与 `BASE_A1` 对应单腿的逐日收益相关系数**。

---

## 5. 三类有效干预门禁、7 条红线、5 截点物理截断与 Phase 2 Schema（闭合 `P0-04`, `P1-02`）

1. **三类有效干预定义（移除不适用于硬过滤的 `interventions <= fills` 限制）**：
   - **成交变更干预**（Track 1、`CHAN_OH_TILT`、Track 4 非零权重）：实际成交且止损或仓位相对 `BASE_A1` 发生变化的独立生命周期，门槛 `>= 20` 笔（美股双池均 `>= 20`，加密 `CORE6 >= 20`，`both` 双市场均达标）；
   - **反事实过滤干预**（`CHAN_OH_FILTER`、Track 4 零权重邻点）：在 `BASE_A1` 中**实际已成交**、但在候选中被零权重跳过的独立信号（反事实对齐 `BASE_A1` 成交清单，杜绝把本就满槽的信号计入样本），门槛 `>= 20` 笔；
   - **宏观专用样本门禁**（Track 3 `CHAN_MACRO_BREAK` / `CHAN_MACRO_3SELL`，**替代 20 笔交易门槛**）：有效宏观严格严于 `BASE_A1` 原生宏观的独立连续交易日区段数 **`>= 5` 次** **且** 累计受影响交易日数 **`>= 20` 天**（`Q4_NEW34` 与 `PIT_TOP30_27Y` 均须满足）。
2. **7 条机械红线**：完整沿用未舍入浮点攻守双轨相对 `BASE_A1` 判据；统一使用 `BASE_A1` 原生赢家窗口；5,000 次耦合块抽样（`seed=20261213`，2,159 日收益日历，关闭原始降档与熔断防双重叠加）。
3. **5 截点原始输入物理截断 + 3/4/5 笔全样本活性检查**：
   - 美股 `2012-12-31` / `2022-06-30`（覆盖 `QQQ` 宏观状态标志、`zs_id`、脱离态与核心仓流水）与加密 `2023-06-30 23:59` / `2024-12-31 23:59` / 日内 4H `2024-06-15 12:00 UTC`，前缀最大误差严格 **`== 0.0`**；
   - 全样本活性检查覆盖 `Q4_NEW34`、`PIT_TOP30_27Y`、`CORE6`、`OOS6` 及 `QQQ` 在 `min_bi_delta ∈ {3, 4, 5}` 下的所有标的，断言 **`0` 死锁**。
4. **Phase 2 独立 Schema（`schema_version: "pure_chan_phase2_v1"`）**：`--verify` 独立重算 7 条红线、邻点票数、三类样本门禁、4 项 `FIXED_QTY` 归因、5,000 次压测及 `3/4/5` 笔全池活性，拒绝缺项、重复键、非有限数、篡改裁决或过期指纹。

---

## 6. 三阶段交付边界与可执行验收命令（采纳 `P1-02` 验收顺序）

- **Stage 1**：`backtest/pure_chan_signals.py` + `backtest/test_pure_chan_signals.py` + `02_HANDOFF.md`（Stage 1 段落）。复用 `chan_fib_core.py` 且原有 82 项测试全绿。
- **Stage 2**：`backtest/run_pure_chan_phase2_cert.py`（按笔参数分组复用市场缓存确保高效运行）+ `backtest/test_pure_chan_phase2_cert.py`（覆盖双基线 0.0、5 截点含 QQQ 宏观截断、硬上限、`19/20` 笔、`4/5` 次降档、`19/20` 日、同柱复位、零权重过滤不回退 DC40、排除 `QQQUSDT`、`BASE_A1` 统一赢家窗口与损坏 JSON）+ 更新 `02_HANDOFF.md`。
- **Stage 3**：生成 `backtest/results_pure_chan_phase2_cert.json` + 通过 `--verify` + 全中文终审报告 `docs/pure_chan_phase2_cert_20261227.md` + 更新 `02_HANDOFF.md`。

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py -v
& $py -m pytest backtest/test_pure_chan_phase2_cert.py -v
& $py backtest/run_pure_chan_phase2_cert.py
& $py backtest/run_pure_chan_phase2_cert.py --verify
```
