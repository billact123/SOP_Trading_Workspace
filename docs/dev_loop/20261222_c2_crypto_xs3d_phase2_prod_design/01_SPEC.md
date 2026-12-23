# 立项规格书（01_SPEC · v2 修订稿）：`C2_CRYPTO_V7_XS3D` 实盘化深度压力测试（Phase 2A）与隔离模拟盘架构设计（Phase 2B）

- **任务编号**：`20261222_c2_crypto_xs3d_phase2_prod_design`
- **立项 / 修订日期**：`2026-12-22` / `2026-12-23`（v2 修订，全量吸纳 R1 设计审核 [01_DESIGN_REVIEW.md](01_DESIGN_REVIEW.md) 全部 `5 P0 + 8 P1 + 7 P2` 与方向 C R4 边界沉淀）
- **目标基线与分支**：基于本地 `main` 已合入方向 C 阶段一终版归档提交 **`e7c0939`**（代码提交 `16afbf1`）；设计审核定稿后再从 `main` 创建独立 Worktree `..\wt_c2_crypto_xs3d_phase2`（分支 `feat/c2-crypto-xs3d-phase2`）
- **当前状态**：`v2 修订稿（待 Astra 6.3 High R2 只读设计审核）`
- **负责分工**：架构师（Neon High：立项/规格/阶段验收/仲裁） ↔ 程序员（Astra 6.3 High：只读设计审核/分阶段落地） ↔ 老法师（Astra 6.3 XHigh：独立洁净室全局终审）

---

## 1. 背景、阶段一基线锚定与双阶段目标

### 1.1 阶段一基线锚定（解决 R1 `P0-1`）
方向 C 阶段一洁净室认证已于本地 `main` 提交 **`e7c0939`**（代码提交 `16afbf1`，经 R1–R4 四轮复核与 `47/47` 宿主机单测通过）正式合入主分支，既有依赖文件均已在目标基线分支就位：
- `backtest/run_dir_c_crypto_pit_expansion.py`
- `backtest/test_dir_c_crypto_pit_expansion.py`
- `backtest/results_dir_c_crypto_pit_expansion.json`
- `docs/dir_c_crypto_pit_expansion_cert_20261222.md`

阶段一校正后最终结论（全线 **`No-Go`**，继续有效）：
- `C1A_V7_PIT12_CORE` / `C1B_V7_PIT12_RISKNORM`（单纯把 `v7` 扩池至 `PIT Top 12`）全面证伪；
- **`C2_CRYPTO_V7_XS3D`**（加密 35% 预算内 `70% v7 + 30% 3D PIT-15` 横截面多空 `MOM_VOLADJ_14D`）是当前最强正交候选：
  - 主段（`2021-01-01 ~ 2026-12-02` UTC）：年化 **`+4.0774pp`**（`42.278% → 46.356%`）、最大回撤 **`-3.6254pp`**（`23.820% → 20.195%`）；
  - 联合表现：`Q4_59` 年化 **`+0.9280pp`** / 回撤 **`+0.2987pp`**、`PIT_59` 年化 **`+1.4615pp`** / 回撤 **`-0.3867pp`**、`Q4_89` 年化 `-0.4070pp` / 回撤 `-1.0370pp`、`PIT_89` 年化 `-0.0988pp` / 回撤 `-1.3367pp`；
  - `OOS18`（2018–2020，10 币现货代理 + 1bp/8H 合成资金费）：年化 `85.047%`（`-15.7201pp`）、最大回撤 `13.738%`（`-5.6300pp`）；
  - 5,000 次耦合块抽样压测：`Q4 / PIT` 联合回撤中位/P95/P99 分别降低 **`-1.75 ~ -2.65pp`**，任一子账号触熔断概率降低 **`-1.40 ~ -1.42pp`**；
  - 扣除内部划转后日收益低相关：`XS` vs `v7 = 0.1106`、`XS` vs `BTC = 0.0158`、`XS` vs 美股 = `0.0151 ~ 0.0234`。
- 核心未决风险（本立项 Phase 2A 的攻关目标）：
  1. 2025–2026 近期震荡市是否存在 Alpha 衰减；
  2. 真实执行摩擦盈亏平衡点与 4H 棒内限价代理情景边界；
  3. 参数档位（`top_k / w_xs`）能否将 `Q4_59` 联合回撤压入 `<= +0.20pp` 同时保持两池增效；
  4. 确定性退市闪崩 / 空头轧空 / 双杀 / 持续逆向资金费下的独立与合并账户存活率；
  5. 币安 U 本位永续单币/联合保证金（`BFUSD`）占用与 `MMR` 裕度。

### 1.2 双阶段交付目标与硬闸门
本立项分为两个强衔接阶段，**Phase 2A 全部 5 项门禁达标并经架构师与用户书面放行前，严禁启动 Phase 2B 编码**：
- **Stage 1（Phase 2A：实盘化深度压力测试与细节排雷 — 纯离线只读研究）**：按四层严格因果时序与三套分离账户口径，完成 A1–A5 五大专项压测、9 档唯一候选绑定门禁判定与全中文终审报告；**注意：合法、可复现的 `No-Go` 同样构成 Stage 1 工程验收通过**。
- **Stage 2（Phase 2B：独立容器纸面模拟盘 `sop-crypto-xs-bot` — 零侵入现网）**：采用独立 Compose 项目、最小化独立 `Dockerfile.crypto-xs`、独立 SQLite、仅调币安公开只读行情接口，首版**取消可选 Web 看板**（仅保留 Telegram 监控指令与容器健康检查）。

---

## 2. 非目标与绝对禁改红线（Non-Goals）

- **明确不做**：
  - 不修改现网美股 `SOP_US_v4` 与加密 `SOP_Crypto_v7` 的任何信号、止损、仓位、调度、风控或 Web 看板逻辑；
  - 不开发任何带签名实盘下单客户端或修改现有币安 API 密钥权限；
  - Phase 2A 不联网抓取任何新历史 K 线（100% 复用本地 201 份既有数据文件）；
  - 不在 TradingView 创建新脚本或改动任何布局/预警。
- **绝对禁改文件/目录**：
  - 现网交易、存储与部署：`bot/runner.py`、`bot/crypto_runner.py`、`bot/core/strategy_us_v3b.py`、`bot/core/strategy_crypto_v7.py`、`bot/core/portfolio.py`、`bot/core/capital_ledger.py`、`bot/core/rebalance_monitor.py`、`bot/storage/state_db.py`、`bot/exchange/*`、`bot/web/*`、`bot/deploy/Dockerfile`、`bot/deploy/docker-compose.yml`、`bot/deploy/docker-compose.crypto.yml`；
  - 现网密钥与策略备份：`pine/`、`backups/`、`bot/.env`、`bot/.env.us`、`bot/.env.crypto`、`bot/.env.web`、`bot/.env.crypto.web`、`bot/config/settings.yaml`、`bot/config/crypto_settings.yaml`（**例外说明，解决 R1 `P0-5`**：Stage 2 仅允许新增零密钥纯模板 `bot/.env.crypto_xs.example` 并在 `.gitignore`、`.dockerignore` 中追加 XS 隔离规则）；
  - 既有认证脚本与结果：`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/run_dir3_cta_cert.py`、`backtest/run_growth_frontier_cert.py`、`backtest/run_dir_c_crypto_pit_expansion.py`、`backtest/results_dir_c_crypto_pit_expansion.json`。
- **安全与汇报红线**：严禁提交真实密钥/凭据；严禁执行 `git push`、打 Tag、操作生产 VPS 或触发实盘下单；面向人的报告与 Markdown 表格统一使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 3. Stage 1 技术方案（Phase 2A：实盘化深度压力测试）

### 3.1 本地数据依赖、双终点与披露边界（解决 R1 `P1-1` & `P2-5`）
1. **完整本地数据依赖（零联网，开工前强制核验 201 份文件 SHA-256 指纹与 `results_dir_c_crypto_pit_expansion.json` 一致）**：
   - `backtest/data/crypto_xs_25_pit/`：34 只币安 U 本位永续 4H K 线 + 真实可变间隔资金费（`manifest.json`，不含 `TRXUSDT`）；
   - `backtest/data/v6_longterm/`：6 核心永续原引擎复现数据（`BASE / BASE_A1`）；
   - `backtest/data/crypto_v8_audit/`：`2018–2020` 10 币现货代理数据（供 `Q4_89 / PIT_89` 长样本诊断）；
   - `backtest/data/us_27y_audit/`：美股 `Q4_NEW34` 与 `PIT_TOP30_27Y` 底座数据（通过 `cleanroom_core` 复现）。
2. **双终点冻结（严禁通过截断基线抹平差异）**：
   - **原生基线复现终点**：保留 `2026-12-03` 首根 4H 柱（`2,163` 日），逐日/逐柱权益、交易数、熔断数、闲置比例、两池两期限联合净值与再平衡次数与归档误差严格为 `0.0`；
   - **候选配对统计终点**：主段统一为 `2021-01-01 ~ 2026-12-02` UTC 日末（`2,162` 日，`2020` 年仅作指标预热）；长样本 `Q4_89 / PIT_89` 沿用 `2018–2020` 现货代理与 `2021-01-01` 独立起跑永续段拼接规则；美股休市日收益记零。
3. **强制披露偏差**：报告必须明确披露 `34` 币永续母池存在残余幸存者偏差与退市遗漏、`TRXUSDT` 缺失以及参数网格择优偏差。

### 3.2 四层严格因果时序分离（解决 R1 `P0-2` 与方向 C R4 `P1-1`/`P1-2`）
禁止使用当柱收盘后才确认的 `high/low/close/volume/duration` 决定当柱开盘目标权重或开盘成交；严格拆分四层独立时序：
1. **`signal_eligible`（历史完整日指标层）**：仅使用严格 `< bar_day_key` 的完整 UTC 日（6 根连续足时 4H、合法正有限 OHLC 且 `volume > 0`），新上市币累计满 `>= 64` 完整日且具 30 日 `DV30` 方可入选 `PIT`；
2. **`open_tradable`（开盘可交易层）**：在 `00:00 UTC` 开盘时刻仅依据正有限 `open` 价与此前已确认停牌状态执行挂单撮合、跳空计价与到期批次调仓；残柱或零量柱**不得撤销**已发生的开盘成交；
3. **`intrabar_audit`（盘中保护与极端估值层）**：
   - **所有合法正成交量柱（含短柱与完整柱）**的实际 `high/low` 均同时纳入 `v7` 既有保护单（止损/止盈）撮合、`XS` 子账户与合并账户的盘中最低权益压力审计；
   - 任何跨子腿内部资金调拨**之前**，必须先按开盘跳空计价后的权益采样一次最低权益（防止调拨补资掩盖跳空跌破 `20%`）；
   - 零量占位柱（如 `TONUSDT` 自 `2026-06-23 12:00 UTC` 起的占位柱）按末次有效收盘价估值、忽略盘中价格、确认零量后暂停开盘交易、恢复有效收柱后解除，**严禁按未来停牌日提前排除**；
4. **`close_indicator`（收盘指标推进层）**：短柱与零量柱不计入完整日、不推进移动止损、不生成新信号。
- **因果必测项**：固定历史与当柱 `open` 价、篡改当柱后续 `high/low/close/volume/close_time` 时，开盘目标权重与开盘成交价完全不变；同步保留双截断（`2023-06-30`、`2024-12-31`）物理删未来前缀一致测试；并分别报告与阶段一 `M0` 兼容口径的数值差异。

### 3.3 三套账户口径严格拆分与门禁绑定（解决 R1 `P0-3`）
为彻底消除阶段一共享账本与拟部署独立模拟盘之间的语义错配，本阶段严格拆分并冻结三套命名口径：

| 口径标识 | 名称与核心规则 | 使用场景与绑定门禁 |
| :--- | :--- | :--- |
| **`M0`** (`C2_STAGE1_COMPAT`) | 完全复用阶段一 `results_dir_c_crypto_pit_expansion.json` 口径（共享权益 + 分桶换手计费 + 月度内部调拨 + 合并 `40%` 熔断） | 仅用于 `0.0` 误差基线复现与口径差异对照，**不直接替代独立模拟盘** |
| **`M1`** (`XS_STANDALONE_PAPER`) | **拟部署独立模拟盘口径**：独立 `XS` 子账户、3 错峰桶（`utc_day_index % 3`，固定锚点 `2021-01-01 UTC`）按**全账户净仓变动**撮合并按净变化计费、单币目标名义硬上限 **`15%`**、总名义基准 `0.75×`（硬上限 `1.0×`）、无跨策略内部调拨、独立渐进降档（`12%→0.65×, 18%→0.35×`）与独立 **`25%`** 永久锁存熔断 | **绑定门禁 `G1`、`G5`**，以及 **`G4` 独立账户存活判定**；A1/A2/A4/A5 均须输出 `M1` |
| **`M2`** (`C2_DUAL_CORE`) | **双核合并账户口径**：外部维持 `65/35`，加密 `35%` 内部按 `(1 - w_xs) * v7_raw + w_xs * XS_M1_raw` 每日固定权重合成并共享加密 `H1a`（`18%/28%`）与 `40%` 锁存；5,000 次耦合块抽样复用 `run_growth_frontier_cert.py` 共享抽样器（`seed=20261213`，30D 块，1,825 天，记录抽样索引 SHA-256 指纹） | **绑定门禁 `G2`、`G3`**，以及 **`G4` 合并账户存活判定** |

### 3.4 五大专项压力测试模块

#### 模块 A1：2021–2026 分年 & 2025–2026 逐季衰减审计（含 `P2-3`/`P2-4`）
- 在 **`M1`（独立 `XS_3D`）** 与 **`M2`（合并 `C2`）** 上输出 `2021–2026` 分年与 `2025Q1–2026Q4`（共 8 个季度切片）指标：区间净收益、年化收益、夏普、最大回撤、相对 `BASE_A1` 超额收益；
- **完整季度标识（`P2-3`）**：每个季度切片显式输出 `valid_days` 与 `is_full_quarter`（明确标示 `2026Q4` 截至 `2026-12-02` 为非完整季）；
- **多空归因与成本占比（`P2-4`）**：输出 `Long` / `Short` 毛收益、交易成本、资金费净贡献、日均单边换手率、与 `v7` / `BTC` 的 63 日滚动相关性均值/峰值；当区间毛收益 `<= 0` 时，成本占比显式记为 `null`（报告渲染为 `N/A`，禁止非有限值或误导性负占比）。

#### 模块 A2：执行摩擦连续谱与 4H 棒内代理情景估计（解决 R1 `P1-2` & `P1-3`）
1. **盈亏平衡单边成本可执行求解契约（`P1-3`）**：
   - 定义三种 `v7` 摩擦配对：① **`NORMAL_V7`**（`G2` 门禁采用主情景）；② **`SL40`**（诊断）；③ **`SL20+EX10`**（诊断）；
   - 在 `c_xs ∈ [0.0, 40.0] bps` 区间上，先以步长 `1.0 bps` 粗扫描定位所有 `ΔCAGR(c_xs) = CAGR(M2, c_xs) - CAGR(BASE_A1)` 由正转非正的区间，对**首个下穿区间**采用二分法求解至精度 `<= 0.05 bps` 记为 `breakeven_bps`（不要求浮点严格 `== 0.0`）；
   - 边界与无根处理：若 `ΔCAGR(0.0) <= 0` 则 `breakeven_bps = 0.0`；若 `[0.0, 40.0]` 全程 `> 0` 则记 `breakeven_bps_status = "GT_40"`（数值下界 `40.0`，判为满足 `>= 12.0 bps`）；同步报告预设点 `{0, 2, 5, 7.5, 10, 15, 25} bps` 明细。
2. **4H 棒内代理情景估计（`P1-2`）**：
   - 明确标注为**“代理情景估计（Proxy Scenario Estimate）”**，披露 4H OHLCV 无法验证真实盘口排队位置；
   - `00:00 UTC` 调仓柱首秒（`00:00` 整点）资金费严格归旧仓；买/卖限价单 `buy_limit = open * (1 - off)`、`sell_limit = open * (1 + off)`（`off ∈ {0, 5} bps`），仅当 `low < buy_limit` / `high > sell_limit` 视为严格穿透（`maker_fee = 2 bps`）；
   - **柱内成交时间与非整点资金费双界**：针对调仓柱内部非整点资金费（如 `01:00/02:00/03:00 UTC`），穿透情形输出**保守主口径**（柱内非整点资金费按新旧仓中更不利一方计费，且新仓价格收益自收盘/下柱起算）与**乐观参考口径**（穿透即按限价成交并自当柱起算）；
   - **未穿透兜底严格不回溯**：未穿透时买单按 `max(open * (1 + 10 bps), close)`、卖单按 `min(open * (1 - 10 bps), close)` 加 `taker_fee = 5 bps` 成交，且新仓**严格自下一根 4H 柱（`04:00 UTC`）起生效**，绝不回溯享受调仓当柱收益。

#### 模块 A3：预注册参评网格、唯一候选绑定与耦合压测（解决 R1 `P0-4` & `P2-2`）
- **9 个预注册参评候选**：`top_k ∈ {10, 15, 20}` × `w_xs ∈ {0.20, 0.25, 0.30}`，固定 `side_n = 3, rebal_days = 3, gross = 0.75, single_coin_cap = 0.15`，唯一参数 ID 为 **`XS_K{top_k}_N3_W{int(w_xs*100)}`**（`w_xs = 0.15` 与 `side_n ∈ {2, 4}` 仅作灵敏度诊断，无晋级资格）；
- 对全部 9 个参评候选在 `M1` 与 `M2` 上计算 A1/A2/A3 历史指标（`Q4_59 / PIT_59 / Q4_89 / PIT_89`）；
- 对其中**所有**满足 `Q4_59` 与 `PIT_59` 历史 `ΔCAGR > 0` 且 `ΔMDD <= +0.20pp` 的参评候选（另加中心参考 `XS_K15_N3_W30`），**全量执行**两池 5,000 次耦合块抽样（复用 `run_growth_frontier_cert.py` 共享抽样器，落盘抽样索引指纹）。

#### 模块 A4：确定性黑天鹅、空头轧空、退市与资金费压力测试（解决 R1 `P1-4`）
- **代表性重仓日冻结选择**：在主段真实持仓路径上，分别取 `M1` 多头单币最大权重日、空头单币最大权重日与合并总名义峰值日；出现数值并列时**确定性取最早 UTC 时间戳**；
- **共享账户逐币快照**：为评估部署方案 II（共享子账号），构建可导出 `v7` 逐币持仓快照的回放器并硬校验其逐柱权益与原生 `v7` 误差严格为 `0.0`；同币跨策略反向仓在币安单向全仓模式下按净持仓计风险、不同币种不轧差；
- **4 类确定性冲击与统一清算顺序**（均同时在 **`M1` 独立 XS** 与 **`M2` 合并账户** 上执行）：
  1. 多头闪崩：当日最大多头跳空 **`-70%` / `-90%`** 强平（另扣 `20 bps`），其余腿按实际收盘估值；
  2. 空头轧空：当日最大空头暴涨 **`+100%` / `+200%`** 强平（另扣 `20 bps`），其余腿按实际收盘估值；
  3. 同步双杀：全部多头 `-25%` 叠加全部空头 `+25%`；
  4. 持续 30 天逆向资金费：取 `M1` 滚动 30 日平均总名义最高窗口起点，在真实资金费之上对全部 `XS` 持仓额外叠加 **`10 bps / 8H`** 逆向资金费（共 90 次结算）。
- 若冲击后权益或可用保证金 `<= 0` 立即记为**穿仓（`bankrupt = true`）**并停止后续计息。

#### 模块 A5：币安 U 本位永续单/联合保证金（`BFUSD`）与 `MMR` 审计（解决 R1 `P1-4`）
- 显式声明以下参数为**压力测试假设**（非交易所实时动态梯度表）：`5×` 全仓单向持仓、`IM = sum(|notional_i|) / 5 = 20%`、两档保守维持保证金率 **`MM_rate ∈ {1.5%, 2.5%}`**、联合保证金模式下 `BFUSD` 抵押占比按 `85%`（对齐现网比例）与 `100%` 两档且折算率 `haircut = 99.9%`；
- 核算公式：`margin_balance = realized_equity * effective_haircut + unrealized_pnl`；若 `margin_balance <= 0` 则 `MMR = +Inf`（记为穿仓）、否则 `MMR = MM / margin_balance`，可用保证金比例 `free_margin_ratio = (margin_balance - IM) / margin_balance`；
- 对比 **部署方案 I（独立子账号 `M1`）** 与 **部署方案 II（与 `v7` 共享子账号 `M2`）** 的全周期峰值总名义、双边 `IM` 峰值、最低可用保证金比例、最高 `MMR` 及 A4 极端情景下的 `MMR` 裕度。

### 3.5 Phase 2A → Phase 2B 预注册量化准入门禁（解决 R1 `P0-4`）
> 全部基于未舍入双精度原始浮点值判定；缺失字段、`NaN/Inf`、布尔混入、缺失抽样结果或日历不一致一律判 `FAIL`。**严禁跨档拼接**：必须存在**同一个预注册参评候选 ID**（`XS_K{top_k}_N3_W{w}`）同时通过全部 5 项门禁，且经架构师与用户确认后方可批准启动 Phase 2B。

| 门禁 | 绑定账户口径 | 量化判据（须同一候选 ID 同时满足） |
| :--- | :---: | :--- |
| **G1 近期未衰减** | `M1` 独立 XS | `2025–2026` 独立 `XS_3D` 累计净收益 **`> 0`** 且 8 个季度切片中至少 **`4/8`** 为正收益 |
| **G2 摩擦安全边际** | `M2` (`NORMAL_V7`) | 主段相对 `BASE_A1` 盈亏平衡单边成本 **`breakeven_bps >= 12.0 bps`**（含 `GT_40`） |
| **G3 联合稳健档位** | `M2` 两池历史+压测 | 该候选同时满足 `Q4_59` 与 `PIT_59` 历史 **`ΔCAGR > 0`**、**`ΔMDD <= +0.20pp`**，且 5,000 次耦合块抽样两池 **`ΔP95_MDD < 0`、`ΔP99_MDD < 0`、`Δp_trip <= 0`** |
| **G4 黑天鹅存活** | `M1` **且** `M2` | 在 A4 多头 `-90%` 与空头 `+100%` 确定性冲击下，**`M1` 独立账户与 `M2` 合并账户均零穿仓**且盘中最低权益 **`> 20%`** |
| **G5 保证金安全** | `M1` 独立子账号 | 主段保守 `MM_rate = 2.5%` 下峰值 **`MMR < 25%`** 且最低可用保证金比例 **`> 40%`** |

- **多候选全通时的唯一预注册择优规则**：按 `(PIT_59 压测 ΔP99_MDD 升序 → PIT_59 历史卡尔玛降序 → breakeven_bps 降序 → 参数 ID 字典序)` 唯一选出 1 个胜出者；无任一候选 5 项全通则裁决 `No-Go`（`winner = None`）。

---

## 4. Stage 2 架构设计（Phase 2B：隔离纸面模拟盘 `sop-crypto-xs-bot`）

> Stage 2 仅在 Phase 2A 出现唯一 `G1–G5` 全通胜出者并获用户书面批准后开工。

### 4.1 独立 Compose 项目与最小化镜像/卷/进程级零侵入隔离（解决 R1 `P0-5` & `P1-7`）
- **准确隔离边界**：同宿主机独立 Docker Compose 项目 `bot/deploy/docker-compose.crypto-xs.yml`（`name: sop-crypto-xs`），实现镜像层、进程、配置、数据卷与网络凭据的零侵入隔离；
- **首版取消可选 Web 看板（`P1-7`）**：仅运行单容器 `sop-crypto-xs-bot`（Telegram 指令 + 文件心跳探活），零触碰 `bot/web/*`；
- **最小化独立构建文件 `bot/deploy/Dockerfile.crypto-xs`（`P0-5`）**：严禁复用 `bot/deploy/Dockerfile`，仅 `COPY` 最小只读白名单代码（`bot/xs_public_client.py`、`bot/core/strategy_crypto_xs.py`、`bot/storage/xs_state_db.py`、`bot/crypto_xs_runner.py`、`bot/requirements.txt`），默认入口 `CMD ["python", "-m", "bot.crypto_xs_runner", "--daemon"]`；镜像内不存在 `bot/runner.py`、`bot/crypto_runner.py`、`bot/exchange/*` 及任何现网 `.env*`；
- **独立卷与硬模式拦截**：
  - 仅挂载独立目录 `bot/data_crypto_xs/sop_crypto_xs.db`（WAL 模式 + 单事务原子写）与 `bot/logs_crypto_xs/`，**禁止挂载现网 `bot/data` 或 `bot/data_crypto`（含只读挂载）**；
  - 环境模板 `bot/.env.crypto_xs.example` 仅含独立 Telegram Bot Token 与白名单 User ID，**零交易所密钥**；
  - `crypto_xs_runner.py` 启动时使用显式异常拦截 `if cfg.execution.mode != "paper": raise RuntimeError("sop-crypto-xs-bot only permits paper mode")`（**严禁使用 `assert`**），并通过 AST/单测验证导入闭包零引用现网 Runner、签名客户端及现网 `.env`。

### 4.2 3 日错峰状态机、SQLite 幂等恢复与模拟盘口契约（解决 R1 `P1-5`、`P1-6`、`P2-6`、`P2-7`）
- **统一桶锚点（`P1-5`）**：`utc_day_index = (utc_date - date(2021, 1, 1)).days`，到期批次 `cohort_id = utc_day_index % 3`，与 Phase 2A 回测 `M1` 逐日权重单测 100% 一致；
- **SQLite 幂等与故障恢复约束（`P1-5`）**：
  - `xs_cohorts`：`(utc_date, cohort_id, strategy_ver)` 联合唯一；
  - `xs_paper_orders`：确定性 `client_order_id` 主键与严格状态机（`NEW → WORKING → FILLED / FALLBACK_FILLED / CANCELLED`）；
  - `xs_fills`：`(client_order_id, fill_seq)` 唯一键与数量守恒校验；
  - `xs_funding_events`：`(symbol, funding_time_ms)` 联合唯一防重复扣费；
  - `xs_meta`：持久化高水位、回撤降档、永久锁存、暂停标志、试运行状态及 Telegram `last_update_id`；
  - **异常恢复规则**：每日 `00:05 UTC` 调仓，若因断电/重启错过且仍在当日 `04:00 UTC` 前则允许补跑一次、超时跳过并告警；公开行情时间戳延迟 `> 120s` 拒绝交易；`/flatten` 与调仓共享单事务锁，`/flatten` 优先取消全部在途模拟挂单并结清净仓。
- **模拟 Maker 成交率契约（`P1-6`）**：
  - 统一命名为**“模拟 Maker 成交率（Simulated Maker Fill Rate）”**，报告强制披露公开 `bookTicker` 无法反映真实排队位置的代理误差；
  - 冻结参数：挂单偏移按 Phase 2A 优选档位（`0` 或 `5 bps`）、观察窗 `15 分钟`、采样周期 `5 秒`、盘口过期阈值 `30 秒`、首次挂单若立即跨价则直接按当前 `ask/bid` 计模拟 Taker 成交、滑点基准统一为调仓触发时刻 `mid_price`；
- **独立风控与可测性（`P2-6`/`P2-7`）**：渐进降档 `12%/18%`、独立 `25%` 永久锁存、单币上限 `15%`、总名义基准 `0.75×`（硬上限 `1.0×`）；内置确定性离线行情回放与可控时钟供单测验证全状态机边界；Telegram 指令 `/status`、`/cohorts`、`/slippage`、`/funding`、`/pause`、`/resume`、`/flatten` 均只操作纸面 SQLite。
- **Paper → Live 准入门槛**：连续稳定运行 `>= 60 天`（覆盖 `>= 20` 轮完整 3 日周期）、记录有效调仓覆盖率/行情覆盖率/异常中断数、实测等效单边成本 `<= 10 bps`、无状态漂移/重复记账，且须另行立项并获用户书面批准。

---

## 5. 分阶段文件白名单与可执行验收命令（解决 R1 `P1-8` & `P2-1`）

### Stage 1（Phase 2A）文件白名单（仅允许新增，支持分节点自检：`数据基线 → 回放引擎 → A1–A5 压测 → 门禁与报告`）
1. `backtest/run_c2_crypto_xs3d_phase2.py`（支持 `--verify` 只读完整重算：校验重复 JSON 键、非有限值、且校验前后原 JSON 与报告 SHA-256 保持不变）
2. `backtest/test_c2_crypto_xs3d_phase2.py`（覆盖 201 份数据指纹预检、双基线 `0.0` 误差、M0 兼容复现、四层因果/开盘篡改不变/双截断、R4 短柱极值与调拨前采样、M1 净仓与 15% 上限、A1 季度标识与负毛收益 `N/A`、A2 盈亏平衡求解与代理双界、A4 确定性冲击与资金守恒、A5 `IM/MM/MMR` 与穿仓、G1–G5 跨档拼接/缺失抽样/参数篡改拒认）
3. `backtest/results_c2_crypto_xs3d_phase2.json`
4. `docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md`（全中文终审报告）
5. `docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md`（审查留档 `03_*.md` 按审计归档例外执行）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "缺少官方虚拟环境解释器: $py" }
git merge-base --is-ancestor e7c0939 HEAD; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -m pytest backtest/test_c2_crypto_xs3d_phase2.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check e7c0939; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```

### Stage 2（Phase 2B，仅在 Phase 2A 出现全通胜出者并获用户书面批准后实施）
- 新增：`bot/xs_public_client.py`、`bot/core/strategy_crypto_xs.py`、`bot/storage/xs_state_db.py`、`bot/crypto_xs_runner.py`、`bot/config/crypto_xs_settings.example.yaml`、`bot/deploy/Dockerfile.crypto-xs`、`bot/deploy/docker-compose.crypto-xs.yml`、`bot/.env.crypto_xs.example`、`bot/tests/test_crypto_xs_paper.py`；
- 允许微改的既有文件（仅追加 XS 隔离项）：`.gitignore`、`.dockerignore`。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "缺少官方虚拟环境解释器: $py" }
& $py -m pytest bot/tests/test_crypto_xs_paper.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -m pytest bot/tests -q -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose -f bot/deploy/docker-compose.crypto-xs.yml config -q; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
