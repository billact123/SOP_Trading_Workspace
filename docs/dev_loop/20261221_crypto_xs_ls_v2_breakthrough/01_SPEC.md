# 立项规格书（01_SPEC · 终版冻结）：`SOP_Crypto_XS_LS v2` 加密多因子横截面 2.0 与双核加密合体突破认证

- **任务编号**：`20261221_crypto_xs_ls_v2_breakthrough`
- **定稿日期**：`2026-12-21`（已全量采纳 Astra 6.3 High R1 只读设计审核 [01_DESIGN_REVIEW.md](./01_DESIGN_REVIEW.md) 全部 3 项 `P0-01..03`、7 项 `P1-01..07` 与 6 项 `P2-01..06`）
- **目标分支（阶段三 Worktree）**：`feat/crypto-xs-ls-v2`
- **Worktree 路径**：`c:\Users\billl\.gemini\antigravity\scratch\wt_crypto_xs_ls_v2`
- **主工作区官方解释器**：`c:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`
- **协同模式**：Neon High（架构师/验收） + Astra 6.3 High（只读设计审核/分阶段编码） + Astra 6.3 XHigh（老法师独立全局复核）
- **阶段性质**：严格离线只读研究与洁净室认证；**零修改任何生产代码、Pine 脚本、既有数据与既有回测文件**。

---

## 1. 背景、突破目标与禁改红线

### 1.1 背景：Phase 1C 精准暴露的 4 个可根治硬伤与金矿线索
Phase 1C 终审（已合入本地 `main` `06d56cc`，结论 `No-Go`、`3/7`）证实：两项单因子逆波主力失败于四个可从第一性原理根治的结构性问题，而非横截面多空逻辑本身无效：
1. **单窗尖峰与 2025–2026 衰减**：单一 `L=14` 动量在 `L=10/21` 夏普骤降至 `0.40–0.74`；2025–2026 多头毛贡献转负、1D Rank-IC 转负。同杠杆对照组 `CTL_3D_K3_CARRY`（`MOM14_CARRY`）取得年化 `45.63%` / 回撤 `15.10%` / 夏普 `1.735`（`TIER_2X` 仍达 `1.30`），证明资金费 `Carry` 是强正交 Alpha；
2. **逆波加权（`1/ATR%`）单币轧空风险**：低波空头被严重重仓，导致 `2021-02-20 20:00 UTC` 假设 `+200%` 轧空 `UNI` 时单日损失高达 **`44.50% / 65.62%`**；而等名义对照组 `CTL_1D_K4_EQ` 在 `15 bps` 连续 WF 中已达 **`0.973`**（高于逆波的 `0.749`）；
3. **无缓冲高换手**：日频年均手续费吞噬年初权益约 `10%`、三日约 `6%`，拉低 `15 bps` 连续 WF；
4. **独立第三子账号人为新增熔断源**：三腿 `55/30/15` 在全部 4 组底座把历史卡尔玛全面推高、把 5 年 `P95/P99` 尾部回撤硬砍 **`3.7–4.4pp`**，但因给 XS 单独开一个 `30%` 锁存子账号，导致 5 年“任一子账号触熔断率 `p_trip`”上升 `+3.30 ~ +8.34pp`。

### 1.2 本轮突破设计核心假设（四大机制革新，零自由度先验构造）
1. **多周期波动调整动量 + 真实资金费 `Carry`（及 `BTC-Beta` 残差变体）**：消除 `L=14` 单点尖峰；
2. **废除 `1/ATR%`，改用等名义权重（`EQ`）**：单槽目标权重每币恒为 `± leverage / (2K)`（例如 `K=4, L=0.75` → 单槽单币目标 **`9.375%`**；跨槽净额抵消、未满槽及盘中价格漂移会影响实际敞口，极端冲击仍以模块 3 真实逐柱回放为准）；
3. **滞回缓冲带状态机（`B = K + buffer_ext`，基准 `buffer_ext = 2`）**：逐槽独立追踪上期持仓符号，压降无效翻仓磨损；
4. **加密双核合体架构（`UNIFIED_CRYPTO`）**：保持外部 **`65% 美股 / 35% 加密`** 双账号不变，在加密子账号内部合并时序趋势 `SOP_Crypto_v7` 与横截面多空 `XS v2`，共享一套 `H1`（`18%/28% → 0.65×/0.35×`）与同一道 `40%` 熔断锁存，不新增第三个独立锁存源。

### 1.3 非目标与绝对禁改红线（Non-Goals）
- **明确不做**：不改生产 `bot/`、不改 Pine 脚本、不联网抓取新数据、不做无边界参数搜索、**严禁事后将对照组/邻点提拔为晋级冠军**。
- **绝对禁改**：`bot/`、`pine/`、`backups/`、`.env*`、`GEMINI.md`、`.agents/`、全部 `backtest/data/`、既有 `backtest/run_*.py`、`backtest/test_*.py`、`backtest/results_*.json`、`backtest/audit_2adb957_cleanroom/cleanroom_core.py`。
- **严格改动白名单（仅允许以下 5 类路径，超出直接判不通过）**：
  1. `backtest/run_crypto_xs_ls_v2.py`（新增）
  2. `backtest/test_crypto_xs_ls_v2.py`（新增）
  3. `backtest/results_crypto_xs_ls_v2.json`（新增）
  4. `docs/crypto_xs_ls_v2_breakthrough_cert_20261221.md`（新增）
  5. `docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/**`（本任务交接包文档与会话记录）
- **安全与语言红线**：禁止 `git push`、禁止强推、禁止触碰 VPS；原始 CSV 始终以只读 `rb` 模式打开，**严禁调用旧版带 Phase 1C 目录副作用的 `phase1c.read_raw(physical=True)`**（截断临时数据仅允许写入内存 `io.BytesIO` 或本任务白名单目录）；所有面向人的文档、交接单、审计单与 Markdown 表格统一中文（标的代码、代码标识符、原始文件名除外）。

---

## 2. 数据底座、零前瞻与冻结数学定义

### 2.1 数据底座与资金费口径（采纳 `P0-03`, `P1-01`, `P2-06`）
- **严格按清单读取**：仅读取 `backtest/data/crypto_xs_25_pit/manifest.json` 登记的 **34 币、68 份有效 CSV**（34 份 4H K 线 + 34 份真实资金费率文件，断言 `len(symbols) == succeeded_count == 34`），**严禁按目录 glob 匹配**（目录下存在失败标的遗留文件 `fapi_TRXUSDT_4h.csv`，必须忽略）。
- **诚实数据披露**：① 固定 34 币母池存在**退市遗漏与幸存者偏差**；② 实际资金费存在变频记录（`1H: 208` / `2H: 98` / `4H: 13,854` / `8H: 209,522`），统一称为**按真实结算事件聚合**而非“固定 8H 资金费”，完整日有效性延续 Phase 1B 规则（完整日内 `counts[full] > 0`，并按精确毫秒将 `[T_rebal, T_rebal + 1000ms)` 首秒事件归属旧仓），在输出 JSON 与报告中同步记录各结算间隔计数。
- **时间区间**：预热起 `2020-01-01`；2020 历史前推验证段 `2020-03-01 ~ 2020-12-31`（覆盖 `2020-03-12` 崩盘，并诚实披露 2020 段已被前期研究观察、属历史前推验证而非全新未见数据）；主段 `2021-01-01 ~ 2026-12-07`；连续 WF 测试期 `2023-01-01 ~ 2026-12-07`；联合压测统一日历 `2021-01-04` 建账（`10,000 USD`）、配对收益日 `2021-01-05 ~ 2026-12-02`（共 `2,158` 日，美股休市记 `0.0`）。
- **严格因果原则**：任何交易日 `t` 的池筛选、排名、波动率、`Beta`、`Carry`、滞回状态机及目标权重，严格只使用截止 `t-1` 日收盘前（即 `t` 日 `00:00 UTC` 前）已完全收盘的数据。
- **只读复用组件**：仅复用 `phase1b.truncate_csv` / `phase1b.panel` / `phase1b.pool_masks` / `prior.read_bars` / `prior.zscore` / `prior.metrics`、`a1`、`dir3`、`cleanroom_core` 与实时对照 `phase1c.simulate()`；**v2 独立实现 `Config`、`Market`、因子计算、`select_hysteresis()`、`simulate()` 与 `path_targets()`**（采纳 `P0-02`）。

### 2.2 底层池、配置键与三大核心因子（采纳 `P1-02`）
- **配置对象与唯一键 `Config.key`**：包含全部结构维度：
  `factor, w_mom (tuple[int,int,int]), w_carry (int), pool (int), k (int), buffer_ext (int), period (int), inverse (bool), leverage (float)`
  （例：`PIT15_MC_M7-14-28_C7_K4_B6_EQ_3D_0.75x`）。
- **底层池**：沿用 `PIT_TOP15`（过去 30 个完整日成交额均值的降序前 15 币，满足连续 30 个完整日、`close[t-1] > 0`、`atrp[t-1] > 0` 且有限、`adv > 0` 且有限；同分按币名稳定排序）。
- **截面标准化**：沿用 `prior.zscore`（`ddof=0`）：当日有效集合内减均值除总体标准差（标准差为 `0` 返回 `NaN`）。不额外引入裁切自由度。
- **单币基础日收益**：`r_{i,t-1} = close_{i,t-1} / close_{i,t-2} - 1`（`pct_change(fill_method=None)`）。

1. **`MH_MOM`（多周期波动调整动量）**：
   - 窗口组 `W_mom`（基准 `(7, 14, 28)`；扰动 `(5, 10, 20)` 与 `(10, 21, 42)`；须全部动态计算，不依赖旧版预计算字典）：
     - 每个 `L ∈ W_mom`：`raw_L = (close[t-1] / close[t-1-L] - 1) / std(r[t-L .. t-1], ddof=1)`（`std == 0` 置 `NaN`）；
   - 仅在当日 `mask`（`PIT_TOP`）内 3 个 `raw_L` 均有限的共同子集上分别做池内截面 `zscore` 后等权平均：`MH_MOM = (z_L1 + z_L2 + z_L3) / 3.0`。

2. **`CARRY`（永续资金费率反向套息）**：
   - 回看窗 `W_carry`（基准 `7` 个完整日；扰动 `3` 与 `14` 日）：
   - `carry = -sum(rate[t-W_carry .. t-1])`（要求窗口内全部 `W_carry` 个完整日 `rate` 均有限）。

3. **`RESID_MH_MOM`（BTC-Beta 严格因果残差多周期动量）**：
   - 以 `BTC` 日收益 `r_BTC` 为市场因子；
   - 对每个非 `BTC` 币 `i` 与完整日 `s`：
     - 滚动 30 日因果回归系数：`beta_{i,s} = Cov(r_i[s-30..s-1], r_BTC[s-30..s-1], ddof=1) / Var(r_BTC[s-30..s-1], ddof=1)`（要求 30 对日收益均有限且 `Var > 0`；**严格滞后 1 日**，计算 `s` 日残差只用截止 `s-1` 的 `beta_{i,s}`）；
     - 单日残差：`e_{i,s} = r_{i,s} - beta_{i,s} * r_BTC[s]`；
   - **`BTC` 自身特判**：定义 `e_{BTC,s} = NaN`，在 `RESID_MH_MOM` 与 `RMC` 中明确将 `BTC` 排除出有效池（最多 14 币，并在报告显式披露）。
   - 对窗口组 `W_mom`（**`RMC` 同步接受 `W_mom` 参数高原扰动 `(5,10,20)` / `(10,21,42)`**）：
     - 统一冻结为**简单累计和 t-stat 公式**：`resid_raw_L = sum(e[t-L .. t-1]) / std(e[t-L .. t-1], ddof=1)`（要求窗口内全部 `L` 日残差有限；`std == 0` 置 `NaN`；**不使用复利公式**）；
   - 在 `mask & (coin != BTC)` 且 3 窗均有限的共同子集上分别做截面 `zscore` 后等权平均：`RESID_MH_MOM = (z_L1 + z_L2 + z_L3) / 3.0`。

4. **两大零自由度合成因子**：
   - **`MC`**：在 `mask` 内 `MH_MOM` 与 `CARRY` 均有限的共同子集上分别做 `zscore` 后等权平均：`MC = 0.5 * z(MH_MOM) + 0.5 * z(CARRY)`；
   - **`RMC`**：在 `mask & (coin != BTC)` 内 `RESID_MH_MOM` 与 `CARRY` 均有限的共同子集上分别做 `zscore` 后等权平均：`RMC = 0.5 * z(RESID_MH_MOM) + 0.5 * z(CARRY)`。
   - **路径级重算（采纳 `P0-02`）**：在 MC 退市模拟中，`path_targets(removed)` 必须先按 `~removed` 重新排 `PIT_TOP{pool}` 有效池，再在该路径的新有效池内**重新执行上述全部多窗口 / Carry / 合成截面 `zscore`**，绝不复用未剔除退市币的预计算合成得分！

### 2.3 等名义权重、滞回缓冲带状态机与槽位生命周期（采纳 `P1-03`）
- **等名义权重（`inverse = False`）**：单槽选中 `K` 个多头与 `K` 个空头时，每个选中币单槽目标权重为 `± leverage / (2 * K)`；单槽目标毛名义敞口恒为 `leverage`（基准 `0.75×`、`K=4` 时单槽单币目标 **`9.375%`**；跨槽净额抵消、未满槽、漂移会影响实际账户总毛敞口）。
- **滞回缓冲带选币（`B = K + buffer_ext`）**：
  - 维护 `P` 个错期槽位各自独立的上一期目标符号 `prev_sign[slot, coin] ∈ {-1, 0, +1}`；
  - 当槽位 `m` 到期换仓时，对当日有效且打分有限的 `M` 个币（若 `M < 2 * K`，本槽位目标与 `prev_sign` 清零，不强行开单；若池宽 `< 2 * K` 则全部槽位清空）按降序稳定排序得 `rank_long ∈ {1..M}` 与 `rank_short = M + 1 - rank_long`（同分按币名稳定排序）：
    1. **多头先留后补**：先保留 `prev_sign == +1` 且有效、`rank_long <= B` 且 `rank_short > K` 的币（按 `rank_long` 升序最多 `K` 个）；空位按 `rank_long` 升序从未选多头且 `rank_short > K` 的币中补满至 `K` 个；
    2. **空头先留后补（与多头严格互斥）**：先保留 `prev_sign == -1` 且有效、未被多头选中且 `rank_short <= B` 的币（按 `rank_short` 升序最多 `K` 个）；空位按 `rank_short` 升序从未被多头/空头选中的币中补满至 `K` 个；
    3. 更新该槽位 `prev_sign` 与目标权重向量。
- **槽位生命周期冻结（消除歧义）**：
  1. **普通起跑**：所有槽位目标与 `prev_sign` 初始化为零，按 `m = (t - anchor) mod P` 逐槽建仓；
  2. **空池（`M < 2K`）与恢复**：当日 `M < 2K` 时清空所有槽位目标与 `prev_sign`；后续恢复 `M >= 2K` 时从零符号状态逐槽重建；
  3. **WF 换配置**：每年 `01-01 00:00 UTC` 先按旧仓结算资金费与盯市得到权益；若新配置 `!=` 旧配置（或首测试日），清空并一次性将全部 `P_new` 个槽位用当日新目标与新 `prev_sign` 初始化（`anchor = i`），按净仓差 `|q_new - q_old|` 计费；
  4. **WF 同配置跨年**：原样继承所有槽位目标、`prev_sign` 与 `anchor` 轮转，零额外重置；
  5. **零量柱占位强平**：首次观察到已收盘 `volume == 0 & close > 0` 占位柱后，按该柱收盘价结清净持仓中该币腿并扣费；该币次日自然脱离有效池，并在下一次槽位到期重算时从 `prev_sign` 移除；
  6. **MC 永久退市移池**：某币永久退市移出后续候选池后，立即清仓该币并**同步清除所有槽位中该币的目标权重与 `prev_sign`**，同时在后续日期重新筛选 `PIT_TOP` 与截面标准化。

### 2.4 冻结主力候选集（3 个，唯一参评）与对照消融集（7 个，禁晋级）

| 代号 | 角色 | `eligible_for_promotion` | 因子 | `W_mom` | `W_carry` | `P` | `K` | `B` | 权重 | 杠杆 | 池宽 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`V2_MC_3D_K4`** | **主力 #1** | `true` | `MC` | `7/14/28` | `7` | `3D` | `4` | `6` | `EQ` | `0.75×` | `15` |
| **`V2_MC_1D_K4`** | **主力 #2** | `true` | `MC` | `7/14/28` | `7` | `1D` | `4` | `6` | `EQ` | `0.75×` | `15` |
| **`V2_RMC_3D_K4`** | **主力 #3** | `true` | `RMC` | `7/14/28` | `7` | `3D` | `4` | `6` | `EQ` | `0.75×` | `15` |
| `CTL_P1C_1D_K4` | Phase 1C 基准对照 | `false` | `MOM_VOLADJ_14D` | `14` | — | `1D` | `4` | `4` | `1/ATR%` | `0.75×` | `15` |
| `CTL_P1C_3D_K3` | Phase 1C 基准对照 | `false` | `MOM_VOLADJ_14D` | `14` | — | `3D` | `3` | `3` | `1/ATR%` | `0.75×` | `15` |
| `CTL_MHMOM_3D_K4` | 消融：去 Carry | `false` | `MH_MOM` | `7/14/28` | — | `3D` | `4` | `6` | `EQ` | `0.75×` | `15` |
| `CTL_CARRY_3D_K4` | 消融：纯 Carry | `false` | `CARRY` | — | `7` | `3D` | `4` | `6` | `EQ` | `0.75×` | `15` |
| `CTL_MC_3D_K4_NOBUF` | 消融：去缓冲带 | `false` | `MC` | `7/14/28` | `7` | `3D` | `4` | `4` | `EQ` | `0.75×` | `15` |
| `CTL_MC_3D_K4_INV` | 消融：逆波加权 | `false` | `MC` | `7/14/28` | `7` | `3D` | `4` | `6` | `1/ATR%` | `0.75×` | `15` |
| `CTL_MC_3D_K4_H1` | 诊断：XS 内置 `H1` | `false` | `MC` | `7/14/28` | `7` | `3D` | `4` | `6` | `EQ` | `0.75×` | `15` |

---

## 3. 六大洁净室认证模块规格

### 3.1 模块 1｜基线 1:1 复现、物理截断零前瞻与 2020 历史前推验证（采纳 `P0-01`, `P0-03`, `P1-07`, `P2-03`, `P2-04`, `P2-06`）
1. **Phase 1C 实时 1:1 对齐**：`CTL_P1C_1D_K4` 与 `CTL_P1C_3D_K3` 直接与 `phase1c.simulate()` 实时输出比较（`7.5 / 15.0 / TIER_1X / TIER_2X`），逐日 `nav`、逐日 `turnover`、逐日 `paid` 最大绝对误差严格 `== 0.0`。
2. **字节级物理截断 + 未来扰动**：
   - 在 `2022-06-30` 与 `2024-06-30` 从 manifest 登记的 68 份原始 CSV 以 `rb` 只读打开，将截断字节写入内存 `io.BytesIO`（**不修改原始 CSV，也不写入白名单外目录**）；
   - 断言全部 3 个主力在重叠前缀上的特征、`NET_FIXED` 净值、`00:00`/`12:00 UTC` 切点、`+4H` 延迟与连续 WF 前缀（注：`2022-06-30` 验证训练轨迹前缀，`2024-06-30` 验证 `547` 日 WF 测试前缀）最大误差严格 `== 0.0`；
   - 增加单日未来数据扰动单测（扰动 `t` 日收盘价、资金费、`BTC` 收益，断言 `t` 日及此前目标与特征误差严格 `== 0.0`）。
3. **2020 历史前推验证（`2020-03-01 ~ 2020-12-31`，诚实处理 `RMC` 预热约束）**：
   - `2020-01-01 ~ 2020-02-29` 预热；自 `2020-03-01` 单位净值起跑至 `2020-12-31`（`7.5 / 15.0 / 25.0 / TIER_1X / TIER_2X`）；
   - 每个候选显式记录：`first_entry_date`（首次建仓日）、`active_days`（有效持仓天数）、`march_ret_pct`、`march_min_equity_pct`、`march_active_days`（3 月 1–31 日有持仓天数）。
   - **冻结 `RMC` 预热规则（回应 `P0-01`）**：`RMC` 因 30 日滞后 Beta + 28 日残差窗需 59 日连续收盘，在 3·12 期间必然空仓（`2020-03-31` 恰好满 8 币首次建仓）。门禁 #3 仍统一检验完整 `2020-03-01 ~ 2020-12-31` 收益/回撤/最低权益，并**新增 `active_days >= 180`** 防止长期空仓钻空子；报告与 JSON 必须明确标注 `RMC` 在 `2020-03-12` 空仓（首次建仓 `2020-03-31`，闭区间 3 月末仅持仓 1 天 `march_active_days == 1`，无 3·12 持仓敞口证据）。

### 3.2 模块 2｜参数高原、连续账户锚定 WF 与修正后 2025–2026 IC 归因（采纳 `P1-04`）
1. **多维紧邻参数高原（门禁 #2，`7.5 bps` 判定，同步披露 `15.0 bps` 与 `TIER_1X`）**：
   - 围绕每个主力单维扰动（不含中心自身）：`W_mom ∈ {(5,10,20), (10,21,42)}`（2 点）、`W_carry ∈ {3, 14}`（2 点）、`pool ∈ {12, 18}`（2 点）、`K ∈ {3, 5}`（同步 `B = K + 2`，2 点）、`buffer_ext ∈ {0, 3}`（固定 `K=4`，2 点）、`leverage ∈ {0.50, 1.00}`（2 点）、周期 `P`（`3D` 主力测 `{2, 4}` 共 **14 点**；`1D` 主力测 `{2}` 共 **13 点**）。全部邻点 `eligible_for_promotion = false`。
2. **连续账户锚定 Walk-Forward（2023–2026）**：
   - 主共享网格 `wf_main`（8 组）：`factor ∈ {MC, RMC} × period ∈ {1, 3} × pool ∈ {15, 20}`（均 `EQ, W_mom=(7,14,28), W_carry=7, K=4, B=6, L=0.75×`）。
   - 辅助网格（仅诊断）：`wf_mc_only`（4 组）、`wf_rmc_only`（4 组）。
   - 按训练集 `15.0 bps` 与 `7.5 bps` 夏普分别择优（平手差 `<1e-12` 按更低累计换手 → 键字典序破平）；年度切换语义严格遵守 §2.3。
3. **权益金额口径 Alpha 归因与无前瞻 IC（根治 `P1-04` / 旧 `P2-R1-01`）**：
   - 逐年（2021–2026）金额归因：`多头价格毛盈亏 + 空头价格毛盈亏 - 资金费支付 - 交易费 = 年内权益净变动`，残差 `< 1e-9`；
   - **严格因果 IC 规则（禁止旧版 `ic_labels()` 先滤未来标签再排名）**：每日 `t` 严格先按当日有效池 `valid_t` 全部币计算当日因子排名及顶/底 `K` 多空集合，再匹配前瞻 `1D / 3D` 收益标签；未来发生零量柱/缺失的币直接置 `NaN`（不补位、不重新排名、不改变当日多空分组）；有效样本 `< 2`（相关性）或任一侧为空（多空价差）时跳过该日并记入缺失计数。单测必须包含 **`2026-06-21` `TON`（`06-23` 零量柱）回归用例**。

### 3.3 模块 3｜集中度、极端冲击与分批 1,000 次蒙特卡洛（采纳 `P2-02`）
- `Leave-Top-1/2/3-Coins-Out`：从 34 币母池彻底移除贡献最高 1/2/3 币后从头重跑（`7.5 bps` & `TIER_1X`）；
- 确定性最坏单次冲击：遍历全部持仓日与全部 6 根 4H 柱，最大名义多头 `-95%` 暴雷与最大名义空头 `+200%` 轧空（强平费 `20 bps`，剩余柱按真实价格推演至收盘），报告最坏单日净值损失、最坏 4H 盘中最低权益与穿仓标志；
- 1,000 次蒙特卡洛逐路径重演（`SEED = 20261221`）：**分批向量化运行**并单测验证批大小一致；每路径随机 3 天最大多头 `-80%` 永久退市（移出池并清除所有槽位残留、重算截面因子）+ 2 天最大空头 `+150%` 轧空；汇报 `P50/P95/P99` 年化、回撤及 **最低盘中权益跌破 `25%`** 的路径比例。单测必须包含无冲击路径与正常 `simulate()` 逐日完全一致的断言。

### 3.4 模块 4｜执行微结构、UTC 错峰、延迟与盈亏平衡扫描
- 复用 Phase 1C 精确毫秒资金费归属（首秒归旧仓）、`NET_DRIFT` 诊断、`TIER_1X / TIER_2X` 分层滑点、6 UTC 切点（`00/04/08/12/16/20 UTC`，24h 左闭右开 6 根完整 4H 柱）、`+4H` 延迟成交（`00:00` 冻结信号与档位，`04:00` 首秒资金费归旧仓）、`5..40 bps` 9 点盈亏平衡扫描。

### 3.5 模块 5｜`UNIFIED_CRYPTO` 双核合体（主口径）+ 三子账号对照（采纳 `P1-05`, `P2-05`）
- **底座与日历**：复用 `phase1c.foundations()` 的 4 组底座（`Q4_BASE`, `Q4_A1_US_150`, `PIT30_BASE`, `PIT30_A1_US_150`）、**历史与抽样统一使用关闭 H1 与熔断的原生（raw）日收益 `series[group, True]`**（`replay=True` 彻底保证 100% 苹果对苹果同引擎比较！）、同一日历（`2021-01-04` 建账 `10,000 USD`，`2021-01-05 ~ 2026-12-02` 共 `2,158` 配对日）与 `dir3.block_indices(seed=20261213, block=30, horizon=1825, runs=5000)`。XS 腿主口径使用 `TIER_1X`（另附 `7.5 bps` 敏感性）。
- **主架构 `UNIFIED_CRYPTO`（外部 `65/35` 双账号，加密内 `w_v7 / w_xs` 每日固定配比合成）**：
  - 预注册加密内部配比：`70/30` 与 `60/40`（门禁 #7 主评估），另附 `50/50` 与外部 `60/40`（`60% 美股 / 40% 双核加密`）诊断对照；
  - 内部收益说明：`r_cr_raw[t] = w_v7 * r_v7_raw[t] + w_xs * r_xs_raw[t]`（等效于同一加密子账号每日成本忽略不计的内部名义配比平衡；在报告显式披露该假设）；
  - **风险净值与划转账本分离**：维护 `(nav_us, peak_us, dd_us, locked_us)` 与 `(nav_cr, peak_cr, dd_cr, locked_cr)`（外部划转**不**改变 `nav/peak/dd` 回撤档位）；每日分别计算 `m_us = 0.35 if dd_us>=0.22 else (0.65 if dd_us>=0.15 else 1.0)`、`m_cr = 0.35 if dd_cr>=0.28 else (0.65 if dd_cr>=0.18 else 1.0)`，更新 `nav/value`，美股 `dd>=0.35` / 加密 `dd>=0.40` 永久锁存并退出再平衡；外部 `H5b` 再平衡偏离 `±8%`、单次上限活跃权益 `15%`、最低 `10 USD`、接收方扣 `5 bps`。
  - **输出约定**：`P50 / P95 / P99` 明确指 **5 年路径最大回撤分位数**；同步单列加密单子账号自身对比（纯 `Crypto_v7` vs 双核加密 `70/30`, `60/40`, `50/50`）与原版归档历史 `65/35` 交叉核对值。
  - **标量-向量化验证 + 边界单测**：实现纯 Python 标量参考 `unified_scalar()`，断言真实历史路径、抽样前 64 条路径及人工构造的降档/锁存/15%上限/10美元门槛边界样例误差 `< 1e-10`。
- **次架构对照 `THREE_SUBACCOUNT`（仅诊断）**：`60/30/10`、`55/30/15`（XS `30%` 独立锁存），并列对比关闭 vs 开启单次日收益级 `XS H1`（`12%/18% → 0.65×/0.35×`，仅施加一次且不叠加杠杆缩放）。

---

## 4. 7 条预注册铁血门禁、决选规则与 JSON Schema（采纳 `P1-06`）

> 全部门禁按未舍入原始浮点值判定；指标计算时若出现零分母（如全期波动率为 `0`）或非有限值（`NaN/inf`），**明确返回失败原因**，不得用 `0.0` 掩盖无效指标。仅 3 个主力候选（`V2_MC_3D_K4`, `V2_MC_1D_K4`, `V2_RMC_3D_K4`）具备晋级资格。

| 门禁 | 机械判定标准（未舍入原值） |
| :--- | :--- |
| **#1 双倍分层压力** | `TIER_2X` 下主段净夏普 `>= 0.90`、最大回撤 `<= 22.0%`、最低 4H 盘中权益 `> 25.0%`、`exhausted == 0` |
| **#2 参数高原稳健性** | 紧邻扰动集合（`7.5 bps`，不含中心）合格率 **`>= 75.0%`**（`14` 点至少 `11` 点、`13` 点至少 `10` 点满足 `CAGR >= 12.0%, Sharpe >= 1.10, MaxDD <= 22.0%, min_intraday > 25.0%, exhausted == 0`） |
| **#3 2020 前推与连续 WF** | ① `2020-03-01 ~ 2020-12-31`（`7.5 bps`）累计收益 `> 0.0%`、`MaxDD <= 25.0%`、`min_intraday > 25.0%`、且 `active_days >= 180`；② 共享 8 组主网格连续 WF（按训练集 `15.0 bps` 夏普择优）`15.0 bps` 同费率夏普 **`>= 0.90`** 且 `TIER_1X` 夏普 **`>= 1.00`** |
| **#4 去明星币集中度** | `Leave-Top-2-Coins-Out` 从头重跑主段（`7.5 bps`）：`CAGR >= 12.0%`、`Sharpe >= 0.95`、`MaxDD <= 25.0%` |
| **#5 极端暴雷与轧空** | 全期全部持仓日与 6 根 4H 柱遍历：多头 `-95%` 与空头 `+200%` 最坏单日损失均 **`< 25.0%`**、最低盘中权益 **`> 25.0%`**、零穿仓 |
| **#6 执行时点稳健性** | 6 个 UTC 切点至少 **`5/6`** 满足（`7.5 bps`, `Sharpe >= 1.00`, `MaxDD <= 25.0%`），且 `+4H` 延迟（`7.5 bps`）夏普 **`>= 0.90`** |
| **#7 加密双核合体增效** | `UNIFIED_CRYPTO`（外部 `65/35`，`TIER_1X`）下存在**同一加密内部配比**（`70/30` 或 `60/40`），在全部 4 组底座中同时满足：历史卡尔玛 `> 基准`、历史夏普 `> 基准`、抽样 `P95 < 基准`、`P99 < 基准`、且 **`Δp_trip <= 0.0`** |

- **终审决选规则**：
  - 存在通过 `7/7` 的主力 → `verdict = "Go"`；多个均 `7/7` 时按严格字典序选唯一胜出者：`(-TIER_2X_sharpe, worst_shock_loss, TIER_2X_turnover, config_key)`；
  - 无 `7/7` 但存在通过 `>= 5/7` 且必过 `#1, #5, #7` → `verdict = "Conditional-Go"`, `winner = None`（记录缺口）；
  - 否则 → `verdict = "No-Go"`, `winner = None`。
- **JSON Schema 契约（`schema_version = "crypto_xs_ls_v2.v1"`）**：
  - 根键：`schema_version`, `seed`, `sampling`, `bounds`, `manifest_stats`（含资金费间隔分布）, `limitation`, `alignment`, `prefix`, `early`, `walk_forward`, `controls`（7 项，`eligible_for_promotion=false`）, `V2_MC_3D_K4`, `V2_MC_1D_K4`, `V2_RMC_3D_K4`（3 项，`eligible_for_promotion=true`，各自含 `config_key`, `execution`, `plateau`（`14/13/14` 点）, `attribution`, `ic`, `concentration`, `shock`, `mc`（含 `below_25_pct_ratio`）, `utc`, `stops`）, `joint`（含 `archive`, `unified_crypto`, `single_crypto_account`, `three_subaccount`）, `gates`, `decision`；
  - `validate(data)` 必须严格校验上述集合、数值有限性（`allow_nan=False`）、禁止对照/邻点晋级、并独立复算 `gates` 与 `decision` 确保 100% 一致。

---

## 5. 分阶段交付与验收命令（采纳 `P1-07`, `P2-01`）

- **Stage 1（特征、执行、模块 1–4 与 P1 单测）**：按「① 特征与因果 → ② 滞回执行引擎 → ③ 模块 1–4 认证」三检查点实现 `backtest/run_crypto_xs_ls_v2.py` 与 `backtest/test_crypto_xs_ls_v2.py`（标明 `@pytest.mark.integration` 分离依赖 JSON 的测试）。
- **Stage 2（模块 5–6、全量实跑、Schema 校验与中文终审报告）**：完成 `UNIFIED_CRYPTO` + `THREE_SUBACCOUNT` + 7 门禁 + `validate()` + 全套单测 + 生成 `backtest/results_crypto_xs_ls_v2.json` + 全中文报告 `docs/crypto_xs_ls_v2_breakthrough_cert_20261221.md`。
- **冻结验收顺序（逐条检查 `$LASTEXITCODE`）**：

```powershell
$py = 'C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider -m "not integration"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -B backtest/run_crypto_xs_ls_v2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --name-status main...HEAD
git diff --name-status HEAD
git ls-files --others --exclude-standard
git diff --check main...HEAD
git diff --check HEAD
```
