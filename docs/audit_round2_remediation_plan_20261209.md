# 2026-12-09 二轮审计逐项核对、实质根因复盘与 3 批次系统性整改方案

- 对应原始审计报告：[audit_round2_us_v4_crypto_v7_20261209.md](audit_round2_us_v4_crypto_v7_20261209.md)
- 核对基线：`git HEAD = 5803348`（全套单测 `67/67` 通过）
- 核对结论：**P0-1 与全部 17 项 P1 经逐行回源码复核 100% 实锤成立**（`L-2` 与 `L-5` 附有实盘边界备注）。

> [!NOTE]
> **最新状态（2026-12-09 闭环）**：批次 1–3 已于 `eb96b8c` 全面落地，三轮审计（[audit_round3_us_v4_crypto_v7_20261209.md](audit_round3_us_v4_crypto_v7_20261209.md)）发现的 6 项 P1 与 12 项 P2 亦已全部整改完毕并通过全套单元测试；**原 `P0-1` 上线红线已解除**，东京 VPS 拉取最新代码并重编容器后可按灰度流程推进至 `semi_auto` / `live`。

---

## 一、逐项源码核对确认表

### 1.1 P0 与全部 17 项 P1（18/18 实锤确认）

| 级别与编号 | 核对状态 | 源码位置 | 源码复核确认要点 |
| :---: | :---: | :--- | :--- |
| **P0-1** | ✅ 完全实锤（极高危） | `bot/core/capital_ledger.py` L66–120<br>`bot/storage/state_db.py` L273–303 | 全新账户入金 `10,000U` 后 48h 内首次 `live` 启动，建账按当前净值记 `shares=10,000`；同一次调用又按 `now-48h` 拉回同一笔入金 → `eq_before=0 → nav_before=1.0 → shares=20,000 → cur_nav=0.50`（假回撤 `50%`），必然立刻锁存熔断并市价清零 `QQQ`。 |
| **U-1** | ✅ 完全实锤 | `bot/runner.py` L696–702 | 收盘追踪移损返回 `TRAIL_BREACHED_CLOSE` 若零成交，直接走 `else: mark_position_closed`，本地删仓变裸仓。 |
| **U-2** | ✅ 完全实锤 | `bot/exchange/binance_equity_spot.py` L221–243 | `_fetch_wallet_rows` 仅在两钱包全失败（`ok_count==0`）时抛错；但 3B-2 已实证现金与 `EQ_*` 100% 在资金钱包（Funding），资金钱包单点报错而现货钱包返回 `[]` 时会误判净值暴跌触发熔断或删仓。 |
| **U-3** | ✅ 完全实锤 | `bot/runner.py` L822–849 | 深熊清零 `QQQ` 写了 `not is_paused()`，且暂停时第 3 步提前返回，导致人工暂停或熔断期间深熊清零与 `50%` 降档减仓均停摆。 |
| **U-4** | ✅ 完全实锤 | `bot/runner.py` L633–641, L839–840 | 熔断联动清 `QQQ` 仅首次锁存执行一次且无完成标记；若触发在周末/休市抛异常，此后开盘也不再补执行。 |
| **U-5** | ✅ 完全实锤 | `bot/exchange/binance_equity_spot.py` L550–636 | `open_position_with_protection` 显式传 `timeout_sec=3.5`（覆盖新默认 `6.0`），若异步索引延迟超过 `3.5s` 判零成交，第二档可能重复买入或形成未登记孤儿仓。 |
| **U-6 / C-5** | ✅ 完全实锤 | `bot/runner.py` L650–1161<br>`bot/crypto_runner.py` L216, L731<br>`bot/storage/state_db.py` L557–575 | 仅看门狗与 15s 守护持 `_op_lock`；`post_close / market_open / flatten_all / telegram_poll` 并发执行，且 `upsert_position` 的 `ON CONFLICT` 会把已 `CLOSED` 仓位覆写复活回 `OPEN`。 |
| **U-7** | ✅ 完全实锤 | `bot/runner.py` L437–450 | 15 秒守护每次全量拉取 `exchangeInfo`（每小时 240 次），报价异常静默 `continue`，无连续失败告警与心跳。 |
| **C-1** | ✅ 完全实锤 | `bot/exchange/binance_futures.py` L794–850 | `close_position_protective` 先 `cancel_all_orders`（含 Algo 止损/止盈）再发平仓单，网络/限频失败即裸奔；`flatten_all` 无逐币异常隔离。 |
| **C-2** | ✅ 完全实锤 | `bot/exchange/binance_futures.py` L139–154, L668–675 | `_query_order_by_cid` 将“确认不存在（`-2013`）”与“网络查询失败”混同返回 `None`，迟到成交会失联变无止损孤儿仓。 |
| **C-3** | ✅ 完全实锤 | `bot/exchange/binance_futures.py` L705–707 | 挂止损 3 次失败后的 `_emergency_market_flatten` 未包 `try`，抛错会中断整个 4H 周期且无落库告警。 |
| **C-4** | ✅ 完全实锤 | `bot/crypto_runner.py` L539–542 | 加密 4H 追踪止损击穿平仓分支漏接 E4 部分成交保护，零成交或部分成交都直接删仓。 |
| **L-1** | ✅ 完全实锤 | `bot/core/capital_ledger.py` L66–215 | 仅写入放进事务，读份额与 `has_capital_flow` 在锁外，多线程并发同步可丢失份额增量。 |
| **L-2** | ✅ 实锤（附边界） | `bot/exchange/binance_equity_spot.py` L396–456<br>`bot/core/capital_ledger.py` L62, L86 | 先取净值快照后拉流水存在时序错位，异常仅打 `debug` 日志。（备注：主子账号划转即时到账，主要影响链上提现在途期间；纳入在途状态前需核实币安官方充提状态码枚举以防误算被拒提现。） |
| **L-3** | ✅ 完全实锤 | `bot/core/capital_ledger.py` L266–343 | `MANUAL` 去重为单向且窗口为 `24h`（非 `48h`），官方流水已自动入账后再手工 `/deposit` 会重复份额化。 |
| **L-4** | ✅ 完全实锤 | `bot/storage/state_db.py` L396–421 | `semi_auto → live` 属于同一真实账户灰度切换，却被判身份冲突强迫 `--reset-ledger` 清空全部真实持仓；备份失败被 `except: pass` 静默吞掉。 |
| **L-5** | ✅ 实锤（需 VPS 实测） | `bot/web/dashboard.py` L41–42<br>`docker-compose*.yml` `:ro` | `StateDB` 每次短连接关闭后 SQLite WAL 会清理 `-wal/-shm`，`:ro` 只读目录无法重建共享内存文件导致看板间歇空白，且 `/health` 不查库掩盖故障。 |

### 1.2 关键 P2 / P3 核对确认
- **策略 1:1 回测对齐项**：`U-8`（引擎 C 第 9 天提前时间止损）、`U-9`（引擎 A 入场当日即上移追踪止损）、`C-6`（加密被拒信号未写入 4 根冷却）均已源码确认。
- **运维与安全项**：`L-6`（空 `TELEGRAM_ALLOWED_USER_IDS` 默认放行）、`L-7`（offset 批末才存 + 全新库首启执行历史积压）、`L-8`（队列满阻塞 15 秒交易线程）、`L-9`（月报跨月起点）、`C-8`（`RuntimeError` 混用引发容器重启死循环）、`C-9`（两次确认间隔与 `userTrades` 起点）、P3 加密看板日志正则 `sop_bot_*.log` 漏匹配 `sop_crypto_*.log`、`runner.py:918` 缺省 `capital_cap_usdt=1000` 口径不一致，均已确认。

---

## 二、P0 / P1 产生的 5 个实质性工程根因

1. **时间轴缺少「账本纪元边界（Epoch）」，新旧机制时空重叠（制造 `P0-1`、`L-2`、`L-3`、`U-8`、`U-9`）**
   - 一轮整改将流水回看窗口扩至 `48h`，但未设立建账纪元下界 `nav_init_ms`，导致“建账时刻快照（已含历史入金）”与“向前回看的增量事件流（`t ≤ t₀`）”发生重叠重复计账。
2. **「按点打补丁」而非「收口为统一横切不变量」（制造 `U-1`、`C-4`、`U-10`、`U-6`、`C-5`、`L-1`）**
   - 一轮修 E4 部分成交扣减时漏改击穿平仓与 `flatten_all`；加锁时仅加在看门狗和 15s 守护上，未建立「全写入口共持同一可重入锁」「已平仓位不可覆写复活（单调状态机）」「NAV 读-判-写同锁原子化」等统一不变量。
3. **「先破坏保护再发不可靠请求」+「把三态折叠成二态」（制造 `C-1`、`C-2`、`C-3`、`U-2`、`U-5`）**
   - `C-1` 先撤止损再发平仓单，违背“先 `reduceOnly` 平仓确认归零，再清残余挂单”的安全范式；`C-2 / U-2 / U-5` 将交易所的“确认有 / 确认无 / 未知（网络或异步索引延迟）”三态强行折叠为二态。
4. **「灰度控制面」与「风控状态机」语义耦合（制造 `L-4`、`U-3`、`U-4`）**
   - `L-4` 混淆审批方式（`semi_auto` vs `live`）与底层账本（`paper` vs `real`）；`U-3 / U-4` 将“暂停加仓”和“风控减仓”绑死，且熔断清 `QQQ` 缺少持久化完成标记与持续收敛机制。
5. **测试盲区集中在「Day-1 冷启动」「多定时任务并发」「容器中间件语义」（放过 `P0-1`、`U-6`、`L-5`）**
   - 既有 67 条单测未覆盖“入金后 10 分钟首次 `live` 启动”的 Day-1 场景、多线程并发抢锁与 Docker `:ro` 下 SQLite WAL 文件行为。

---

## 三、3 批次系统性整改方案

### 批次 1：账本纪元化 + 账本并发锁 + 灰度身份解耦（根治 `P0-1`、`L-1`、`L-2`、`L-3`、`L-4`、`L-9`）
1. **引入建账纪元 `nav_init_ms` 与基线归档（根治 `P0-1`）**：
   - `ensure_nav_initialized` 持久化写入 `nav_init_ms = now_ms`。
   - 后续拉取的官方流水，凡 `ts_ms <= nav_init_ms` 一律以 `shares_delta = 0, note = "BASELINE_PRE_INIT"` 静默入库防重，**绝不参与份额增减**；仅对 `ts_ms > nav_init_ms` 的增量流水执行份额化。
2. **全程进程级 `RLock` + 先流水后快照 + 双向 48h 去重（根治 `L-1`、`L-2`、`L-3`）**：
   - `capital_ledger.py` 用统一 `RLock` 包裹 `sync_capital_and_nav` 与 `apply_manual_capital_flow` 的完整读-算-写周期。
   - 调整顺序为**先拉外部流水，再取净值快照**；流水接口异常提升为 `WARNING`；核实币安官方充提状态码后纳入在途提现，防在途期误熔断。
   - 手工 `/deposit` / `/withdraw` 改为**双向 48h 模糊去重**（实盘若 48h 内已存在相似官方流水则拒绝重复登记，并与官方流水一对一绑定）。
3. **账本分组隔离 + 安全 Reset + 月报跨月锚点（根治 `L-4`、`L-9`）**：
   - `check_or_bind_runtime_identity` 按 `ledger_group = "paper" if mode == "paper" else "real"` 校验，实现 `semi_auto ↔ live` 无缝灰度不丢持仓；`paper ↔ real` 或切换 `venue` 仍严格拦截。
   - `--reset-ledger` 检测到 `OPEN` 持仓直接拒绝重置；备份改用 SQLite 原生 `conn.backup()`，失败即抛错中止。
   - 月报归因起点改为“上月最后一张快照”（`L-9`）。

### 批次 2：全入口 `RLock` + 单调状态机 + 零裸仓与三态执行（根治 `U-1`~`U-7`、`C-1`~`C-5`、`U-10`、`U-11`）
1. **统一 `threading.RLock()` + 禁止 `CLOSED → OPEN` 复活（根治 `U-6`、`C-5`）**：
   - 美股与加密的 `_op_lock` 统一改为 `threading.RLock()`（防 `post_close` 嵌套调用 `watchdog` 死锁），覆盖全部入口：`watchdog / client_sl_guard / post_close / market_open / scan_4h / flatten_all / telegram_poll`。
   - `StateDB` 区分新开仓写入与更新在途仓（`UPDATE ... WHERE status='OPEN'`），从 SQL 层杜绝旧对象覆写复活已平仓位。
2. **平仓结算单一入口 + 失败不删仓（根治 `U-1`、`U-10`、`C-4`、`U-11`）**：
   - 加密线补齐与美股一致的 `_apply_close_fill_to_position`；美股与加密的 `TRAIL_BREACHED_CLOSE` 及 `flatten_all` 全部走统一结算入口——零成交保持 `OPEN`（美股同步更新 `cur_sl` 交由 15 秒守护继续平），部分成交严格扣减剩余数量；多标的循环全部逐只 `try/except` 隔离。
3. **先平仓后撤单 + 三态显式处理（根治 `C-1`、`C-2`、`C-3`、`U-2`、`U-5`、`U-7`）**：
   - 加密 `close_position_protective`：**先发 `reduceOnly` 平仓，确认成交归零后再 `cancel_all_orders`**，杜绝裸奔窗口。
   - 加密 `_query_order_by_cid` 显式区分 `("NOT_FOUND", None)` 与 `("UNKNOWN", None)`，3 次重试仍未知则按 `positionRisk` 前后差额补挂保护单；`_emergency_market_flatten` 增加 `try` + 2 次短重试 + `CRITICAL` 告警与孤儿落库。
   - 美股 `_fetch_wallet_rows`：任一钱包（尤其 Funding）接口异常直接整体抛错中止本轮；下单后 `_poll_order_detail` 统一 `10s` 超时 + `/order/history` 回退，第二档下单前先核对资金钱包 `EQ_*` 股数差额防重买。
   - 美股 15 秒守护：`get_contract_specs` 内存缓存 1 小时；连续 20 次（约 5 分钟）报价失败发 Telegram 告警并写心跳键。
4. **暂停与降风险解耦 + 持久化 `breaker_core_done`（根治 `U-3`、`U-4`）**：
   - 铁律：`paused` 仅禁止加风险买入（`diff > 0`），永远放行宏观深熊清零 / `50%` 降档卖出 / 熔断清零 `QQQ`。
   - 熔断锁存写入 `breaker_latched=1, breaker_core_done=0`，清零动作包 `try/except` 并告警；只要未完成，每次开盘与看门狗在可交易时段持续重试直至 `QQQ` 归零才标记 `breaker_core_done=1`（`/resume` 解除锁存时同步复位）。

### 批次 3：策略 1:1 对齐 + WAL/Telegram/运维与高价值 P3（解决 `U-8`、`U-9`、`C-6`~`C-9`、`L-5`~`L-8` + P3）
1. **策略 1:1 对齐**：`U-8` 引擎 C 入场当日不累加 `hold_days`（严格第 10 交易日平仓）；`U-9` 引擎 A 移损加 `pos.entry_date != sig_date`；`C-6` 加密冷却在槽位截断前对全部原始信号写入 `last_sig_map`。
2. **安全与运维收口**：
   - `C-8`：新增专用 `SecurityViolation` 异常，仅提现红线中止启动，普通 SAPI 网络报错降级告警不引发容器重启死循环；
   - `C-7 / C-9`：止损重试复用同一 `clientAlgoId`；二次确认平仓最小间隔 `≥60s`，`userTrades` 用入场时间作 `startTime`；
   - `L-5`：`StateDB` 在 bot 守护进程内保活 1 条轻量只读连接防 WAL `-shm` 被清理，看板 `/health` 实查 SQLite（失败返回 `503`），部署后在东京 VPS 实测空闲态看板可用性；
   - `L-6 / L-7 / L-8`：空 `TELEGRAM_ALLOWED_USER_IDS` 默认仅放行私聊正数 `chat_id`；逐条处理前先存 `offset` 且全新库首启跳过 24h 旧积压；异步队列满时丢弃最旧非关键消息，交易线程永不同步阻塞；
   - 高价值 P3：加密看板日志匹配兼容 `sop_crypto_*.log`、`runner.py:918` 缺省 `capital_cap_usdt=0.0`、加密启动主动 `sync_server_time()`。

---

## 四、回归单测与上线验收清单

全部 3 批次完成后，须在既有 `67` 条单测基础上新增 **`15+` 条专项回归单测**并全部 100% 通过：
1. **P0-1 Day-1 冷启动测试**：全新库入金 `10,000U` 后 10 分钟首次 `live` 启动，48h 回看命中同一笔入金 → 断言 `shares=10,000`、`NAV=1.0000`、`dd=0%`、不触发熔断；
2. **`semi_auto → live` 灰度切换与安全 Reset**：断言保留存量真实持仓不要求 reset；有 `OPEN` 持仓时 `--reset-ledger` 被拒绝；
3. **4 条裸仓路径回归**：美股 `TRAIL_BREACHED_CLOSE` 零成交保 `OPEN` 并更新 `cur_sl`；资金钱包单点报错中止；加密平仓失败时 Algo 止损单仍在；加密 `TRAIL_BREACHED_CLOSE` 部分成交扣减剩余数量；
4. **并发与防复活**：旧 `PositionRecord` 无法复活已 `CLOSED` 仓位；多线程并发 `sync_capital_and_nav` 份额零丢失；
5. **暂停/熔断联动**：暂停期宏观深熊仍清零 `QQQ`；首次熔断休市清 `QQQ` 失败后，开盘自动重试直到 `breaker_core_done=1`；
6. **策略对齐与运维**：引擎 C 第 10 交易日才触发时间止损、引擎 A 入场日不移损、加密被拒信号仍进入 4 根冷却；空白名单群聊拒控、异步队列满不阻塞交易线程；
7. **VPS 实机验证**：东京 VPS 重建后验证空闲态 `:ro` 看板 `/health` 与页面正常渲染（`L-5`），以及加密看板日志面板正常显示 `sop_crypto_*.log`。
