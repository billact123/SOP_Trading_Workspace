# 全局架构师审计与返工单（第 7 轮 → 第 8 轮最终闭环）

- **任务编号**：`20261222_a1_us_150_prod`（分支 `feat/a1-us-150-prod`，基线 `719b40f`，当前提交 `e4303e3`）
- **审计依据**：老法师第 7 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R7.md](03_GLOBAL_REVIEW_ELDER_R7.md)
- **本轮边界（严格遵循方案 A）**：单进程、单实例实盘模型，**严禁重新引入重型回执重放状态机**，严禁顺手修复 P2/P3，严禁修改加密文件、开仓信号、初始止损、`U1/U4`、`H1_US`、`core_sweep`、15 秒守护触发条件、`.env*` 或 `backups/`。本轮**仅闭环老法师 R7 的 2 项 `P1`（`P1-01 / P1-02`）**。

---

## 一、必须闭环的 2 项 `P1` 阻塞问题

### 1. `P1-01`　撤单复查超时保留已确认成交并立即受 15s 守护
- **根因**：`bot/exchange/binance_equity_spot.py:2420–2428` 中首次查单已取得可信的 `PARTIALLY_FILLED` 成交量，但撤单后的二次 `_poll_order_detail()` 若抛出超时异常，整个买入函数直接异常退出，执行器异常处理仅恢复前档成交，导致当前档已确认成交量脱离 15s 止损保护。
- **靶向修改**：
  1. `bot/exchange/binance_equity_spot.py:2120–2145`（`_poll_order_detail`）：轮询循环中遇到非 `486218` 异常或网络超时时，若已观察到 `filled_qty > 0`，记录告警并直接 `return "UNKNOWN", filled_qty, avg_px`（绝不丢弃已确认成交）；若 `filled_qty == 0`，维持原有抛出行为以兼容现有单测（如 `interrupt_second_buy`）。
  2. `bot/exchange/binance_equity_spot.py:2420–2428`（`open_position`）：将 `if st_final != "FILLED":` 内的 `_cancel_order(oid)` 与撤单后二次 `_poll_order_detail(oid, timeout_sec=2.0)` 分别用 `try/except Exception` 保护；二次查单异常时记录告警、保留已确认的 `fq` 与 `apx`、将 `st_final = "UNKNOWN"`，继续走下方 `filled_total += fq` / `unresolved_qty = max(0.0, rem - fq)` / `break` 返回含可信成交量与未决敞口的 `ExecutionResult`，复用现有 `apply_initial_buy_fill_atomic()` 立即登记持仓并保留未决买单与买入门禁。

### 2. `P1-02`　历史回退接收 `PARTIALLY_FILLED` 与多源成交量单调一致性校验
- **根因**：`bot/runner.py:437–469`（`_pending_order_detail`）的 `terminal_detail()` 仅接受四种终态，忽略历史接口返回的可信 `PARTIALLY_FILLED` 记录；且当详情返回部分成交、历史接口返回累计成交量更小的终态时，直接采用历史结果并错误核销未决买单、放开买入门禁。
- **靶向修改**：
  1. 将 `terminal_detail(item)` 扩展为可解析有效订单字典的 `parse_detail(item)`（接受终态及 `PARTIALLY_FILLED` 等有效非空状态与有限非负 `filledQty / executedQty`）。
  2. 在 `row`、`polled`、`hist`（仅当 `polled` 缺失、非终态、或终态数量小于 `max(row_qty, recorded)`、或 `FILLED` 但数量为 `0` 时查询 `_lookup_order_in_history`，不增加正常终态路径的额外查单）之间做单调一致性归并：
     - 计算 `max_obs_qty`（取三源有效观测最大值）与对应有效 `best_px`，并对比 `recorded = float(rec.get("recorded_filled_qty") or 0.0)`；
     - 仅当某终态观测同时满足 `q >= max_obs_qty - 1e-8`、`q >= recorded - 1e-8`（且 `FILLED` 时 `q > 0`）时，才返回该终态；
     - 若某终态观测出现数量回退（`q < max_obs_qty - 1e-8` 或 `< recorded - 1e-8`），记录明确告警、**禁止返回回退终态**；若 `max_obs_qty > 1e-8` 返回 `("PARTIALLY_FILLED", max_obs_qty, best_px)`，否则返回 `("UNKNOWN", max_obs_qty, best_px)`；
     - 若无终态但存在 `PARTIALLY_FILLED`（含详情超时后由历史接口返回 `PARTIALLY_FILLED`），返回 `("PARTIALLY_FILLED", max_obs_qty, best_px)`，进入现有增量入账事务并保留未决挂单与买入门禁。

---

## 二、必补 6 项回归测试（`bot/tests/test_a1_us_150_trail_cap.py`，对应老法师 R7 第九节）

1. **`R8-01`**：首档确认部分成交 `2` 股，撤单复查超时 → 立即登记 `2` 股，保留挂单，15s 守护可卖出全部 `2` 股；
2. **`R8-02`**：首档成交 `4` 股，末档确认成交 `2` 股后复查超时 → 本地立即持有 `6` 股，`entry_atr` 与止损正确，15s 守护覆盖全部 `6` 股；
3. **`R8-03`**：上述异常恢复后取得最终累计成交 → 只补差额，零重复流水、零重复抵扣；
4. **`R8-04`**：详情接口超时，历史接口返回 `PARTIALLY_FILLED 2` 股 → 立即原子登记增量（总 `6` 股受 15s 守护），保留未决买单与禁买门禁；
5. **`R8-05`**：详情返回 `PARTIALLY_FILLED 2` 股，历史终态返回 `CANCELED 0` 股 → 不丢失已确认成交、不提前核销挂单、不放开买入门禁；
6. **`R8-06`**：两接口最终收敛至相同终态累计数量 → 持仓、钱包与流水一致，挂单正确核销且重开买入门禁。

---

## 三、验收命令（完工后追加至 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
& $py -m pytest bot/tests -q -rs
git diff --check 719b40f
git status --short
```
