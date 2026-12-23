# 全局架构师审计与返工单（第 4 轮 → 第 5 轮靶向闭环）

- **任务编号**：`20261222_a1_us_150_prod`（分支 `feat/a1-us-150-prod`，基线 `719b40f`）
- **审计依据**：老法师第 4 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R4.md](03_GLOBAL_REVIEW_ELDER_R4.md)
- **本轮边界（严格遵循方案 A）**：单进程、单实例实盘模型（多实例数据库争抢与发单前卖出意图 WAL 已正式剥离，不纳入本轮）。本轮**仅闭环老法师 R4 指出的 4 项单实例精确边界 `P1`（`P1-01..04`）**，严禁重新引入重型回执重放状态机、严禁顺手扩大至 `P2` 项或无关重构。

---

## 一、必须闭环的 4 项 `P1` 阻塞问题

### 1. `P1-01`　已关仓碎股卖单终态浮点尾差核销
- **根因**：`bot/storage/state_db.py:1583` 使用严格 `filled <= 0`，当钱包差额补记已关仓而末档终态产生浮点尾差（如 `0.3 - 0.1 - 0.19999999999999998 = 2.78e-17` 或 `4.1 - 3 - 1.0999999999999996 = 4.44e-16`）时，挂单拒绝核销并永久锁死 `_can_submit_new_buy()` 与退出权。
- **靶向修改**：
  1. `bot/storage/state_db.py`（`apply_trail_sell_atomic` 约第 1583 & 1611 行）：将已关仓零增量核销判定放宽至容限 `filled <= 1e-8`，且仅在 `filled > 1e-8` 时执行平仓账本记账；**必须保留**真实正增量（`filled > 1e-8`）在已关仓时仍返回 `False` 的安全防线，绝不静默丢单。
  2. `bot/runner.py`（`_reconcile_pending_sell_orders` 约第 2833–2838 行）：计算 `delta = float(fq) - recorded` 后，若 `delta <= 1e-8` 统一归一化为 `0.0` 再传入 `_apply_trail_sell(...)`。
- **必补回归（`bot/tests/test_a1_us_150_trail_cap.py`）**：覆盖老法师 R4 复算的两组碎股用例（`0.3 = 0.1 + 0.19999999999999998` 对终态 `0.2`；`4.1 = 3.0 + 1.0999999999999996` 对终态 `1.1`），验证挂单清空、`_can_submit_new_buy()` 恢复、退出权释放且零重复平仓流水。

### 2. `P1-02`　分档碎股买入浮点尾差导致终态买单永久锁死
- **根因**：`_finish_buy_submission()` 通过 `float(current["qty"]) - rem` 反推末档成交量（`1.0 - 0.7 = 0.30000000000000004`），而 `_reconcile_pending_buy_orders()` 第 497 行在容差之前执行严格 `float(fq) < recorded_filled_qty`（`0.3 < 0.30000000000000004`），永久阻断买入门禁。
- **靶向修改**：
  1. `bot/exchange/base.py`：在 `ExecutionResult` 增加可选字段 `last_order_filled_qty: Optional[float] = None`（默认 `None`，保持全部既有调用与 mock 100% 兼容）。
  2. `bot/exchange/binance_equity_spot.py`（`open_position_with_budget`）：记录末档未决订单的真实 `fq`，并在 `unresolved_qty > 0.0` 返回 `ExecutionResult` 时填充 `last_order_filled_qty=float(fq)`。
  3. `bot/runner.py`：
     - `_finish_buy_submission()`（约第 363–368 行）：优先读取 `getattr(res, "last_order_filled_qty", None)`（非 `None` 时直接使用，否则回退 `min(filled, max(0.0, float(current["qty"]) - rem))`）；
     - `_reconcile_pending_buy_orders()`（约第 497 行）：将倒退检查改为 `float(fq) < float(rec.get("recorded_filled_qty") or 0) - 1e-8`。
- **必补回归**：首档成交 `1.0` 股、末档委托 `1.0` 股成交 `0.3` 股（未决 `0.7` 股）、重启对账收到终态 `CANCELED` 累计成交 `0.3` 股，验证未决挂单清空、持仓精确 `1.3` 股、买入门禁恢复且零重复流水。

### 3. `P1-03`　第二档查单异常时第一档已成交数量永久遗漏
- **根因**：第一档终态回调 `on_order_settled(cid1)` 先删除了第一档挂单，而前档成交量 `prior_filled_qty` 要等到整个适配器返回后才由 `_finish_buy_submission()` 写入第二档。若第二档 `_poll_order_detail()` 抛异常或进程中断，重启后只能查到第二档，第一档已成交的 `4` 股永久遗漏。
- **靶向修改**：
  1. `bot/storage/state_db.py`：新增单事务原子替换方法（如 `replace_pending_buy_order(old_key, rec)`，在单个 `BEGIN IMMEDIATE` 事务内同时写入新档挂单并删除 `old_key`），确保任意时刻既无「0 挂单空窗」也无「两档并存重复记账窗口」。
  2. `bot/exchange/binance_equity_spot.py`（`open_position_with_budget`）：
     - 维护 `prev_settled_cid: Optional[str] = None`；
     - 构造第 `k` 档 `intent` 时，若 `filled_total > 0`，直接携带 `"prior_filled_qty": float(filled_total)` 与 `"prior_fill_price": weighted_notional / filled_total`（若有 `prev_settled_cid` 同时携带 `"replace_key": prev_settled_cid`）；
     - 当第 1 档确认终态且循环准备进入第 2 档时，**不要立即调用 `on_order_settled(cid)` 删除第 1 档**，而是记为 `prev_settled_cid = cid`，待第 2 档 `on_order_submitted(intent)` 原子替换掉第 1 档；若当档已达标/为末档退出循环或第 2 档遇确定性 4xx 退出，再按原逻辑清理挂单。
  3. `bot/runner.py`：
     - `_buy_callbacks()` 的 `submitted(rec)` 若检测到 `replace_key`，调用单事务原子替换接口并同步更新 `submitted_keys`（写入 DB 前弹出辅助键 `replace_key`）；
     - `_reconcile_pending_buy_orders()`（约第 506–508 行）：当 `prior_qty > 0` 且末档 `fq == 0` 时，直接使用 `prior_fill_price`（避免经 `limit_price` 加减引入浮点漂移）。
- **必补回归**：使用真实离线 `BinanceEquitySpotBroker` 适配器，在第 1 档成交 `4` 股后于第 2 档 `_poll_order_detail()` 注入异常，分别覆盖第 2 档最终成交 `0` 股（重启恢复 `4` 股）与 `6` 股（重启恢复 `10` 股）两个场景，验证持仓数量、买入流水、`entry_atr` 与止损保护全部准确。

### 4. `P1-04`　15 秒守护部分平仓覆盖收盘已提交的新峰值
- **根因**：`bot/storage/state_db.py:1689-1705` 的 `apply_close_position_atomic()` 在部分平仓时直接用调用方旧 `PositionRecord` 的 `peak_fav` / `cur_sl` 覆写数据库，若 15s 守护网络卖出期间收盘任务已提交更高峰值，剩余仓位峰值会倒退。
- **靶向修改**：
  1. `bot/storage/state_db.py`（`apply_close_position_atomic` 约第 1688–1706 行）：在 `BEGIN IMMEDIATE` 事务内、执行部分平仓前重新读取 `positions` 表中 `symbol=? AND status='OPEN'` 的最新行：
     - 对**美股引擎 A 多头**（`row["engine"] == "A"` 且 `int(row["direction"] or 1) == 1`）：校验 `row["entry_date"] == pos.entry_date`（同批次，不匹配返回 `False, 0.0`），基于最新库内 `qty` 扣减本次实际成交 `qty`（`new_qty = max(0.0, float(row["qty"]) - float(qty))`），保留 `cur_sl = max(float(row["cur_sl"]), float(pos.cur_sl))`、`peak_fav = max(float(row["peak_fav"]), float(pos.peak_fav))`、`trail_date = max(str(row["trail_date"] or ""), str(pos.trail_date or ""))`，保持库内 `entry_atr` 不变，`sl_order_id = row["sl_order_id"] or pos.sl_order_id`；
     - 对**加密/空头/非引擎 A**持仓：100% 保持既有更新语义不变。
- **必补回归**：单实例双线程并发回归（用 `threading.Event` 屏障控制时序）：守护线程读取 10 股旧仓（`peak_fav=110, cur_sl=105, entry_atr=4`）并在网络卖出期间暂停 → 收盘任务提交新峰值 `peak_fav=120` 与最新 `trail_date` → 守护完成 3 股部分平仓；断言剩余 7 股保留 `peak_fav=120`、最新 `trail_date`、`entry_atr=4`、`cur_sl=105`，且次日 `ATR=4` 移损正确上移至 `106`。

---

## 二、绝对禁改红线与验收命令

- **严禁触碰**：`bot/core/strategy_crypto_v7.py`、`bot/crypto_runner.py`、`bot/config/crypto_settings.example.yaml`、`pine/SOP_Crypto_v7_币安4H双引擎版.pine`、初始止损公式、`U1/U4`、`H1_US`、`core_sweep`、15s 止损触发逻辑、`.env*`、`backups/`；严禁 `git push` 或操作生产环境。
- **验收命令**（完工后更新 `02_HANDOFF.md` 如实记录结果）：
  ```powershell
  $py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
  & $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
  & $py -m pytest bot/tests -q -rs
  git diff --check 719b40f
  git status --short
  ```
