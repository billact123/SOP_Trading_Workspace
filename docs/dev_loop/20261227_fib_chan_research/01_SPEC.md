# 立项规格书（01_SPEC · 终版冻结 v2）：斐波那契数列 + 缠论理论融入现网双引擎系统 Phase 1 只读洁净室研究

- **任务编号**：`20261227_fib_chan_research`
- **定稿日期**：`2026-12-27`（已全量采纳并闭环 Astra 6.3 High R1 只读设计审核 [01_DESIGN_REVIEW.md](./01_DESIGN_REVIEW.md) 全部 `5 P0 + 3 P1` 及用户拍板的「方案一」范围）
- **协同模式**：Neon + Astra 6.3 双系统五阶段闭环（第三阶段独立 Git Worktree `..\wt_fib_chan_research`，分支 `feat/fib-chan-phase1`；第四阶段架构师 + 老法师 `Astra 6.3 XHigh` 并行独立复核）
- **基线提交**：`main @ d86ed30`
- **解释器约定（采纳 `P1-3`）**：独立 Worktree 不携带被忽略的 `bot/.venv`，所有验收命令统一复用主仓虚拟环境 `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`

---

## 1. 现网双系统基线、数据边界与禁改红线

### 1.1 现网双基线对照台账（采纳 `P0-4`, `P0-5`）
1. **`BASE`（纯对照基线）**：100% 复现 `cleanroom_core.run_clean_us` / `run_clean_crypto` / `run_clean_joint`（美股 `A1_US_150` 关闭；仅作增量对照，**不具备签发 `Go` 资格**）。
2. **`BASE_A1`（官方主裁决基线）**：在 `BASE` 基础上对美股引擎 A 启用 `A1_US_150`（`eff_atr = min(ATR14_t, 1.50 * entry_atr)`），断言与 `backtest/run_a1_h1_cert.py` 逐日净值、交易数、熔断次数最大误差严格 **`== 0.0`**。**全部候选分别继承各自对应基线的 `A1` 开关，仅相对 `BASE_A1` 通过全部 7 条红线方获 `Go`。**
3. **冻结真实数据日期与指纹（采纳 `P0-5`）**：
   - 美股 `Q4_NEW34` / `CRASHED_50` 单腿：`2017-01-03` 至 `2026-12-07`；
   - 美股 `LEGACY_27Y` / `PIT_TOP30_27Y` 单腿：`2000-01-03` 至 `2026-12-07`；
   - 加密 `CORE6` 主段：`2021-01-01` 至 `2026-12-03`；加密 `OOS6`：`2018-01-01` 至 `2020-12-31`；
   - 联合窗口（**各自独立建账起跑，禁止截取长周期净值**）：`Q4_59` / `PIT_59`（`2021-01-04` 至 `2026-12-03`）、`Q4_89` / `PIT_89`（`2018-01-02` 至 `2026-12-03`）；
   - 耦合抽样收益日历：`2021-01-05` 至 `2026-12-03`（共 `2,159` 日，关闭原始单腿降档与熔断防止双重叠加，沿用 `run_dir3_cta_cert.py` / `run_growth_frontier_cert.py` 共享抽样索引 `seed=20261213`）；
   - **数据指纹**：加载全部原始 CSV 时计算并落盘 SHA-256 指纹字典，缺失任何必需文件直接抛出 `FileNotFoundError`，严禁静默跳过。

### 1.2 绝对禁改红线与明确剪枝（Non-Goals）
- **明确剪枝（不编码、不入实验矩阵）**：`C_ENTRY_BEICHI`、`D_V6_STRUCT_TP`、斐波那契时间窗、多级递归缠论线段、裸斐波那契固定止盈、主观斜向趋势线。
- **TradingView 看盘辅助层**：仅在终审报告中输出零重绘中枢+斐波那契看盘需求说明，**严禁修改任何 `pine/` 文件**。
- **Phase 1 绝对禁改文件/目录**：`bot/`、`pine/`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backups/`、任何 `.env*` 密钥配置。
- **安全红线**：禁止 `git push`、合并 `main`、操作 VPS 或触发实盘脚本；全部汇报文档与 Markdown 表格统一中文（标的代码、代码标识符、分支名、原始文件名除外）。

---

## 2. 唯一确定的严格因果「缠论 + 斐波那契」状态机（闭合 `P0-1`, `P0-2`）

模块路径：`backtest/chan_fib_core.py`（纯 Python 标准库，零依赖 `bot/` 与任何外部回测模块）。

### 2.1 对外接口与不可变快照规范
- 主类：`ChanFibEngine(min_bi_delta: int = 3, macd_fast: int = 12, macd_slow: int = 26, macd_signal: int = 9)`
- 输入：`BarInput(idx: int, timestamp: int | str, open: float, high: float, low: float, close: float)`
  - **严格数据校验**：若 `open/high/low/close` 含非有限数（`NaN/Inf`）、`high < max(open, close)`、`low > min(open, close)`、`high < low`、`idx` 非严格递增（`idx <= last_idx`）或 `timestamp` 逆序/重复，立即抛出 `ValueError`。
- 输出：`update(bar: BarInput) -> FrozenSnapshot`（全部字段为 `dataclass(frozen=True)` 或 `tuple`，严禁暴露内部可变 `list`/`dict` 引用；任何历史已发布的 `Fractal`、`Stroke`、`Zhongshu`、`FrozenSnapshot` 对象永久不可变）。

### 2.2 步骤 1：因果包含关系处理（唯一平局规则）
- 维护合并柱队列 `M`（元素含 `m_idx, high, low, start_idx, end_idx, high_idx, low_idx`）。
- 合并方向 `merge_dir`：若 `len(M) < 2`，`merge_dir = +1`；否则若 `M[-1].high > M[-2].high` 或（`M[-1].high == M[-2].high` 且 `M[-1].low > M[-2].low`）取 `+1`，否则取 `-1`。
- 包含判定：`(bar.high <= M[-1].high and bar.low >= M[-1].low) or (bar.high >= M[-1].high and bar.low <= M[-1].low)`。
- **等高/等低唯一平局规则（保留最早原始柱索引）**：
  - 向上合并（`+1`）：`new_high = max(M[-1].high, bar.high)`（仅 `bar.high > M[-1].high` 时 `high_idx = bar.idx`，相等保留 `M[-1].high_idx`）；`new_low = max(M[-1].low, bar.low)`（仅 `bar.low > M[-1].low` 时 `low_idx = bar.idx`，相等保留 `M[-1].low_idx`）；
  - 向下合并（`-1`）：`new_high = min(M[-1].high, bar.high)`（仅 `bar.high < M[-1].high` 时 `high_idx = bar.idx`，相等保留 `M[-1].high_idx`）；`new_low = min(M[-1].low, bar.low)`（仅 `bar.low < M[-1].low` 时 `low_idx = bar.idx`，相等保留 `M[-1].low_idx`）；
  - `end_idx = bar.idx`；仅更新 `M[-1]`，绝不修改 `M[0..m-2]`。
- 非包含时追加新合并柱 `m_idx = len(M)`，极值索引均初始化为 `bar.idx`。

### 2.3 步骤 2：因果分型确认（单调不可变）
- 仅在追加新非包含合并柱 `M[k]`（`k >= 2`）时检验 `M[k-1]`：
  - `TOP`：`M[k-1].high > M[k-2].high and M[k-1].high > M[k].high and M[k-1].low > M[k-2].low and M[k-1].low > M[k].low` → 发射不可变 `Fractal(kind="TOP", price=M[k-1].high, extreme_idx=M[k-1].high_idx, m_idx=k-1, confirm_idx=bar.idx)`；
  - `BOTTOM`：`M[k-1].low < M[k-2].low and M[k-1].low < M[k].low and M[k-1].high < M[k-2].high and M[k-1].high < M[k].high` → 发射不可变 `Fractal(kind="BOTTOM", price=M[k-1].low, extreme_idx=M[k-1].low_idx, m_idx=k-1, confirm_idx=bar.idx)`。
- 一经发射永不删改；分型生效时刻严格为 `confirm_idx = bar.idx`。

### 2.4 步骤 3：严格因果笔（无死锁唯一状态转移表，v2.1 修订闭合老法师 R1 `P1-01`）
- **数学依据（合并柱严格非包含定理 + 无死锁证明）**：包含处理后的相邻合并柱必严格同升或严格同降。因此，只要对同向更极端分型执行**无条件单调极值延伸**，并对反向分型执行**严格合并柱间距 + 方向有效性**校验，即可在严格零前瞻与历史快照不可变的前提下，彻底消除「双边越界永久死锁（Mode 1）」与「短间距尖刺后区间停滞（Mode 2）」。
- **完整无死锁状态转移表**：
  1. **无锚点无在途笔**：收到首个确认分型 `F` → 置 `anchor = F`。
  2. **仅有 `anchor`、无在途笔**：
     - 收到同向分型 `F`：若严格更极端（`TOP: F.price > anchor.price`；`BOTTOM: F.price < anchor.price`），**无条件替换** `anchor = F`；否则忽略。
     - 收到反向分型 `F`：若间距满足 `F.m_idx - anchor.m_idx >= min_bi_delta`（新笔 `3`，老笔 `4`）且方向严格有效（`UP: F.price > anchor.price`；`DOWN: F.price < anchor.price`）→ 建立首个**在途笔** `ActiveBi(start=anchor, end=F, direction=dir, confirm_idx=F.confirm_idx)`；否则忽略 `F`（保留 `anchor`）。
  3. **存在在途笔 `ActiveBi(start, end, dir)`**：
     - 收到与 `end` 同向的分型 `F`：若 `F` 严格更极端（`UP: F.price > end.price`；`DOWN: F.price < end.price`）→ **无条件延伸**为新的不可变 `ActiveBi(start=start, end=F, direction=dir, confirm_idx=F.confirm_idx)`（不再因之前被忽略的短间距反向毛刺击穿 `start` 而拒绝延伸；已发布的历史快照对象永不修改）；否则忽略。
     - 收到与 `end` 反向的分型 `F`：若间距满足 `F.m_idx - end.m_idx >= min_bi_delta` 且方向严格有效（`UP→DOWN: F.price < end.price`；`DOWN→UP: F.price > end.price`）：
       - 将 `[start → end]` **终结冻结**为不可变 `Stroke(stroke_id, direction=dir, start=start, end=end, high=max(start.price, end.price), low=min(start.price, end.price), extreme_start_idx=start.extreme_idx, extreme_end_idx=end.extreme_idx, confirm_idx=end.confirm_idx, finalize_idx=F.confirm_idx, macd_area=...)`（`macd_area` 仍按原始柱闭区间 `[start.extreme_idx, end.extreme_idx]` 计算），追加至 `finalized_strokes`；
       - 同时以 `[end → F]` 启动新在途笔 `ActiveBi(start=end, end=F, direction=-dir, confirm_idx=F.confirm_idx)`；
       - 否则（间距不足或方向无效）忽略 `F`，维持原在途笔等待后续合法分型。
- **全样本活性与停滞诊断硬要求**：在 `results_fib_chan_phase1_cert.json` 与终审报告 `docs/fib_chan_phase1_cert_20261227.md` 中必须单列「状态机活性与停滞诊断」表，统计 `Q4_NEW34`、`PIT_TOP30_27Y`、`CORE6`、`OOS6` 在新笔（`3`）与老笔（`4`）下的总标的数、终结笔中位/最小数、最长无新笔停滞跨度与死锁标的数量，确保全样本 **`0` 死锁**。

### 2.5 步骤 4：因果中枢 `[ZD, ZG]` 与离开/再进入唯一规则
- 仅在 `finalized_strokes` 新增一笔 `S_k` 时更新中枢状态：
  1. **无活跃中枢**：若 `len(finalized_strokes) >= 3`，取末 3 笔 `(S_{k-2}, S_{k-1}, S_k)`，`zd = max(lows)`，`zg = min(highs)`；若 `zg > zd`，诞生不可变 `Zhongshu(zs_id=1, zd=zd, zg=zg, dd=min(lows), gg=max(highs), birth_idx=bar.idx, last_update_idx=bar.idx, n_strokes=3, entry_stroke_id=S_{k-3}.stroke_id if k>=3 else None)`，并初始化 `outside_strokes = ()`。
  2. **已有活跃中枢 `ZS`**：判定 `S_k` 是否与冻结区间 `[ZS.zd, ZS.zg]` 重叠：`overlaps = (S_k.low <= ZS.zg) and (S_k.high >= ZS.zd)`：
     - 若 `overlaps`：**恢复并延伸旧中枢**——发布新不可变 `Zhongshu`（沿用原 `zs_id` 与冻结 `zd, zg`，更新 `dd = min(ZS.dd, S_k.low)`、`gg = max(ZS.gg, S_k.high)`、`n_strokes = ZS.n_strokes + 1`、`last_update_idx = bar.idx`），并**清空 `outside_strokes = ()` 及所有候选中枢与旧脱离态**；
     - 若 `not overlaps`：将 `S_k` 追加至 `outside_strokes`。若 `len(outside_strokes) >= 3`，对末 3 笔计算 `[zd_new, zg_new]`：当且仅当 `zg_new > zd_new` 且严格不相交于旧中枢（`zd_new > ZS.zg` 或 `zg_new < ZS.zd`）时，诞生新活跃中枢（`zs_id = ZS.zs_id + 1`，`entry_stroke_id` 取新中枢前紧邻的已终结笔 `S_{k-3}.stroke_id`），清空 `outside_strokes` 并重置脱离态。

### 2.6 步骤 5：脱离事件、三买事件与 MACD 背驰唯一生命周期（闭合 `P0-2`）
1. **标准因果 MACD `(12, 26, 9)`**：
   - 使用标准 EMA12、EMA26（前 `N` 根 SMA 起步）及对 DIF（自第 26 根起）求 EMA9；仅当 `bar_count >= 34` 时 `macd_valid = True`（此前 `macd_hist = NaN`）。
   - 任意笔 `[start_idx, end_idx]` 的同向柱面积：在原始柱闭区间 `i ∈ [start_idx, end_idx]` 内，若全部 `macd_valid` 为真，多头取 `sum(max(hist[i], 0.0))`、空头取 `sum(max(-hist[i], 0.0))`；否则返回 `NaN`（视为不可用）。
2. **中枢脱离事件 `DepartureState`（解决“首离开笔起点与中枢重叠”矛盾）**：
   - 活跃中枢 `ZS` 存在期间：
     - 若发生中枢延伸或更换新中枢，清空 `DepartureState`；
     - **向上脱离触发**：当不存在活跃向上脱离且（最新在途上升笔 `ActiveBi.end.price > ZS.zg` 且 `ActiveBi.end.confirm_idx == bar.idx` 或 最新已终结上升笔 `S_k.high > ZS.zg` 且 `S_k.finalize_idx == bar.idx`），建立向上脱离态 `DepartureState(dep_id, zs_id=ZS.zs_id, direction=+1, extreme_price=high_val, extreme_idx=high_idx, anchor_low=ZS.zd, anchor_high=ZS.zg, consumed_3buy=False)`；
     - 脱离态维持期间若出现更高的确认顶分型/在途上升笔高点，因果刷新 `extreme_price` 与 `extreme_idx`；若某柱 `bar.low < ZS.zd`（彻底击穿中枢下沿），销毁当前向上脱离态；
     - 向下脱离严格对称镜像（`low_val < ZS.zd`，击穿 `bar.high > ZS.zg` 销毁）。
3. **缠论三买/三卖触发事件（`B_FIB_3BUY`）**：
   - 仅在 `DepartureState` 有效且 `not consumed_3buy` 且当根 `bar.idx` 刚确认反向分型 `F`（多头 `BOTTOM`、空头 `TOP`，`F.confirm_idx == bar.idx` 且 `F.extreme_idx > dep.extreme_idx`）时检验：
     - **唯一锚点回调率**：多头 `denom = dep.extreme_price - ZS.zd`，若 `denom > 0` 则 `fib_ret = (dep.extreme_price - F.price) / denom`；空头 `denom = ZS.zg - dep.extreme_price`，若 `denom > 0` 则 `fib_ret = (F.price - dep.extreme_price) / denom`；
     - **严格中枢边界**：
       - `delta == 0.0`：多头**严格** `F.price > ZS.zg`（空头**严格** `F.price < ZS.zd`）；
       - `delta > 0.0`：多头 `F.price >= ZS.zg - delta * atr14` 且 `bar.close > ZS.zg`（空头 `F.price <= ZS.zd + delta * atr14` 且 `bar.close < ZS.zd`）；
     - 满足回调区 `f_lo <= fib_ret <= f_hi` 即触发三买/三卖信号，并立即置 `consumed_3buy = True`（同一 `(zs_id, dep_id)` 最多触发 1 次）。
4. **因果 MACD 笔背驰事件（`C_TRAIL_GUARD`）**：
   - `S_in` 唯一选取：若 `ZS.entry_stroke_id` 对应笔与持仓方向 `d` 同向则取之，否则取属于 `ZS` 内部的最早一根同向已终结笔；若不存在或 `area(S_in)` 为 `NaN` 或 `<= 0`，背驰严格为 `False`。
   - `S_out` 唯一选取：当根 `bar.idx` 刚确认与持仓方向 `d` 相反的分型 `F`（多头 `TOP`，空头 `BOTTOM`，`F.confirm_idx == bar.idx`）且当前在途笔与持仓同向（其终点即 `F`），取 `S_out` 原始柱闭区间 `[ActiveBi.start.extreme_idx, F.extreme_idx]` 计算同向 MACD 面积 `area_out`；要求极值创新（多头 `F.price > S_in.high`，空头 `F.price < S_in.low`）且 `area_out < 0.85 * area_in`；
   - 仅当持仓同时满足 `fib_ext = d * (peak_fav - Z_edge) / max(ZS.zg - ZS.zd, 0.5 * atr14) >= k_ext`（多头 `Z_edge=ZS.zg`，空头 `Z_edge=ZS.zd`）与上述背驰确认时，对该持仓**永久消费一次**（`pos.c_guard_used = True`），将追踪倍数收紧为 `trail_tight`，自下一根生效，继承美股 `A1_US_150` 封顶且严格保持止损单调。

---

## 3. 方案一冻结实验矩阵、硬上限合规与诊断（闭合 `P0-3`, `P0-4`, `P1-1`, `P1-2`）

### 3.1 严格尊重现网风险硬上限（零杠杆膨胀）
- **计算顺序**：`现有动态风险（美股 U4×U1×H1 / 加密 C1×C3×H1a） → 乘实验风险系数 exp_mult → 硬上限截断（美股 min(..., 0.0175 * throttle_mult)；加密 min(..., 0.0143 * throttle_mult)） → 名义仓位与现金约束`。
- 所有实验风险倾斜系数均设计在 **`<= 1.00×`**（对结构劣势/过度延伸降权，绝不突破现网硬上限）。
- **固定缩放对照（严格因果，严禁事后均值反哺）**：预注册固定风险缩放组 `{0.75×, 0.85×, 0.95×, 1.00×}`；全量披露 `avg_risk_mult_theory`、`avg_risk_mult_filled`、`cap_clip_count`、`actual_risk_pct_mean`。

### 3.2 冻结实验清单（10 项正式实验 + 2 项探索对照 + 拆分与诊断）

| 优先级 | 实验代码 | 展开市场（独立实验数） | 参数网格与中心点 | 高原所需邻点票 | 关键工程与交易时序约束 |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **第一优先** | **`D_V6_FIB_TILT`** | `cr_only`（1） | `(w_gold, w_mid, w_deep)` 5 点：`{(1.00,0.90,0.65), (1.00,0.85,0.55), (1.00,0.80,0.45), (1.00,1.00,0.50), (1.00,1.00,0.00)}`；中心 **`(1.00, 0.85, 0.55)`** | `3 / 4` | 仅作用于加密 `V6`，`DC40` 不动；以最近已终结顺势笔 `[P_start, P_end]` 算回踩率（多头 `(P_end - low_t)/(P_end - P_start)`，空头镜像）：`[0.382,0.618]` 且未破活跃中枢反向边界取 `w_gold`，`>0.786` 或破反向边界取 `w_deep`，其余取 `w_mid`，无有效顺势笔回退 `1.00` |
| **第一优先** | **`A_ZS_TILT`** | `us_only` / `cr_only` / `both`（3） | `(e_hi, e_far) ∈ {(1.000,1.618), (1.618,2.618), (2.618,4.236)} × w_far ∈ {0.55, 0.65, 0.75}`（`w_mid=(1+w_far)/2`），共 9 点；中心 **`((1.618, 2.618), 0.65)`** | `6 / 8` | 扩展度 `E = d*(close_b - Z_edge)/max(H_zs, atr14)`；`E <= e_hi`（含 `E < 0`）或无活跃中枢取 `1.00`；`(e_hi, e_far]` 取 `w_mid`；`> e_far` 取 `w_far` |
| **第二优先** | **`A_ZS_SL`** | `us_only` / `cr_only` / `both`（3） | `beta ∈ {0.25, 0.50, 0.75}`，共 3 点；中心 **`0.50`**；**必附拆分对照 `A_ZS_SL_FIXED_QTY`**（仅收紧止损，股数仍按原 `2×ATR` 风险距计算） | `2 / 2` | 候选结构止损 `cand_sl = Z_edge - d * beta * atr14`；**仅当加缓冲后 `cand_sl` 严格比原 `2×ATR` 更紧**（多头 `cand_sl > orig_sl`，空头 `cand_sl < orig_sl`）时替换；次根开盘重算 `sd_open = d*(entry_open - sl)`，若跳空穿损或超出 `[0.5, 5.0]×ATR` 直接拒单（绝不静默裁剪） |
| **第二优先** | **`C_TRAIL_GUARD`** | `us_only` / `cr_only` / `both`（3） | `k_ext ∈ {1.618, 2.618, 4.236} × trail_tight ∈ {2.25, 2.50, 2.75}`，共 9 点；中心 **`(2.618, 2.50)`** | `6 / 8` | 仅作用于美股 A / 加密 DC（隔离 V6）；继承美股 `A1_US_150` 封顶；旧止损先判，新追踪次根生效且止损严格单调；美股入场当根不查止损与追踪，加密入场当根查止损且止损优先止盈 |
| **降级探索（非签发）** | **`B_FIB_3BUY`** | `us_only` / `cr_only`（2） | `delta ∈ {0.0, 0.25, 0.50} × fib ∈ {(0.236,0.618), (0.382,0.618), (0.382,0.786)}`；中心 **`(0.0, (0.382, 0.618))`** | 单列探索，不发 `Go` | 仅空槽独立建仓，**`source="CHAN_3BUY"`**；原生信号绝对优先；同标的不加仓；消耗冷却并服从行业/槽位/PIT 上限；止损 `min(close - 2*ATR, L_pull - 0.5*ATR)`（空头 `max`），次根跳空穿损或超出 `[0.5, 5.0]×ATR` 拒单；原生赢家保护严格过滤 `source=="NATIVE"`，被挤出计入损伤 |

- **两项纯诊断与结构敏感性（不入正式红线投票）**：
  1. **中枢成熟度诊断**：按冻结中枢 `n_zs ∈ {3, 4-5, >=6}` 与 `H_zs / ATR14` 分档统计原生突破交易的平均 R 与胜率；
  2. **斐波那契特异性对照**：在 `D_V6_FIB_TILT`（中心权重）与 `B_FIB_3BUY`（中心 `delta=0`）上，将 `[0.382, 0.618]`（宽 `0.236`）对比两个等宽非斐波那契区间 `[0.250, 0.486]` 与 `[0.514, 0.750]`；
  3. **老笔结构敏感性**：对全部 4 个正式中心以 `min_bi_delta=4`（老笔）单独复跑对照，不参与高原票数计算。

---

## 4. 7 条预注册机械红线、最小样本门禁与 5 截点物理截断（闭合 `P0-4`, `P0-5`）

1. **最小有效样本门禁**：按**实际发生干预的独立交易生命周期**计数（同一持仓多次触发只计 1 笔）。美股实验要求 `Q4_NEW34` 与 `PIT_TOP30_27Y` 均 `>= 20` 笔，加密实验要求 `CORE6` `>= 20` 笔，`both` 要求双市场均 `>= 20` 笔；不足直接判 **`证据不足`**（严禁发 `Go`）。
2. **7 条机械红线（全未舍入原始浮点判定，沿用 `growth_frontier_cert` 攻守双轨相对 `BASE_A1`）**：
   - **#1 `65/35` 联合**：进攻 `Q4_59 & PIT_59 ΔCAGR ≥ +0.30pp, ΔMDD ≤ +0.20pp` 且 `Q4_89 & PIT_89 ΔCAGR ≥ 0.00pp`；防守 `59 ΔMDD ≤ -1.00pp, ΔCAGR ≥ -0.30pp` 且 `89 ΔMDD ≤ -0.50pp, ΔCAGR ≥ -0.30pp`；
   - **#2 长周期 / OOS**：受影响市场 `LEGACY_27Y / OOS6` 达标（进攻 `ΔCAGR ≥ 0, ΔMDD ≤ +0.50pp`；防守 `ΔMDD ≤ -0.50pp, ΔCAGR ≥ -0.30pp`）；未受影响市场逐日误差严格 `== 0.0`；
   - **#3 高摩擦**：仅考核受影响市场——美股覆盖 `Q4_NEW34` 与 `PIT_TOP30_27Y` 各 `5+15bp` & `10+10bp`，加密覆盖 `CORE6` 的 `SL40` & `SL20+EX10`，全组达标且零新增熔断；
   - **#4 去偏差**：受影响市场 `PIT_TOP30_27Y` / `CORE6` 单腿达标且 `PIT_59` 联合过 #1；
   - **#5 前 5% 赢家保护**：固定 `BASE_A1` 原生前 `K = max(1, ceil(0.05*N))` 赢家窗口，严格过滤 `source == "NATIVE"`，损伤率 `≤ 5.0%`；
   - **#6 参数高原**：中心自身通过其余红线，且非空邻点集合中至少 `ceil(2 * N_neighbor / 3)` 在两池 `5.9Y` 联合达标（禁止空邻点集合过关）；
   - **#7 5,000 次耦合压测**：共享 `seed=20261213`、30 天块 1,825 天（2,159 日收益日历），进攻两池 `p_win ≥ 85%`, `ΔP99_MDD ≤ 0`, `Δp_trip ≤ 0`；防守两池 `ΔP50/P95/P99_MDD ≤ -0.50pp`, `Δp_trip ≤ 0`, 中位年化损失 `≤ 0.30pp`。
3. **5 截点物理截断零前瞻校验（在原始数据进入指标/状态机前切除未来行）**：
   - 美股：`2012-12-31`、`2022-06-30`（覆盖宏观、PIT 输入）；
   - 加密：`2023-06-30 23:59 UTC`、`2024-12-31 23:59 UTC` 及**日内 4H 截点 `2024-06-15 12:00 UTC`**（验证绝不读取当日未收盘 UTC 日线）；
   - 逐项断言前缀**完全相等**：时间轴、结构快照、信号列表、订单流水、持仓状态、净值曲线（最大误差 `== 0.0`）。

---

## 5. 三阶段交付边界与完整验收命令（闭合 `P1-3`）

- **Stage 1（因果核心状态机 + 8 大类病理单测）**：
  - 交付：`backtest/chan_fib_core.py`、`backtest/test_chan_fib_core.py`、`docs/dev_loop/20261227_fib_chan_research/02_HANDOFF.md`（Stage 1 段落）。
  - 单测必须覆盖 Astra R1 全部 8 大类病理用例：包含处理（空/单柱/连续内包/连续外包/完全相等/等高等低/零振幅）、分型确认（右柱连续反包单调性/极值与确认分离）、成笔（间距 2/3/4、同向延伸、反向不足间距忽略、合并柱越界、末笔未终结）、中枢（零宽交集、边界相触、连续延伸、离开再进入、新旧替换）、斐波那契（除零、极小中枢、多空镜像）、MACD（预热不足、零面积、临界阈值）、防重绘（逐前缀重算与替换未来极端行情、快照不可变）、数据异常（缺柱/重复/逆序/非有限价）。
- **Stage 2（双基线/覆盖率/全实验洁净室引擎 + 专项对抗单测）**：
  - 交付：`backtest/run_fib_chan_phase1_cert.py`（完整支持运行生成与 `--verify` 骨架）、`backtest/test_fib_chan_phase1_cert.py`、更新 `02_HANDOFF.md`。
  - 单测必须覆盖：`BASE` 与 `BASE_A1` 0.0 误差复现、5 截点物理截断全字段前缀一致、风险硬上限截断（绝不超 `1.75%/1.43%×throttle`）、`A_ZS_SL` 跳空拒单与 `FIXED_QTY` 拆分、`B_FIB_3BUY` 原生优先与 `source` 隔离防赢家污染、19 vs 20 笔样本门禁临界值、浮点红线边界与损坏 JSON 拒绝。
- **Stage 3（5,000 次耦合压测 + 全量结果生成 + 独立 `--verify` 闭环 + 全中文终审报告）**：
  - 交付：`backtest/results_fib_chan_phase1_cert.json`、`docs/fib_chan_phase1_cert_20261227.md`（含全部中文表格、两项诊断、老笔敏感性及 TradingView 零重绘看盘层需求说明）、更新 `02_HANDOFF.md`。
  - `--verify` 必须独立重算增量、邻点票数、赢家损伤与 7 项裁决，拒绝缺项、重复项、过期数据指纹及非有限数值。

### 完整可执行验收命令（Worktree 根目录执行）
```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py -v
& $py backtest/run_fib_chan_phase1_cert.py
& $py -m pytest backtest/test_fib_chan_phase1_cert.py -v
& $py backtest/run_fib_chan_phase1_cert.py --verify
```
