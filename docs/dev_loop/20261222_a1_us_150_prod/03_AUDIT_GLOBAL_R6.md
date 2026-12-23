# 全局架构师审计与返工单（第 6 轮 → 第 7 轮最终闭环）

- **任务编号**：`20261222_a1_us_150_prod`（分支 `feat/a1-us-150-prod`，基线 `719b40f`，当前提交 `c986a91`）
- **审计依据**：老法师第 6 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R6.md](03_GLOBAL_REVIEW_ELDER_R6.md)
- **本轮边界（严格遵循方案 A）**：单进程、单实例实盘模型，**严禁重新引入重型回执重放状态机**，严禁修改加密文件、初始止损、定仓规则、`H1_US`、`core_sweep`、15 秒守护触发条件、`.env*` 或 `backups/`。本轮仅闭环老法师 R6 的 3 项 `P1`（`P1-01 / P1-02 / P1-03`），不扩大至 P2/P3。

---

## 一、必须闭环的 3 项 `P1` 阻塞问题

### 1. `P1-01`　延迟确认的人工全平卖单与即时全平共用同一原子买单抵扣事务
- **根因**：`_reconcile_pending_sell_orders()`（`bot/runner.py:2910–2919`）处理无本地仓或卖出超本地仓的延迟终态全平卖单时，仅补记卖出流水并删挂单，未同事务推进同标的未决买单的 `late_closed_qty`，导致后续买单终态对账重建已卖股份。
- **靶向修改**：
  1. 在 `bot/storage/state_db.py` 复用/统一单事务原子方法，使即时全平与 `_reconcile_pending_sell_orders()` 的延迟全平终态共用同一套 `BEGIN IMMEDIATE` 逻辑：在事务内重读最新 `OPEN` 仓位，按 `unrecorded_sold = max(0.0, filled_q - pos_covered)` 在同一事务内完成「持仓扣减/关仓（若有） + 卖出流水 + 同标的未决买单 `late_closed_qty` 累加 + 未决卖单核销」。
  2. 兼容「本地已有 4 股、钱包实际 6 股、卖单延迟终态累计成交 6 股」场景：正常关闭本地 4 股、将超出 2 股原子计入未决买单抵扣并核销该卖单（不得卡死未决卖单）。

### 2. `P1-02`　引擎 A 已成交终态买单保留至首次入账事务成功再原子清理
- **根因**：`binance_equity_spot.py:2460–2469` 的 `settled()` 回调在买单刚确认终态、尚未执行 `apply_initial_buy_fill_atomic()` 时即提前删除未决买单；若此时恰逢人工 `/flatten`（或首次写库失败），挂单已消失，导致无法记录抵扣（双卖）或无法重启恢复。
- **靶向修改**：
  1. 对引擎 A 已产生有效成交的终态买单，不在适配器 `settled()` 回调中提前删除挂单，而是保留至 `apply_initial_buy_fill_atomic()` 的同一 `BEGIN IMMEDIATE` 事务内原子完成「复核/消费最新 `late_closed_qty` 抵扣 + 持仓写入（净量 > 1e-8）+ 买入流水 + 清理终态买单」；
  2. 在 `_close_late_buy()` 取得退出权后重新在锁内读取同批挂单的最新 `late_closed_qty`（避免 `_finish_buy_submission()` 后到 `_close_late_buy()` 前的间隙被 `/flatten` 穿插导致双卖）。

### 3. `P1-03`　末档持续 `PARTIALLY_FILLED` 时即时原子登记可信正增量并受 15s 守护
- **根因**：`_reconcile_pending_buy_orders()`（`bot/runner.py:531–560`）在末档非终态 `PARTIALLY_FILLED` 时只处理 `prior_filled_qty`，未对末档已明确返回的增量成交量入账，导致新增已成交股份在末档未决期间脱离 15s 止损保护。
- **靶向修改**：
  1. 在 `bot/storage/state_db.py` 增加/扩展原子方法（在 `BEGIN IMMEDIATE` 内复核挂单快照），当非终态订单返回可信累计成交 `fq > recorded_filled_qty + 1e-8` 时，计算正增量 `delta = fq - recorded_filled_qty`，扣除 `used_late = min(delta, late_closed_qty)` 后将净增量并入 `positions`（携带 `entry_atr` 与保护状态），写入幂等 `execution_fills` 流水，原子推进 `recorded_filled_qty = fq` 与剩余 `late_closed_qty`，同时**保留末档未决挂单与买入门禁**；
  2. 后续终态到达时仅按剩余差额补录，严禁重复记账或重复抵扣。

---

## 二、必补 7 项回归测试（对应老法师 R6 第九节）

1. `P1-01`：全平卖单先返回 `NEW`、后终态成交 `6` 股，再核销买单 → 钱包与本地均为 `0`，零重复卖出；
2. `P1-01`：本地 `4` 股、钱包 `6` 股，全平卖单延迟确认 `6` 股 → 正确抵扣额外 `2` 股，买卖挂单全部核销；
3. `P1-02`：买单终态回调之后暂停（线程屏障），人工 `/flatten` 后恢复 → 只提交 1 次卖单，本地与钱包均为 `0`；
4. `P1-02`：`_finish_buy_submission()` 返回后暂停，人工 `/flatten` 后恢复 → 同样零双卖、零幽灵仓；
5. `P1-02`：终态买入首次入账写库注入异常失败后重启 → 凭保留的未决买单自动恢复，成交仅入账一次；
6. `P1-03`：首档 `4` 股、末档连续返回 `PARTIALLY_FILLED 2` 股 → `6` 股全部获得 15s 止损保护；
7. `P1-03`：部分成交补录后重复查单及最终取得终态 → 不重复记账、不重复抵扣、不遗留孤儿仓。

---

## 三、验收命令（完工后更新 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
& $py -m pytest bot/tests -q -rs
git diff --check 719b40f
git status --short
```
