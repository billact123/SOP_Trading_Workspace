# 立项规格书（01_SPEC）— 实盘前整改批次 1（美股主线与共享底座）

- **任务编号**：`20261215_pre_live_batch1_us`
- **立项日期**：`2026-12-15`
- **目标分支**：`feat/pre-live-batch1-2-hardening`（基于 `main` `b068256`）
- **负责分工**：Neon（立项/洁净室审计） ↔ Codex（终端落地/单测自检）

## 1. 背景与目标

基于 `docs/dev_loop/20261214_pre_live_full_checkup/03_AUDIT_R1.md` 实锤确认的美股主线与共享底座实盘阻断项，本批次一次性修复以下 9 项缺陷并补齐回归单测，同时严格保持第五轮冻结回放器 `04_REPLAY.md`（70 用例）零回归（`69 通过 / 0 失败 / 1 待核 B11-01 / 0 疑似回归`）：
- `P0-01`（美股买单发送前先登记意图）
- `P0-05`（严格校验 `mode` 与美股 `venue`，防大小写/空格误切真实适配器）
- `P1-05`（美股 `/flatten` 查仓异常禁止返回 `FLATTEN_EMPTY` 且立即暂停；全平对退出锁忙与非本地挂单撤单做严谨追踪）
- `P1-06`（美股未决买单按订单级 `recorded_filled_qty` 做增量记账，杜绝累计成交重复叠加或跳过）
- `P1-07`（美股客户端止损跨轮撤单未知持久化 `pending_sell_orders`，防下轮无防重盲目重卖）
- `P1-08`（共享账本 `capital_ledger.py` 非正权益且有持仓时正确触发熔断与冻结新增风险）
- `P1-13`（美股开盘前对账异常或存在未解释孤儿仓时阻断新增买单，保留减仓/止损）
- `P1-14`（守护进程启动时先启 `client_sl_guard` 与 `daemon_heartbeat`，收盘漏跑补跑改为调度器内异步一次性任务，消除止损空窗）
- `P2-07`（美股首档买单确认终态无未决时先释放本档预留再进入二档门禁，防止二档重试被自身拦截）

## 2. 非目标与禁改红线（Non-Goals）

- **本批次不改加密线代码**（`bot/crypto_runner.py`、`bot/exchange/binance_futures.py` 留待批次 2 专项修复；`P0-05` 仅在共享校验函数 + `bot/runner.py` 接入，批次 2 再接入 `crypto_runner.py`）。
- **严禁修改**：策略信号、止损/止盈倍数、仓位乘数、标的池 `bot/config/universe_34.yaml`、`bot/config/settings.example.yaml`（维持 `simple_earn_auto_sweep.enabled: false`）、`pine/`、`backups/`、`专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/`、`.agents/`、`.env*`。
- **无需执行 `git commit` 或运行 `bot\.venv`**（本地提交、全套 `bot\.venv` `pytest` 与 `04_REPLAY.md` 均由 Neon 洁净室统一执行；Codex 可用内置 Python + `PYTHONPATH=bot/.venv/Lib/site-packages` 跑新增专项单测验证）。
- **严禁篡改 `B11-01` 安全披露语义**：`flatten_all_positions` 在存在未决买单时仍须如实返回 `pending_orders` 与 `failed`。

## 3. 精准技术方案

### 3.1 `P0-01` & `P2-07`：美股买单发送前先登记意图 + 首档终态释放自身预留
- **文件**：`bot/exchange/binance_equity_spot.py`（`open_position_with_protection`）、`bot/runner.py`（`_call_open_position_with_budget`、`_buy_core_position`、`_run_market_open_locked`、`_can_submit_new_buy`、`_reserved_buy_notional`）。
- **改动要求**：
  1. `open_position_with_protection` 新增可选参数 `on_order_settled: Optional[Callable[[str], None]] = None`（`_call_open_position_with_budget` 同样按 `inspect.signature` 过滤透传，保证兼容无此参数的测试替身）。
  2. 每档下单前：在 `pre_submit_check()` 通过之后、调用 `self._place_equity_order(**place_kw)` **之前**，先生成 `cid = uuid.uuid4().hex` 并调用 `on_order_submitted({"symbol": symbol, "engine": engine, "order_id": "", "client_order_id": cid, "qty": float(rem), "limit_price": float(limit_px), "reserved_notional": round(float(rem) * float(limit_px), 6), "status": "SUBMITTING", "recorded_filled_qty": 0.0})`。**若发送前回调抛异常，必须立即中止发送（严禁裸发无登记买单）！**
  3. `_place_equity_order` 返回 `oid` 后，再次调用 `on_order_submitted(..., "order_id": str(oid), "status": "NEW")` 更新持久记录中的 `order_id`。
  4. 若 `_place_equity_order` 抛出异常：
     - 若为明确客户端拒绝（`isinstance(exc, BinanceAPIError)` 且 `400 <= int(getattr(exc, "http_status", 0) or 0) < 500` 且非 `_is_unknown_outcome_api_error(exc)`），调用 `on_order_settled(cid)` 清理本档 `SUBMITTING` 记录并中止；
     - 否则（网络超时、5xx、未知异常）**保留** `SUBMITTING`/`SUBMIT_UNKNOWN` 持久化记录并立即返回 `ExecutionResult(success=False, symbol=symbol, action="EQUITY_OPEN_PENDING_UNKNOWN", order_id="", requested_qty=target_qty, order_status="SUBMIT_UNKNOWN", unresolved_qty=float(rem), unresolved_notional=round(float(rem) * float(limit_px), 6), client_order_id=cid, message=...)`，阻断后续候选继续买入直至对账核销。
  5. **修复 `P2-07`**：当本档订单确认进入终态（`st_final in ("FILLED", "CANCELED", "REJECTED", "EXPIRED")`）且本档无未决余量时，立即调用 `on_order_settled(cid)`（清除本档在 `pending_buy_orders` 中的预留，并从 `submitted_keys` 移除），使得若本档因未成交被明确撤单（`CANCELED`）且仍需重试二档时，二档前 `pre_submit_check()` 不会被本档旧记录误拦截；若存在其他未决单，`_can_submit_new_buy()` 依然拦截。
  6. `_reserved_buy_notional` 查询 `self.broker.get_open_orders()` 异常时记录告警日志；同时在 `_run_market_open_locked` 与 `_buy_core_position` 中，若首单已部分成交且仍有 `unresolved_qty > 0` 并已将部分成交写入本地仓位，务必将 `recorded_filled_qty = float(res.filled_qty)` 写入持久化未决买单记录（衔接 `P1-06`）。

### 3.2 `P0-05`：严格校验 `mode` 与美股 `venue`
- **文件**：`bot/storage/state_db.py`、`bot/runner.py`。
- **改动要求**：
  1. 新增共享校验函数 `validate_runtime_mode(raw_mode: Any) -> str`（放于 `bot/storage/state_db.py`）：仅接受严格字符串且无首尾空白、全小写的 `"paper"`、`"semi_auto"`、`"live"`；对于 `"Paper"`、`"paper "`、`""`、`None` 或未知值一律抛出 `ValueError` 拒绝启动。
  2. 新增 `validate_us_venue(raw_venue: Any) -> str`：仅接受 `"equity_spot"` 或 `"futures"`（严格小写无空白），否则抛出 `ValueError`，禁止未知场所静默落入永续分支。
  3. `bot/runner.py` 的 `build_engine` 在绑定数据库身份与构造适配器之前即调用上述校验，确保数据库身份绑定、适配器选择与引擎 `self.mode` 使用同一合法规范值。

### 3.3 `P1-05`（美股）：`/flatten` 查仓异常处理与全平严谨追踪
- **文件**：`bot/runner.py`（`_handle_telegram_update_locked`、`flatten_all_positions`）。
- **改动要求**：
  1. `cmd == "/flatten"` 捕获 `self.broker.get_exchange_positions()` 异常并记入 `ex_pos_err_cmd`：仅当 `(not all_syms) and (not ex_orders_cmd) and (not pending_buys_cmd) and (ex_orders_err_cmd is None) and (ex_pos_err_cmd is None)` 才允许返回 `"FLATTEN_EMPTY"`；一旦查仓报错，必须立即 `set_paused(True)`、在二次确认摘要中披露异常并返回 `"FLATTEN_PROMPTED"`。
  2. `flatten_all_positions()` 捕获 `self.broker.get_exchange_positions()` 异常并记入 `failed`（绝不伪装空仓成功）；对于并发退出锁忙（`not self._try_begin_symbol_exit(sym)`）的标的，将其显式记入 `pending_orders` 与 `failed`（不重复发卖单，但绝不静默跳过假装已平）；对于非本地 `ex_orders`，撤单后若 broker 支持 `_poll_order_detail` 须复查终态，仅确认为 `CANCELED`/`REJECTED`/`EXPIRED` 且零未决才算撤单完成，否则记入 `pending_orders` 与 `failed`。
  3. **保留 `B08-03`、`B08-R3`、`B11-01`、`B11-03`、`B11-C`、`B11-R3` 全部语义**：并发忙时仍不发第二笔卖单，单据未决时仍披露 `pending_orders` 与 `failed`。

### 3.4 `P1-06`：美股未决买单按订单级增量记账
- **文件**：`bot/runner.py`（`_reconcile_pending_buy_orders`、`_run_market_open_locked`、`_buy_core_position`）。
- **改动要求**：
  1. 未决买单记录新增字段 `recorded_filled_qty`（默认 `0.0`）；开盘/核心买单出现部分成交已入本地仓位同时保留未决余量时，将已入账的 `float(res.filled_qty)` 写入 `recorded_filled_qty`。
  2. `_reconcile_pending_buy_orders` 查到终态且 `fq > 0` 时，计算真实增量 `delta_fq = max(0.0, float(fq) - float(rec.get("recorded_filled_qty", 0.0) or 0.0))`：
     - 仅当 `delta_fq > 1e-8` 时才按 `delta_fq` 累加至已有持仓（加权更新均价）或新建持仓，并同步更新 `recorded_filled_qty = float(fq)`，同时记成交流水（若 `record_execution_fill` 可用）；
     - 杜绝“已部成 4、终态累计 10 被叠成 14”以及“原有底仓 4、新单独立成交 4 被误判相等跳过”两类错误。
  3. 对于 `oid == ""` 且 `client_order_id` 非空的 `SUBMITTING`/`SUBMIT_UNKNOWN` 记录：若 `broker` 支持 `get_open_orders()` 或钱包核查，保留在 `still_pending`（若 `cancel_if_paused=True` 且交易所挂单中匹配到同 `clientOrderId`/同标的买单则尝试撤单），绝不静默丢弃。

### 3.5 `P1-07`：美股客户端止损跨轮撤单未知持久化保护
- **文件**：`bot/runner.py`（`run_client_sl_guard`、`run_watchdog`、`flatten_all_positions` 及新增 `_get/upsert/remove/reconcile_pending_sell_orders`）。
- **改动要求**：
  1. 在 `bot_state` 中持久化 `pending_sell_orders_json`（按 `symbol` 或 `order_id` 键存储 `symbol`, `order_id`, `requested_qty`, `recorded_filled_qty`, `status`, `created_ms`, `cur_sl`, `engine`）。
  2. 当 `run_client_sl_guard` 调用 `close_position_protective` 返回 `action == "EQUITY_CLOSE_PENDING_CANCEL"` 或 `unresolved_qty > 0`（或发送卖单抛未知异常）时：
     - 若已有部分成交，按 `filled_qty` 更新本地仓位并将 `recorded_filled_qty = filled_qty` 写入 `pending_sell_orders`；
     - 持久化该未知在途卖单，并触发节流（60s）🚨 紧急红警通知；
  3. 下一轮 `run_client_sl_guard`（以及 `run_watchdog`、`flatten_all_positions`）执行前先调用 `_reconcile_pending_sell_orders()`：
     - 对在途卖单先查 `_poll_order_detail`（未终态则尝试 `_cancel_order` 再复查），若确认终态且存在增量成交 `delta_fq > 0`，原子扣减/平仓本地持仓并清除记录；
     - 若仍非确定终态，本轮禁止对该标的再发新卖单，保持跨轮防重卖保护并持续告警直至查清。

### 3.6 `P1-08`：非正权益且有持仓时熔断与冻结保护
- **文件**：`bot/core/capital_ledger.py`（`sync_capital_and_nav`）。
- **改动要求**：
  1. 在 `shares > 0 and cur_eq <= 0` 且 `open_cnt > 0` 分支（第 862–866 行）：
     - 若 `flow_sync_degraded or snapshot_untrusted`：保持 `cur_nav = last_nav`，`tripped = False`，`dd = 0.0`，`allow_new_risk = False`；
     - 若数据可信（`not flow_sync_degraded and not snapshot_untrusted` 且 `peak_nav > 0`）：直接判定 `cur_nav = 0.0`、`dd = 1.0`、`tripped = (1.0 >= max_dd_breaker_pct)`、`allow_new_risk = False`（绕过 `check_drawdown_breaker(0.0, peak_nav)` 返回 `(False, 0.0)` 的盲区）。
  2. 同步确保当 `cur_eq <= 0` 或 `tripped` 为真时，`allow_new_risk` 一律为 `False`。

### 3.7 `P1-13` & `P1-14`：开盘前对账异常禁买 + 守护进程先启止损后补跑
- **文件**：`bot/runner.py`（`_run_market_open_locked`、`main`）。
- **改动要求**：
  1. **`P1-13`**：`run_market_open` / `_run_market_open_locked` 调用 `wd = self.run_watchdog(fast_verify_fills=True)` 时，捕获异常并检查 `wd.get("error")` 或 `wd.get("orphans")`；只要前置对账失败、存在未解释孤儿仓、或存在未决买单/卖单，禁止本轮全部卫星与 `QQQ` 新增买入（记录审计日志与告警，跳过新增但保留既有持仓与止损）。
  2. **`P1-14`**：`main()` `--daemon` 模式中，将原第 4746–4755 行在 `sched.start()` 之前的同步 `_guarded_post_close()` 补跑，改为在注册完 `daemon_heartbeat` 与 `client_sl_guard` 之后，通过 APScheduler `DateTrigger(run_date=datetime.now(ET_TZ) + timedelta(seconds=3))`（`id="startup_post_close_catchup"`）异步排队执行，确保 `sched.start()` 零阻塞立即拉起 15s 止损守护与心跳。

## 4. 回归测试与交付要求

- 在 `bot/tests/test_pre_live_batch1_us.py`（新建专属测试文件，避免污染既有测试）中为全部 9 项修复补齐针对性回归单测：
  1. `P0-01`：买单发送前先登记 `SUBMITTING`，发送超时保留未决并阻断后续候选；明确 4xx 拒绝清理预留；发送前回调异常不发单。
  2. `P2-07`：首档买单撤单终态零成交后先释放自身预留，二档可正常发出并成交；若另有其他未决单仍被拦截。
  3. `P0-05`：`"Paper"`、`"paper "`、`""`、未知 `venue` 在 `build_engine` 直接抛 `ValueError` 拒绝启动。
  4. `P1-05`：美股 `/flatten` 查仓抛错返回 `FLATTEN_PROMPTED` 且立即 `is_paused() == True`；`flatten_all_positions` 查仓报错或退出锁忙记入 `failed`/`pending_orders`。
  5. `P1-06`：部成 4 已建仓 + 终态累计 10 → 仓位准确变为 10（非 14）；原有底仓 4 + 新单独立成交 4 → 仓位准确变为 8（不跳过）。
  6. `P1-07`：止损首轮撤单未知后持久化 `pending_sell_orders`，次轮不重复盲发卖单，直至查明终态并按增量结案。
  7. `P1-08`：有仓且权益归零（可信快照）触发 `dd=1.0, tripped=True, allow_new_risk=False`；降级快照保持 `tripped=False, allow_new_risk=False`。
  8. `P1-13`：开盘前 `run_watchdog` 返回 `error` 或 `orphans` 时，开盘零新买单。
  9. `P1-14`：验证 `--daemon` 启动补跑调度逻辑（可抽轻量辅助函数 `schedule_startup_post_close_catchup(...)` 单测验证不阻塞 `sched.start()`）。
- 将改动清单、自测命令与真实输出、遗留假设写入 `docs/dev_loop/20261215_pre_live_batch1_us/02_HANDOFF.md`。
