# 立项规格书（01_SPEC · 初稿）：`C2_CRYPTO_V7_XS3D` 实盘化深度压力测试（Phase 2A）与物理隔离模拟盘架构设计（Phase 2B）

- **任务编号**：`20261222_c2_crypto_xs3d_phase2_prod_design`
- **立项日期**：`2026-12-22`
- **目标分支**：`feat/c2-crypto-xs3d-phase2`（设计审核定稿后再从 `main` 创建独立 Worktree）
- **当前状态**：`初稿（待 Astra 6.3 High R1 只读设计审核）`
- **负责分工**：架构师（Neon High：立项/规格/阶段验收/仲裁） ↔ 程序员（Astra 6.3 High：只读设计审核/分阶段落地） ↔ 老法师（Astra 6.3 XHigh：独立洁净室全局终审）

---

## 1. 背景与双阶段目标

### 1.1 立项背景
方向 C 阶段一洁净室认证（分支 `feat/dir-c-crypto-pit-expansion`，提交 `fc8d66b`，详见 `docs/dir_c_crypto_pit_expansion_cert_20261222.md`）证实：
- 单纯把 `SOP_Crypto_v7` 动态扩池至 `PIT Top 12`（`C1A / C1B`）均显著劣化；
- **`C2_CRYPTO_V7_XS3D`**（加密 35% 预算内 `70% v7 + 30% 3D PIT-15` 横截面多空 `MOM_VOLADJ_14D`）是当前最强正交突破候选：
  - 主段（`2021–2026-12-02`）年化收益 **`+4.0774pp`**（`42.278% → 46.356%`）、最大回撤 **`-3.6254pp`**（`23.820% → 20.195%`）；
  - 5,000 次耦合块抽样压测中，`Q4/PIT` 联合回撤中位/P95/P99 分别降低 **`-1.75 ~ -2.65pp`**，任一子账号触熔断概率降低 **`-1.40 ~ -1.42pp`**；
  - 日收益相关性极低：`XS` vs `v7 = 0.1106`、`XS` vs `BTC = 0.0158`、`XS` vs 美股 = `0.0151 ~ 0.0234`。
- 但阶段一按 7 条机械红线暂未获 `Go`（进攻轨未过 #1/#2/#3/#7，防守轨未过 #1/#2/#3/#4/#6），核心未决风险为：
  1. `Q4_59` 联合回撤差 `+0.2987pp` 略超进攻轨 `+0.20pp` 上限（可能与 `w_xs=0.30` 偏高有关）；
  2. `OOS18`（2018–2020）仅 10 币现货代理退化（年化 `-12.53pp`，回撤降 `-5.94pp`）；
  3. 高摩擦 `XS 25bp` 情境拖累收益（盈亏平衡成本待量化）；
  4. 5,000 次压测胜率 `69.08% / 68.72% < 85%`（但回撤与熔断全面改善）。

### 1.2 双阶段交付目标
本立项分为两个强衔接阶段，**Phase 2A 达标前严禁启动 Phase 2B 编码**：
- **Stage 1（Phase 2A：实盘化深度压力测试与细节排雷 — 只读研究）**：
  1. 2021–2026 分年与 **2025–2026 逐季衰减审计**；
  2. 执行摩擦连续谱与 **4H 棒内 Post-Only Maker-Fallback 代理建模**；
  3. 池宽 `top_k`、权重 `w_xs` 与 `side_n` 对 `Q4_59` 回撤红线的敏感性矩阵；
  4. 确定性极端黑天鹅（退市 `-70%/-90%`、空头轧空 `+100%/+200%`、双杀与极端资金费偏斜）存活压力测试；
  5. 币安 U 本位永续单币/联合保证金（`BFUSD`）占用与 `MMR` 核算。
- **Stage 2（Phase 2B：物理隔离 `paper` 模拟盘架构落地 — 零侵入现网）**：
  - 仅在 Phase 2A 全部 5 项准入门禁达标并经架构师/用户放行后实施：新增完全独立容器 `sop-crypto-xs-bot`、独立 SQLite、独立配置与 `paper` 纸面撮合引擎，与现网东京 VPS 的 `sop-us-v4` 与 `sop-crypto-v7` **100% 物理隔离**。

---

## 2. 非目标与绝对禁改红线（Non-Goals）

- **明确不做**：
  - 不修改现网美股 `SOP_US_v4` 与加密 `SOP_Crypto_v7` 的任何信号、止损、仓位、调度或风控逻辑；
  - 不开发任何实盘下单客户端或修改现有币安 API 密钥权限；
  - 不在本阶段联网抓取新历史 K 线（Phase 2A 100% 复用本地既有数据）；
  - 不在 TradingView 创建新脚本或改动任何布局/预警。
- **绝对禁改文件/目录**：
  - 现网交易与部署：`bot/runner.py`、`bot/crypto_runner.py`、`bot/core/strategy_us_v3b.py`、`bot/core/strategy_crypto_v7.py`、`bot/core/portfolio.py`、`bot/core/capital_ledger.py`、`bot/core/rebalance_monitor.py`、`bot/storage/state_db.py`、`bot/exchange/*`、`bot/web/*`、`bot/deploy/docker-compose.yml`、`bot/deploy/docker-compose.crypto.yml`；
  - 策略与备份：`pine/`、`backups/`、`bot/.env*`、`bot/config/settings.yaml`、`bot/config/crypto_settings.yaml`；
  - 既有认证脚本：`backtest/audit_2adb957_cleanroom/cleanroom_core.py`、`backtest/run_dir3_cta_cert.py`、`backtest/run_dir_c_crypto_pit_expansion.py`、`backtest/results_dir_c_crypto_pit_expansion.json`。
- **安全与运行红线**：严禁提交密钥/凭据；严禁执行 `git push`、打 Tag、操作生产 VPS 或触发实盘下单；面向人的报告与 Markdown 表格统一使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 3. Stage 1 技术方案（Phase 2A：实盘化深度压力测试 — 只读研究）

### 3.1 数据基线与严格因果继承
- **本地数据源（零联网）**：
  - 主段：`backtest/data/crypto_xs_25_pit/`（34 只币安 U 本位永续真实 4H K 线 + 真实可变间隔资金费，`manifest.json` 核验；主段统计冻结 `2021-01-01 ~ 2026-12-02` UTC，`2020` 年仅作指标预热）；
  - 基线与美股曲线：`backtest/data/v6_longterm/`（原生 `BASE_A1` 严格 `0.0` 误差复现）与 `cleanroom_core` 美股 `BASE_A1` 曲线（`Q4_NEW34` 与 `PIT_TOP30_27Y`）。
- **严格因果与异常柱规则（与 Dir C 保持一致）**：
  - 完整 UTC 日必须包含 6 根连续足时合法且 `volume > 0` 的 4H 柱；新上市币累计满 `>= 64` 有效完整日并具备 30 日 `DV30` 方可入选 `PIT`；
  - 决策仅使用严格 `< bar_day_key` 的完整日线；
  - 真实可变间隔（`1H / 2H / 4H / 8H`）资金费按 `fundingTime` 归整至 `(bar_open_time, bar_close_time]`（`±60s` 抖动），整点归属旧仓、禁止重复扣费；
  - 零量占位柱（如 `TONUSDT` 自 `2026-06-23 12:00 UTC` 起的 1,056 根零量柱）仅按末次有效价估值、禁止常规交易与入选，**严禁按未来停牌日提前排除**。

### 3.2 五大专项压力测试模块

#### 模块 A1：2021–2026 年度 & 2025–2026 逐季衰减审计
- 输出独立 `XS_3D` 子腿（默认 `top_k=15, side_n=3, rebal_days=3, gross=0.75, cost=7.5bp`）与合并 `C2` 加密腿：
  - **2021–2026 分年** 与 **2025Q1–2026Q4（截至 2026-12-02）逐季** 指标：区间/年化收益、夏普、最大回撤、相对 `BASE_A1` 超额收益；
  - **多空分拆归因**：`Long` 腿与 `Short` 腿各自毛收益、成本损耗、资金费净贡献；
  - **换手与相关性**：日均单边换手率、交易成本占毛收益比例、与 `v7` / `BTC` 的 63 日滚动相关性均值/峰值。

#### 模块 A2：执行摩擦连续谱与 Post-Only Maker-Fallback 代理建模
1. **连续成本谱**：在 `c_xs ∈ {0, 2, 5, 7.5, 10, 15, 25} bps` 单边总成本下重跑主段 `C2`，精确求解相对 `BASE_A1`（常规 `v7` 摩擦）及高摩擦 `v7` 情境的盈亏平衡单边成本 **`breakeven_bps`**（`ΔCAGR == 0.0`）。
2. **4H 棒内保守 Maker-Fallback 代理模型**：
   - 明确披露本地历史数据为 **4H OHLCV（非 1m 逐笔盘口）**，本模型仅作离线方向性下界参考，真实 Maker 成交率须在 Phase 2B 模拟盘公开盘口中实测；
   - `00:00 UTC` 调仓柱挂 Post-Only 限价单：`buy_limit = open * (1 - off)`、`sell_limit = open * (1 + off)`，测试 `off ∈ {0, 5} bps`；
   - **严格穿透判定**：仅当买单 `low < buy_limit` 或卖单 `high > sell_limit` 时视为全额 Maker 成交（`maker_fee = 2 bps`）；
   - **未穿透保守兜底**：买单按 `max(open * (1 + 10 bps), close)` 成交、卖单按 `min(open * (1 - 10 bps), close)` 成交，并叠加 `taker_fee = 5 bps`；
   - 同步与纯 `15 bps` Taker、`7.5 bps` 基线对照，报告穿透率（Proxy Fill Rate）、等效均价成本（bps）、年化与最大回撤。

#### 模块 A3：池宽、权重与 `Q4_59` 回撤红线敏感性矩阵
- 在主段与两池联合账户（`Q4_59 / PIT_59 / Q4_89 / PIT_89`，美股腿严格 `0.0` 误差）上扫描：
  - `top_k ∈ {10, 15, 20}` × `w_xs ∈ {0.15, 0.20, 0.25, 0.30}` × `side_n ∈ {2, 3, 4}`；
  - 重点检验 `w_xs ∈ {0.20, 0.25}` 能否在不丧失主段与联合正超额收益前提下，将 `Q4_59` 联合 `ΔMDD` 压入 **`<= +0.20pp`**（甚至 `< 0`）；
  - 对候选稳健档位（至少含中心 `top_k=15, side_n=3, w_xs=0.30` 与优选 `w_xs ∈ {0.20, 0.25}`）跑 **5,000 次耦合块抽样压测**（`seed=20261213`，30D 块，1,825 天，历史 `raw=True` 路径内重施 `H1a` 与 40% 锁存熔断）。

#### 模块 A4：确定性极端黑天鹅、空头轧空与退市压力测试
- 在主段真实持仓路径的代表性重仓日（分别取 `XS` 多头/空头权重最高日与合并总名义峰值日，严禁不可复现随机数）施加 4 类确定性冲击：
  1. **退市级多头闪崩**：当日最大持仓多头单日跳空 **`-70%` / `-90%`**（模拟 `LUNA/FTX`）；
  2. **极端空头轧空**：当日最大持仓空头单日暴涨 **`+100%` / `+200%`**；
  3. **跨腿同步双杀**：全部多头 `-25%` 叠加全部空头 `+25%` 同步发生；
  4. **持续极端资金费偏斜**：在真实主段路径中对全部 `XS` 持仓叠加连续 30 天逆向资金费 **`10 bps / 8H`**（多付/空付，共 90 次结算）。
- 逐项输出：`XS` 子腿与合并加密腿冲击后权益、盘中最低权益比例、是否穿仓（`<= 0%`）以及是否触及 25%/40% 熔断线。

#### 模块 A5：币安 U 本位永续单币/联合保证金（`BFUSD`）占用与 `MMR` 审计
- 按币安 `5×` 全仓单向持仓规则（不同币种多空不轧差，初始保证金 `IM = nominal / 5 = 20%`，维持保证金保守取两档 **`MM_rate = 1.5% / 2.5%`**；联合保证金模式下 `BFUSD` 抵押折算率 **`99.9%`**）：
  - 对比 **部署方案 I（独立子账号仅跑 `XS_3D`）** 与 **部署方案 II（与 `v7` 共享子账号 `70/30`）**；
  - 输出主段全周期峰值总名义倍数、双边 `IM` 峰值占用、最低可用保证金比例、最高维持保证金率（`MMR = MM / margin_balance`）以及极端波动日（如 `A4` 场景）下的 `MMR` 裕度。

### 3.3 Phase 2A → Phase 2B 预注册量化准入门禁
> 全部基于未舍入原始浮点值判定；缺失字段、`NaN/Inf` 或日历不一致一律判 `FAIL`。仅当 **5 项全通过** 且经架构师与用户确认后，方可放行启动 Phase 2B 模拟盘代码开发。

| 门禁 | 量化判据 |
| :--- | :--- |
| **G1 近期未衰减** | `2025–2026` 独立 `XS_3D` 腿累计净收益 **`> 0`** 且 8 个季度切片中至少 **`4/8`** 为正收益 |
| **G2 摩擦安全边际** | 主段 `C2` 相对 `BASE_A1` 盈亏平衡单边成本 **`breakeven_bps >= 12.0 bps`** |
| **G3 联合稳健档位** | 在 `top_k ∈ {10,15,20}, w_xs ∈ {0.20,0.25,0.30}, side_n=3` 中至少存在 1 档同时满足：`Q4_59` 与 `PIT_59` 联合 **`ΔCAGR > 0`**、**`ΔMDD <= +0.20pp`**，且 5,000 次压测两池 **`ΔP95_MDD < 0`、`ΔP99_MDD < 0`、`Δp_trip <= 0`** |
| **G4 黑天鹅存活** | 在 `A4` 的多头 `-90%` 与空头 `+100%` 确定性冲击下，`C2` 合并账户**零穿仓**且盘中最低权益 **`> 20%`** |
| **G5 保证金安全** | 独立子账号方案下，主段保守 `MM_rate=2.5%` 峰值 **`MMR < 25%`** 且最低可用保证金 **`> 40%`** |

---

## 4. Stage 2 架构设计（Phase 2B：物理隔离模拟盘 `sop-crypto-xs-bot`）

> Stage 2 仅在 Phase 2A 5 项门禁全通并获用户批准后开工。

### 4.1 100% 物理隔离部署拓扑
- 独立 Docker Compose 项目：`bot/deploy/docker-compose.crypto-xs.yml`（`name: sop-crypto-xs`）；
- 独立容器：
  - `sop-crypto-xs-bot`（常驻纸面守护进程，启动命令 `python -m bot.crypto_xs_runner --daemon`）；
  - `sop-crypto-xs-web`（可选只读看板，绑 `127.0.0.1:8082`，严禁挂载任何 `.env` API 密钥文件）；
- 独立存储与配置（严禁挂载现网 `bot/data` 或 `bot/data_crypto` 写卷）：
  - SQLite：`bot/data_crypto_xs/sop_crypto_xs.db`（WAL 模式 + 单事务原子写）；
  - 日志：`bot/logs_crypto_xs/`；
  - 配置模板：`bot/config/crypto_xs_settings.example.yaml`；
  - 环境模板：`bot/.env.crypto_xs.example`（仅含独立 Telegram Bot Token 与白名单 User ID，**零实盘交易密钥**）；
- **硬安全门禁**：`crypto_xs_runner.py` 启动时硬断言 `execution.mode == "paper"`，且**严禁导入或实例化任何带签名写单客户端**（仅使用币安公开只读 REST 行情接口 `klines / bookTicker / premiumIndex / fundingRate`）。

### 4.2 3 日错峰批次状态机与净仓撮合
- 新增模块：
  - `bot/core/strategy_crypto_xs.py`：纯函数信号引擎（完整 UTC 日验证、`DV30` 选 `PIT Top K`、`MOM_VOLADJ_14D` 排序、逆 `ATR14%` 权重、3 桶权重合成），**必须通过与 Phase 2A 回测函数的逐日权重一致性单测**；
  - `bot/storage/xs_state_db.py`：独立 SQLite Schema（`xs_cohorts` 分桶目标/持仓、`xs_net_positions` 净仓、`xs_paper_orders` 模拟限价/兜底单、`xs_fills` 成交与滑点明细、`xs_funding_events` 资金费账本、`xs_equity_snapshots` 权益与回撤状态、`xs_meta` 熔断/暂停/心跳）；
  - `bot/crypto_xs_runner.py`：主调度与 Telegram 指令轮询（含 `/tmp/sop_xs_daemon_heartbeat` 探活）。
- **核心运行节拍**：
  - 维护 3 个错峰批次 `cohort_id ∈ {0, 1, 2}`（按 `utc_day_index % 3` 绑定）；
  - 每日 **`00:05 UTC`** 校验候选池前日 6 根完整 4H 柱，仅重算当日到期 `cohort_id` 的目标权重，其余 2 桶维持既有仓位；
  - **账本按桶归因、纸面撮合按全账户净仓变动执行**（避免跨桶对冲造成无效双边换手）；
  - 纸面执行模拟 **Post-Only Maker-Fallback**：按公开 `bookTicker` 模拟挂单（观察窗 `10–30 分钟`），买单触及 `ask <= limit` 计 Maker `2bp` 成交，超时未成交按当前 `ask` 计 Taker `5bp` + 滑点兜底（卖单对称）；真实记录每笔 **Maker 成交率、模拟滑点 bps 与真实资金费事件**。

### 4.3 独立风控、熔断与 Telegram 指令
- **独立回撤保护**：
  - 渐进降档：`12%` → `0.65×`、`18%` → `0.35×`；
  - **独立 `25%` 永久锁存熔断**（低波中性策略比 `v7` 的 `40%` 更早保护，`/resume` 需二次确认并进入 `50%` 试运行期）；
  - 硬约束：单币目标名义上限 **`15%`**、总名义基准 **`0.75×`**（硬上限 `1.0×`）；
  - 极端单币异动告警/急停开关（阈值按 Phase 2A 模块 A4 实测冻结）。
- **Telegram 指令集（全部仅操作纸面 SQLite）**：`/status`、`/cohorts`、`/slippage`、`/funding`、`/pause`、`/resume`、`/flatten`。
- **Paper → Live 实盘准入门槛**：
  1. 纸面容器连续稳定运行 **`>= 60 天`**（覆盖 `>= 20` 轮完整 3 日调仓周期）；
  2. 零未捕获异常、零状态漂移/重复记账；
  3. 实测等效单边执行成本 **`<= 10 bps`**（含真实盘口 Maker 成交率与滑点）；
  4. 实测资金费率偏离与回测一致且无极端系统性失血；
  5. 须另行立项并获用户书面批准后，方可设计小资金实盘迁移方案。

---

## 5. 分阶段文件白名单与验收命令

### Stage 1（Phase 2A）文件白名单（仅允许新增）
1. `backtest/run_c2_crypto_xs3d_phase2.py`（支持 `--verify` 只读完整重算且不覆盖原 JSON）
2. `backtest/test_c2_crypto_xs3d_phase2.py`（覆盖双基线 0.0 误差、因果物理截断、A1 逐季分拆正确性、A2 Maker 穿透/兜底边界、A3 网格与压测一致、A4 确定性冲击与资金守恒、A5 `IM/MM/MMR` 公式、G1–G5 门禁临界值与篡改拒认）
3. `backtest/results_c2_crypto_xs3d_phase2.json`
4. `docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md`（全中文终审报告）
5. `docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md`

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_c2_crypto_xs3d_phase2.py -v -rs
& $py backtest/run_c2_crypto_xs3d_phase2.py
& $py backtest/run_c2_crypto_xs3d_phase2.py --verify
git diff --check main
git status --short --untracked-files=all
```

### Stage 2（Phase 2B，Phase 2A 达标批准后）文件白名单
- 新增：`bot/core/strategy_crypto_xs.py`、`bot/storage/xs_state_db.py`、`bot/crypto_xs_runner.py`、`bot/config/crypto_xs_settings.example.yaml`、`bot/deploy/docker-compose.crypto-xs.yml`、`bot/.env.crypto_xs.example`、`bot/tests/test_crypto_xs_paper.py`；
- 唯一允许微改的既有文件：`.gitignore`（仅追加 `bot/data_crypto_xs/`、`bot/logs_crypto_xs/`、`bot/.env.crypto_xs`、`bot/.env.crypto_xs.web`、`bot/config/crypto_xs_settings.yaml`）。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_crypto_xs_paper.py -q -rs
& $py -m pytest bot/tests -q -rs
git diff --check main
git status --short
```
