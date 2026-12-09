# 2026-12-09 第三轮全面独立审计报告（二轮批次 1–3 整改逐项回溯 + 全项目与双线 BOT 策略深度审计）

- **审计范围**：二轮整改提交 `eb96b8c`（13 个文件，`+3045 / -814` 行）逐项回溯核验 + 全工作区源码全量独立重审（`bot/` 全部核心模块、适配器、账本、数据库、Telegram、只读看板、Docker/VPS 部署脚本、[SOP_US_v4_币安24H全自动版.pine](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/pine/SOP_US_v4_币安24H全自动版.pine)、[SOP_Crypto_v7_币安4H双引擎版.pine](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/pine/SOP_Crypto_v7_币安4H双引擎版.pine)、`backtest/` 认证回测脚本及 `docs/` 运维规范）。
- **对照基准**：[audit_round2_us_v4_crypto_v7_20261209.md](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/audit_round2_us_v4_crypto_v7_20261209.md)（共 41 项：`1` 项 P0 + `17` 项 P1 + `13` 项 P2 + `10` 项 P3）与 [audit_round2_remediation_plan_20261209.md](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/audit_round2_remediation_plan_20261209.md)。
- **单测验证**：全套 **`84/84` 单测 100% 通过**（沙箱内 `80/84` 通过，4 条本地 HTTP 端口绑定看板单测在解除沙箱回环限制后全部通过）。
- **密钥与容器隔离复核**：`settings.yaml` / `crypto_settings.yaml` / `.env*` 未进入 Git 历史，[.dockerignore](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/.dockerignore#L1-L28) 与只读看板无密钥隔离持续有效 ✅。

> [!WARNING]
> **实盘准入裁决（暂缓切 `semi_auto` / `live`）**：二轮唯一的无条件必炸缺陷 **`P0-1`（全新库 Day-1 常规路径 48h 回看重复份额化）主路径及大部分二轮 P1 已有效修复**，本轮**未发现 P0 级无条件必炸缺陷（`0` 个 P0）**。但通过对抗性全链路推演与跨模块交叉审查，发现 **6 个 P1 级高危缺陷**（涉及流水接口抖动吞错污染 `peak_nav`/误熔断、`P0-1` 存量库 `nav_init_ms=0` 与首轮吞错残余缺口、`FDUSD` 资产口径错配误熔断、美股 15 秒止损守护平仓未包 `try/except` 及卖出侧漏修钱包差额核对、美股冷启动缺宏观默认 100% 买 `QQQ`、开盘卫星腾挪 `QQQ` 现金缺口拒单）以及 **12 个 P2 级缺陷**（含美股 3 日冷却未接线、加密 `userTrades` 平仓均价跨单污染等）和 **8 个 P3 优化项**。建议完成本报告 **6 项 P1（及美股冷却 `R3-P2-1`、加密平仓对账 `R3-P2-3`）收口补丁**后再将东京 VPS 从 `paper` 切换至 `semi_auto` / `live`。

---

## 一、二轮审计（共 41 项：1 P0 + 17 P1 + 13 P2 + 10 P3）整改落实回溯总表

### 1.1 P0 与美股线 P1（`P0-1`, `U-1`–`U-7`）

| 二轮编号 | 落实状态 | 源码核对位置 | 回溯核验与残余边界说明 |
| :---: | :---: | :--- | :--- |
| **P0-1** | ⚠️ 主路径已修，留有 3 处边界缺口（见 `R3-P1-2`） | [capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L94-L145)<br>[state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L305-L340) | 已引入 `just_initialized` 与建账纪元 `nav_init_ms`，建账前流水以 `BASELINE_PRE_INIT (shares_delta=0)` 静默归档，Day-1 常规路径测试通过。<br>**残余缺口**：① `eb96b8c` 前已建账存量库升级后 `nav_init_ms=0` 失效；② 未建账新库首轮看门狗前先发 `/deposit` 仍双重份额化；③ Day-1 首轮若流水接口报错被吞仍锁死未对时本地 `nav_init_ms`。 |
| **U-1** | ✅ 已完全落实 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L810-L826) | `TRAIL_BREACHED_CLOSE` 零成交时保持 `OPEN` 并更新 `cur_sl` 与 `peak_fav`，交由 15 秒守护继续平仓；部分成交统一走 `_apply_close_fill_to_position`。 |
| **U-2** | ✅ 已完全落实 | [binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L253-L278) | `_fetch_wallet_rows` 只要 `failed_wallets` 非空（任一钱包包括资金钱包单点报错），即抛 `RuntimeError` 中止本轮对账与快照。 |
| **U-3** | ✅ 已完全落实 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L958-L988) | 深熊清零 `QQQ` 前置到暂停检查之前，暂停/熔断分支调用 `_rebalance_core_sweep(..., allow_buy=False)`，仅拦买入、永远放行 50% 降档减仓与深熊清零。 |
| **U-4** | ✅ 已完全落实 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L402-L437)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L722-L743)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L974-L979) | 新增持久化状态键 `breaker_core_done`，清零异常隔离并告警，在看门狗（23/5 开市期）与每次开盘持续重试直至 `QQQ` 归零，`/resume` 二次确认时同步复位。 |
| **U-5** | ⚠️ 买入侧已落实，卖出侧漏修（见 `R3-P1-4`） | [binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L594-L660)<br>[binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L696-L745) | 买入侧已升级 10 秒轮询、3 分钟 `/order/history` 回退及资金钱包 `EQ_*` 差额防重买。<br>**残余缺口**：卖出侧 `close_position_protective`（`L821–930`）未做资金钱包股数差额核对。 |
| **U-6** | ✅ 已完全落实 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L129)<br>[state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L691-L747) | 全入口统一共持 `threading.RLock()`（含 `client_sl_guard`、`watchdog`、`post_close`、`market_open`、`flatten_all`、`handle_telegram_update`）；`StateDB` 拆分 `open_new_position` 与 `update_open_position`（强制 `WHERE status='OPEN'`）根除 `CLOSED → OPEN` 复活。 |
| **U-7** | ✅ 已完全落实 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L149-L158)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L490-L503)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L570-L583) | 已落地 1 小时规格缓存、心跳键 `sl_guard_last_heartbeat_utc` 与连续 20 次失败 Telegram 告警（单标平仓调用缺 `try/except` 另列 `R3-P1-4`）。 |

### 1.2 加密线 P1 与账本/存储/看板 P1（`C-1`–`C-5`, `L-1`–`L-5`）

| 二轮编号 | 落实状态 | 源码核对位置 | 回溯核验与残余边界说明 |
| :---: | :---: | :--- | :--- |
| **C-1** | ✅ 已完全落实 | [binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L905-L1010)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L849-L869) | `close_position_protective` 改为先发 `reduceOnly` 平仓单（限价 IOC + 市价兜底），确认完全归零后才调 `cancel_all_orders`；平仓报错时原 Algo 止损单完整保留；`flatten_all` 逐币异常隔离。 |
| **C-2** | ⚠️ 主路径已落实，留有基准与双盲告警缺口（见 `R3-P2-5`） | [binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L143-L171)<br>[binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L748-L776) | 已实现三态查单（`FOUND / NOT_FOUND / UNKNOWN`）并回退 `positionRisk` 确认迟到成交；但未在下单前记录 `pre_pos` 基准，且查单与 `positionRisk` 均失败时未发即时告警。 |
| **C-3** | ✅ 已完全落实 | [binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L677-L702)<br>[binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L807-L819) | `_emergency_market_flatten` 内部捕获异常并重试 2 次，失败返回 `OPEN_NAKED_EMERGENCY_FAILED`；双线主流程均自动落库 `ORPHAN` 持仓并发 `CRITICAL` 告警交看门狗接管。 |
| **C-4** | ✅ 已完全落实 | [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L218-L253)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L599-L609)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L857-L863) | `TRAIL_BREACHED_CLOSE` 与 `flatten_all` 统一复用 `_apply_close_fill_to_position`，零成交或部分成交均保持 `OPEN` 绝不删仓。 |
| **C-5** | ✅ 已完全落实 | [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L105) | 全入口（含 `paper_sl_tp_guard`、`watchdog`、`run_4h_cycle`、`flatten_all`、半自动审批与 Telegram 指令）共持 `threading.RLock()` + `StateDB` 防复活。 |
| **L-1** | ✅ 已完全落实 | [capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L22)<br>[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L67-L304)<br>[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L340-L416) | 全程持 `_LEDGER_LOCK` + `BEGIN IMMEDIATE` 单事务原子落库，且 Telegram HTTP 发送移出锁外，8 线程并发单测零份额丢失。 |
| **L-2** | ⚠️ 顺序与状态码已改，但衍生/残留两项 P1 与一项 P2 | [capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L74-L93)<br>[binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L428-L524) | 已改为先拉流水后取快照、异常升为 `WARNING`、纳入充值 `1/6` 与提现 `0/2/4/6` 及退回 `1/3/5` `WD_REV` 回冲。<br>**残余缺口**：流水接口异常被静默吞掉仍更 `peak_nav`/判熔断（`R3-P1-1`）、`FDUSD/BUSD` 错配（`R3-P1-3`）及超 48h 退回漏抓（`R3-P2-8`）。 |
| **L-3** | ⚠️ 单向一对一绑定已落实，反向漏排除基线与已配对记录（见 `R3-P2-10`） | [capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L148-L160)<br>[state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L499-L584) | “先手工后多笔同额官方流水”已通过 `matched_external_id` 一对一核销；但反向 `find_similar_official_flow` 未排除 `BASELINE_PRE_INIT` 与已绑定官方流水。 |
| **L-4** | ⚠️ 核心已落实，附 `paper` 重置与残余键小瑕疵（见 `R3-P2-10`） | [state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L450-L497) | `{semi_auto, live}` 共享 `"real"` 账本组无缝灰度、原生 `src.backup(dst)` 失败中止、有仓拒重置；仅 `paper` 虚拟仓也会阻拦 `--reset-ledger` 且漏删 `crypto_last_sig_ms_json`。 |
| **L-5** | ⚠️ 运行期有效，重启窗口访问首页裸抛 500（见 `R3-P2-11`） | [state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L29-L46)<br>[dashboard.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/web/dashboard.py#L127-L145) | 空闲 WAL 保活连接不阻塞 Checkpoint，`/health` 实查 SQLite 失败返 `503`；但 Bot 停机重启删除 `-shm` 期间，`:ro` 看板访问 `/` 无异常捕获直接返回 500。 |

### 1.3 二轮全部 13 项 P2（`U-8`–`U-11`, `C-6`–`C-9`, `L-6`–`L-10`）

| 二轮编号 | 落实状态 | 源码核对位置 | 回溯核验说明 |
| :---: | :---: | :--- | :--- |
| **U-8** | ✅ 已完全落实 | [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L209-L217)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L842-L844) | 经逐日推演，`evaluate_post_close` 在 `increment_hold_days` 之前执行，入场当日不累加 `hold_days`，严格在第 10 个入场后交易日（`Day 11` 收盘）标平、次日开盘平仓，与回测 1:1 对齐。 |
| **U-9** | ✅ 已完全落实 | [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L194-L208) | 引擎 A 已加 `pos.entry_date != sig_date` 守卫，入场当日收盘不提前上移追踪止损。 |
| **U-10** | ✅ 已完全落实 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1259-L1301) | 美股 `flatten_all_positions` 已统一走 `_apply_close_fill_to_position` 且逐只 `try/except` 隔离。 |
| **U-11** | ✅ 已完全落实 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L785-L832) | 美股收盘移损循环已逐只 `try/except` 隔离异常并推送告警，不中断其余标的与信号落库。 |
| **C-6** | ✅ 已完全落实 | [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L508)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L779-L783) | 加密在槽位截断前收集 `raw_signal_symbols` 并对全部原始信号写入 4 根冷却（注：美股线同类冷却漏接线见 `R3-P2-1`）。 |
| **C-7** | ✅ 已完全落实 | [binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L493-L582)<br>[binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L644-L676) | 止损重试复用同一 `clientAlgoId` 并先查 `openAlgoOrders`，撤旧单已捕获全部网络异常不影响新止损返回。 |
| **C-8** | ✅ 已完全落实 | [binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L22-L24)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L545-L553)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1266-L1273) | 新增 `SecurityViolation` 专用异常隔离普通 SAPI 错误（`-2015/-1021`）避免重启死循环；4H 前置看门狗与单候选开仓均已包 `try/except`。 |
| **C-9** | ⚠️ 60s 间隔已落实，成交回查引入跨单污染（见 `R3-P2-3`） | [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L335-L364) | 两次缺失确认已强制 `>= 60s`；但 `since_ms` 放宽至 `entry_date` 00:00 UTC 后，`get_recent_exit_fill` 把该区间内多笔已平历史成交混算加权均价。 |
| **L-6** | ⚠️ 代码已落实，模板未同步（见 `R3-P2-12`） | [telegram_bot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/notify/telegram_bot.py#L230-L241)<br>[init_vps.sh](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/deploy/init_vps.sh#L38-L47) | 空白名单时已拦截群聊/频道仅放行私聊正数 `chat_id`（建议 L239 补 `if not from_id or from_id != cid:`）；但 `init_vps.sh` 模板仍漏 `TELEGRAM_ALLOWED_USER_IDS`。 |
| **L-7** | ⚠️ 日常幂等已落实，首启遇异常会被绕过（见 `R3-P2-7`） | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1581-L1613)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1206-L1238) | 逐条处理前先保存 `last_tg_offset`、`/deposit` & `/withdraw` 按 `MANUAL:TG:{message_id}` 幂等去重；但首启首次轮询若网络异常仍标记已初始化并重放旧积压。 |
| **L-8** | ⚠️ 守护线程不阻塞已落实，CLI 单次退出丢消息（见 `R3-P2-6`） | [telegram_bot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/notify/telegram_bot.py#L67-L130) | 队列满（200 条）时淘汰最旧非关键消息并优先保留关键告警，交易线程永不同步阻塞；但 `daemon=True` 下 CLI `--job` 退出未 `flush()` 导致战报丢失。 |
| **L-9** | ⚠️ 上月末锚点已落实，跨月流水未对齐快照窗（见 `R3-P2-9`） | [state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L996-L1042)<br>[dashboard.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/web/dashboard.py#L57-L85) | 起点已改为上月最后一张快照；但流水仍按 `flow_date LIKE 'YYYY-MM%'` 统计，上月末快照至 `00:00Z` 间或首月首快照前的流水会错配归属月。 |
| **L-10** | ❌ 存量升级场景未落实（见 `R3-P2-12`） | [Dockerfile](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/deploy/Dockerfile#L18)<br>[cloud_vps_deployment_guide_20261206.md](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/cloud_vps_deployment_guide_20261206.md) | 仅新建初始化脚本有 `chown`；`Dockerfile` 无权限自检，升级手册与 `README.md` 未写明旧 `root` 数据 `chown -R 10001:10001`，且 `init_vps.sh` 用 `root` 跑热备有权限污染风险。 |

### 1.4 二轮全部 10 项 P3 优化项（`eb96b8c` 当时回溯状态 vs 三轮最终收口状态）

| 二轮 P3 优化项 | `eb96b8c` 当时状态 | 三轮最终收口状态 | 源码核对与说明 |
| :--- | :---: | :---: | :--- |
| 美股 `market_open` `capital_cap_usdt` 缺省值统一为 `0.0` | ✅ 已修复 | ✅ 已闭环 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1057) 已统一改为 `0.0`。 |
| 加密启动主动调用 `sync_server_time()` 对时 | ✅ 已修复 | ✅ 已闭环 | [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1262-L1265) 与 [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1808) 均已启动对时。 |
| 加密看板日志匹配 `sop_crypto_*.log` | ✅ 已修复 | ✅ 已闭环 | [dashboard.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/web/dashboard.py#L150-L154) 已同时匹配 `sop_bot_*.log` 与 `sop_crypto_*.log`。 |
| 加密 `yaml` 中 `bb_len`/`rsi_len`/`dc_len`、`recv_window`、`use_algo_conditional` 可配置化 | ❌ 当时未修 | ✅ 已在三轮闭环 (`R3-P3-3`) | [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L274-L398) 与 [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1278-L1286) 已全部读取透传。 |
| 美股现货周末/休市 `get_account_snapshot` 无报价跳过周末快照 | ⚠️ 维持现状 | 🛡️ 设计保留 | 23/5 休市期间跳过快照为 `E3` 核心防误熔断保护，防止用 `0` 报价算市值误触发 `35%` 熔断；`R3-P3-1` 已排除 `19:00–20:00 ET` 结算窗与 NYSE 假日误报。 |
| 美股现货 `_signed_request` 网络异常重试 `POST` 依赖币安对 `clientOrderId` 去重 | ⚠️ 维持现状 | ✅ 已在三轮闭环 (`R3-P3-4`) | [binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L166-L195) 已对 `POST` 写请求限制 `max_net_attempts = 1`。 |
| 加密 `_fmt` 价格统一向下取整（空单止损紧 1 tick） | ⚠️ 维持现状 | 🛡️ 设计保留 | 偏差 `< 0.0003%` 且方向偏向保守收紧空单止损，不放大亏损风险。 |
| `/api/overview` 返回全量 `bot_state`（含 `pending_*` token） | ❌ 当时未修 | ✅ 已在三轮闭环 (`R3-P3-6`) | [dashboard.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/web/dashboard.py#L45-L47) 已剥离 `pending_resume_json` / `pending_flatten_json` 且拒绝中文占位密码。 |
| Docker `HEALTHCHECK` 只查目录存在，未查调度器心跳 | ⚠️ 仅 Web 已修 | ✅ 已在三轮闭环 (`R3-P3-7`) | 双线 `--daemon` 新增 30s `/tmp/sop_daemon_heartbeat` 心跳，并在 [docker-compose.yml](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/deploy/docker-compose.yml) 与 [docker-compose.crypto.yml](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/deploy/docker-compose.crypto.yml) 启用调度器真实存活检查。 |
| `requirements.txt` 含 `pytest`；`trade_history`/`execution_fills` 无幂等键与原子事务 | ❌ 当时未修 | ✅ 原子事务/幂等键已闭环 (`R3-P3-8`) | 已新增 `apply_close_position_atomic` 单事务与局部唯一 `idempotency_key` 索引；`requirements.txt` 故意保留 `pytest==9.2.0` 以支持 VPS 生产容器内直跑冒烟回归单测。 |

---

## 二、第三轮全新独立审计发现（全项目 + 部署 BOT 策略）

### 2.1 P0 级（无条件必炸）

- **0 项**（`eb96b8c` 已解除 `P0-1` Day-1 常规路径必炸风险，但下文 `R3-P1-1` 与 `R3-P1-2` 仍属切 `semi_auto/live` 前必补的高危缺口）。

### 2.2 P1 级（高危：可触发假回撤误熔断清零 `QQQ`、多仓止损保护中断、双卖 `QQQ` 或开盘拒单）—— 共 6 项

#### `R3-P1-1`【资金账本 · 双线通用】外部流水接口异常被静默吞掉，仍更新 `peak_nav` 与判定回撤熔断
- **位置**：[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L79-L83)、[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L251-L254)、[binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L428-L524)
- **问题机制**：`get_capital_flows()` 内部（三个子接口各自 `except` 返回空）以及 `sync_capital_and_nav` 调用层（`L81` `except` 记 `WARNING` 后置 `raw_flows = []`）在遭遇网络超时或币安 `5xx/429` 时**静默吞掉异常并继续执行份额与回撤计算**。
- **实盘致命后果**：
  1. **提现当轮接口抖动**：账户 `10,000U` 提现 `4,000U` 时若流水接口超时 1 次，`raw_flows=[]`、`cur_eq=6,000U` → `NAV` 瞬间跌至 `0.6000` → **立即误触发 `35%`/`40%` 熔断永久锁存，并市价清零 `QQQ` 核心仓**。
  2. **入金当轮接口抖动或异步延迟**：账户 `10,000U` 入金 `6,000U` 时若当轮未拉到流水，`cur_nav=1.60` 会**永久写入 `peak_nav=1.60`**；15 分钟后下一轮恢复拉到入金并增加份额，真实 `NAV` 回落至 `1.00` → **`(1.60 - 1.00)/1.60 = 37.5%` 幽灵回撤反向触发熔断清零 `QQQ`**！
- **修复建议**：实盘模式下 `get_capital_flows()` 任一子接口抛错不得静默吞掉（应透传异常或显式返回降级状态 `flow_sync_degraded=True`）；一旦发生流水拉取异常，本轮**严禁上调持久化 `peak_nav`，且严禁触发 `tripped` 回撤熔断**（与 `E3/U-2` 异常中止原则对齐）。

#### `R3-P1-2`【资金账本 · `P0-1` 三处残余缺口】存量库 `nav_init_ms=0` 失效、未建账先 `/deposit` 重复份额化、Day-1 首轮吞错破防
- **位置**：[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L94-L127)、[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L352-L377)、[state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L212-L310)
- **问题机制**：
  1. **存量库升级 `nav_init_ms=0`**：`eb96b8c` 之前已运行的东京 VPS 数据库里已有 `nav_initialized="1"` 和 `nav_backfilled_v2="1"`，但缺失 `nav_init_ms` 键；升级后 `_backfill_legacy_nav_if_needed`（`L212`）与 `ensure_nav_initialized`（`L308`）均直接 `return`，导致 `nav_init_ms` 恒为 `0`，`L127` 建账纪元防线对存量库完全失效。
  2. **未建账新库先发 `/deposit`**：全新库首轮看门狗运行前（如存量 `5,000U` + 新充 `5,000U`），若用户先发送 `/deposit 5000`，`apply_manual_capital_flow`（`L354`）先用含入金的 `10,000U` 建账记 `shares=10,000`，随后 `L368` 又减 `5,000U` 算 `nav_before=0.50` → `shares=20,000, NAV=0.50`（**50% 假回撤立刻熔断**）。
  3. **Day-1 首轮吞错 + 本地时钟偏慢**：美股现货 `runner.py` 启动未调 `sync_server_time()`，且 `L127` 使用严格 `<`（`ts_f < nav_init_ms`）；若首轮 `get_capital_flows()` 超时被吞但余额已写入 `nav_initialized="1"`，第 2 轮时只要币安服务器时间比本地快 500ms，该笔建账前入金就会突破 `ts_f < nav_init_ms` 再次份额化。
- **修复建议**：① 升级迁移自动为已初始化但缺 `nav_init_ms` 的库回填最早快照时间或当前时间；② `apply_manual_capital_flow` 在未建账时直接以 `eq_before` 建账（或直接按 `shares = eq_after, NAV = 1.0` 初始化）；③ `runner.py` 启动同步对时，首轮流水拉取失败时禁止置 `nav_initialized="1"`，并将 `L127` 放宽为 `ts_f <= nav_init_ms + 5000`。

#### `R3-P1-3`【美股现货适配器】快照净值漏计 `FDUSD`/`BUSD` 及钱包 `freeze` 冻结余额，与流水口径错配
- **位置**：[binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L339-L393)
- **问题机制**：`get_capital_flows()`（`L393`）把 `{"USDT", "USDC", "USD", "BUSD", "FDUSD"}` 全部计为入金并增加基金份额 `shares`；但 `get_account_snapshot()`（`L342, L368`）仅统计 `("USDC", "USDT", "USD")` 的 `free + locked`，漏计 `FDUSD`/`BUSD` 以及临时风控冻结字段 `freeze`。
- **实盘致命后果**：一旦向子账号转入 `FDUSD` 或发生资金临时 `freeze`，份额上升而快照总净值未计入该笔资产，瞬间造成 `NAV` 暴跌并误触 `35%` 回撤熔断清零 `QQQ`。
- **修复建议**：统一提取共享常量 `USD_CASH_ASSETS = ("USDC", "USDT", "USD", "FDUSD", "BUSD")`，并在快照 `tot_v` 中计入 `float(r.get("freeze", 0.0) or 0.0)`（不计入 `available_balance`）。

#### `R3-P1-4`【美股 15s 止损守护与现货卖出防重】守护循环平仓未隔离异常 + 卖出侧漏做钱包差额核对
- **位置**：[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L526-L569)、[binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L821-L930)
- **问题机制**：
  1. `run_client_sl_guard` 循环内调用 `close_position_protective`（`L530` 与 `L555`）未包裹 `try/except`，只要第一只触发止损的标的因网络超时或 API 报错抛异常，整轮 15 秒守护立刻中断——**同一轮其余持仓全部失去止损检查**，且跳过了 `L570–583` 的报价失败计数与告警。
  2. `BinanceEquitySpotAdapter.close_position_protective`（`L821–930`）未沿用买入侧（`U-5`）的资金钱包 `EQ_*` 股数差额核对；若夜盘第一档限价 SELL 已实际成交但 `/order/detail` 与 `/order/history` 异步索引延迟超过 `12s` 仍返回 `486218`，`filled_total` 仍为 `0` → 第二档继续按全量 `pos_qty` 重复发卖单：在多只持仓或分批减仓 `QQQ` 时会**双倍超卖 `QQQ` 底仓**，全平场景则会因余额不足抛出未捕获异常。
- **修复建议**：在 `run_client_sl_guard` 逐只平仓外层加 `try/except` 隔离并推送告警；在 `close_position_protective` 下单前记录 `_get_funding_symbol_qty(symbol)`，第二档前及零成交返回时核对钱包减少量防重复卖出。

#### `R3-P1-5`【美股核卫冷启动】全新库 `last_macro_json` 为空时默认回退 `regime = 2` 满仓扫入 `100% QQQ`
- **位置**：[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L172-L186)、[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1173-L1174)
- **问题机制**：`_get_core_shield_frac()` 在 `last_macro_json` 为空时默认初始化 `regime = 2`（强牛 `100%` 系数）。若全新数据库在首次 `post_close` 运行前先启动并迎来 `09:32 ET` `run_market_open`，第 5 步 `_rebalance_core_sweep(..., allow_buy=True)` 会**无视当前大盘是否处于深熊（目标 `0%`）或顶部早警（目标 `50%`），直接满仓买入 `100% QQQ`**。
- **修复建议**：`last_macro_json` 为空时默认不放行核卫加仓（返回 `SKIP_MACRO_UNINITIALIZED`），或在冷启动 `market_open` 前同步拉取一次 `QQQ/VIX` 计算宏观状态。

#### `R3-P1-6`【美股开盘卫星腾挪 `QQQ`】3 条资金缺口路径导致卫星买单被资金钱包 USDC 不足拒绝
- **位置**：[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L206-L207)、[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1084-L1106)
- **问题机制**：虽然 3B-2 已实证 `equity_spot` 卖出 `QQQ` T+0 秒结算回 Funding `USDC`，但开盘卫星腾挪存在 3 处数值缺口：
  1. 当缺口 `deficit` 落在 `0.01 ~ 4.99 USDC`（`< core_spec.min_notional = 5.00 USDC`）时，`_sell_core_position`（`L206–207`）直接返回 `None`（0 股卖出），随后 `L1106` 照常提交全额卫星买单，因差几美元被拒；
  2. `need_cash = plan.target_notional * 1.002`（+20 bps）小于第二档重挂限价 `entry_retry_slippage_pct=0.0025` + `0.05%` 费率（`1.0030`）及小额单最低 `0.17 USDC` 手续费；
  3. 在 `1.0x` 满仓边界同时开第 2 只卫星仓时，卖完剩余全部 `QQQ` 后因双边滑点与 `0.10%` 交易费磨损，实际 `available_balance` 可能略低于 `plan.target_notional`，但 `L1106` 未像 27 年回测（`maxAfford = cash / (1 + FeeSide)`）那样按最新 `available_balance` 二次截断 `plan.qty`，导致 `QQQ` 已卖出但卫星单直接被拒。
- **修复建议**：当 `0 < deficit` 且剩余 `QQQ` 可卖市值达到 `min_notional` 时，强制 `sell_usd = max(deficit * 1.005, core_spec.min_notional * 1.02)`；腾挪后实时重查 `available_balance` 并对 `plan.qty` 执行 `maxAfford` 向下截断与 `min_risk_ratio` 校验。

---

### 2.3 P2 级（策略 1:1 一致性、对账准确性、消息可靠性与运维安全）—— 共 12 项

| 编号 | 所属模块 | 源码位置 | 问题描述与实盘影响 | 修复建议 |
| :---: | :--- | :--- | :--- | :--- |
| **`R3-P2-1`** | 美股策略 1:1 一致性 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L764-L766)<br>[strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L240-L246) | **美股 3 日信号冷却 `cooldown_bars=3` 在 `runner.py` 完全未接线**：`evaluate_post_close` 的 `last_signal_dates` 参数从未传入、也未持久化。任何因满槽截断、半自动拒绝、开盘跳空 `sd<0.5ATR` 跳过或当日止损未持仓的信号，次日可违背冷却规则连续重发。 | 参照加密 `C-6`，在 `bot_state` 持久化 `us_last_sig_dates_json`，在槽位截断前为全部原始信号记录 `sig_date` 并传入 `evaluate_post_close`。 |
| **`R3-P2-2`** | 美股行情与调度 | [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L166-L174)<br>[market_data.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/data/market_data.py#L245-L281)<br>[market_data.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/data/market_data.py#L379-L407)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1853) | **4 项行情健壮性缺口**：① 单标循环未校验 `b.date_str == sig_date`（`QQQ` 已收盘而个股滞后时用昨柱当今日信号）；② `fetch_twelvedata_daily` 缺少 Yahoo 版的盘中未收盘柱剔除；③ VIX 全源滞后时无最大滞后天数上限，且单源数值异常 `DataIntegrityError` 未触发下一备源回退；④ `16:05 ET` 若 `QQQ` 日线尚未发布，直接跳过当天无后续 `16:25 ET` 补跑机制。 | 校验 `b.date_str == sig_date`；为 TwelveData 补齐未收盘柱剔除；VIX `DataIntegrityError` 纳入备源循环并限制最大滞后 `<=3` 交易日；新增 `16:25 ET` 仅当 `last_post_close_date < today` 时补跑任务。 |
| **`R3-P2-3`** | 加密平仓对账 | [binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L191-L227)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L356-L364) | **`get_recent_exit_fill` 跨单均价污染**：`C-9` 将 `since_ms` 放宽至入场日 `00:00 UTC` 后，若同币在 7 天内开平过两笔（先止损一笔、再重开并止盈一笔），`userTrades` 会把前一次与本次的全部平仓成交混在一起算加权均价，扭曲 `trade_history` 盈亏与滑点统计。 | 持仓记录保存精确毫秒开仓时间戳 `entry_ts_ms`，并优先按最近 `orderId` 或倒序匹配直到累计平仓量 `>= pos.qty` 即止。 |
| **`R3-P2-4`** | 加密 `/flatten` 与半自动清理 | [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1176-L1189)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L908-L917)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1036-L1074) | ① 加密 `/flatten` 提示分支仅查本地 `db.get_open_positions()`，漏了交易所孤儿仓（美股线已合并 `ex_pos`）；② 加密 `semi_auto` 超过 30 分钟未点的信号若用户从不点击，状态永久留为 `PENDING_APPROVAL`（待审批列表永久挂着过期单）；③ `L1044/L1067` `json.loads` 缺异常捕获。 | 加密 `/flatten` 合并 `get_exchange_positions()`；看门狗顺带清理超时 `PENDING_APPROVAL` 为 `EXPIRED`；`json.loads` 加 `try/except`。 |
| **`R3-P2-5`** | 加密 `C-2` 双盲告警 | [binance_futures.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L723-L775) | `open_position_with_protection` 未在下单前记录 `pre_pos`，且当“下单超时 + 查单 `UNKNOWN` + `positionRisk` 查询也失败”时仅记日志后返回未成交，无即时 Telegram 高危告警提醒人工核查可能已成交的裸仓。 | 下单前读取 `pre_pos` 计算真实净增量；查单与 `positionRisk` 双盲时在 `ExecutionResult` 返回特殊动作并立即发 Telegram 告警。 |
| **`R3-P2-6`** | Telegram 异步队列 | [telegram_bot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/notify/telegram_bot.py#L67-L85)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1776)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1276) | **单次 CLI `--job` 退出直接丢弃 Telegram 消息**：`async_queue=True` 启动 `daemon=True` 后台线程，执行 `--job monthly_report` / `watchdog` / `post_close` / `scan_4h` 后主进程立即退出强杀线程（且 `flush()` 仅查 `empty()` 未调 `join()`）。 | `flush()` 改为带超时的队列排空等待（`self._send_q.join()` 或等待工作线程空闲），非 `--daemon` 模式关闭 `async_queue` 或注册 `atexit(notifier.flush)`。 |
| **`R3-P2-7`** | Telegram 首启防重放 | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1581-L1596)<br>[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1206-L1221) | **全新库首启跳过积压存在两处绕过**：① 首次 `poll_updates()` 若网络超时返回 `[]`，仍置 `tg_offset_initialized="1"`，5 秒后第 2 次轮询将执行全部 24h 历史指令；② `getUpdates` 单批上限 100 条，积压超 100 条时第 101 条起仍会被执行。 | 区分“网络请求异常”与“成功返回空列表”，异常绝不置 `tg_offset_initialized="1"`；首启循环排空全部历史积压或传 `offset=-1`。 |
| **`R3-P2-8`** | 提现退回长延迟 | [binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L496-L521)<br>[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L78) | **在途提现超 48h 被拒漏抓 + 缺 `completeTime` 回退偏差**：币安 `withdraw/history?startTime=` 按 `applyTime` 过滤，若提现审核超 48 小时后失败，48h 窗口拉不到 `WD_REV`；且用户取消（`status=1`）常无 `completeTime`，`L497` 回退 `applyTime` 可能误判 `< nav_init_ms` 归入基线。 | 当本地存在在途提现或定期回看 30 天提现历史时扩大查询窗口；`w_status in (1,3,5)` 缺 `completeTime` 时回退 `now_ms` 而非 `applyTime`。 |
| **`R3-P2-9`** | 月报跨月边界流水 | [state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L993-L1003)<br>[dashboard.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/web/dashboard.py#L56-L95) | **跨月快照与流水时间窗未对齐**：上月最后快照（如 `30日 23:50Z`）至 `00:00Z` 之间的入金，或首月无上月快照时早于首张快照 `eq_rows[0]` 的非基线入金，会引发月报净盈亏跨月正负虚增。 | 存在快照时，将当月流水严格按快照时间戳区间 `ts > anchor_row['ts'] AND ts <= end_row['ts']` 截取统计。 |
| **`R3-P2-10`** | 账本去重与重置边界 | [state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L479-L493)<br>[state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L555-L584)<br>[capital_ledger.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/capital_ledger.py#L251) | ① `find_similar_official_flow` 未排除 `BASELINE_PRE_INIT` 与已绑定官方流水，可能误拦正常 `/deposit`；② `paper` 虚拟仓也会阻拦 `--reset-ledger` 且漏删 `crypto_last_sig_ms_json`；③ 全额提现至 `0U` 时 `cur_nav` 回退 `1.0` 会对空仓历史盈利账户触发假回撤熔断。 | `find_similar_official_flow` 排除基线与已配对记录；`paper` 组允许重置清空虚拟仓并补删全量运行键；`cur_eq <= 0` 且全空仓时不触发回撤熔断。 |
| **`R3-P2-11`** | 看板降级与连接泄漏 | [dashboard.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/web/dashboard.py#L363-L380)<br>[state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L48-L54)<br>[runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L1220) | ① Bot 重启关闭保活连接删除 `-shm` 期间，`:ro` 看板访问 `/` 裸抛 500；② `StateDB._connect()` 返回原生连接在 `with` 退出时仅提交不关闭（`conn.close()`）；③ `_record_equity_snapshot` 双调 `get_account_snapshot()` 造成双倍限频与微秒级数据撕裂。 | 看板捕获 `OperationalError` 渲染维护提示页；`StateDB._connect()` 改用 `@contextmanager` 并在 `finally` 关闭连接；`record_equity_snapshot` 直接复用 `nav_st.real_equity`。 |
| **`R3-P2-12`** | 部署脚本、手册与回测脚本同步 | [init_vps.sh](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/deploy/init_vps.sh#L38-L72)<br>[cloud_vps_deployment_guide_20261206.md](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/cloud_vps_deployment_guide_20261206.md)<br>[run_us_v4_27y_and_breaker_cert.ps1](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/backtest/run_us_v4_27y_and_breaker_cert.ps1#L545-L764) | ① `init_vps.sh` 漏 `TELEGRAM_ALLOWED_USER_IDS` 与 `.env.crypto*` 模板，且 `root` 定时热备可能污染 UID `10001` 权限；② 部署手册仍写公网开 `8080`、永续 5x、`inspect_binance` 且缺 `L-10` `chown` 步骤；③ 规则与 `GEMINI.md` 仍停留在 `67/67` 与旧 `P0-1` 禁令；④ 27 年 C# 脚本与 Pine/Bot 主公式存在 3 处细微条件漂移（`qE50>qE200`、引擎 A `Ema100/阳线`、仅影响 `EnableB=true` 对照组的引擎 B 条件）。 | 补齐 `init_vps.sh` 模板与非 root 热备、按 `equity_spot` + `SOP_Crypto_v7` + SSH 隧道更新部署手册并补充 `chown 10001`、同步规则/文档至 `84/84`，并对齐 27 年脚本 3 处条件。 |

---

### 2.4 P3 级（工程健壮性与配置/工具洁净度）—— 共 8 项

| 编号 | 位置 | 优化建议说明 |
| :---: | :--- | :--- |
| **`R3-P3-1`** | [calendar_us.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/data/calendar_us.py#L145-L156) | `is_us_equity_23x5_open()` 未剔除每日 `19:00–20:00 ET` 1 小时盘间结算停盘窗及 NYSE 工作日法定假日，期间持有美股卫星仓会导致 15 秒守护连续 20 次无报价误发 `🚨` 告警。 |
| **`R3-P3-2`** | [verify_futures_testnet.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/verify_futures_testnet.py#L167-L302) | 仍调用旧 `upsert_position`、传入过时的 `runtime`/`risk`/`capital_ledger` 配置键，且 `finally` 调用 `_emergency_market_flatten` 未解包 `(ok, msg)` 元组。 |
| **`R3-P3-3`** | [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L1257)<br>[strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L302-L307) | `crypto_settings.yaml` 中 `bb_len`/`rsi_len`/`dc_len`、`recv_window` 与 `use_algo_conditional` 未透传至适配器/策略实例。 |
| **`R3-P3-4`** | [binance_equity_spot.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L166-L190) | 美股现货 `_signed_request` 对写请求 `POST` 仍最多重试 3 次，建议参考永续适配器将写请求限制为 `max_attempts=1` + 查单确认。 |
| **`R3-P3-5`** | [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py#L119-L120) | 若热切 `venue: "futures"` 且忘关 `core_sweep.enabled: true`，`core_symbol="QQQUSDT"` 仍会屏蔽 `QQQUSDT` 的卫星信号。 |
| **`R3-P3-6`** | [dashboard.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/web/dashboard.py#L45-L364) | `/api/overview` 返回全量 `bot_state`（含 `pending_resume_json`/`pending_flatten_json`）及 `dashboard.py:320` 未拦截 `init_vps.sh` 中文占位密码 `"请改为至少12位强密码"`。 |
| **`R3-P3-7`** | [Dockerfile](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/deploy/Dockerfile#L20-L21) | `sop-us-v4-bot` 与 `sop-crypto-v7-bot` 容器 `HEALTHCHECK` 仅判断目录存在，建议改为校验心跳文件或 SQLite 心跳时间。 |
| **`R3-P3-8`** | [requirements.txt](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/requirements.txt#L1-L8)<br>[state_db.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/storage/state_db.py#L100-L161) | 生产镜像仍含 `pytest==9.2.0` 且未锁定传递依赖；`trade_history`/`execution_fills` 缺少唯一幂等键且平仓分 3 次独立事务提交。 |

---

## 三、双线部署策略（Pine vs 回测引擎 vs 现网 BOT）1:1 一致性专项核验

### 3.1 美股线 `SOP_US_v4 B 1.5%`（[SOP_US_v4_币安24H全自动版.pine](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/pine/SOP_US_v4_币安24H全自动版.pine) vs 回测 vs [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py) / [runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/runner.py)）

| 策略维度 | Pine 与基准回测口径 | 现网 BOT 源码实现 | 一致性结论 |
| :--- | :--- | :--- | :---: |
| **大盘四态宏观** | `QQQ` `EMA50/EMA200` + `VIX >= 28` 三态映射（`2 / 1 / -1`） | [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L93-L125) 完全一致 | ✅ 1:1 对齐（`R3-P1-5` 为冷启动未设值特例） |
| **动态波动率护城河** | Wilder `ATR14 / Close >= 2.5%` | [indicators.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/indicators.py#L42-L63) 与 [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L236-L238) 完全一致 | ✅ 1:1 对齐 |
| **RS63 与早警门槛** | 跑赢 `SPY`（`RS >= 0`）；`regime == 1` 早警要求 `RS >= +15%` | [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L250-L260) 完全一致 | ✅ 1:1 对齐 |
| **引擎 A（DC40 突破）** | 正股、`regime >= 1`、放量 `>= 1.2×SMA20`、`Close > HH40[1]`、`Close > EMA100`、阳线、`SL=2×ATR`、`3.5×ATR` 追踪 | [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L194-L300) 完全一致 | ✅ 1:1 对齐 |
| **引擎 B（基金回踩）** | `b15_core_mode=true` 时关闭 | [settings.example.yaml](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/config/settings.example.yaml#L37-L54) `enable_b: false, cap_b: 0` | ✅ 1:1 对齐 |
| **引擎 C（RSI2<=3）** | 非 `QQQ` 全池、`regime == 2`、`Close > EMA200`、`RSI2 <= 3`、`SL=3×ATR`、站上 `SMA5` 或满 `10` 交易日标平 | [strategy_us_v3b.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L209-L217) 与 `U-8` 严格对齐 | ✅ 1:1 对齐 |
| **`QQQUSDT` 核卫防冲突** | 屏蔽 `QQQ` 卫星单，`QQQ` 仅作 `100%/50%/0%` 核卫底仓 | `universe_34.yaml` 虽含 `QQQUSDT`，但由 `runner.py:119` + `strategy_us_v3b.py:223` + `portfolio.py:39` **三重物理屏蔽** | ✅ 1:1 安全隔离 |
| **开盘跳空护栏** | `0.5 * ATR14 <= (open - SL) <= 5.0 * ATR14` | [portfolio.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/portfolio.py#L99-L120) 完全一致 | ✅ 1:1 对齐 |
| **3 日信号冷却** | 每次出信号后冷却 `3` 个交易日 | `strategy_us_v3b.py:241` 已实现但 **`runner.py:764` 未传入也未持久化** | ❌ 存在漏接线（`R3-P2-1`） |
| **算仓与核卫腾挪** | `1.5%` 风险 / 单仓 `50%` / `1.0x` 零杠杆 / 卫星优先腾挪 `QQQ` | `compute_order_plan` 一致；但腾挪 `QQQ` 缺 `minNotional` 兜底与卖后现金重截断 | ⚠️ 边界差异（`R3-P1-6`） |

**`U-8` / `U-9` 逐日算术证明（确认 `U-8` 严格第 10 个交易日收盘标平、非第 9 天亦非第 11 天）**：

| 时间节点（美东） | 回测柱序号 | Pine / C# 回测判据 | BOT 评估前 `hold_days` | `evaluate_post_close` 判定 | `increment_hold_days` 后入库 |
| :--- | :---: | :--- | :---: | :--- | :---: |
| `Day 0 · 16:05` | `pos_eb - 1` | 产生信号，`pend_entry = true` | — | 保存 `exec_date = Day 1` 候选 | — |
| `Day 1 · 09:32` | `pos_eb` 开盘 | 成交开仓，`pos_eb = i` | 建仓 `entry_date = Day 1, hold_days = 0` | — | `0` |
| `Day 1 · 16:05` | `pos_eb` 收盘 | `i > pos_eb` 为假 → 跳过 A 移损与 C 平仓 | `0` | `entry_date == sig_date` → **跳过 A 移损（`U-9`）与 C 评估** | `entry_date == sig_date` 跳过 → 仍为 `0` |
| `Day 2 · 16:05` | `pos_eb + 1` | `i - pos_eb = 1 < 10` | `0` | `0 + 1 = 1 < 10`（若站上 SMA5 则平，否则续持） | `0 → 1` |
| `Day 10 · 16:05` | `pos_eb + 9` | `i - pos_eb = 9 < 10`（不触发时间止损） | `8` | `8 + 1 = 9 < 10`（不触发） | `8 → 9` |
| `Day 11 · 16:05` | `pos_eb + 10` | `i - pos_eb = 10 >= 10`（触发标平） | `9` | `9 + 1 = 10 >= 10`（**触发 `ExitPlan`**） | `9 → 10` |
| `Day 12 · 09:32` | `pos_eb + 11` 开盘 | `pend_exit` 开盘市价平仓 | `10` | `run_market_open` 优先平仓 | `CLOSED` |

### 3.2 加密线 `SOP_Crypto_v7 @ 1.43%`（[SOP_Crypto_v7_币安4H双引擎版.pine](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/pine/SOP_Crypto_v7_币安4H双引擎版.pine) vs 回测 vs [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py) / [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py)）

| 策略维度 | Pine 与 C# 认证引擎口径 | 现网 BOT 源码实现 | 一致性结论 |
| :--- | :--- | :--- | :---: |
| **死锁 6 核心主流永续** | `BTC/ETH/SOL/BNB/LINK/SUI` 全局 3 槽、同币单仓 | [crypto_universe_6.yaml](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/config/crypto_universe_6.yaml) + `max_slots=3` | ✅ 1:1 对齐 |
| **4H 收盘与严格因果日线** | `limit=1500` 已收盘 4H K 线 + `utc_key < bar.utc_key` 聚合日线 | [crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L195-L216)、[strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L235-L326) | ✅ 1:1 对齐 |
| **日线宏观与 ADX/RS63** | `EMA10/34`、`Wilder ADX14 >= 25`、方向性 `±RS63 vs BTC` | [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L171-L293) 与 Pine `ta.dmi` 一致 | ✅ 1:1 对齐 |
| **引擎 1（V6 + ADX25）** | `BB(20, 1.8σ)` 总体标准差、展开 `>= 1.6×ATR`、实体 `<= 2.2×ATR`、`RSI7(30/70)` 回勾、`4H EMA200` 顺势、`SL=2×ATR`、`TP=1.15R` | [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L136-L157)、[strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L444-L471) | ✅ 1:1 对齐 |
| **引擎 2（DC40 放量突破）** | `Vol >= 1.2×SMA20`、日线顺势 + `4H EMA200` 顺势、突破前 40 根高/低点、`3.5×ATR` 双向追踪移损 | [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L395-L426)、[strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L474-L488) | ✅ 1:1 对齐 |
| **UTC 周末护栏与 4 根冷却** | 当前柱或次根 4H 落入 UTC 周六/周日禁开新仓；全原始信号进 4 根冷却 | [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L367-L370)、[crypto_runner.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/crypto_runner.py#L779-L783) | ✅ 1:1 对齐 |
| **算仓、熔断与多空模拟盘** | `1.43%` 风险 / 单仓 `71.4%` / 总杠杆 `3.0x` / `40%` 锁存熔断；`PaperBroker` 支持双向做空与部分成交 | [strategy_crypto_v7.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/core/strategy_crypto_v7.py#L514-L579)、[paper_broker.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/exchange/paper_broker.py#L65-L190) | ✅ 1:1 对齐 |

---

## 四、已验证坚固可靠的模块清单 & 建议收口修复优先级

### 4.1 已通过三轮审计验证坚固可靠的模块
- **币安 2026 Algo Order API 闭环**（`/fapi/v1/algoOrder` + `openAlgoOrders` + `algoOpenOrders`）：多空双向止损/止盈、先挂新后撤旧及 `clientAlgoId` 重试去重逻辑完全成立；
- **加密先平仓后撤单（`C-1`）与全入口 `RLock` + 单调防复活状态机（`U-6` / `C-5`）**：彻底消除了先撤保护再平仓裸奔与并发复活已平仓位风险；
- **美股暂停与降风险解耦 + `breaker_core_done` 持续收敛（`U-3` / `U-4`）**：人工暂停或熔断锁存期间宏观深熊/降档减仓照常执行，休市熔断后开盘自动重试清零 `QQQ`；
- **双线策略核心数学指标与 `QQQ` 三重防卫星冲突隔离**；
- **`.dockerignore`、`127.0.0.1` 回环绑定只读看板、非 root `10001:10001` 容器与双线物理隔离**。

### 4.2 建议收口修复优先级（实盘上线前最后冲刺）
1. **第一步（上线前必做 · 封堵 6 项 P1）**：修复 `R3-P1-1`（流水接口异常禁更 `peak_nav` 与禁触发熔断）、`R3-P1-2`（存量库 `nav_init_ms` 自动回填、未建账 `/deposit` 修复、美股启动对时）、`R3-P1-3`（统一 `USD_CASH_ASSETS` 与 `freeze` 余额）、`R3-P1-4`（15s 守护平仓 `try/except` 隔离 + 美股卖出侧钱包股数差额核对）、`R3-P1-5`（未初始化宏观禁买 `QQQ`）与 `R3-P1-6`（卫星腾挪 `minNotional` 下限、缓冲及卖后 `maxAfford` 重截断）。
2. **第二步（高价值 P2 · 策略与对账闭环）**：修复 `R3-P2-1`（美股 3 日冷却接线持久化）、`R3-P2-2`（单标日期对齐 + TwelveData 剔未收盘柱 + `16:25 ET` 补跑）、`R3-P2-3`（加密 `userTrades` 精确切分）、`R3-P2-4`（加密 `/flatten` 合并孤儿仓与半自动过期清理）、`R3-P2-6` + `R3-P2-7`（CLI 退出刷空 Telegram 队列 + 首启积压防绕过）。
3. **第三步（运维、看板与文档同步）**：修复 `R3-P2-8`..`R3-P2-12`（提现退回宽窗口、月报按快照时间戳对齐流水、看板 `OperationalError` 降级页与 `StateDB._connect` 显式 `close()`、更新 `init_vps.sh` / 部署手册 / `GEMINI.md` / `.agents/rules/sop-trading-context.md`）并补充回归单测后，即可安全将东京 VPS 推进至 `semi_auto` / `live`。


---

## 五、三轮审计整改落地与全量回归验证记录（2026-12-09 闭环）

> [!NOTE]
> **整改与门禁结论**：三轮审计发现的全部 **6 项 P1**（`R3-P1-1`..`R3-P1-6`）、**12 项 P2**（`R3-P2-1`..`R3-P2-12`）与 **8 项 P3**（`R3-P3-1`..`R3-P3-8`）已全部完成代码落地、运维/文档同步与回归闭环，并新增专属回归测试集 [test_audit_round3_remediation.py](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/tests/test_audit_round3_remediation.py)。全量单元测试 **`91 / 91` 通过（0 失败 / 0 跳过）**，可按灰度流程将东京 VPS 从 `paper` 推进至 `semi_auto` / `live`。

### 5.1 整改落地明细表

| 编号 | 严重度 | 落地状态 | 核心修复摘要与回归验证位置 |
| :--- | :---: | :---: | :--- |
| **`R3-P1-1`** | P1 | ✅ 已闭环 | `BinanceEquitySpotAdapter` 增加 `last_flow_fetch_had_error`；`sync_capital_and_nav` 遇流水异常或部分报错时标记 `flow_sync_degraded=True`，禁更 `peak_nav`、禁触发回撤熔断、不推进 `nav_last_sync_ms`，且首次建账降级时不锁死 `nav_initialized`。 |
| **`R3-P1-2`** | P1 | ✅ 已闭环 | `StateDB._ensure_legacy_nav_init_ms()` 为存量升级库自动回填 `nav_init_ms`；`apply_manual_capital_flow` 在未建账 `live` 库执行 `/deposit` 时避免双倍份额化；`capital_ledger` 统一使用 `ts_f <= nav_init_ms`；美股 `build_engine` 启动同步调用 `sync_server_time()`。 |
| **`R3-P1-3`** | P1 | ✅ 已闭环 | `BinanceEquitySpotAdapter` 抽离统一 `USD_CASH_ASSETS` 常量，并将 `freeze` 余额计入总净值 `total_margin_balance`（`available_balance` 仍严格仅计资金钱包可用 `free` 现金）。 |
| **`R3-P1-4`** | P1 | ✅ 已闭环 | `run_client_sl_guard` 逐只平仓外包 `try/except` 防止单只报错中断其余持仓止损；`close_position_protective` 查单滞后返回 0 成交时按资金钱包股数减幅补记成交，防止延长时段第二档重复卖空；`replace_stop_loss_atomic` 透传 `is_partial`/`requested_qty`。 |
| **`R3-P1-5`** | P1 | ✅ 已闭环 | `last_macro_json` 为空时 `_rebalance_core_sweep` 返回 `SKIP_MACRO_UNINITIALIZED`，彻底阻断冷启动默认 `regime=2` 满仓买入 `QQQ`。 |
| **`R3-P1-6`** | P1 | ✅ 已闭环 | 卫星开仓资金缓冲覆盖重试滑点与手续费；小额资金缺口按 `max(deficit*1.003, min_notional*1.02)` 卖出 `QQQ` 防止跳过；卖后余额仍略不足时按 `maxAfford` 重截断 `plan.qty` 放行。 |
| **`R3-P2-1`..`5`** | P2 | ✅ 已闭环 | 美股 `us_last_sig_dates_json` 3 日冷却接线并记录被截断原始信号；单标滞后跳过、TwelveData 剔除未收盘柱、`16:25 ET` 补跑、VIX 异常回退备源与 5 日最大滞后拦截；加密 `userTrades` 隔离最新平仓 `orderId` 并过滤非稳定币手续费；`/flatten` 合并未入库孤儿仓、半自动审批超时清理与 `OPEN_UNKNOWN_BLIND` 双盲告警。 |
| **`R3-P2-6`..`12`** | P2 | ✅ 已闭环 | `TelegramNotifier.flush()` 等待 `unfinished_tasks == 0` 且 CLI 退出/`atexit` 刷空队列；首启 `poll_updates` 失败不设 `tg_offset_initialized` 且循环排空 `>=100` 积压；提现退回 30 天回看与 `completeTime`；月报与看板跨月快照/流水窗口对齐；`StateDB._connect` 自动 `close()`、看板 `503` 降级页与 `is_us_equity_23x5_open` 排除 `19:00–20:00 ET` 及休市日。 |
| **`R3-P3-1`..`6`** | P3 | ✅ 已闭环 | `calendar_us` 排除 `19:00–20:00 ET` 结算与休市日；`verify_futures_testnet.py` 键名/元组对齐与 `open_new_position`；`bb_len/rsi_len/dc_len`、`recv_window`、`use_algo_conditional` 透传；美股现货 `POST` 限 `1` 次尝试；`futures` 模式屏蔽 `core_symbol` 隔离；`/api/overview` 剥离 `pending_*` 令牌并拒绝默认占位密码。 |
| **`R3-P3-7`..`8`** | P3 | ✅ 已闭环 | 双线 `--daemon` 新增 30s `/tmp/sop_daemon_heartbeat` 心跳及 Compose `healthcheck`；`StateDB.apply_close_position_atomic` 将关仓/减仓 + `trade_history` + `execution_fills` 合并为单事务并引入局部唯一 `idempotency_key`（`requirements.txt` 有意保留 `pytest` 用于容器内直跑冒烟）。 |

### 5.2 全量回归命令与结果

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests -v
```

- **实测结果**：`91 passed`（含原 `84` 项全量回归与新增 `7` 项三轮审计专项测试，覆盖策略 1:1 历史对账、实盘风控边界、Telegram/Web 基本鉴权与 `127.0.0.1` 只读看板端到端测试）。


### 5.3 东京 VPS 线上升级与四容器验收记录（2026-12-09 23:22）

| 线上验收项 | 实测结果 | 状态 |
| :--- | :--- | :---: |
| **双线 SQLite 热备** | `pre_r3`（`sop_bot_pre_r3_20261209_224129.db` `100K` / `sop_crypto_pre_r3_20261209_224129.db` `80K`）与 `pre_p3` 双批次在线热备均已落盘 | ✅ 已落盘 |
| **远端版本对齐** | `5803348 → 679d887 → a21e45f`（含二轮批次 1–3 及三轮 `6 P1 + 12 P2 + 8 P3` 全量收口，非 root `10001:10001` 权限已恢复） | ✅ 已对齐 |
| **美股线双容器** | `sop-us-v4-bot` `Up (healthy)`（`mode=paper`，已启用 `15s` 美股现货止损守护，`/tmp/sop_daemon_heartbeat=1796829595` 通过首个 30s Docker `HEALTHCHECK`）<br>`sop-us-v4-web` `Up (healthy)`（仅绑 `127.0.0.1:8080`，`/health` 返回 `{"ok":true,"readonly":true,"db":"ok"}`） | ✅ 正常 |
| **加密线双容器** | `sop-crypto-v7-bot` `Up (healthy)`（`mode=paper`，`risk=1.43%` / `breaker=40%`，`/tmp/sop_daemon_heartbeat=1796829607` 通过首个 30s Docker `HEALTHCHECK`）<br>`sop-crypto-v7-web` `Up (healthy)`（仅绑 `127.0.0.1:8081`，`/health` 返回 `{"ok":true,"readonly":true,"db":"ok"}`） | ✅ 正常 |
| **生产容器内回归单测** | `pytest -o cache_dir=/tmp/pytest_cache bot/tests/test_audit_round3_remediation.py -v` → **`7 / 7 passed`（`13.47s`）** | ✅ 通过 |
