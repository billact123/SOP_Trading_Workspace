# 全局架构师审计与返工单（第 5 轮 → 第 6 轮统一根治闭环）

- **任务编号**：`20261222_a1_us_150_prod`（分支 `feat/a1-us-150-prod`，基线 `719b40f`，当前提交 `4eebce0`）
- **审计依据**：老法师第 5 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R5.md](03_GLOBAL_REVIEW_ELDER_R5.md)
- **本轮边界（严格遵循方案 A）**：单进程、单实例实盘模型，**严禁重新引入重型回执重放状态机**，严禁修改加密文件、初始止损、定仓规则、`H1_US`、`core_sweep`、15 秒守护触发条件、`.env*` 或 `backups/`。本轮仅针对 R5 剩余 3 项 `P1`（`P1-01 / P1-02 / P1-03`）做统一根因闭环。

---

## 一、必须闭环的 3 项 `P1` 阻塞问题（统一根因修复）

### 1. `P1-02`　第二档持续非终态期间，首档已确认成交立即入账受 15 秒止损守护
- **根因**：`_reconcile_pending_buy_orders()` 在 `st_u not in terminal` 时直接 `continue`，导致 `prior_filled_qty` 只能等末档取得终态才入账，期间已确认的 4 股无本地 `OPEN` 持仓，15s 止损守护无法触发。
- **靶向修改**：
  1. `bot/storage/state_db.py`：新增单事务原子方法 `apply_pending_buy_prior_fill_atomic(key, expected_order, trade_date, fee_usdt, fallback_name) -> bool`：
     - 在 `BEGIN IMMEDIATE` 事务内复核 `orders.get(key) == expected_order`；
     - 读取 `prior_qty = float(rec.get("prior_filled_qty") or 0.0)`、`prior_px = float(rec.get("prior_fill_price") or 0.0)`、`late_closed = float(rec.get("late_closed_qty") or 0.0)`；
     - 若 `prior_qty <= 1e-8` 或 `prior_px <= 0` 返回 `False`；
     - 消耗已平抵扣：`used_late = min(prior_qty, max(0.0, late_closed))`，`net_prior = prior_qty - used_late`；
     - 若 `net_prior > 1e-8`，构造 `PositionRecord`（携带 `entry_atr`、`initial_sl`、`cur_sl = max(initial_sl, trail_sl)`、`peak_fav = max(prior_px, trail_peak)`、`trail_date`）并调用 `_merge_buy_in_tx(conn, pos)` 立即建仓/合仓；
     - 插入幂等买入流水（`idempotency_key = f"US_BUY_PRIOR:{sym}:{key}"`，数量 `prior_qty`，价格 `prior_px`）；
     - **保留 `orders[key]` 未决挂单本身**（维持买入门禁与末档追踪），但原子清除 `prior_filled_qty` 与 `prior_fill_price`，并更新 `late_closed_qty = max(0.0, late_closed - used_late)`（若为 0 可清除该键），防后续末档终态重复抵扣！
  2. `bot/runner.py`：
     - `_reconcile_pending_buy_orders()`（约第 507–514 行）：在 `st_u not in terminal` 分支中，若 `float(rec.get("prior_filled_qty") or 0.0) > 1e-8` 且 `sym not in self._active_exit_syms`，先调用 `apply_pending_buy_prior_fill_atomic(...)`（成功后 `_position_version += 1` 并刷新 `rec` 快照），再继续将更新后的 `rec` 留在 `still_pending`；
     - 在 `run_market_open()` 调用 `_call_open_position_with_budget` 的异常捕获路径中，若该标的新产生含 `prior_filled_qty > 1e-8` 的未决买单，立即尽力同步触发一次该标的 `apply_pending_buy_prior_fill_atomic`（或复核），避免在下次看门狗前出现保护空窗。

### 2. `P1-01`　人工 `/flatten` 卖出未入账股份时，原子推进未决买单 `late_closed_qty`
- **根因**：`flatten_all_positions()` 按交易所钱包实际数量卖出后，仅关闭已有本地 `pos.qty`，未把超出的未入账卖出量（来自首档 `prior_filled_qty` 或末档未记账部分成交）记入同标的未决买单的 `late_closed_qty`，导致后续买单终态补录时重建幽灵 `OPEN` 仓。
- **靶向修改**：
  1. `bot/storage/state_db.py`：提供原子辅助方法（或在现有平仓/流水写入事务内支持附加推进），在 `BEGIN IMMEDIATE` 写锁内将 `unrecorded_sold > 1e-8` 累加到同标的（`symbol == sym`）未决买单记录的 `late_closed_qty` 中（若该标的存在未决买单，按创建时间顺序累加至活动买单记录，并在写平仓记录的同一临界区内持久化）。
  2. `bot/runner.py`（`flatten_all_positions()` 约第 4565–4589 行）：当 `/flatten` 实际成交 `filled_q > 0` 时，计算 `pos_covered = min(filled_q, float(pos.qty)) if pos else 0.0` 与 `unrecorded_sold = max(0.0, filled_q - pos_covered)`；若 `unrecorded_sold > 1e-8`，同步原子累加 `unrecorded_sold` 至该标的未决买单的 `late_closed_qty`。
  3. 复核 `apply_pending_buy_fill_atomic()`（约第 1413–1439 行）：确认当 `qty > 1e-8` 且 `late_closed_qty >= qty - 1e-8`（即 `net_qty <= 1e-8`）时，正常清理未决买单、补齐 `OPEN` 流水、且**不创建任何 `OPEN` 持仓**（同时若因浮点尾差出现 `net_qty` 略小于 0 但在 `-1e-8` 内，视为 `0.0` 正常核销）。

### 3. `P1-03`　开盘买入回报暂停与人工 `/flatten` 并发交错防双卖
- **根因**：开盘线程持有 `_symbol_lock(sym)` 期间人工 `/flatten` 已按钱包卖光全部股份；买入线程恢复后 `_finish_buy_submission()` 删除已结算挂单，随后 `_close_late_buy()` 仅凭 `_flatten_epoch` 变化便再次按原始 `pos.qty` 提交重复卖单。
- **靶向修改**：
  1. `bot/runner.py`（`_finish_buy_submission()` 与 `run_market_open()` 约第 4230–4253 行）：
     - 在 `_finish_buy_submission()` 清理/更新 `sat_submitted_keys` 之前，读取同批未决买单上已被 `/flatten` 推进的 `late_closed_qty` 累计值，按 `already_flattened = min(float(res.filled_qty or 0.0), total_late_closed)` 扣减本次已平数量（若仍有 `rem > 0` 未决挂单，将剩余 `max(0.0, total_late_closed - already_flattened)` 保留在该未决挂单上，避免重复扣减或丢失）；
     - 将 `already_flattened` 传入 `_close_late_buy(..., already_flattened=already_flattened)`。
  2. `bot/runner.py`（`_close_late_buy()` 约第 2024–2054 行）：
     - 取得退出权 `_try_begin_symbol_exit(sym)` 后，计算待平净额 `sell_target = max(0.0, float(pos.qty) - float(already_flattened))`；
     - 仅当 `sell_target >= spec.min_qty` 时才调用 `_submit_sell(pos, sell_target, ...)`（若 `already_flattened > 0` 且 `sell_target > 0`，进一步复核实时 `get_exchange_positions()` 可卖余额取 `min`，防止超卖；若 `already_flattened == 0`，保持对既有合成 `_flatten_epoch` 单元测试的完全兼容）；
     - 当 `sell_target < spec.min_qty`（已被 `/flatten` 全平）时，**零提交卖单**，`closed = 0.0`，剩余净仓 `remaining = max(0.0, float(pos.qty) - float(already_flattened) - closed)`（为 `0.0`），仍正常通过 `apply_initial_buy_fill_atomic(..., remaining=0.0)` 记入 `OPEN` 流水且不建本地 `OPEN` 仓。

---

## 二、必补回归测试（`bot/tests/test_a1_us_150_trail_cap.py`）

1. **`P1-01` 回归**：
   - 场景 A：首档成交 `4` 股、二档查单异常 → 人工 `/flatten` 卖光 `4` 股 → 分别测试二档终态 `CANCELED (fq=0)` 与 `FILLED (fq=6)`，重启对账后本地 `OPEN` 净仓严格为 **`0` 股** 与 **`6` 股**，零幽灵仓、零重复入账；
   - 场景 B：买单已入账 `4` 股、交易所实成 `6` 股 → 人工 `/flatten` 按钱包卖出 `6` 股 → 重启对账收到终态 `fq=6`，本地 `OPEN` 净仓严格为 **`0` 股**，无幽灵止损触发。
2. **`P1-02` 回归**：
   - 首档成交 `4` 股（`initial_sl=92, entry_atr=4`）、二档查单异常并重启后持续返回 `NEW`，钱包持 `4` 股、买一价跌至 `89` → 看门狗/对账立即为首档 `4` 股建立受保护 `OPEN` 仓（同时保留二档未决状态与买入门禁），15s 止损守护立即触发保护性卖出；另验证二档后续终态再成 `6` 股时总入账不重复。
3. **`P1-03` 回归**：
   - 真实双线程 `threading.Event` 屏障 + 离线 `BinanceEquitySpotBroker`：开盘买入 `10` 股成交后暂停回报 → 人工 `/flatten` 按钱包卖出 `10` 股（钱包归零）→ 恢复买入回报；断言全流程仅提交 **1 次卖单**、最终钱包 **`0` 股**、本地 `OPEN` **`0` 股**、未决买单 **`0` 条**。

---

## 三、验收命令（完工后更新 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
& $py -m pytest bot/tests -q -rs
git diff --check 719b40f
git status --short
```
