# 立项规格书（01_SPEC · v3 冻结定稿）：`C2_CRYPTO_V7_XS3D` 实盘化深度压力测试（Phase 2A）与隔离模拟盘架构设计（Phase 2B）

- **任务编号**：`20261222_c2_crypto_xs3d_phase2_prod_design`
- **立项 / 冻结日期**：`2026-12-22` / `2026-12-23`（v3 冻结终版，全量闭环 Astra R1 [01_DESIGN_REVIEW.md](01_DESIGN_REVIEW.md) `5 P0 + 8 P1 + 7 P2`、Astra R2 [01_DESIGN_REVIEW_R2.md](01_DESIGN_REVIEW_R2.md) `4 P0 + 6 P1 + 6 P2` 及方向 C R4 压力边界）
- **目标基线与分支**：基于本地 `main` 已合入方向 C 阶段一终版归档提交 **`e7c0939`**（代码提交 `16afbf1`）；开工时从 `main` 创建独立 Worktree `..\wt_c2_crypto_xs3d_phase2`（分支 `feat/c2-crypto-xs3d-phase2`）
- **当前状态**：`已冻结定稿（v3 终版，已全量闭环 Astra R1 5 P0 + 8 P1 与 R2 4 P0 + 6 P1）`
- **Schema 版本**：`c2_xs3d_phase2.v1`
- **负责分工**：架构师（Neon High：立项/规格/阶段验收/仲裁） ↔ 程序员（Astra 6.3 High：只读设计审核/分阶段落地） ↔ 老法师（Astra 6.3 XHigh：独立洁净室全局终审）

---

## 1. 背景、阶段一基线锚定与双阶段目标

### 1.1 阶段一基线锚定（R1 `P0-1`）
方向 C 阶段一洁净室认证已于本地 `main` 提交 **`e7c0939`**（代码提交 `16afbf1`，经 R1–R4 四轮复核与 `47/47` 宿主机单测通过）正式合入主分支，既有依赖文件均已在目标基线分支就位：
- `backtest/run_dir_c_crypto_pit_expansion.py`
- `backtest/test_dir_c_crypto_pit_expansion.py`
- `backtest/results_dir_c_crypto_pit_expansion.json`
- `docs/dir_c_crypto_pit_expansion_cert_20261222.md`

阶段一校正后最终结论（全线 **`No-Go`**，继续有效）：
- `C1A_V7_PIT12_CORE` / `C1B_V7_PIT12_RISKNORM` 全面证伪；
- **`C2_CRYPTO_V7_XS3D`**（加密 35% 预算内 `70% v7 + 30% 3D PIT-15` 横截面多空 `MOM_VOLADJ_14D`）为当前最强正交候选：
  - 主段（`2021-01-01 ~ 2026-12-02` UTC）：年化 **`+4.0774pp`**（`42.278% → 46.356%`）、最大回撤 **`-3.6254pp`**（`23.820% → 20.195%`）；
  - 联合表现：`Q4_59` 年化 **`+0.9280pp`** / 回撤 **`+0.2987pp`**、`PIT_59` 年化 **`+1.4615pp`** / 回撤 **`-0.3867pp`**、`Q4_89` 年化 `-0.4070pp` / 回撤 `-1.0370pp`、`PIT_89` 年化 `-0.0988pp` / 回撤 `-1.3367pp`；
  - `OOS18`（2018–2020，10 币现货代理 + 1bp/8H 合成资金费）：年化 `85.047%`（`-15.7201pp`）、最大回撤 `13.738%`（`-5.6300pp`）；
  - 5,000 次耦合块抽样压测：`Q4 / PIT` 联合回撤中位/P95/P99 分别降低 **`-1.75 ~ -2.65pp`**，任一子账号触熔断概率降低 **`-1.40 ~ -1.42pp`**；
  - 扣除内部划转后日收益低相关：`XS` vs `v7 = 0.1106`、`XS` vs `BTC = 0.0158`、`XS` vs 美股 = `0.0151 ~ 0.0234`。

### 1.2 双阶段交付目标与硬闸门
- **Stage 1（Phase 2A：实盘化深度压力测试与细节排雷 — 纯离线只读研究）**：按四层严格因果时序、资金费三重时间戳与 `M0/M1/M2` 三套账户契约，完成 A1–A5 五大专项压测、9 档唯一候选绑定门禁判定与全中文终审报告；**合法、可复现的 `No-Go` 同样构成 Stage 1 工程验收通过（退出码 `0`）**。
- **Stage 2（Phase 2B：独立容器纸面模拟盘 `sop-crypto-xs-bot` — 零侵入现网）**：**仅在 Phase 2A 出现唯一 `G1–G5` 全通胜出者并经架构师与用户书面放行后方可开工**。采用独立 Compose 项目、最小化独立 `Dockerfile.crypto-xs`、独立 SQLite、仅调币安公开只读行情接口，首版**取消可选 Web 看板**。

---

## 2. 非目标与绝对禁改红线（Non-Goals）

- **明确不做**：不修改现网美股 `SOP_US_v4` 与加密 `SOP_Crypto_v7` 的任何信号、止损、仓位、调度、风控或 Web 看板逻辑；不开发任何带签名实盘下单客户端或修改现有币安 API 密钥权限；Phase 2A 零联网抓取新数据；不触碰 TradingView 布局/脚本/预警。
- **绝对禁改文件/目录**：
  - 现网交易、存储与部署：`bot/runner.py`、`bot/crypto_runner.py`、`bot/core/strategy_us_v3b.py`、`bot/core/strategy_crypto_v7.py`、`bot/core/portfolio.py`、`bot/core/capital_ledger.py`、`bot/core/rebalance_monitor.py`、`bot/storage/state_db.py`、`bot/exchange/*`、`bot/web/*`、`bot/deploy/Dockerfile`、`bot/deploy/docker-compose.yml`、`bot/deploy/docker-compose.crypto.yml`；
  - 现网密钥与策略备份：`pine/`、`backups/`、`bot/.env`、`bot/.env.us`、`bot/.env.crypto`、`bot/.env.web`、`bot/.env.crypto.web`、`bot/config/settings.yaml`、`bot/config/crypto_settings.yaml`（**例外说明**：Stage 2 仅允许新增零密钥纯模板 `bot/.env.crypto_xs.example` 并在 `.gitignore`、`.dockerignore` 追加 XS 隔离规则）；
  - 既有认证脚本与结果：`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/run_dir3_cta_cert.py`、`backtest/run_growth_frontier_cert.py`、`backtest/run_dir_c_crypto_pit_expansion.py`、`backtest/results_dir_c_crypto_pit_expansion.json`。
- **安全与汇报红线**：严禁提交真实密钥/凭据；严禁执行 `git push`、打 Tag、操作生产 VPS 或触发实盘下单；面向人的报告与 Markdown 表格统一使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 3. Stage 1 技术方案（Phase 2A：实盘化深度压力测试）

### 3.1 本地数据依赖、四类冻结日历与复现参照（R1 `P1-1` / R2 `P0-3`, `P1-1`, `P2-5`）
1. **本地数据依赖（零联网，开工前强制核验 201 份文件 SHA-256 指纹与 `results_dir_c_crypto_pit_expansion.json` 一致）**：
   - `backtest/data/crypto_xs_25_pit/`（34 只永续 4H K 线 + 真实可变间隔资金费，`manifest.json`，不含 `TRXUSDT`）、`backtest/data/v6_longterm/`（6 核心永续）、`backtest/data/crypto_v8_audit/`（2018–2020 现货代理）、`backtest/data/us_27y_audit/`（美股底座）。
2. **四类冻结日历（R2 `P0-3`，同类对象严格相等，严禁跨类混比或人为补齐截断）**：

| 日历类别 | 起止范围（UTC） | 冻结长度 | 用途与校验规则 |
| :--- | :--- | ---: | :--- |
| **原生加密基线**（`BASE / BASE_A1`） | `2021-01-01 ~ 2026-12-03`（含末日首根 4H 柱） | `2,163` 日 | 实时重跑洁净室原生引擎作为逐柱参照，汇总指标核对归档 JSON 误差 `0.0` |
| **加密候选主段**（`M0 / M1 / M2`） | `2021-01-01 ~ 2026-12-02` 日末 | `2,162` 日 | 统一配对主段（`2020` 年仅作预热）；长样本 `Q4_89 / PIT_89` 沿用 2018–2020 现货代理 + 2021-01-01 永续独立起跑拼接 |
| **两池联合净值**（`Q4_59 / PIT_59`） | `2021-01-04 ~ 2026-12-02`（首日初始净值 `10,000`） | `2,159` 日 | 双方首个共同有效日起算，美股休市日收益记零 |
| **耦合抽样日收益序列** | `2021-01-05 ~ 2026-12-02` | `2,158` 条 | 联合净值相邻日收益率；直接校验阶段一归档 `payload.sample.indices_sha256` |

3. **三套复现参照清晰区分（R2 `P1-1`）**：① 洁净室原生 `v7`（实时重跑提供逐柱权益参照，汇总核对归档 `0.0` 误差）；② 阶段一 `PIT` 预热 `v7`；③ 阶段一兼容 `M0`（汇总指标核对 `results_dir_c_crypto_pit_expansion.json` 误差 `0.0`）。
4. **`Sampling.paths()` 真实输入契约（R2 `P0-3`, `P2-5`）**：传入对象须提供 `_cfg`（未启用 H1/熔断）、`_dates`（对齐联合日历）、`trips == 0`、`joint._paired`（`2,158` 条日收益）及 `apr`；固定记录 Python/NumPy 版本及抽样索引 `dtype = int64`。
5. **偏差披露**：报告强制披露 34 币母池残余幸存者偏差、`TRXUSDT` 缺失及参数网格择优偏差。

### 3.2 四层严格因果时序与资金费三重时间戳（R1 `P0-2` / R2 `P0-2` / 方向 C R4 `P1-1`,`P1-2`）
1. **四层独立时序**：
   - `signal_eligible`：仅用 `< bar_day_key` 完整 UTC 日（6 根连续足时 4H、合法正有限 OHLC 且 `volume > 0`），累计 `>= 64` 完整日且具 30 日 `DV30` 方可入选 `PIT`；
   - `open_tradable`：`00:00 UTC` 开盘仅用正有限 `open` 价与此前已确认停牌状态，禁止读取当柱收盘后的 `high/low/close/volume/duration`，残柱/零量柱不撤销已发生开盘成交；
   - `intrabar_audit`：所有合法正量柱（含短柱与完整柱）的实际 `high/low` 均纳入 `v7` 保护单、`XS` 与合并账户盘中最低权益审计；任何内部调拨**之前**必须先采样一次开盘跳空后的最低权益；零量占位柱按末次有效收盘价估值、忽略盘中价格、确认零量后暂停开盘交易、恢复有效收柱后解除，严禁按未来停牌日提前排除；
   - `close_indicator`：短柱与零量柱不计入完整日、不推进移动止损、不生成新信号。
2. **资金费三重时间戳与严格可见性（R2 `P0-2`）**：
   - 本地 CSV 实测存在整点后 `+1ms / +15ms` 延迟落账记录（如 `2025-01-01 00:00 +15ms` 共 34 条、`2026-12-03 00:00 +1ms` 共 33 条）；每条资金费记录强制保留三字段：
     - `raw_event_ms`（CSV 原始 `fundingTime`，绝不篡改）；
     - `bucket_ms`（`±60s` 归整整点，仅用于归属旧仓/新仓）；
     - `visible_ms = raw_event_ms`（策略最早可见时间）。
   - `00:00 UTC` 开盘决策、目标权重与开盘下单名义**严禁使用任何 `raw_event_ms > open_ms` 的记录**（延迟落账的整点结算归属旧仓，但仅在 `00:00` 开盘决策完成后的当柱结算阶段入账）；
   - `M0` 保留阶段一兼容行为；`M1 / M2` 必须通过：**① 按 `raw_event_ms` 物理删除 `> cutoff_ms` 未来记录的双截断测试；② 篡改整点后 `+1ms / +15ms / +60000ms` 资金费率不影响当刻 `00:00` 目标权重断言；③ 固定历史与当柱 `open` 篡改后续 OHLCV/duration 不变性断言**。

### 3.3 三套账户口径、`M1` 7 步唯一持仓路径与 `M2` 三接口（R1 `P0-3` / R2 `P0-1`, `P0-4`）

| 口径标识 | 核心定义与接口 | 绑定门禁与用途 |
| :--- | :--- | :--- |
| **`M0`** (`C2_STAGE1_COMPAT`) | 完全复用阶段一共享权益 + 分桶计费 + 月度调拨 + 合并 `40%` 熔断 | 仅用于汇总 `0.0` 误差基线复现与口径差异对照 |
| **`M1`** (`XS_STANDALONE_PAPER`) | **拟部署独立模拟盘口径**：独立 `XS` 子账户、3 错峰桶按全账户净仓变动撮合并按净变化计费、单币目标名义硬上限 `15%`、总名义基准 `0.75×`（硬上限 `1.0×`）、无跨策略调拨、独立降档（`12%→0.65×, 18%→0.35×`）与独立 `25%` 永久锁存；缓存三档 `top_k` 的 `M1` 回放避免重复计算（`P2-2`） | **绑定 `G1`、`G5` 及 `G4` 独立账户判定** |
| **`M2_CURVE`**（双核收益合成接口） | 输入关闭 H1/熔断的 `v7_raw` 与关闭独立降档/25% 熔断的 `XS_M1_raw`，每日按 `(1 - w_xs) * r_v7 + w_xs * r_xs_m1` 合成原生日收益；**在唯一位置**施加一次加密 H1a（`18%/28%`）与 `40%` 锁存；送入 `Sampling.paths()` 的必须是**未施加风控的合成原生日收益**（另附每日重配 5bps 换手成本敏感性诊断） | **绑定 `G2`、`G3`** |
| **`M2_SHARED_LEDGER`**（逐柱共享账本接口） | 在统一共享保证金账户上逐 4H 柱同时跟踪 `v7`（逐币持仓快照回放器，校验逐柱净值与原生 `v7` 误差 `0.0`）与 `XS_M1` 逐币持仓；每日 `00:00 UTC` 按当前总权益以 `(1-w_xs, w_xs)` 缩放目标名义，同币跨策略反向仓在全仓单向模式下按净持仓计风险、不同币不轧差；资金费按净持仓逐笔归属 | **绑定 `G4` 合并账户判定与 A5 共享方案 II 审计** |

- **`M2` 接口勾稽单测（R2 `P0-1`）**：在零摩擦、无共享降档/熔断且单币无反向对冲的合成夹具上，断言 `M2_CURVE` 与 `M2_SHARED_LEDGER` 逐日权益最大绝对误差 `< 1e-10`。
- **`M1` 每日 `00:00 UTC` 7 步唯一确定性持仓路径（R2 `P0-4`，Phase 2A 与 2B 共享同一确定性样例单测）**：
  1. **合格池与可交易过滤**：`cohort_id = ((utc_date - date(2021, 1, 1)).days) % 3`；取历史完整日 `>= 64` 且 `DV30` 前 `top_k`，剔除已确认零量停牌币与当柱无正有限 `open` 价标的；
  2. **不足 `2 * side_n`（6 只）处理**：仅将**当日到期桶**目标权重置空（平掉到期桶可交易旧仓、冻结停牌旧仓），未到期两桶不动；
  3. **选币与侧内反波动率分配**：按 `MOM_VOLADJ_14D` 排序（并列按标的字典序升序），多空各取 `side_n` 币，单桶多空各占 `gross / 6`（`12.5%`），侧内按 `1 / ATR14%` 归一；
  4. **降档与熔断作用顺序**：触发 `25%` 永久锁存时，所有可交易旧仓立即清零（停牌冻结仓保持冻结估值，禁开新仓与挂单）；处于 `12%/18%` 降档（`m ∈ {1.0, 0.65, 0.35}`）时，**仅乘于当日到期桶目标名义**（未到期桶不提前强平）；
  5. **三桶合并与单币 `15%` 净名义硬上限**：保留未到期两桶存量名义权重 `w_keep[s]`（含停牌冻结仓 `w_frozen[s]`），合并 `w_raw[s] = w_keep[s] + w_due[s]`；若 `|w_raw[s]| > 0.15`，仅裁剪该币来自到期桶的增量使 `|w_net[s]| <= 0.15`，**裁剪掉的多余权重直接留存为现金，不做二次重分配**（若冻结仓自身已 `> 0.15`，仅禁止加仓、保持冻结仓不动）；
  6. **总名义 `1.0×` 硬上限**：若 `sum(|w_net[s]|) > 1.0`，仅对全部可交易非冻结净目标按统一因子 `(1.0 - sum(|w_frozen|)) / sum(|w_tradable|)` 等比收缩（若冻结仓自身 `>= 1.0`，所有可交易仓清零）；
  7. **净仓变动撮合与计费**：`delta_qty[s] = target_qty[s] - current_qty[s]`，仅对 `|delta_qty[s]| > 0` 计单边摩擦，跨桶反向仓天然轧差。

### 3.4 五大专项压力测试模块

#### 模块 A1：2021–2026 分年 & 2025–2026 逐季衰减审计
- 在 `M1` 与 `M2_CURVE` 上输出 `2021–2026` 分年与 `2025Q1–2026Q4`（8 季度）收益、夏普、回撤、超额、多空毛收益、交易成本、资金费净贡献、日均单边换手率与 63 日滚动相关性；
- 每季度显式标注 `valid_days` 与 `is_full_quarter`（`2026Q4` 截至 `2026-12-02` 为非完整季）；当区间毛收益 `<= 0` 时成本占比记为 `null`（报告显示 `N/A`）。

#### 模块 A2：执行摩擦连续谱与 4H 棒内代理情景估计（R1 `P1-2`,`P1-3` / R2 `P1-2`）
1. **盈亏平衡单边成本求解契约**：
   - 定义三种 `v7` 摩擦配对：`NORMAL_V7`（`G2` 主情景）、`SL40`（诊断）、`SL20+EX10`（诊断）；
   - 在 `c_xs ∈ [0.0, 40.0] bps` 先以 `1.0 bps` 粗扫定位首个 `ΔCAGR` 由正转非正区间，二分至精度 `<= 0.05 bps`；若 `0.0 bps` 已 `<= 0` 记 `0.0`，全程 `> 0` 记 `GT_40`（下界 `40.0`）；
   - **12 bps 临界精确判定（R2 `P1-2`）**：门禁 `G2` 除要求 `breakeven_bps >= 12.0`（或 `GT_40`）外，**必须在精确点 `c_xs = 12.0 bps` 直接实算并满足 `ΔCAGR(12.0) >= 0`**，杜绝二分近似根误判。
2. **4H 棒内代理情景估计（R2 `P1-2`, `P2-4`）**：
   - 明确命名为“代理情景估计”，并与 Phase 2B 15 分钟模拟盘成交率分开汇报；
   - 保留逐事件资金费时间戳 `(raw_event_ms, bucket_ms, rate)`；反手调仓按净仓差一次结算；`00:00` 首秒资金费归旧仓；限价单 `off ∈ {0, 5} bps` 严格穿透（`low < buy_limit` / `high > sell_limit`）输出保守主口径（柱内非整点资金费按新旧仓更不利一方归属、新仓收益自收盘起算）与乐观参考口径；未穿透按 `max(open*(1+10bp), close)` / `min(open*(1-10bp), close)` 加 `5 bps` 兜底，**旧仓在当柱按收盘结清、新仓严格自下一根 4H 柱（`04:00 UTC`）起生效**。

#### 模块 A3：9 档预注册参评网格与唯一候选绑定（R1 `P0-4` / R2 `P2-3`）
- 9 个参评候选：`top_k ∈ {10, 15, 20}` × `w_xs ∈ {0.20, 0.25, 0.30}`，固定 `side_n = 3, rebal_days = 3, gross = 0.75, single_coin_cap = 0.15`，唯一 ID `XS_K{top_k}_N3_W{int(w_xs*100)}`（`w_xs=0.15` 与 `side_n ∈ {2,4}` 仅作诊断不参评）；
- 对全部满足 `Q4_59` 与 `PIT_59` 历史 `ΔCAGR > 0` 且 `ΔMDD <= +0.20pp` 的参评候选（外加中心 `XS_K15_N3_W30`）全量执行两池 5,000 次耦合块抽样；输出按候选展开的五门禁失败原因矩阵（`P2-3`）。

#### 模块 A4：确定性黑天鹅、空头轧空、退市与资金费压力测试（R1 `P1-4` / R2 `P1-3`）
- **快照时点与分母冻结（R2 `P1-3`）**：重仓日按权重降序、并列取最早 UTC 时间戳；冲击施加于选定重仓日 `00:00 UTC` **调仓完成后**（非调仓日为 `00:00 UTC` 开盘后）的持仓快照；盘中最低权益分母严格冻结为冲击前权益 `eq_before_shock`；
- **冲击与清算顺序**（同时运行于 `M1` 独立账户与 `M2_SHARED_LEDGER` 共享账户）：
  1. 多头 `-70%` / `-90%` 强平（扣 `20 bps`），其余持仓按当日剩余实际收盘估值；
  2. 空头 `+100%` / `+200%` 强平（扣 `20 bps`），其余持仓按当日剩余实际收盘估值；
  3. 同步双杀（全部多头 `-25%` + 全部空头 `+25%`）；
  4. 持续 30 天逆向资金费：取 `M1` 全段滚动 30 日平均总名义最高窗口起点（显式声明基于全段择最坏窗口仅属事后压力诊断），窗口期内策略照常交易，在真实资金费之上额外叠加 `10 bps / 8H` 逆向资金费。

#### 模块 A5：币安 U 本位永续保证金与 `MMR` 审计（R1 `P1-4` / R2 `P1-4`）
- 声明为**压力测试假设**：`5×` 全仓单向、`IM = sum(|notional_i|) / 5 = 20%`、`MM_rate ∈ {1.5%, 2.5%}`、`BFUSD` 折算率 `99.9%`；抵押占比测两档：**`85% BFUSD`（`effective_haircut = 0.99915`，冻结为 `G5` 门禁主口径）**与 `100% BFUSD`（`0.999`，对照）；
- **JSON 严格有限值序列化（R2 `P1-4`）**：`margin_balance = realized_equity * effective_haircut + unrealized_pnl`；当 `margin_balance <= 0` 时，**严禁写入 `Inf/NaN`**，统一序列化为 `"mmr": null, "free_margin_ratio": null, "margin_status": "BANKRUPT"`；正常时 `"margin_status": "OK"` 且 `mmr`、`free_margin_ratio` 必须为有限浮点（常规状态缺失或非有限值一律拒认）；对比部署方案 I（`M1` 独立子账号）与方案 II（`M2_SHARED_LEDGER` 共享子账号）。

### 3.5 Phase 2A → Phase 2B 预注册量化准入门禁
> 全部基于未舍入双精度浮点判定；缺失字段、`NaN/Inf`、布尔混入、缺失抽样或同类日历不一致一律判 `FAIL`（仅合法 `"BANKRUPT"` 状态允许 `mmr = null`）。**严禁跨档拼接**：必须存在**同一个参评候选 ID** 同时满足全部 G1–G5，且经架构师与用户书面确认后方可启动 Phase 2B。

| 门禁 | 绑定接口 | 量化判据（须同一候选 ID 同时满足） |
| :--- | :---: | :--- |
| **G1 近期未衰减** | `M1` | `2025–2026` 独立 `XS_3D` 累计净收益 **`> 0`** 且 8 季度中至少 **`4/8`** 为正收益 |
| **G2 摩擦安全边际** | `M2_CURVE` (`NORMAL_V7`) | **`breakeven_bps >= 12.0`**（含 `GT_40`）**且** 精确点 **`ΔCAGR(12.0 bps) >= 0`** |
| **G3 联合稳健档位** | `M2_CURVE` | `Q4_59` 与 `PIT_59` 历史 **`ΔCAGR > 0`**、**`ΔMDD <= +0.20pp`**，且 5,000 次耦合块抽样两池 **`ΔP95_MDD < 0`、`ΔP99_MDD < 0`、`Δp_trip <= 0`** |
| **G4 黑天鹅存活** | `M1` **且** `M2_SHARED_LEDGER` | A4 多头 `-90%` 与空头 `+100%` 冲击下，**两套账户均零穿仓**且盘中最低权益 **`> 20%`** |
| **G5 保证金安全** | `M1` (`85% BFUSD`, `MM=2.5%`) | 主段无穿仓（`margin_status == "OK"`）、峰值 **`MMR < 25%`** 且最低可用保证金比例 **`> 40%`** |

- **多候选全通唯一择优**：`(PIT_59 压测 ΔP99_MDD 升序 → PIT_59 历史卡尔玛降序 → breakeven_bps 降序 → 参数 ID 字典序)`；无一全通则裁决 `No-Go`（`winner = None`，工程退出码 `0`）。

---

## 4. Stage 2 架构设计（Phase 2B：隔离纸面模拟盘 `sop-crypto-xs-bot`）

> 仅在 Phase 2A 出现唯一 `G1–G5` 全通胜出者并获用户书面批准后开工。

### 4.1 独立 Compose 项目、配置注入与最小化镜像隔离（R1 `P0-5`,`P1-7` / R2 `P1-5`）
- 同宿主机独立 Compose 项目 `bot/deploy/docker-compose.crypto-xs.yml`（`name: sop-crypto-xs`），单容器 `sop-crypto-xs-bot`，**首版取消可选 Web 看板**（零触碰 `bot/web/*`）；
- **最小化独立 `bot/deploy/Dockerfile.crypto-xs`**：严禁复用 `bot/deploy/Dockerfile`，仅 `COPY` `bot/xs_public_client.py`、`bot/core/strategy_crypto_xs.py`、`bot/storage/xs_state_db.py`、`bot/crypto_xs_runner.py`、`bot/requirements.txt`，入口 `CMD ["python", "-m", "bot.crypto_xs_runner", "--daemon"]`；镜像内零现网代码、零现网 `.env`；
- **显式配置与持久化卷挂载（R2 `P1-5`）**：
  - 只读配置挂载：`./bot/config/crypto_xs_settings.yaml:/app/config/crypto_xs_settings.yaml:ro`（缺省或模式非 `paper` 时拒启动）；
  - 独立读写目录挂载：`./bot/data_crypto_xs:/app/data_crypto_xs:rw`（完整覆盖 SQLite 主库及 `-wal/-shm`）、`./bot/logs_crypto_xs:/app/logs_crypto_xs:rw`；**严禁挂载现网 `bot/data` 或 `bot/data_crypto`（含只读）**；
  - 环境变量文件 `bot/.env.crypto_xs`（源自零密钥模板 `bot/.env.crypto_xs.example`）仅含独立 Telegram Token 与白名单 User ID；
- **硬拦截与白名单网络**：启动显式执行 `if cfg.execution.mode != "paper": raise RuntimeError(...)`（禁用 `assert`，须在 `python -O` 下测试拒启动）；`xs_public_client.py` 硬编码允许域名白名单（仅 `fapi.binance.com` 公开 GET 与 Telegram Bot API）；AST/导入单测断言零导入现网 Runner/签名客户端/现网 `.env`。

### 4.2 3 日错峰状态机、幂等恢复与模拟 Maker 契约（R1 `P1-5`,`P1-6` / R2 `P1-6`,`P2-6`）
- **回测对齐边界（R2 `P1-6`）**：模拟盘每日 `00:05 UTC` 与回测 `00:00 UTC` 对齐的是**基于前日完整日线的目标权重计算**（共用 `M1` 7 步流水线与 `2021-01-01 UTC` 桶锚点），5 分钟延迟造成的实盘成交价差单独计入实测滑点；
- **SQLite 幂等与故障恢复契约**：
  - 唯一键：`xs_cohorts(utc_date, cohort_id, strategy_ver)`、`xs_paper_orders(client_order_id)`、`xs_fills(client_order_id, fill_seq)`、`xs_funding_events(symbol, funding_time_ms)`、`xs_meta`（高水位/降档/锁存/暂停/试运行/Telegram `last_update_id`）；
  - **关键异常分支（R2 `P1-6`, `P2-6`）**：① 重启发现 `WORKING` 模拟挂单时，若已超 `15 分钟`观察窗直接转模拟 Taker 兜底，未超窗按剩余时长继续观察；② 部分成交强制校验 `filled_qty + remaining_qty == order_qty`；③ 断电错过 `00:05 UTC` 且在 `04:00 UTC` 前允许补跑一次，超时跳过告警；④ 缺失资金费在下次轮询按 `(symbol, funding_time_ms)` 幂等回补；⑤ 行情过期 `> 120s` 拒交易、盘口过期 `> 30s` 暂停挂单判定；⑥ 永久锁存下 `/resume` 需二次确认且进入 `50%` 风险试运行；⑦ `/flatten` 拥有最高抢占优先级（单事务锁内立即取消全部 `WORKING` 模拟单并结清净仓）；⑧ 单测验证断电重启恢复与连续运行最终数据库快照完全一致；
- **模拟 Maker 成交率**：固定观察窗 `15 分钟`、采样 `5 秒`、盘口过期 `30 秒`、首次挂单即跨价按当前 `ask/bid` 计模拟 Taker、滑点基准为触发时刻 `mid_price`，与 Phase 2A 4H 代理分开汇报并披露排队代理误差；内置离线回放与可控时钟；
- **Paper → Live 准入门槛**：连续稳定 `>= 60 天`（`>= 20` 轮完整 3 日周期）、统计有效调仓/行情覆盖率与异常中断数、实测等效单边成本 `<= 10 bps`、零状态漂移，且须另行立项并获用户书面批准。

---

## 5. 分阶段文件白名单与可执行验收命令（R1 `P1-8` / R2 验收专项）

### Stage 1（Phase 2A）文件白名单（仅允许新增，审查留档 `03_*.md` 按审计归档例外执行）
1. `backtest/run_c2_crypto_xs3d_phase2.py`（`--verify` 校验重复 JSON 键、非有限值、原 JSON 与中文报告逐字节一致且原文件 SHA-256 不变；合法 `No-Go` 返回退出码 `0`，数据损坏/篡改/不一致返回非零退出码）
2. `backtest/test_c2_crypto_xs3d_phase2.py`
3. `backtest/results_c2_crypto_xs3d_phase2.json`
4. `docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md`（全中文终审报告）
5. `docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md`

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "缺少官方虚拟环境解释器: $py" }
git merge-base --is-ancestor e7c0939 HEAD; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -m pytest backtest/test_c2_crypto_xs3d_phase2.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check e7c0939; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

### Stage 2（Phase 2B，仅在 Phase 2A 出现全通胜出者并获用户书面批准后实施）
- 新增：`bot/xs_public_client.py`、`bot/core/strategy_crypto_xs.py`、`bot/storage/xs_state_db.py`、`bot/crypto_xs_runner.py`、`bot/config/crypto_xs_settings.example.yaml`、`bot/deploy/Dockerfile.crypto-xs`、`bot/deploy/docker-compose.crypto-xs.yml`、`bot/.env.crypto_xs.example`、`bot/tests/test_crypto_xs_paper.py`；
- 允许微改的既有文件（仅追加 XS 隔离项）：`.gitignore`、`.dockerignore`。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "缺少官方虚拟环境解释器: $py" }
& $py -m pytest bot/tests/test_crypto_xs_paper.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -O -m pytest bot/tests/test_crypto_xs_paper.py -k "non_paper_rejected" -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -m pytest bot/tests -q -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose -f bot/deploy/docker-compose.crypto-xs.yml config -q; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```
