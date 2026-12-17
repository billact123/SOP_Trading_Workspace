# 洁净室独立审计单（03_AUDIT_R1）

- **任务编号**：`20261217_write_api_hardening`
- **审计轮次**：`R1`
- **审计基准**：分支 `feat/write-api-hardening-20261217`（基线 `8aa424a` + R1 工作区变更）
- **独立复测结果**：
  - `bot\.venv\Scripts\python.exe -m pytest bot/tests/test_write_api_hardening.py bot/tests/test_futures_account_settings.py -v`：**89 passed, 0 failed**
  - `bot\.venv\Scripts\python.exe -m pytest bot/tests -v`：**458 passed, 1 failed**（`bot/tests/test_pre_live_batch2_crypto.py::test_terminal_partial_only_retries_delta[False]`）
- **红线核查**：**通过**（严格遵循 `01_SPEC.md` 第 2 节，未修改策略逻辑、配置、Pine、备份、密钥或任何禁改文件）。
- **本轮结论**：**打回 R2 定向修复**（`P0 = 0`，`P1 = 1`，采纳优化 `P2 = 7`，技术债 `P3 = 5`）。

---

## 一、 需本轮 R2 修复的缺陷清单（P1 + 采纳的 P2）

| 编号 | 严重度 | 文件路径与行号 | 问题与风险描述 | 期望改法与验收要点 |
|---|---|---|---|---|
| `R1-P1-1` | **P1（阻断）** | `bot/tests/test_pre_live_batch2_crypto.py:194` | `test_terminal_partial_only_retries_delta[False]` 静态将 `_get_symbol_signed_pos_qty_and_entry` 固定为 `return_value=(0, 0)`，与 `C-P1-1` 平仓二档前查实仓逻辑冲突，导致全套 `pytest` 1 项失败（无法通过 `01_SPEC.md` 第 5 节门禁）。已独立核实 `close_position_protective` 生产逻辑本身无缺陷。 | **显式授权本轮仅更新该用例 `not opening` 分支的仓位模拟**为 `side_effect=[(0.3, 100), (0, 0), (0, 0)]`（首档后残仓 `0.3`、二档后归零、撤单核销归零），**原第 198–200 行全部断言一字不动**，确保全套 `bot/tests` 退出码 `0`（`0 failed`）。 |
| `R1-P2-1` | **P2（采纳）** | `bot/exchange/binance_equity_spot.py:2597-2617` | 非正盘且 `spec.fractionable_eh is False`、持仓 `2.5` 股时，一档卖完 `2.0` 股后，二档余 `0.5` 股（`math.floor(0.5) < 1`）走到 `L2611` 调用 `rejected(...)`，将已完成的一档正常成交覆写为 `action="EQUITY_CLOSE_REJECTED"`、`order_status="REJECTED"` 并多发一次多余行情请求。 | 在二档循环中当 `not rth and spec.fractionable_eh is False` 且 `math.floor(rem) < 1` 时：若 `filled > 0` 则直接 `break` 保留原 `EQUITY_CLOSE_EXTENDED` / `FILLED` 返回（尽量在 `get_book_ticker` 前或发现后直接 `break`）；仅当 `filled == 0` 才返回 `rejected(...)`。在 `test_extended_capabilities` 中补充断言 `res.action == "EQUITY_CLOSE_EXTENDED"` 与 `res.order_status == "FILLED"`。 |
| `R1-P2-2` | **P2（采纳）** | `bot/runner.py:2838-2842, 4467-4496` | `/flatten` 平掉交易所孤儿仓（本地 DB 无持仓，`owner.engine == "?"`）若触发 `EQUITY_CLOSE_PENDING_CANCEL` / `PENDING_UNKNOWN` 记入 `pending_sell_orders_json`，后续 `_reconcile_pending_sell_orders` 见终态 `FILLED` 且 `delta > 1e-8` 时查 `pos = self.db.get_open_positions().get(sym)` 为 `None` 直接跳过，导致孤儿未决卖单永不清理、永久阻塞全账户 `_can_submit_new_buy()`。 | 在 `_reconcile_pending_sell_orders` 中，当 `delta > 1e-8` 且 `not pos and rec.get("engine") == "?" and px and math.isfinite(px) and px > 0` 时，调用 `self.db.record_execution_fill(...)` 记账（与 `L4487-4492` 口径一致）并调用 `self._remove_pending_sell_order(sym)` 解锁。在 `test_write_api_hardening.py` 补回归单测。 |
| `R1-P2-3` | **P2（采纳）** | `bot/runner.py:3303-3306` | `run_watchdog` 仍在 `with self._op_lock:` 内部调用 `self._check_probation_relatch(...)`（`_run_market_open_locked` 已移出，但 `run_watchdog` 漏移）；因 `_op_lock` 为可重入 `RLock`，试运行二次锁存触发清仓 `QQQ` 与收紧止损期间仍会全程占用 `_op_lock` 阻塞 15s 止损守护。 | 参照 `_run_market_open_locked:3798`，将 `run_watchdog` 中的 `self._check_probation_relatch(nav_st, today_str, dry_run=False)` 移出 `with self._op_lock:` 之外，并补单测验证不会在 `_op_lock` 内调用 `get_last_price` / 清仓。 |
| `R1-P2-4` | **P2（采纳）** | `bot/runner.py:408-412` | `_find_submitted_order` 匹配池外带连字符标的代码（如已调出观察池的 `BRK-BUSDT`）时，`sym.removesuffix("USDT")` 仍为 `"BRK-B"` 而非 `"BRK.B"`，与币安历史单 `"BRK.B"` 失配。 | 对 `sym.removesuffix("USDT")` 和 `sym.removesuffix("USDC")` 同样应用 `.replace("-", ".")`（若适配器提供 `_equity_ticker` 亦可纳入候选集合），并补回归单测。 |
| `R1-P2-5` | **P2（采纳）** | `bot/crypto_runner.py:698-701`；`bot/tests/test_write_api_hardening.py` | 加密 `_settle_close` 新增的“交易所已归零但本次 `filled < pos.qty` 交由看门狗汇总 VWAP”分支缺少回归单测。 | 在 `test_write_api_hardening.py` 补充单测：覆盖 `close_position_protective` 返回 `(success=True, filled_qty=0.7, is_partial=False, EXPIRED)` 与 `(success=True, filled_qty=0.0, is_partial=False, REJECTED)` 通过 `_settle_close` 后 `not db.is_paused()`、本地仓位保留待看门狗核销、无提前写入不完整平仓成交。 |
| `R1-P2-6` | **P2（采纳）** | `bot/crypto_runner.py:631-632, 1033-1034`；`bot/tests/test_write_api_hardening.py` | `TRAIL_ALREADY_FLAT` 仅在适配器层有测试，缺少通过 `CryptoBotEngine._protect` 与 `_run_4h_cycle_locked` 的调用链验证。 | 在 `test_write_api_hardening.py` 补单测验证 `TRAIL_ALREADY_FLAT` 经 `_protect` 与 `_run_4h_cycle_locked` 时不覆写 `pos.sl_order_id=""` / `pos.cur_sl`、不误暂停。 |
| `R1-P2-7` | **P2（采纳）** | `bot/tests/test_futures_account_settings.py` | `C-P1-2` 仅覆盖了 `positionRisk` 返回 `{}` 非列表的回退，未显式测试 `GET /fapi/v2/positionRisk` 抛出网络/API 异常时的 fail-safe 回退。 | 在 `test_futures_account_settings.py` 增加 1 个用例：模拟 `GET /fapi/v2/positionRisk` 抛出 `TimeoutError`，断言仍正常执行 `POST /fapi/v1/marginType` 与 `POST /fapi/v1/leverage`。 |

---

## 二、 非阻断技术债记录（P3，可选顺手收口或留档）

| 编号 | 位置 | 说明 |
|---|---|---|
| `R1-P3-1` | `bot/exchange/binance_equity_spot.py:2091-2092` | `_find_history_order` 中 `int(since_ms)` 若收到 `""` 会抛 `ValueError`、`0` 会发 `startTime=0`；建议在 `try` 内按 `since_ms` 非空且 `> 0` 保护。 |
| `R1-P3-2` | `bot/runner.py:423-425` | `_pending_order_detail` 中 `filledQty` 为显式 `None` 或 `""` 时显式回退 `executedQty`。 |
| `R1-P3-3` | `bot/runner.py:3806-3812` | `_run_market_open_locked` 将 `breaker_latched` 判定复核移入 `with self._op_lock:`，消除与 `run_watchdog` 置 `breaker_core_done` 的微小 TOCTOU。 |
| `R1-P3-4` | `bot/exchange/binance_futures.py:893, 1098` | `get_open_orders` 改用 `r.get("algoId") or r.get("orderId")`；`place_take_profit_order` 对 `tp_resp` 补 `isinstance(tp_resp, dict)` 护栏。 |
| `R1-P3-5` | `bot/runner.py:2790-2796, 4470-4485` | `_pending_sell_state_after_fill` 使用 `.get(sym)` 防 `_corrupt` 键触发 `KeyError`；`flatten_all_positions` 避免对同一部分成交未决卖单向 `failed` 列表重复追加两条记录。 |

---

## 三、 R2 返工要求

1. 严格仅修复上述 `R1-P1-1` 及 `R1-P2-1..7`（以及可选的 `R1-P3-1..5`），禁止顺手重构无关代码。
2. 补齐对应回归单测，并亲自运行以下两条验收命令确认 **100% 全绿（0 failed）**：
   - `bot\.venv\Scripts\python.exe -m pytest bot/tests/test_write_api_hardening.py bot/tests/test_futures_account_settings.py bot/tests/test_pre_live_batch2_crypto.py -v`
   - `bot\.venv\Scripts\python.exe -m pytest bot/tests -v`
3. 将 R2 逐项销项说明与真实输出追加更新至 `docs/dev_loop/20261217_write_api_hardening/02_HANDOFF.md`。
