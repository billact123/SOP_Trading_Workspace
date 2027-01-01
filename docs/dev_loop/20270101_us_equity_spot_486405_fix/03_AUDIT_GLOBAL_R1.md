# 独立洁净室终审 R1 仲裁与返工派单（`03_AUDIT_GLOBAL_R1.md`）

- **仲裁人**：Neon
- **仲裁日期**：`2027-01-01`
- **依据文件**：`03_GLOBAL_REVIEW_ELDER.md`（R1 独立洁净室终审：`P0=2, P1=7, P2=3`，裁决 `退回返工`）
- **规格增补**：已同步将 `01_SPEC.md` 升级至 **v2.1 冻结版**，仅授权对 `bot/storage/state_db.py` 做零表结构变化的 3 处最小事务修复（`P0-02` / `P1-01` / `P1-07`）。

---

## 1. 仲裁结论总览

- **全量采纳（必改，共 11 项）**：`P0-01`、`P0-02`、`P1-01`、`P1-02`、`P1-03`、`P1-04`、`P1-05`、`P1-06`、`P1-07`、`P2-02`、`P2-03`。
- **延期披露（本轮不改，严禁越界）**：`P2-01`（`bot/notify/telegram_bot.py` 异步队列满 200 条静默丢弃仍返 `True`，涉及非白名单文件，留作后续独立小任务，在 `02_HANDOFF.md` 与 `04_SIGNOFF.md` 如实披露）。

---

## 2. 逐项强制返工指令

| 编号 | 允许改动文件 | 强制实现要求与闭环验收标准 |
| :--- | :--- | :--- |
| **`P0-01`** | `bot/exchange/binance_equity_spot.py` | 1) **卖出差额补记**：`close_position_protective`（`L2853-2866`）改调 `_get_funding_symbol_balance(symbol, fast=True)` 而非 `_get_funding_symbol_qty()`。**仅当** `baseline_found is True` 且 `cur_bal is not None` 且 `cur_bal[2] is True`（响应明确存在该标的余额行，含显式 `"0.0"`）且**非** `status in ("CANCELED", "REJECTED", "EXPIRED") and last_fill == 0` 时，才允许钱包差额补记；缺行（`found_row=False`）绝不得凭空制造已成交记录（保留 `test_audit_round3_remediation.py:226-249` 语义：`status=="NEW"` 且显式 `free=="0.0"`、`found_row=True` 仍正常防重）。<br>2) **买入差额补记**：`open_position_with_protection` 的买前/买后均使用 `_get_funding_symbol_balance(symbol, fast=True)`。`st_final in ("CANCELED", "REJECTED", "EXPIRED") and fq <= 0` 时禁造假成交；若买前 `pre_bal[2] is False` 而买后 `cur_bal[2] is True` 且 `cur_total > Decimal(str(leg_rem)) + Decimal(str(filled_total)) + Decimal("1e-8")`（实证买前缺行漏计存量持仓），认定买前基线不可信并跳过补记。 |
| **`P0-02`** | `bot/storage/state_db.py`、`bot/exchange/binance_equity_spot.py`、`bot/runner.py` | 1) `state_db.py` `apply_initial_buy_fill_atomic`（`L1494`）：将 `execution_fills.category` 由写死 `'ENTRY'` 改为 `'CORE' if pos.engine == 'CORE' else 'ENTRY'`；<br>2) `binance_equity_spot.py`（`L2484, 2596`）：取消 `engine == "A"` 限制，令 `CORE`（与 `B`）两档买入同样写入 `prior_filled_qty`/`prior_fill_price` 并通过 `prev_settled_cid` 交接首档；<br>3) `runner.py`（`_buy_core_position`、`_close_late_buy` 的 `CORE` 分支及二档异常 `_book_prior_buy`）：统一改用 `db.apply_initial_buy_fill_atomic(...)` 原子提交持仓、未决进度与流水，彻底消除写前中断丢首档（`5→1`）或写后中断重复入账（`5→6`）。补齐 4 个中断点 + 连续两次重启对账真实 SQLite 测试。 |
| **`P1-01`** | `bot/storage/state_db.py`、`bot/runner.py` | 1) `state_db.py` `apply_pending_buy_fill_atomic`（`L1524-1529`）与 `runner.py` `_reconcile_pending_buy_orders`（`L596-637`）：改用精确 `Decimal` 计算 `delta_d = Decimal(str(prior_qty)) + Decimal(str(cumulative_qty)) - Decimal(str(recorded))`，正增量门槛由 `1e-8` 下调至 `Decimal("1e-12")`（确保 `6e-9` 与 `1e-8` 真实增量正常原子入账）；<br>2) `_reconcile_pending_buy_orders`：当 `delta_d > Decimal("1e-12")` 且 `apply_pending_buy_fill_atomic` 返回 `False` 时，**严禁删除/核销未决买单记录**，保留诊断供复查。 |
| **`P1-02`** | `bot/runner.py` | `_reconcile_pending_buy_orders`（`L596-599`）：仅当 `rec` 显式存在 `leg_qty`，或（`recorded_filled_qty == 0` 且 `status in ("SUBMITTING", "NEW")` 属未收尾原始意图）时，才直接调用 `_normalize_buy_fill` 截断；若旧记录缺少 `leg_qty` 且 `recorded_filled_qty > 0`，当 `qty > 0` 时按 `Decimal(str(recorded)) + Decimal(str(qty))` 重建（并记录日志）或无法确定时跳过截断，**严禁**把累计回报 `fq` 与已扣减剩余预留 `qty` 直接比较截断。 |
| **`P1-03`** | `bot/exchange/binance_equity_spot.py` | 1) `_place_equity_order`：对 `POST /sapi/v1/equity/account/disclaimer` 抛出的**任意异常**（含 HTTP 502 / 超时 / `BinanceAPIError` / `RuntimeError`）统一打标 `exc._from_disclaimer = True`；<br>2) `close_position_protective`（及 `open_position_with_protection`）：将 `getattr(exc, "_from_disclaimer", False)` 判断移到 `not definite` / 未知结果判定**之前**！首次下单已确定拒单（`486213/486410`）、协议签署失败导致二发未送出时，返回确定性 `EQUITY_CLOSE_REJECTED`（`unresolved_qty=0.0`、零未决卖单、零余额重试）；实际 `/order/place` 自身的 HTTP 502/超时/`http_status=None` 严格保留 `PENDING_UNKNOWN`。 |
| **`P1-04`** | `bot/exchange/binance_equity_spot.py`、`bot/runner.py` | 1) `close_position_protective`：持续追踪 `locked_seen_d`（涵盖卖前 `bal[1]`、重试 `retry_bal[1]` 与卖后 `cur_bal[1]`）以及 `cancel_unconfirmed`（`cancel_all_orders` 返回 `bool` 反映是否全部确认撤销，兼容测试替身返回 `None` 视为已确认）。只要 `locked_seen_d > Decimal("1e-7")`（或 `cancel_unconfirmed` 且 `orig_rem > 1e-7`），即使 `orig_rem * bid < spec.min_notional`，仍强制置 `is_partial = True`；<br>2) `runner.py` `_apply_close_fill_to_position`：两个分支（`pending_sell_orders is not None` 与 `None`）在置 `is_fully_closed = True` 前均须要求 `not getattr(res, "is_partial", False)`。补测 `pos=10, free=9.98, locked=0.02 @ $100`（市值 `$2 < $5`）必须保留 `0.02` `OPEN`、报未完成、保留活期待办。 |
| **`P1-05`** | `bot/runner.py` | 1) `_ensure_breaker_core_liquidated`：在调用 `_notify_manual_earn_advice` 前快照读取 `pending_sw_raw`；当 `adv_b is not None and adv_b.get("action") != "DEGRADED"` 时立即在短锁内按原始值 CAS 清除 `pending_manual_earn_advice_json` 并置 `_manual_earn_advice_sent = True`；<br>2) 将 `run_watchdog` 熔断路径的发送状态（如 `watchdog_manual_earn_advice_sent`）透传至 `_run_market_open_locked` 与 `run_market_open` / `_handle_open_earn_advice`，彻底杜绝前置看门狗先发卡后开盘又重发第二张卡或误清新待办；<br>3) **重写 R1-16 为真实端到端 `run_market_open()` 集成测试**（严禁 mock 替换 `_run_market_open_locked`），覆盖深熊熔断、半配熔断、熔断发卡期间写入新待办 3 个场景。 |
| **`P1-06`** | `bot/runner.py` | `_ensure_breaker_core_liquidated` 传入调用级 `failure_info: Dict[str, Any] = {}` 经 `_apply_breaker_core_action` 透传给 `_sell_core_position`；当 `res.get("pending")` 为真或 `core_sym in self._get_pending_sell_orders()` 时**严禁**置 `breaker_core_done = "1"`（严格绑定 `not pending` 且目标完成）；遇到确定性熔断卖出失败（`not pending`、`code != "already_closed"`、`not dry_run`）发送限频 `🚨 [紧急告警 · 熔断清仓失败]` Telegram 告警（含脱敏 `failure_info["reason"]`）。 |
| **`P1-07`** | `bot/storage/state_db.py`、`bot/runner.py` | 1) `state_db.py` `apply_us_trail_atomic`（`L1736`）：改用精确 `Decimal` 减法 `remaining = max(0.0, float(Decimal(str(pos.qty)) - Decimal(str(filled))))`；<br>2) 同事务内，当 `not initial_sell and not pending and filled <= 1e-8` 且 `row` 仍为残尘（`pos.qty <= 1e-8` 或 `pos.qty < sell["min_qty"]` 或 `price > 0 and pos.qty * price < sell["min_notional"]`）时，直接原子标记 `positions` 为 `CLOSED`（**不**插入重复 `trade_history`）；<br>3) 扩展 R1-18 覆盖 `NEW → FILLED` 终态核销及连续 2 次 `run_watchdog()`，断言 `len(trade_history) == 1`、`len(execution_fills) == 1`、无 `OPEN`。 |
| **`P2-02`** | `bot/exchange/binance_equity_spot.py` | `_fmt_qty` 与 `_place_equity_order` 支持直接传入 `Decimal`（兼容 `float`）；序列化前复核最终 `Decimal` 委托量严格 `<=` 原始 `Decimal` 上限（含可用余额与预算上限），杜绝极大股数（`> 67M`）转浮点向上进位。 |
| **`P2-03`** | `bot/runner.py` | 移除 `_rebalance_core_sweep` 深熊清零（`shield_frac <= 0.0`）分支内冗余的 `self.broker.get_account_snapshot()` 调用（`L2399-2402`），防止 Spot / Simple Earn 等无关账户接口故障阻断 `QQQUSDT` 紧急深熊清仓。仅在 `shield_frac > 0.0` 按比例调仓分支保留 `get_account_snapshot()`。 |

---

## 3. 验收要求

1. `dev` S2 R1 须运行快速专项验收命令并通过（避免超时）；
2. 随后由主流程在 **Codex 沙盒外** 独立执行 `01_SPEC.md` 第 4 节全部两条验收命令，要求 **均退出码 `0`、`0 failed`**；
3. 完成后由全新独立洁净室老法师 `global-review` R2（`xhigh`、`read-only`）逐项复测上述 11 项问题及周一开盘 `QQQUSDT` 推演，达 **`P0=0, P1=0` 放行可签发** 后由 Neon 签发 `04_SIGNOFF.md`。
