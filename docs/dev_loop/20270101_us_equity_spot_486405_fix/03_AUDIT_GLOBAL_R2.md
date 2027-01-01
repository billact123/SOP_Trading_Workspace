# 全局终审 R2 仲裁与 S3 R1 返工派单（`03_AUDIT_GLOBAL_R2.md`）

- **任务编号**：`20270101_us_equity_spot_486405_fix`
- **仲裁日期**：`2027-01-01`
- **依据报告**：`03_GLOBAL_REVIEW_ELDER_R2.md`（独立洁净室老法师 R2 裁决：`退回返工`，`P0=2, P1=3, P2=1`；已知延期 `P2-01` 单独披露）
- **对应规格**：`01_SPEC.md` **v2.2 冻结版**（已增补第 6 节零表结构 `bot/storage/state_db.py` 授权）
- **返工目标**：全新可写 Codex `dev` **S3 R1** 一次性闭环全部 **5 项阻断（2 P0 + 3 P1）+ 1 项 P2**

---

## 1. 仲裁总览

| 编号 | 级别 | 问题摘要 | 涉及文件 | 裁决 |
|---|---|---|---|---|
| `P0-01` | P0 | 买前 Funding 钱包缺行时仍把存量仓误记为新增买入成交 | `bot/exchange/binance_equity_spot.py` | 必须修复 |
| `P0-02` | P0 | 并发 `/flatten` 抵扣仅限引擎 A，导致 `CORE`/`B` 已卖持仓复活且晚到反手卖单缺流水 | `bot/storage/state_db.py`、`bot/runner.py` | 必须修复（v2.2 已授权） |
| `P1-04` | P1 | 锁定残仓保护未跨越未决卖单终态及移损/全平独立事务，低名义锁定余额被误关仓 | `bot/exchange/binance_equity_spot.py`、`bot/runner.py`、`bot/storage/state_db.py` | 必须修复（v2.2 已授权） |
| `P1-06` | P1 | 非零 `breaker_core_target_mult` 在终态恢复后按剩余仓位重复减半 | `bot/runner.py` | 必须修复 |
| `R2 新增 P1` | P1 | 第二档明确 4xx 拒单后首次入账前中断，残留无法自动解除的 `UNKNOWN` 预留 | `bot/exchange/binance_equity_spot.py`、`bot/runner.py` | 必须修复 |
| `P2-02` | P2 | 极大股数（如 `67108864.00000019`）引擎 B 原生止盈委托数量经浮点回转向上进位 | `bot/exchange/binance_equity_spot.py` | 同步修复 |
| `P2-01` | 已知延期 | `bot/notify/telegram_bot.py` 异步队列满 200 条关键告警时普通建议可能被丢弃 | `bot/notify/telegram_bot.py` | 继续延期（禁改） |

---

## 2. 逐项强制返工指令与必补测试

### 2.1 `P0-01` 买前钱包缺行禁止钱包差额补记

- **位置**：`bot/exchange/binance_equity_spot.py` `open_position_with_protection()` 内 `wallet_increase()`（`L2421-2432`）。
- **精确要求**：
  - 当 `pre_bal is None or not pre_bal[2]`（买前 Funding 钱包无明确标的持仓行）时，记录 `WARNING` 日志并**直接返回 `Decimal(0)`**，不再调用额外钱包查单，彻底杜绝将既有存量误记为新成交（同时覆盖即时补记与二档换档前补记）。
  - 订单若为非终态（`NEW`/`UNKNOWN`），继续由既有 `st_final not in terminal` 分支中止二档并保留 `pending_buy` 防重，绝不以不可信缺失基线编造买单成交。
- **必补测试**（`bot/tests/test_equity_spot_486405_fix.py`）：
  1. 买前 `MISSING`、实际存量分别 **小于 / 等于 / 大于** 本次委托量（存量 10，委托 5 / 10 / 15）：即时 `NEW` 零成交 + 买后钱包恢复 10，断言零虚假成交且保留未决；随后转 `CANCELED` 零成交并连续重启两次，断言本地持仓严格保持 `10`、未决清空、无虚假流水。
  2. 完整 `run_market_open()` 两档买入（原持仓 10、首档 `CANCELED` 成交 4、买后钱包 14、二档 0 成交），断言最终本地持仓严格为 `14`（绝非 `24`），无虚假流水。

### 2.2 `P0-02` 并发 `/flatten` 抵扣覆盖全部引擎 + 晚到反手卖单同事务落流水

- **位置**：
  - `bot/storage/state_db.py`（v2.2 第 6 节已授权）：
    - `_credit_flatten_in_tx()`（`L1379-1396`）：移除 `and rec.get("engine") == "A"` 限制，使并发 `/flatten` 超出本地持仓的成交按时间顺序抵扣同标的任意引擎（`A`/`B`/`C`/`CORE`）未决买单；单条容量计算取 `max(float(rec.get("qty") or 0.0), float(rec.get("leg_qty") or 0.0))`。
    - `apply_initial_buy_fill_atomic()`（`L1457-1499`）：新增可选参数 `reverse_sell: Optional[Dict[str, Any]] = None`。在同一 `BEGIN IMMEDIATE` 事务内（位于 `idem` 幂等判重之后），当 `reverse_sell` 非空且 `qty > 0` 时原子写入对应 `CLOSE` / `MANUAL_EXIT` 流水（幂等键 `US_LATE_CLOSE:{pos.symbol}:{pos.entry_date}:{pending_key or order_ref}`）。
  - `bot/runner.py`：
    - `_close_late_buy()`（`L2180-2228`）：使用 `Decimal` 计算 `remaining`；`keep` 判定同时尊重 `self._sell_protect_remainder(res)`；当 `closed > 0` 时构造 `reverse_sell`（包含 `qty=closed`、`price=res.avg_price or pos.entry_price`、`expected_price=bid1 or pos.entry_price`、`fee=self._estimate_leg_fee((res.avg_price or pos.entry_price) * closed)`、`note="全平期间晚到买入保护性反手平仓"`）传给 `apply_initial_buy_fill_atomic()`，使买单 `OPEN` 与保护性反手卖单 `CLOSE` 同事务落库。
    - `_buy_core_position()`（`L2295-2328`）与 `_run_market_open_locked()` 卫星开仓入账处（`L4489-4550`）：将 `self._flatten_epoch != flatten_epoch_before` 检查移入 `with self._op_lock:` 紧邻 `apply_initial_buy_fill_atomic()` 之前，消除检查 `_flatten_epoch` 与加锁入账之间的 TOCTOU 竞争窗口；若锁内发现 `epoch` 已变，立即释放 `_op_lock` 并转入 `_close_late_buy()`。
- **必补测试**：
  - 双线程交错覆盖 `CORE` 与 `B` 四种场景：① 单档 5 股未到账、全平后到账；② 首档 4 股已到账、二档 1 股晚到；③ 单档 5 股已到账、首次记账前全平；④ 两档共 5 股已到账、首次记账前全平。
  - 每种场景重启两次后断言：最终钱包 `0`、本地无 `OPEN`、未决买单清空、`execution_fills` 中 `OPEN` 总量 `= 5`、`CLOSE` 总量 `= 5`（其中场景 ② 精确包含 `4 + 1` 两笔 `CLOSE` 流水）。

### 2.3 `P1-04` 锁定残仓保护跨越未决卖单终态与移损/全平事务

- **位置**：
  - `bot/exchange/binance_equity_spot.py`：
    - `close_position_protective()`（`L2725-2885`）：精确区分外部锁定股数 `ext_locked_d` 与本单自身挂单锁定：
      - 卖前 `bal` 与 `486405` 重查 `retry_bal`：`ext_locked_d = max(ext_locked_d, bal[1])`；
      - 卖后 `cur_bal`（`L2869`）：若 `status not in terminal`，本单自身锁定 `order_locked = max(Decimal(0), rem - Decimal(str(last_fill)))`，仅将超出部分 `max(Decimal(0), cur_bal[1] - order_locked)` 计入 `ext_locked_d`；若 `status in terminal`，全部 `cur_bal[1]` 计入 `ext_locked_d`；
      - 计算 `protect_remainder = bool(ext_locked_d > Decimal("1e-7") or (cancel_unconfirmed and orig_rem > 1e-7))`，写入返回对象动态属性 `res._protect_remainder = protect_remainder`（**严禁改动 `bot/core/models.py`**）；
      - `replace_stop_loss_atomic()`（`L2690-2705`）透传 `res._protect_remainder = getattr(close_res, "_protect_remainder", False)`；
      - `is_partial = pending or protect_remainder or (filled > 0 and self._is_tradable_rem(orig_rem, bid, spec))`。
  - `bot/runner.py`：
    - 新增静态辅助 `_sell_protect_remainder(res) -> bool`：若 `hasattr(res, "_protect_remainder")` 则返回其布尔值，否则兼容单测直接构造的 `bool(getattr(res, "is_partial", False) and not SopBotEngine._sell_pending(res))`；
    - `_track_pending_sell()`（`L2974-2988`）与 `_record_trail_result()`（`L3644-3654`）在持久化未决卖单记录中写入 `"protect_remainder": self._sell_protect_remainder(res)`；
    - `flatten_all_positions()`（`L4817`）调用 `apply_manual_flatten_atomic()` 时传入 `protect_remainder=self._sell_protect_remainder(res)`；
    - `_reconcile_pending_sell_orders()`（`L3060-3123`）：确认终态后取 `protect = bool(rec.get("protect_remainder"))`。若 `not protect` 且存在本地 `OPEN` 持仓且扣减 `delta` 后的剩余量 `> 1e-8` 并落在低名义/低于 `min_qty` 残尘区，且 `self.broker` 具备 `_get_funding_symbol_balance`，则在锁外做一次快速只读复核 `bal = self.broker._get_funding_symbol_balance(sym, fast=True)`，若 `bal is not None and bal[2] and bal[0] + bal[1] > Decimal("1e-7")` 则置 `protect = True`（注意：正常 `<= 1e-8` 精度残尘**零额外 API 调用**，不得破坏既有测试 `side_effect` 序列）；
    - 将 `protect` 传入全部 4 条终态路径：① `_apply_trail_sell(..., protect_remainder=protect)` → `apply_us_trail_atomic(..., protect_remainder=protect)`；② `apply_manual_flatten_atomic(..., protect_remainder=protect)`；③ 常规 `delta > 1e-8` 分支 `ExecutionResult(..., is_partial=(protect and (Decimal(str(pos.qty)) - Decimal(str(delta))) > Decimal("1e-8")))`；④ `delta <= 1e-8` 分支（`L3116-3121`）：仅在 `pos.qty <= 1e-8` 或（`not protect` 且满足低名义/低最小量条件）时才 `mark_position_closed(sym)`。
  - `bot/storage/state_db.py`（v2.2 第 6 节已授权）：
    - `apply_manual_flatten_atomic()` 与 `apply_us_trail_atomic()` 按 v2.2 第 6 节新增 `protect_remainder: bool = False` 并在 `protect` 为真时禁止关仓低名义锁定残仓。
- **必补测试**：
  - 10 股 @ `$100`（`min_notional=$5`），`free=9.98, locked=0.02`：
    - `NEW` 首次累计成交 `0 / 4 / 9.98` 转终态 `FILLED 9.98`（覆盖常规平仓、收盘移损 `apply_us_trail_atomic`、`/flatten` 全平、以及熔断锁存场景）：均保留 `0.02` 股 `OPEN`、看门狗零孤儿仓、熔断 `breaker_core_done == "0"`。
    - 即时终态 `FILLED 9.98`（收盘移损与 `/flatten`）同样保留 `0.02` 股 `OPEN`。
  - 对照验证 QQQ `8.61721913`（`free=8.617219126, locked=0`）经过 `NEW 0 -> FILLED 8.61721912` 后正常关仓（残尘 `1e-8 <= 1e-8`，不被本单自身挂单锁定误拦）。

### 2.4 `P1-06` 非零熔断保留比例固定绝对目标股数

- **位置**：`bot/runner.py` `_apply_breaker_core_action()`（`L2493-2519`）、`_ensure_breaker_core_liquidated()`（`L2520-2576`）及 4 处熔断状态初始化/重置（`L875`, `L3575`, `L4158`, `L4965`）。
- **精确要求**：
  - 新增 `bot_state` 状态键 `breaker_core_target_qty`（零表结构变化）。
  - 3 处新锁存熔断位置（`_check_probation_relatch` `L875`、`run_watchdog` `L3575`、`_run_market_open_locked` `L4158`）与 `/resume` 解除位置（`L4965`）均清空 `breaker_core_target_qty = ""`。
  - `_apply_breaker_core_action()` 中，当 `target_mult > 0.001` 时：在 `_op_lock` 内读取 `breaker_core_target_qty`；为空或无效时按当前 `core_pos.qty` 计算固定绝对目标 `target_keep_d = Decimal(str(core_pos.qty)) * Decimal(str(max(0.0, target_mult)))`，仅当 `not dry_run` 时持久化至 `breaker_core_target_qty`（`f"{target_keep_d:.9f}"`）；否则复用已持久化值。
  - 卖出量按 `sell_qty_d = max(Decimal("0"), Decimal(str(core_pos.qty)) - target_keep_d)` 与 `spec.step_size` 向下取整；当 `target_mult > 0.001` 且 `sell_qty < spec.min_qty` 时返回 `{"action": "BREAKER_CORE_TARGET_MET", "symbol": core_sym, "target_qty": float(target_keep_d), "remaining_qty": core_pos.qty}`（绝不再对剩余仓位重复乘 `target_mult`）。
  - `_ensure_breaker_core_liquidated()` 中 `complete` 条件包含 `act in ("BREAKER_HOLD_CORE", "BREAKER_CORE_TARGET_MET")` 或 `remaining <= 0` 或（`target_mult > 0.001` 且 `act == "SELL"` 且 `res.get("target_met")`）；一旦 `done=True`，同时清空 `breaker_core_target_qty = ""`。默认 `target_mult = 0.0` 仍严格要求 `remaining <= 0`。
- **必补测试**：
  - `breaker_core_target_mult = 0.5`，初始 10 股：
    1. 首笔卖 5 回报 `NEW`（分别覆盖累计 5 和累计 0）→ 重启 → 终态 `FILLED 5` → 再跑两轮看门狗，断言零额外卖出、最终持仓精确 `5` 股、`breaker_core_done == "1"`、`breaker_core_target_qty == ""`。
    2. 首笔仅部分成交 2 股（`CANCELED`）→ 下轮看门狗仅补卖精确 `3` 股（绝非 `8 * 0.5 = 4`），最终持仓精确 `5` 股。
    3. `/resume` 后新建仓 20 股再次触发熔断，重新锚定目标为 `10` 股。

### 2.5 `R2 新增 P1` 第二档明确拒单持久化终态证据防死锁预留

- **位置**：`bot/exchange/binance_equity_spot.py`（`L2517-2528`）与 `bot/runner.py`（`L565-660`）。
- **精确要求**：
  - `open_position_with_protection()` 中，当 `_place_equity_order` 抛出**确定性拒单**（`_from_disclaimer` 或 `BinanceAPIError` 且 `400 <= http_status < 500` 且 `not _is_unknown_outcome_api_error(exc)`）时，在调用 `on_order_settled(cid)` **之前**，若 `on_order_submitted is not None`，先持久化明确拒单证据：`on_order_submitted({**intent, "order_id": "", "qty": 0.0, "reserved_notional": 0.0, "status": "REJECTED", "rejected_unsubmitted": True})`（异常仅记 `WARNING`，不掩盖后续流程）；随后照常调用 `on_order_settled(cid)`。
  - `Runner._reconcile_pending_buy_orders()`（`L568-579`）中，当 `not oid` 且 `str(rec.get("status") or "").upper() == "REJECTED"` 且 `bool(rec.get("rejected_unsubmitted"))` 时，直接视作终态 `st_u, fq, apx = "REJECTED", 0.0, 0.0`（跳过 `_find_submitted_order` 与 `still_pending`），流转至下方原子入账 `apply_pending_buy_fill_atomic(..., partial=False)`（存在 `prior_filled_qty` 时同事务登记前档并删除该未决记录；无前档增量时走 `patch_pending_buy(key, None, expected=rec)` 清除记录）。
  - 真实未知结果提交（HTTP 502、超时、`http_status=None`、`SUBMITTING`/`SUBMIT_UNKNOWN`）**绝不**设置 `rejected_unsubmitted`，重启后继续登记前档并保留未决防重。
- **必补测试**：
  - 首档成交 4 股，二档 1 股明确返回 HTTP 400 `486405`，在 `BEFORE INSERT ON execution_fills` 注入 SQLite 中断 → 连续重启两次：验证持仓精确 `4` 股、流水分类 `CORE`/`ENTRY` 各 1 条、未决买单清空、预留 `0`、`_can_submit_new_buy() == True`。
  - 对照验证二档超时/HTTP 502 时仍登记前档 4 股且保留 `UNKNOWN` 未决防重（`_can_submit_new_buy() == False`）。

### 2.6 `P2-02` 极大股数引擎 B 原生止盈委托精确 `Decimal` 数量

- **位置**：`bot/exchange/binance_equity_spot.py` `_poll_order_detail()`（`L2195-2224`）与 `open_position_with_protection()`（`L2408-2655`）。
- **精确要求**：
  - `_poll_order_detail()` 解析 `raw_qty` 时同步用 `Decimal(str(raw_qty))` 保留精确十进制最大成交量 `filled_qty_d`，写入实例懒初始化字典 `cache = self.__dict__.setdefault("_last_polled_fill_decimal", {})`（超 64 条时清理旧键，兼容绕过 `__init__` 的测试替身），对外保持 `(str, float, float)` 原返回签名。
  - `open_position_with_protection()` 同步维护 `filled_total_d = Decimal("0")`：每档取回 `fq` 后优先取 `cache.pop(str(oid), None)` 中与 `fq` 匹配的精确 `Decimal`（若单测直接 mock `_poll_order_detail` 导致 `Decimal(str(fq)) > leg_rem` 但 `float(leg_rem) == fq`，也按 `leg_rem` 精确还原避免 binary64 进位），同样应用 `Decimal("5e-9")` 进位截断并累加至 `filled_total_d`。
  - 引擎 B 原生止盈单（`L2643-2652`）改传 `qty=_floor_decimal(filled_total_d, step_d)`（**严禁改变 `tp_px` 止盈价格公式**）。
- **必补测试**：
  - 引擎 B 买入委托 `67108864.00000019` 股，订单详情原始 JSON 返回 `filledQty="67108864.00000019"`，断言止盈卖单实际序列化数量严格为 `"67108864.00000019"`（绝非 `"67108864.0000002"`），且止盈价格公式保持不变。

---

## 3. 允许改动范围与禁改红线

- **允许修改生产源码**：`bot/exchange/binance_equity_spot.py`、`bot/runner.py`、`bot/storage/state_db.py`（仅限 v2.1 第 5 节 + v2.2 第 6 节授权内容）。
- **允许修改测试**：`bot/tests/test_equity_spot_486405_fix.py`（仅在确实需要适配兼容性且**严禁削弱任何原有断言**时，方可最小化修改 `01_SPEC.md` 第 2 节列出的 6 个既有测试文件）。
- **严禁触碰**：`bot/core/models.py`、`bot/core/portfolio.py`、`bot/core/strategy_*.py`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`bot/notify/telegram_bot.py`、`bot/tests/test_slippage_and_yield_attribution.py`、`pine/`、`backtest/`、`bot/config/*.yaml`、`backups/`、`.env*`、`.agents/`、`GEMINI.md`；严禁 `git commit` / `git push` / 修改生产 VPS。
- **沙盒测试约束**：Codex 沙盒内仅运行快速精准单测（跳过需 TCP loopback 的全量回归，交由主 VM 沙盒外执行 `ACCEPT1` + `ACCEPT2`）。
