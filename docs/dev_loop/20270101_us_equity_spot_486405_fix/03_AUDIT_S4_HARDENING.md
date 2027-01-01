# 终审预检深度边界收口派单（`03_AUDIT_S4_HARDENING.md` · S4 R1）

- **任务编号**：`20270101_us_equity_spot_486405_fix`
- **派单日期**：`2027-01-01`
- **来源依据**：Elder R3 首轮独立对抗内存实测日志（`logs/elder_r3.jsonl`，确认 R2 全部 6 项指定场景及 QQQ 三路径已过，同时暴露 5 处高价值边界）
- **对应规格**：`01_SPEC.md` **v2.3 冻结版**（保留第 5、6 节授权，新增第 7 节零表结构 `bot/storage/state_db.py` 授权）
- **执行轮次**：全新可写 Codex `dev` **S4 R1**（一次性靶向收口 5 项深度加固）

---

## 1. 五项靶向加固清单

| 编号 | 问题摘要 | 涉及文件 | 归因说明 |
|---|---|---|---|
| `S4-01` | 即时成交恰好达 `99.9%`（如 10 股成交 `9.99`，剩 `0.01` 锁定）跳过卖后钱包复核，造成锁仓盲区 | `bot/exchange/binance_equity_spot.py` | 卖后复核阈值过松 |
| `S4-02` | 市值 `< $0.50` 但真实被锁定（`locked+freeze > 1e-7`，如 `0.004` 股 @ `$100`）的残仓被 `get_exchange_positions()` 过滤，引发看门狗误关仓及熔断误完结 | `bot/exchange/binance_equity_spot.py` | 残尘过滤未区分锁定态 |
| `S4-03` | 引擎 A `apply_close_position_atomic()` 写锁内扣减使用浮点减法，导致 15s 止损守护在 `$5` 临界名义额产生 `0.019999999999999574` 等尾差 | `bot/storage/state_db.py` | 精度收敛遗留（v2.3 已授权） |
| `S4-04` | 晚到买入与正在收尾的 `/flatten` 并发时 `_close_late_buy()` 无短时有界等待遗留 1 股；且卖后首次入账事务崩溃时重启只补 `OPEN` 流水而丢失 `US_LATE_CLOSE` 反手 `CLOSE` 流水 | `bot/runner.py`、`bot/storage/state_db.py` | 并发收口与崩溃流水原子性（v2.3 已授权） |
| `S4-05` | `run_market_open()` 与 `run_watchdog()` 并发触发半仓熔断（`breaker_core_target_mult=0.5`）时重复卖出两笔各 5 股且重复发卡（基线 `08341f2` 亦复现） | `bot/runner.py` | 熔断收敛缺少进程内互斥锁 |

---

## 2. 逐项精确修复要求

### 2.1 `S4-01` 卖后钱包锁仓复核阈值精确化

- **位置**：`bot/exchange/binance_equity_spot.py:2893`（`close_position_protective()`）。
- **要求**：将：
  ```python
  if Decimal(str(last_fill)) < rem * Decimal("0.999") and baseline_found:
  ```
  改为：
  ```python
  if (rem - Decimal(str(last_fill))) > _ORDER_GRID and baseline_found:
  ```
- **预期效果**：10 股委托成交 `9.99`（`CANCELED`、剩 `0.01` 股锁定）会触发卖后钱包复核并置 `protect_remainder=True`；`100%` 成交（`rem - last_fill == 0`）仍零额外查单。

### 2.2 `S4-02` `get_exchange_positions()` 保留真实锁定残仓

- **位置**：`bot/exchange/binance_equity_spot.py:655-685`。
- **要求**：
  - 遍历钱包行时同步累加 `locked_by_sym[internal] = locked_by_sym.get(internal, 0.0) + locked_freeze`（其中 `locked_freeze = float(r.get("locked", 0.0) or 0.0) + float(r.get("freeze", 0.0) or 0.0)`）。
  - 将 `L675` 过滤条件改为：
    ```python
    if px > 0 and qty * px < 0.50 and locked_by_sym.get(sym, 0.0) <= 1e-7:
        continue
    ```
- **预期效果**：QQQ `6e-9` 等 `<= 1e-7` 精度残尘与未锁定 `< $0.50` 残尘继续被过滤；真实被交易所锁定（`> 1e-7`，如 `0.004` 股 @ `$100`）的持仓保留在返回值中，防止看门狗误判空仓关仓和误置 `breaker_core_done = "1"`。

### 2.3 `S4-03` 引擎 A 通用平仓事务精确十进制扣减

- **位置**：`bot/storage/state_db.py`（v2.3 第 7 节已授权）。
- **要求**：
  - `apply_close_position_atomic()`（`L1855`）：将 `remaining_qty = max(0.0, float(row["qty"]) - qty)` 改为 `remaining_qty = max(0.0, float(Decimal(str(row["qty"])) - Decimal(str(qty))))`。
  - 同步移除 `apply_manual_flatten_atomic()` 与 `apply_us_trail_atomic()` 中因修复前浮点重算而加的冗余二次 `UPDATE positions SET qty=? WHERE symbol=? AND status='OPEN'` 语句。

### 2.4 `S4-04` 晚到买入有界等待收口 + 反手卖出崩溃恢复流水

- **位置**：`bot/runner.py`（`_close_late_buy()`）与 `bot/storage/state_db.py`（`apply_initial_buy_fill_atomic()`、`apply_pending_buy_fill_atomic()`，v2.3 第 7 节已授权）。
- **要求**：
  1. **短时有界等待**：`_close_late_buy()` 调用 `self._try_begin_symbol_exit(sym)` 首次返回 `False` 时，在短 `_op_lock` 内检查若 `sym in self._active_exit_syms` 且 `sym not in pending_sells` 且 `"_corrupt" not in pending_sells`，则以 `0.02s` 间隔有界重试获取退出权（总超时 `1.0s`）；若存在未决卖单或记录损坏则立即放弃等待，避免死锁。
  2. **崩溃恢复反手流水**：
     - `_close_late_buy()` 当 `closed > 0` 构造 `reverse_sell`（含幂等键 `US_LATE_CLOSE:{pos.symbol}:{pos.entry_date}:{pending_key or order_ref}`、价格、期望价、数量、手续费、备注、`engine=pos.engine`、`trade_date=pos.entry_date`）；
     - 若 `pending_key` 存在且 `settled > 0` 且 `reverse_sell` 非空，在调用 `apply_initial_buy_fill_atomic()` 前通过 `self.db.patch_pending_buy(...)` 将 `"late_closed_qty"` 与 `"pending_reverse_sell"` 一并持久化（注意若 `pending_reverse_sell` 已存在且非同一笔或需累计，保留并按合理语义不重复记账——最简单稳妥是在该单上记录单个 `reverse_sell` 字典，键 `idempotency_key` 保证幂等）；
     - `apply_initial_buy_fill_atomic()`：保留兼容直接传入 `reverse_sell` 参数或从 `order.pop("pending_reverse_sell", None)` 读取（二者择一去重，仅当有值且 `qty > 0` 时写 `CLOSE` / `MANUAL_EXIT` 流水）；
     - `apply_pending_buy_fill_atomic()`：在 `BEGIN IMMEDIATE` 内 `rev = rec.pop("pending_reverse_sell", None)`，若非空且 `qty > 0`，同一事务内调用 `self.record_execution_fill(..., _conn=conn)` 写入 `CLOSE` / `MANUAL_EXIT` 流水（沿用同一幂等键 `US_LATE_CLOSE:...`）。注意：若 `rev` 写入失败（如触发器注入），整个事务回滚，`pending_reverse_sell` 与 `pending_buy` 均完整保留，待下次重启重试一次补齐 `OPEN` 与 `CLOSE` 两笔流水。

### 2.5 `S4-05` 并发开盘与看门狗半仓熔断互斥防重卖

- **位置**：`bot/runner.py`（`SopBotEngine.__init__` 与 `_ensure_breaker_core_liquidated()`）。
- **要求**：
  - 在 `SopBotEngine.__init__` 中初始化 `self._breaker_core_lock = threading.Lock()`；在 `_ensure_breaker_core_liquidated()` 中使用 `lock = self.__dict__.setdefault("_breaker_core_lock", threading.Lock())`（兼容绕过 `__init__` 的测试对象）。
  - 当 `not dry_run` 时，全程持有 `lock`（锁序严格为 `_breaker_core_lock -> _op_lock`，绝不在持有 `_op_lock` 时获取 `_breaker_core_lock`，且不与其他模块形成环路）；
  - 进入 `lock` 后先在短 `_op_lock` 内检查 `if self.db.get_state("breaker_core_done", "0") == "1": return {"action": "BREAKER_CORE_ALREADY_DONE", "symbol": core_sym}`，防止并发后到线程重复卖出或重复发送活期建议卡。

---

## 3. 必补单测矩阵（`bot/tests/test_equity_spot_486405_fix.py`，`test_s4_*`）

1. **`test_s4_999_pct_fill_triggers_lock_protection`**：10 股委托成交 `9.99`（`CANCELED`、`0.01` 股锁定），验证常规平仓、`/flatten`、收盘移损、熔断四路径均触发卖后复核并保留 `0.01` 股 `OPEN`、看门狗零孤儿仓、熔断 `breaker_core_done == "0"`。
2. **`test_s4_sub_50c_locked_remainder_retained_in_positions`**：`get_exchange_positions()` 保留 `0.004` 股 @ `$100`（`$0.40 < $0.50` 且 `locked=0.004`），同时继续过滤 `6e-9` 未锁定残尘；验证看门狗连续两轮不误关仓、`breaker_core_done == "0"`。
3. **`test_s4_engine_a_decimal_close_guard`**：15s 止损守护平 `9.98/10` 股 @ `$250` 与 `0.65/0.7` 股 @ `$100` 后持仓精确等于 `0.02` / `0.05`（无浮点下偏）；解锁后下轮立即成功卖出收尾。
4. **`test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill`**：
   - 覆盖 `CORE` 与 `B` 在 `/flatten` 卖单刚成交尚未释放退出权时二档 1 股晚到，验证 `_close_late_buy()` 有界等待后收口清零（钱包 `0`、无 `OPEN`、`CLOSE=4+1=5`）；
   - 覆盖反手卖出后在 `US_LATE_CLOSE` 写入时注入 SQLite 中断，验证整笔回滚并在连续两次重启后自动补齐 `OPEN=5` 与 `CLOSE=4+1=5`、无 `OPEN`、无未决。
5. **`test_s4_concurrent_breaker_half_sells_once_and_sends_one_card`**：`breaker_core_target_mult = 0.5`、初始 10 股，`run_market_open()` 与 `run_watchdog()` 双线程并发触发半仓熔断，断言仅卖出 1 笔 `5` 股、仅发 1 张活期建议卡、最终持仓精确 `5` 股、`breaker_core_done == "1"`、`breaker_core_target_qty == ""`。

---

## 4. 允许范围与红线

- **唯一允许修改生产源码**：`bot/exchange/binance_equity_spot.py`、`bot/runner.py`、`bot/storage/state_db.py`（严格限于 v2.1/v2.2/v2.3 授权）。
- **唯一允许修改测试**：`bot/tests/test_equity_spot_486405_fix.py`（若无兼容冲突勿动既有 6 个测试文件；严禁削弱任何既有断言）。
- **严禁触碰**：`bot/core/models.py`、`bot/core/portfolio.py`、`bot/core/strategy_*.py`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`bot/notify/telegram_bot.py`、`bot/tests/test_slippage_and_yield_attribution.py`、`pine/`、`backtest/`、`bot/config/*.yaml`、`backups/`、`.env*`、`.agents/`、`GEMINI.md`；严禁 `git commit` / `git push` / 修改 VPS。
