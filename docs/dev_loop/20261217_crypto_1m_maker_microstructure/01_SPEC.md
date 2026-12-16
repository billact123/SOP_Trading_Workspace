# 立项规格书 · 方向 1B：加密 `1m` 微结构执行认证（`SOP_Crypto_v7`）

2026-12-17 · 分支 `feat/crypto-1m-maker-microstructure` · 任务 ID `20261217_crypto_1m_maker_microstructure`

## 1. 背景与目标

在 [加密降换手与抗滑点研究报告](../../crypto_anti_slippage_research_20261213.md) 中，以 4H 柱粗粒度撮合发现 `R4_MAKER_010_FB` 看似具备显著正收益，但受限于 **4H 棒内价格路径顺序不可见** 与 **逆向选择（成交集中于反向扫损单）** 两大盲区，未予直接放行。

本轮目标是在冻结的现网 **`a96ebae` 加密 `SOP_Crypto_v7`（`CORE6`：`BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, LINKUSDT, SUIUSDT`，`2021-01-01 ~ 2026-12-03`）** 之上，基于刚落盘的 **2,221 个信号入场 4H 柱完整 `240` 根真实 `1m` K 线窗口**（[manifest.json](../../../backtest/data/crypto_1m_entry_windows/manifest.json)），完成短窗 Post-Only Maker + 超时回退 IOC（及纯 Maker 跳过）微结构执行的严格离线认证。

## 2. 非目标与禁改红线

- **绝对禁止修改** 任何生产或已有文件：`bot/`、`pine/`、`GEMINI.md`、`.agents/`、既有 `backtest/run_*.py`、`.env*` 与 `backups/`。
- **绝对禁止** 执行 `git push`、部署操作或实盘接口调用。
- **不改策略信号与风控内核**：严禁修改 `V6` / `DC` 开仓信号、初始止损距离、追踪止损倍数、`H1a (18%/28%)`、`C1 (BTC_ATR>6% -> 0.70x)`、`C3 (空头 0.85x)` 与 UTC 周末过滤。

## 3. 核心建模与撮合规范

### 3.1 同源双基线核对
1. **`4H_BASELINE_REF`**：精确复现 `a96ebae`（`V0_A96`：`risk=1.43%`, `H1a 18%/28%`, `C1`, `C3`, `fee_taker=5bp`, `sl_slip=20bp`）4H 撮合口径。
2. **`1M_TAKER_BASELINE`**：入场仍按 `bars_1m[0].open` 以 Taker 成交（`fee_taker=5bp` + 对应 `entry_taker_slip`），但**入场当根 4H 柱内的 SL/TP 判定严格按 `240` 根 `1m` K 线逐分钟因果推进**，用于隔离「1m 分辨率本身」与「Maker 执行机制」的真实贡献。

### 3.2 严格因果 `1m` 挂单与回退规则
- **挂单价格**：在入场 4H 柱第 0 分钟开盘 `open_0 = bars_1m[0].open` 下 Post-Only 限价单：
  - 做多：`limit_px = open_0 * (1 - off)`
  - 做空：`limit_px = open_0 * (1 + off)`
  - 其中 `off == 0` 视为挂在盘口最优价 `open_0`，**严禁假设免费瞬时成交**，必须同样接受分钟级穿透/触价成交检验。
- **双成交判定口径**：
  1. **主判据（严格穿透 Strict Trade-Through）**：做多需某分钟 `bars_1m[m].low < limit_px`、做空需 `bars_1m[m].high > limit_px`（消除队列排队乐观偏差，作为唯一放行主口径）。
  2. **对照敏感度（触价成交 Touch-Fill）**：做多 `low <= limit_px`、做空 `high >= limit_px`（仅作理论上界对照，不用于放行门禁）。
- **超时回退（`POST_ONLY_IOC_FB`）**：
  - 在第 `0 .. T-1` 分钟内首次满足成交条件即在对应 `m_fill` 分钟以 `limit_px` 成交（`fee_maker = 2 bps`, 滑点 `0 bps`）。
  - 若第 `0 .. T-1` 分钟均未成交，则在第 `T` 分钟开盘（即 `bars_1m[T].open`）撤单并发送 IOC 市价单：
    - 成交价：`open_T * (1 + d * entry_taker_slip)`（做多 `+`，做空 `-`），手续费 `fee_taker = 5 bps`。
    - **重新校验定仓护栏**：按实际下单参考价重新计算 `dist = d * (ent - sl)`，校验 `0.5 * atr <= dist <= 5.0 * atr`；若 `open_T` 已穿透止损或超护栏，则直接放弃该单，记为 `fallback_aborted`。
- **入场当根 4H 柱内逐分钟 SL/TP 保守顺序**：
  - 成交发生在第 `m_fill` 分钟（Maker 取命中分钟 `m_fill`，IOC 回退取 `T`，`1M_TAKER_BASELINE` 取 `0`）：
    - 在 `m_fill` 同一分钟内，**保守优先检查是否触发 `cur_sl`**（按 `sl_slip` 扣滑点），且**不在 `m_fill` 同一分钟内假设止盈先于成交触发**。
    - 从 `m = m_fill + 1 .. 239` 逐分钟检查：若同一 1m 柱同时触及 `cur_sl` 与 `tp`，保守判 **`cur_sl` 先触发**。
    - 4H 收盘时若持仓仍存活，按成交后 `m_fill .. 239` 的真实极值更新 `peak` 与 `DC` 追踪止损 `cur_sl`；后续 4H 柱沿用原 `a96ebae` 4H 引擎。

### 3.3 实验矩阵与成本压力网格
1. **`POST_ONLY_IOC_FB` 主矩阵**：超时窗 `T ∈ {1, 2, 3, 5, 10, 15}` 分钟 × 偏置 `off ∈ {0, 2, 5, 10}` bps（24 组，重点对比 `Strict Trade-Through` 与 `Touch-Fill`）。
2. **`POST_ONLY_SKIP` 对照组**：`T ∈ {3, 5, 10, 15}` × `off ∈ {0, 5}` bps（8 组，超时直接撤单放弃）。
3. **分引擎拆解与混合执行消融**：针对代表点与最优候选（`T ∈ {3, 5}`, `off ∈ {0, 2, 5}` bps），拆解 `V6` 与 `DC` 独立表现，并实测混合方案 **`HYBRID_V6_MAKER_DC_TAKER`**（仅 `V6` 用 Post-Only + IOC 回退，`DC` 直接 Taker）与 **`HYBRID_DC_MAKER_V6_TAKER`**。
4. **成本压力网格**：3 档 Taker 入场冲击 `entry_taker_slip ∈ {0, 5, 10}` bps（回退 IOC 承受同等冲击） × 3 档止损滑点 `sl_slip ∈ {20, 30, 40}` bps。

### 3.4 逆向选择（Adverse Selection）专项拆解
- 对最优候选与代表点按「Maker 成交组 vs 超时回退 IOC 组 vs 回退放弃组」拆解：笔数占比、胜率、盈亏比、均单 R、入场当根 4H 柱即止损率、超时追价成本（bps：`d * (open_T - open_0) / open_0`）。
- 给出相对 `1M_TAKER_BASELINE` 同信号配对的逐笔净优势拆解（bps/笔）：**费率节省（+3 bps） + 限价改善 − 超时追价成本 − 逆向选择/漏单偏移**。

### 3.5 物理截断与 65/35 联合抽样
1. **物理截断零前瞻校验**：在 `2022-06-30` 与 `2024-06-30` 两截点构建工作区临时副本，同时物理删除 4H CSV 与 `1m` 窗口 CSV 未来行，验证 `1M_TAKER_BASELINE`、最优 `POST_ONLY_IOC_FB` 候选及 `HYBRID_V6_MAKER_DC_TAKER` 重叠信号、成交与日度净值最大绝对误差严格 `0.0`。
2. **65/35 联合组合 + 5,000 次耦合块抽样**：将 `1M_TAKER_BASELINE` 与最优候选（分别在 `entry_taker_slip = 0bp` 与 `5bp`、`sl_slip = 20bp` 下）与现网美股 `a96ebae`（`Q4_NEW34` 与 `PIT_TOP30`，5.9Y）做 65/35 + `H5b` + 5,000 次耦合 30 日块抽样（`seed=20261213`，单线程向量化或安全计算，避免 Windows `ProcessPoolExecutor` 沙箱权限问题）。

## 4. 交付物与验收命令

### 交付文件
1. `backtest/run_crypto_1m_maker_microstructure.py`
2. `backtest/test_crypto_1m_maker_microstructure.py`（至少 14 项单元测试：1m 严格穿透 vs 触价、Post-Only `off=0` 不免费成交、同分钟保守先 SL 后 TP、超时回退重算 `dist` 护栏、`HYBRID` 分流、逆向选择统计口径、两次物理截断 `0.0` 误差、65/35 耦合抽样一致性等）
3. `backtest/results_crypto_1m_maker_microstructure.json`
4. `docs/crypto_1m_maker_microstructure_20261217.md`（全中文研究与认证报告）
5. `docs/dev_loop/20261217_crypto_1m_maker_microstructure/02_HANDOFF.md`

### 验收命令
```powershell
bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_1m_maker_microstructure.py -v
bot\.venv\Scripts\python.exe backtest/run_crypto_1m_maker_microstructure.py
```

## 5. 放行门禁（Go / Conditional-Go / No-Go）

| 门禁 | 判定标准 |
| :--- | :--- |
| 门禁 1：零前瞻 & 数据完备 | 2,221 窗口 100% 命中（每窗完整 240 根 `1m` K 线，4H↔1m OHLC 精确对账 `2,219/2,221` 通过，仅余 `BTCUSDT 2024-10-28` 与 `SOLUSDT 2023-11-10` 两处币安 FAPI 历史归档固有微小差异并已记录于 `manifest.json`）；两截点物理删除未来 CSV 后净值误差严格 `0.0` |
| 门禁 2：严格穿透净优势 & 高原性 | 严格穿透口径下，`sl_slip=20bp/30bp`、`entry_taker_slip=5bp` 时最优候选相对 `1M_TAKER_BASELINE` 年化净提升 `>= +1.0 pp`（或 `0bp` 冲击下 `>= +0.5 pp`），最大回撤增幅 `<= +0.20 pp`，卡尔玛不降，且相邻 `(T, off)` 网格至少 60% 单元为正收益差 |
| 门禁 3：逆向选择受控 | 严格穿透口径下逐笔净优势为正，不依赖 Touch-Fill 乐观假设 |
| 门禁 4：65/35 联合尾部不劣化 | 5,000 次耦合块抽样中 `Q4` 与 `PIT30` 的 P95/P99 回撤与任一账号熔断概率均不劣化且卡尔玛提升 |

**裁决分级**：
- **`Go`**：在 `entry_taker_slip = 0bp` 与 `5bp` 场景下均全过门禁 1–4；
- **`Conditional-Go`**：仅在 `entry_taker_slip >= 5bp` 场景下过门禁 1–4（`0bp` 持平或微负），须待实盘 `/slippage` 累计样本证实平均入场滑点 `>= 5bp` 后再启用；
- **`No-Go`**：上述均未满足，维持现网加密 `IOC` 限价单执行不变。
