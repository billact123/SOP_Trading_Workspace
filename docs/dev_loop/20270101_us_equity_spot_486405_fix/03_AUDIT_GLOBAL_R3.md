# 全局终审 R3 仲裁与 S5 R1 终局收口派单（`03_AUDIT_GLOBAL_R3.md`）

- **任务编号**：`20270101_us_equity_spot_486405_fix`
- **仲裁日期**：`2027-01-01`
- **依据报告**：`03_GLOBAL_REVIEW_ELDER_R3.md`（独立洁净室老法师 R3 裁决：`退回返工`，`P0=0, P1=2, P2=1`；已知延期 `P2-01` 单独披露）
- **对应规格**：`01_SPEC.md` v2.3 冻结版（本轮**无需修改**规格书与 `bot/storage/state_db.py`）
- **返工目标**：全新可写 Codex `dev` **S5 R1** 一次性闭环剩余 **2 项 P1 + 1 项 P2**

---

## 1. 仲裁总览

| 编号 | 级别 | 问题摘要 | 涉及文件 | 裁决 |
|---|---|---|---|---|
| `R3-P1-01` | P1 | 卖前钱包快查缺行时跳过卖后余额复核，叠加 `9.99/10` 临界部分成交导致真实锁仓被误核销 | `bot/exchange/binance_equity_spot.py` | 必须修复 |
| `R3-P1-02` | P1 | `get_exchange_positions()` 在跨行汇总锁定量前提前过滤单行 `<= 1e-8`，致微量跨行锁定被漏掉 | `bot/exchange/binance_equity_spot.py` | 必须修复 |
| `R3-P2-01` | P2 | 半仓熔断低名义缺口（`< min_notional`）在即时成交与未决终态恢复间完成判据不一致 | `bot/runner.py` | 同步修复（Neon 正式拍板） |
| `P2-01` | 已知延期 | `bot/notify/telegram_bot.py` 异步队列满 200 条关键告警时普通建议可能被丢弃 | `bot/notify/telegram_bot.py` | 继续延期（禁改） |

---

## 2. 逐项精确修复要求

### 2.1 `R3-P1-01` 分离卖后锁仓证据读取与钱包差额成交补记

- **位置**：`bot/exchange/binance_equity_spot.py:2895-2907`（`close_position_protective()`）。
- **要求**：
  1. 将外层条件由：
     ```python
     if (rem - Decimal(str(last_fill))) > _ORDER_GRID and baseline_found:
     ```
     改为：
     ```python
     if (rem - Decimal(str(last_fill))) > _ORDER_GRID:
     ```
  2. 读取 `cur_bal = self._get_funding_symbol_balance(symbol, fast=True)` 后，只要 `cur_bal is not None and cur_bal[2]`，**始终**更新外部锁定证据：
     ```python
     order_locked = max(Decimal(0), rem - Decimal(str(last_fill))) if status not in terminal else Decimal(0)
     ext_locked_d = max(ext_locked_d, cur_bal[1] - order_locked)
     ```
  3. **仅在**内部嵌套 `if baseline_found:` 时执行钱包差额成交补记（保持原有 `baseline_qty - current - (Decimal(str(filled)) - baseline_filled)` 与 `zero_terminal` 逻辑），严禁在缺失卖前基线时伪造成交。
  4. 满量成交（`rem - Decimal(str(last_fill)) <= _ORDER_GRID`）与一格以内精度残尘保持**零额外钱包查询**。

### 2.2 `R3-P1-02` `get_exchange_positions()` 改用 `Decimal` 先按标的汇总再过滤

- **位置**：`bot/exchange/binance_equity_spot.py:648-688`。
- **要求**：
  1. 将 `qty_by_sym`、`locked_by_sym` 改为 `Dict[str, Decimal]`；使用安全十进制解析辅助函数（`None`/`""` 视作 `Decimal(0)`，兼容整数/浮点/字符串字段），逐行解析 `free`、`locked`、`freeze` 并计算 `locked_freeze_d = locked_d + freeze_d`、`qty_d = free_d + locked_freeze_d`。
  2. **移除**汇总前的 `if qty <= 1e-8: continue`，仅跳过 `qty_d <= 0`（或非有限负值），将同标的所有有效行先累加至 `qty_by_sym[internal]` 与 `locked_by_sym[internal]`。
  3. 汇总完成后再执行过滤：
     - `if qty_d <= Decimal("1e-7"): continue`
     - `qty = float(qty_d)`
     - `if px > 0 and qty * px < 0.50 and locked_by_sym.get(sym, Decimal(0)) <= Decimal("1e-7"): continue`
     （严格使用 `Decimal("1e-7")` 边界比较，杜绝跨行微量锁定与 binary64 浮点误差。）

### 2.3 `R3-P2-01` 统一非零熔断目标低名义缺口的完成判据

- **Neon 正式拍板**：
  - 当 `target_mult > 0.001` 时，若相对固定绝对保留目标 `target_keep_d` 的剩余待卖缺口低于 `spec.min_qty` 或按实时买一价低于 `spec.min_notional`，在物理上已无法在币安挂单；**即时成交与未决终态恢复两条路径统一判定为 `BREAKER_CORE_TARGET_MET`**，置 `breaker_core_done = "1"`、清空 `breaker_core_target_qty = ""`。
  - 默认清零模式（`target_mult <= 0.001`）继续严格要求 `remaining <= 0`，**绝不**因 `below_minimum` 提前完成熔断。
- **位置**：`bot/runner.py:2540-2645`（`_apply_breaker_core_action()` 与 `_run_breaker_core_liquidation()`）。
- **要求**：
  - 在 `_apply_breaker_core_action()` 中准备 `local_fail = failure_info if failure_info is not None else {}` 并传给 `self._sell_core_position(..., failure_info=local_fail)`。
  - 若返回值 `res is None` 且 `target_mult > 0.001` 且 `local_fail.get("code") == "below_minimum"`，则返回：
    ```python
    return {
        "action": "BREAKER_CORE_TARGET_MET",
        "symbol": core_sym,
        "target_qty": float(target_keep_d),
        "remaining_qty": core_pos.qty,
    }
    ```
  - `_run_breaker_core_liquidation()` 中既有 `complete` 已包含 `"BREAKER_CORE_TARGET_MET"`，自然置 `breaker_core_done = "1"`、清空 `breaker_core_target_qty = ""` 且不发失败告警。

---

## 3. 必补交叉回归测试（`bot/tests/test_equity_spot_486405_fix.py`，`test_s5_*`）

1. **`test_s5_missing_or_error_pre_balance_still_protects_post_sell_lock`**：
   - 覆盖卖前快查缺行（`MISSING`）及卖前异常（`None`），叠加 `9.99/10` 股 `CANCELED` 后卖后钱包显示 `free=0, locked=0.01`；
   - 覆盖深熊开盘、默认熔断、收盘移损与 `/flatten` 四条路径：均保留 `0.01` 股 `OPEN`、零虚假钱包补记成交、无建议卡、待办保留、熔断 `breaker_core_done == "0"`、两轮看门狗零孤儿仓；
   - 同时对照验证满量成交（`10/10`）保持零额外卖后钱包快查。
2. **`test_s5_cross_row_decimal_lock_aggregation`**：
   - 覆盖两行同标的资产（如 `0.003999899 + locked 0.000000099` 与 `freeze 0.000000002`）合计锁定量分别为 `9.9e-8`（略低于）、`1.0e-7`（恰好等于）与 `1.01e-7`（略高于）门槛，其中至少一行总额 `<= 1e-8`；
   - 验证 `> 1e-7` 保留在 `get_exchange_positions()` 且两轮看门狗不误关仓、`breaker_core_done == "0"`；`<= 1e-7` 时过滤；未锁定 `6e-9` 残尘继续过滤。
3. **`test_s5_breaker_half_low_notional_gap_consistent_immediate_and_pending`**：
   - `breaker_core_target_mult = 0.5`、10 股 @ `$100`（`min_notional=$5`）、`free=4.99, locked=5.01`（缺口 `0.01` 股 = `$1 < $5`）；
   - 对照即时 `FILLED 4.99` 与 `NEW 0 -> FILLED 4.99` 重启恢复后两轮看门狗：最终持仓均为 `5.01`、`breaker_core_done == "1"`、`breaker_core_target_qty == ""`、零额外卖出；
   - 同时对照默认 `target_mult = 0.0` 下 `0.02` 锁仓 `below_minimum` 仍保持 `breaker_core_done == "0"`。

---

## 4. 允许范围与红线

- **唯一允许修改生产源码**：`bot/exchange/binance_equity_spot.py`、`bot/runner.py`。
- **唯一允许修改测试**：`bot/tests/test_equity_spot_486405_fix.py`。
- **本轮严禁改动**：`bot/storage/state_db.py`、`01_SPEC.md`、六个既有测试文件、`bot/core/*`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`bot/notify/telegram_bot.py`、`bot/tests/test_slippage_and_yield_attribution.py`、`pine/`、`backtest/`、`bot/config/*`、`backups/`、`.env*`、`.agents/`、`GEMINI.md`；严禁 `git commit` / `git push` / 修改 VPS。
