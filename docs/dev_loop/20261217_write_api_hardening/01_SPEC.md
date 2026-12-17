# 双线写接口靶向排雷整改规格书（批次 1 + 批次 2，`01_SPEC.md`）

- **任务编号**：`20261217_write_api_hardening`
- **立项日期**：`2026-12-17`
- **目标分支**：`feat/write-api-hardening-20261217`（基于 `main` `1f46a34`）
- **负责分工**：Neon（立项/设计/洁净室审计/签发） ↔ Codex `gpt-6.3-astra` (`xhigh`)（终端落地/自测/返工）
- **背景依据**：`docs/live_write_api_selfcheck_plan_20261217.md` 及 2026-12-17 双线写接口（`POST`/`DELETE`）只读排雷结论

---

## 1. 目标与总体原则

1. 一次性闭环修复双线写接口（`POST`/`DELETE`）只读排雷发现的 **全部 4 项 P0、9 项 P1、9 项 P2 及相关 P3** 工程缺陷。
2. 补齐**真实 HTTP 响应层（mock `session.request` 而非跳过 `_signed_request`）**与全链路契约级回归单测，彻底消除此前单测 Mock 掩盖区。
3. **零改动交易策略内核**：不改任何买卖信号、止损/止盈公式、仓位风险系数、观察池或配置文件；完全保持向后兼容，全套既有单测 100% 绿灯。

---

## 2. 非目标与禁改红线（Non-Goals）

- **明确不做**：不改动策略信号/指标/风控乘数逻辑（`bot/core/strategy_*.py`、`bot/core/portfolio.py` 除严格必要外的策略参数）；不改动 `pine/`、`backtest/`、`bot/config/*.yaml`、`docs/live_write_api_selfcheck_plan_20261217.md`。
- **禁止修改的文件/目录**：`backups/`、`.env*`、`.agents/`、`GEMINI.md`、`pine/`、`bot/config/`、`专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/`（若存在）。
- **安全与运行红线**：严禁提交任何密钥/凭据；严禁执行 `git push`、强推、修改生产 VPS 或触发任何实盘/测试网真实下单脚本。
- **中文规范**：`02_HANDOFF.md` 及所有面向人的 Markdown 表格必须使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 3. 逐项技术方案与必达验收标准

### 3.1 加密线（`bot/exchange/binance_futures.py`、`bot/crypto_runner.py`）

| 编号 | 缺陷摘要与涉及位置 | 必达实现要求 |
|---|---|---|
| `C-P0-1` | `_execute_leg` 将确定性 4xx 业务拒单误判为未知态致 `crypto_intent` 永久锁死全机（`binance_futures.py:64-71, 186-202, 1146-1175`；`crypto_runner.py:567-576`） | 1) `_signed_request` 全部构造 `BinanceAPIError(...)` 处补传 `http_status=resp.status_code`；<br>2) 新增 `_is_definite_4xx_reject(exc)`：`isinstance(exc, BinanceAPIError)` 且 `400 <= int(exc.http_status or 0) < 500` 且 `exc.http_status not in (418, 429)` 且 `exc.code not in (-1001, -1006, -1007, 418, 429)`；<br>3) `_execute_leg` 捕获确定性 4xx 拒单时，先执行 1 次 `NOT_FOUND` 查单确认：确为 `NOT_FOUND` 则调用 `finish_crypto_intent(cid)` 并返回确定性终态 `{"status": "REJECTED", "executedQty": "0", "avgPrice": "0", "clientOrderId": cid, "symbol": symbol, "side": side, "rejectCode": exc.code, "rejectMsg": exc.msg}`（绝不 `set_paused(True)`、绝不残留脏意图）；若查单为 `FOUND` 或 `UNKNOWN` 则继续走原有短轮询/未知暂停流程；<br>4) `open_position_with_protection` 遇 `REJECTED` 立即停止后续追档并保留拒绝原因（若一档已部分成交、二档被确定性拒单，仍正常为已成交 `filled_qty` 挂止损/止盈结案，不误标 `OPEN_UNKNOWN_BLIND`）；<br>5) `close_position_protective` 遇 `REJECTED`（尤其 `-2022`）时核对 `_get_symbol_signed_pos_qty_and_entry(symbol)`：若净仓已归零，正常转入 `cancel_flat_orders(symbol)` 清理残单，不锁死意图；<br>6) 网络超时 / 5xx / `TimeoutError` 保持原有保守防护（保留 `crypto_intent` + `set_paused(True)`）。 |
| `C-P1-1` | 开仓二档漏校 `min_notional`（`-4164`）；平仓二档 `CLSM` 未核对剩余实仓（`-2022`）（`binance_futures.py:1213-1228, 1395-1416`） | 1) `open_position_with_protection` 二档算出 `lim_px` 后增加 `if rem_qty * lim_px < spec.min_notional: break`（若一档已成交则直接挂保护单结案）；<br>2) `close_position_protective` 发二档 `CLSM` 前查 `_get_symbol_signed_pos_qty_and_entry(symbol)`：净仓已为 `0` 则跳出循环转 `cancel_flat_orders`；若仍有同向残仓且小于 `rem`，按 `floor_to_step(abs(net[0]), spec.step_size)` 缩量（不足 `min_qty` 则跳出）；若 `terminal` 且实仓已确认归零（`net is not None and net[0] == 0`），正常执行 `cancel_flat_orders` 并将实际 `filled` 如实返回，不因 `filled < pos_qty`（例如部分已被止损成交）误判失败暂停。 |
| `C-P1-2` | `POST /fapi/v1/leverage` 100% 盲写；单资产模式下 `marginType` 缺预检（`binance_futures.py:898-913`） | `ensure_account_settings(symbol, leverage, margin_type)` 写前先查一次 `GET /fapi/v2/positionRisk?symbol=<symbol>`（解析失败/异常时 fail-safe 回退原有逻辑）：<br>1) 若当前 `marginType` 已与 `target_margin` 一致（`"cross"`↔`"CROSSED"`、`"isolated"`↔`"ISOLATED"`），直接跳过 `POST /fapi/v1/marginType`（保留联合保证金 `CROSSED` 跳过与 `-4046`/`-4168` 放行）；<br>2) 若当前 `leverage` 已等于 `int(leverage)`，直接跳过 `POST /fapi/v1/leverage`；仅不一致或未查到时才发 `POST`。同步更新 `bot/tests/test_futures_account_settings.py` 覆盖“匹配跳过”与“不匹配补发”。 |
| `C-P1-3` | `-2021` 在移损/余仓补损/V6 止盈路径未分流；`MARK_PRICE` 仍查 `last_price`（`binance_futures.py:942-1088, 1328-1368`；`crypto_runner.py:619-644`） | 1) `_place_stop_loss_with_retry` 遇到 `BinanceAPIError` 且 `code == -2021` 时立即停止重试并原样上抛 `BinanceAPIError`；<br>2) `replace_stop_loss_atomic` 在 `sl_working_type == "MARK_PRICE"` 时优先查 `GET /fapi/v1/premiumIndex?symbol=<symbol>` 的 `markPrice` 做击穿预检（异常回退 `get_last_price`）；<br>3) `replace_stop_loss_atomic` 捕获 `_place_stop_loss_with_retry` 的 `BinanceAPIError(-2021)` 时，先查净仓：已归零则返回归零状态；仍有同向实仓且无同标在途意图则走 `close_position_protective` 返回 `TRAIL_BREACHED_CLOSE`；<br>4) `crypto_runner._protect` 在 `not residual` 且 `place_take_profit_order` 抛 `BinanceAPIError(-2021)`（实价已越过 V6 止盈价）时，核实无同标在途意图后走 `close_position_protective` 止盈落袋并 `_settle_close` 结算，避免看门狗反复 `-2021` 永久锁死新开仓。 |
| `C-P1-4` | `run_watchdog` `cancel_all_orders(sym)` 无异常隔离（`crypto_runner.py:751-756`） | 将已平仓标的的 `cancel_all_orders(sym)` 及核销逻辑包入独立 `try/except`，且先成功后再 `pop` `_missing_pos_ticks`/`_missing_pos_first_ts`；单标撤单异常仅记 `protection_errors` 并告警，绝不中断后续槽位缺损补挂与 40% 熔断检查。 |
| `C-P2-1` | 旧 Algo 保护单残留致误触发或撞 `-4045`（`crypto_runner.py:626-637`；`binance_futures.py:1090-1115`） | `crypto_runner._protect` 在确认新保护单已在 `openAlgoOrders` 就位后，清理同标的、同方向、同类型（`STOP_MARKET` / `TAKE_PROFIT_MARKET`）但 `orderId != oid` 的冗余旧保护单（清理失败记 warning 不中断主流程）。 |
| `C-P2-2` & `C-P3-4` | 浮点减法与 `_verify_protection_ack` 传未取整 `qty` 失配（`crypto_runner.py:474`；`binance_futures.py:52-55, 961-1087`） | `crypto_runner._apply_close_fill_to_position` 改用 `Decimal(str(pre_qty)) - Decimal(str(filled))`；`_place_stop_loss_with_retry` 与 `place_take_profit_order` 统一先做 `qty_norm = floor_to_step(qty, spec.step_size)` 再用于发单与 `_verify_protection_ack`；`matches_protection` 对显式 `None`/空串字段安全回退。 |
| `C-P2-3` | `place_take_profit_order` 无去重重试、`_verify_protection_ack` 0ms 不耐受索引延迟（`binance_futures.py:928-940, 1021-1088`） | `_verify_protection_ack` 复查 `get_open_orders(symbol)` 时增加短退避（如 `(0.0, 0.25, 0.5)`，可设为类属性以便单测 0ms）；`place_take_profit_order` 对 Algo TP 复用 `clientAlgoId` 增加有限重试（`max_retry=2` + `openAlgoOrders` 按 `clientAlgoId` 查重，遇 `-2021` 立即上抛不重试）。 |
| `C-P2-4` | `_signed_request` 读请求 5xx JSON 不重试、`-1021` 分支缺保护（`binance_futures.py:178-211`） | `_signed_request` 在解析响应前先判 `resp.status_code >= 500`：读请求（`not is_write`）按退避重试至 `max_attempts`，写请求不重试并透传 `http_status`；`-1021` 重试分支沿用 `req_timeout` 并正确处理 `429/418/5xx/非JSON` 响应。 |
| `C-P3-2/3` | 紧急自救归零未清残单、`cancel_all_orders` 无账本分支不对称（`binance_futures.py:1177-1191, 1426-1434`） | `_emergency_market_flatten` 确认归零后尝试 `cancel_flat_orders(symbol)`（异常记 warning 不推翻归零成功）；`cancel_all_orders` 在 `intent_db is None` 时统一清理 `allOpenOrders` 与 `algoOpenOrders`。 |

---

### 3.2 美股线（`bot/exchange/binance_equity_spot.py`、`bot/runner.py`、`bot/core/models.py`）

| 编号 | 缺陷摘要与涉及位置 | 必达实现要求 |
|---|---|---|
| `U-P0-1` | 15s 止损捕获任意异常写空 `order_id` 未决卖单导致止损永久失效 + `/flatten` 跳过 + 全账户禁买（`runner.py:2675-2740, 2849-2860`；`binance_equity_spot.py:2501-2689`） | 1) `close_position_protective` 每档发卖单前生成 `client_order_id` 并传给 `_place_equity_order`，首档前增加 `target_qty * bid1 < spec.min_notional` 检查与夜盘 `limit_px <= 0` 防护；<br>2) 严格区分三类结果：① **发单前异常**（如 `get_book_ticker` 超时）或**确定性 4xx 拒单**（`400 <= http_status < 500` 且非 `_is_unknown_outcome_api_error`）：若前档无成交返回 `EQUITY_CLOSE_REJECTED`（`order_status="REJECTED"`, `unresolved_qty=0.0`），若前档已有成交必须保底返回已成交 `filled_qty`；② **发单真未知态**（5xx / 网络超时 / `-1001/-1006/-1007`）：返回 `EQUITY_CLOSE_PENDING_UNKNOWN`（携带 `client_order_id`、`unresolved_qty`、前档已成交量及 `last_order_filled_qty=0.0`）；③ **撤单非终态**：返回 `EQUITY_CLOSE_PENDING_CANCEL`；<br>3) `runner._track_pending_sell` 持久化 `client_order_id`；`run_client_sl_guard` 仅对 `EQUITY_CLOSE_PENDING_CANCEL` / `EQUITY_CLOSE_PENDING_UNKNOWN` / `unresolved_qty > 0` 或真未知异常写 `pending_sell_orders_json`，对 `EQUITY_CLOSE_REJECTED` 或发单前行情异常仅告警不锁死；<br>4) `_reconcile_pending_sell_orders` 在 `oid == ""` 且有 `client_order_id` 时，先查 `get_open_orders(sym)` 与 `_lookup_order_by_client_id_in_history(cid, since_ms=rec.get("created_ms"))` 反查 `orderId` 与终态自愈结案。 |
| `U-P0-2` | `_place_equity_order` `status=="F"` 漏传 `http_status=400` + `pending_buy` 空 `oid` 不查 `order/history` 致永久禁买（`binance_equity_spot.py:2046-2047`；`runner.py:402-423`） | 1) `_place_equity_order` `status=="F"` 显式传 `http_status=400`；<br>2) 适配器新增 `_lookup_order_by_client_id_in_history(client_order_id, since_ms=None)`（带 `_time_offset_ms` 与分页）；<br>3) `runner._reconcile_pending_buy_orders` 在 `not oid` 且 `get_open_orders()` 未命中时，补查 `_lookup_order_by_client_id_in_history`，命中即回填 `oid` 并进入标准终态核销与晚到成交入账。 |
| `U-P0-3` | 收盘移损持 `_op_lock` 调 `replace_stop_loss_atomic` → 阻塞 15s 止损、绕过 `_try_begin_symbol_exit` 并发双卖、丢弃 `order_id/unresolved_qty`（`runner.py:3246-3249, 3327-3378`；`binance_equity_spot.py:2467-2492`） | 1) 将 `run_post_close` 的 `trailing_updates` 网络查价与 `replace_stop_loss_atomic` 移出 `_op_lock`（仅 DB 读写持 `_op_lock`）；<br>2) 击穿平仓路径前必须获取 `_try_begin_symbol_exit(t.symbol)`（并在 `finally` 释放）且跳过已有 `pending_sell_orders_json` 的标的；<br>3) `binance_equity_spot.replace_stop_loss_atomic` 返回 `TRAIL_BREACHED_CLOSE` 时透传 `order_id`、`client_order_id`、`order_status`、`unresolved_qty`、`last_order_filled_qty`；`runner.py` 若见 `unresolved_qty > 0` 或非终态必须调用 `_track_pending_sell`。 |
| `U-P1-1` | `_sell_core_position`、`flatten_all_positions`、引擎 C 与晚到买单反手平仓未统一接退出锁与 `_track_pending_sell`（`runner.py:1939-1972, 2041, 3634, 4017, 4368-4397`） | 抽离共享平仓未决追踪逻辑：上述全部美股平仓入口均须在 `_try_begin_symbol_exit` 保护下执行（含 `L2041`/`L4017` 晚到反手平仓），并在遇到 `EQUITY_CLOSE_PENDING_CANCEL` / `EQUITY_CLOSE_PENDING_UNKNOWN` / `unresolved_qty > 0` 或真未知异常时调用 `_track_pending_sell`，严禁释放锁后触发重复卖 QQQ 或重复平仓。 |
| `U-P1-2` | 夜盘两档卖单二档 `PENDING_CANCEL` 时 `recorded_filled_qty` 混入一档成交量；`_poll_order_detail` 二次轮询可能覆写已有成交（`bot/core/models.py:168-187`；`binance_equity_spot.py:2365-2370, 2550-2555, 2641-2677`；`runner.py:2872`） | 1) `ExecutionResult` 末尾新增 `last_order_filled_qty: Optional[float] = None`；<br>2) `close_position_protective` 返回未决卖单时将 `last_order_filled_qty` 填为最后那笔订单自身成交量；<br>3) `runner.py` 记 `recorded_filled_qty` 优先取 `res.last_order_filled_qty`（避免混入前档）；<br>4) 买卖两侧撤单后二次 `_poll_order_detail(oid, timeout_sec=2.0)` 若返 `fq <= 0` 但撤前首次轮询已看到 `prev_fq > 0`，保留 `max(fq, prev_fq)` 与有效 `apx`，禁止清零覆写。 |
| `U-P1-3` | 正盘 RTH 市价兜底忽略状态仅轮询 `3.5s`、跨 `16:00 ET` 不重检 `is_nyse_rth_now()`（`binance_equity_spot.py:2509, 2578-2603`） | 二档前重新检测 `is_nyse_rth_now()`（若已闭市则切 `24H` 激进限价卖单）；RTH 市价兜底轮询 `10.0s` 并检查终态 `st`（非终态返 `EQUITY_CLOSE_PENDING_CANCEL` + `unresolved_qty` + `last_order_filled_qty`）；修复 `L2592` 当 `apx <= 0` 时的加权均价兜底（用 `limit_px`）。 |
| `U-P1-4` | 卖 `QQQ` 腾挪现金后 0ms 查快照易因入账延迟跳过卫星并回头买回 QQQ（`runner.py:3941-3970`） | 卖 `QQQ` 成交 `sold_usd > 0` 后，首次 `acc_post` 若 `quote_free_post < quote_free_before + sold_usd * 0.90`（含短暂落入 `unsettled_cash_total` 情形），按可覆盖类属性（默认最多 4 次、每次 `0.5s`）有界短轮询等待 Funding USDC 收敛后再判定 `max_afford_notional`。 |
| `U-P1-5` | `/flatten` 未先核销已成交 `pending_buy` 致看门狗复活幽灵仓（`runner.py:4246-4279, 4341-4390`） | `flatten_all_positions` 开头先调 `_reconcile_pending_buy_orders(cancel_if_paused=True)`，将已成交在途买单先正式落账进 `positions` 并清理终态记录，再统一平仓。 |
| `U-P2-1..5` & `U-P3` | 历史回看窗 3 分钟过短、撤单不等解锁、卖单对账留残尘、`exchangeInfo` 夜盘能力位缺失、Simple Earn `FUND` 防误开、只读 POST 重试等（`binance_equity_spot.py`、`runner.py`、`models.py`） | 1) `_lookup_order_in_history(order_id, since_ms=None)` 计入 `_time_offset_ms`、默认回看至少 30 分钟并随 `since_ms` 扩展与分页；<br>2) `cancel_all_orders(symbol)` 发出撤单后短暂轮询确认终态（总计最多 ~2s）；<br>3) `_reconcile_pending_sell_orders` 获取缓存 `spec` 传入 `_apply_close_fill_to_position`，终态清锁后 `< min_notional` 残尘判全平；<br>4) `ContractSpec` 末尾新增 `fractionable_eh: Optional[bool] = None` 与 `overnight_supported: Optional[bool] = None`，`get_contract_specs` 解析 `exchangeInfo` 字段；非 RTH 卖出时若 `overnight_supported is False` 跳过告警待正盘，若 `fractionable_eh is False` 则仅按整数股（`>=1`）卖出（不足 1 股告警待正盘）；<br>5) Simple Earn 保持现有 `test_simple_earn_auto_sweep.py` 100% 兼容，仅在 `subscribe/redeem` 加显式子账号 `FUND` 防误开警告注释/日志；<br>6) `_signed_request` 允许只读查钱包 POST（`/sapi/v1/asset/get-funding-asset`、`/sapi/v3/asset/getUserAsset`）网络抖动重试 3 次，`_get_funding_symbol_qty` 补计 `freeze`；`_rebalance_core_sweep` 在 `spec.status == "SELL_ONLY"` 时仍允许深熊清零；`_run_market_open_locked` 的 `_tighten_satellites_on_breaker` 移出 `_op_lock`（保持语义等价）；`disclaimer` 增加实例级冷却。 |

---

## 4. 新增契约级与 HTTP 层回归测试要求

1. **新增测试文件**：`bot/tests/test_write_api_hardening.py`，全面覆盖上述全部 `C-P0-1`、`C-P1-1..4`、`C-P2-1..4`、`U-P0-1..3`、`U-P1-1..5`、`U-P2-1..4`、`U-P3` 场景。
2. **强制包含真实 HTTP 层测试**（mock `adapter.session.request` 构造真实状态码/JSON/HTML 响应，绝不跳过 `_signed_request`）：
   - 加密：HTTP 400 `-2019`/`-2022`/`-4164` 不锁意图不暂停；HTTP 502 / `TimeoutError` 仍锁意图并暂停；读请求 503 JSON 自动重试 3 次。
   - 美股：HTTP 200 `status=="F"` 抛 `http_status=400` 不锁 `pending_buy`；只读查钱包 POST 抖动重试；真实写订单 POST 502 绝不重试。
3. **同步更新**：`bot/tests/test_futures_account_settings.py`（适配 `C-P1-2`，覆盖已匹配跳过 `POST /fapi/v1/leverage` 与不匹配补发两类用例）。

---

## 5. 验收命令与通过标准

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests/test_write_api_hardening.py bot/tests/test_futures_account_settings.py -v
bot\.venv\Scripts\python.exe -m pytest bot/tests -v
```

- **通过判据**：
  1. 上述两条 pytest 命令全部退出码 `0`、`0 failed`。
  2. `git diff` 严守第 2 节非目标与禁改红线。
  3. 完工后完整填写 `docs/dev_loop/20261217_write_api_hardening/02_HANDOFF.md`（改动文件清单、逐项销项表、实测命令与真实输出、遗留假设）。
