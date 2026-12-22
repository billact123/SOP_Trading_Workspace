# 全局审查方案 A 架构裁决单（03_AUDIT_GLOBAL_R3）：`A1_US_150` 单实例极简稳健收口

- **任务编号**：`20261222_a1_us_150_prod`
- **裁决依据**：用户已拍板采用**方案 A**（基于 R3 报告 [03_GLOBAL_REVIEW_ELDER_R3.md](./03_GLOBAL_REVIEW_ELDER_R3.md) 收敛范围，确保 `A1_US_150` 核心策略安全稳健上线）
- **正式范围边界声明（供下一轮老法师复核遵循）**：
  - 生产东京 VPS 美股容器 `sop-us-v4-bot` 为**单进程单实例运行**；**多实例共享 SQLite 并发争抢（R3 `P1-01`）与发单前预写卖出意图 WAL（R3 `P1-04`）均已正式剥离至独立运维加固单**，不属于本 `A1_US_150` 任务验收范围；
  - 严禁触碰加密线任何文件、`backups/`、`.env*` 与新开仓信号过滤（`P2-04`）。

## 本轮必须完成的 4 项精准收口改动
1. **彻底移除 R3 引入的 `recover_initial_buys` 15 秒止损守护钩子（闭环 R3 `P1-03`）**：
   - 恢复 `15s` 止损守护入口 100% 原始轻量行为，绝不在 `15s` 止损循环中执行任何未决买单回执重放（彻底消除单笔买入恢复异常阻断其余持仓止损守护的风险）；
   - 同时移除 R3 新增的 `initial_buy_receipts` / `stage_trail_sell` 重型回执重放状态机（`bot/runner.py` 与 `bot/storage/state_db.py` 保持干净简洁），保留单实例下的单事务原子入账（`apply_initial_buy_fill_atomic`、`apply_pending_buy_fill_atomic`、`apply_us_trail_atomic`）；若保留未决买单首次提交直接原子入账，须确保单实例中断后仍能通过现有 `_reconcile_pending_buy_orders` 正常收敛且绝不污染 `15s` 止损守护。
2. **补齐已关仓终态卖单清理（闭环 R3 `P1-02`）**：
   - 在 `StateDB.apply_us_trail_atomic()`（及 `_reconcile_pending_sell_orders` 对应路径）中：当卖单确认终态（`FILLED / CANCELED / EXPIRED / REJECTED`）且新增卖出增量 `delta <= 0`、对应持仓已关闭（无 `OPEN` 记录）时，在校验订单键存在后原子清理该已终结的未决卖单记录（**严禁再次扣减持仓或写重复平仓记录**），防止永久阻塞 `_can_submit_new_buy()` 与退出权。
   - 新增回归测试：模拟钱包补记 4 股关仓但订单暂返回 `NEW`，后续查单返回 `FILLED 4` 后未决卖单正确清除且 `_can_submit_new_buy() == True`。
3. **补齐 `peak_updates` 批次校验与 `trail_date >= entry_date` 数据库级防线（闭环 R3 `P1-05`）**：
   - 在 `PostCloseEvaluation` 评估前/执行器写回 `peak_updates` 时，记录评估快照时的原持仓 `entry_date`（`eval_entry_dates[sym]`），写回数据库时仅在 `status='OPEN' AND entry_date = expected_entry_date AND sig_date >= entry_date` 时原子更新 `peak_fav = MAX(peak_fav, new_peak)` 与 `trail_date = MAX(trail_date, sig_date)`；
   - 在 `StateDB` 移损与峰值更新事务内强制校验 `trail_date >= entry_date`，彻底杜绝旧仓评估结果延迟写回污染同标的新仓！
   - 新增回归测试：08-11 旧仓生成 `peak_update=120` → 写回前旧仓关闭、08-12 新仓入场（峰值 100）→ 延迟执行旧 `peak_update` 写回 → 断言新仓峰值仍为 100、`trail_date` 未被写成 08-11、次日不触发误卖。
4. **保留全部已通关的 `A1_US_150` 核心防线与回归**：
   - 保留 `bot/core/models.py`（`entry_atr`、`trail_date`）、`bot/core/strategy_us_v3b.py`（封顶公式、固定样例 99/99/106/92、乱序/倒退/来源日/非有限值防线）、`bot/config/settings.example.yaml`（`1.5`）、`pine/SOP_US_v4_币安24H全自动版.pine` 与 `StateDB` 幂等迁移、同批次未决买单保护传递（含立即/延迟卖单与末档进度为 0）；
   - 清理仅针对已剥离重型回执机（`recover_initial_buys`/`stage_trail_sell`）的废弃用例，保留并确保其余全部单测与新增 R3 `P1-02`/`P1-03`/`P1-05` 回归 100% 通过！

## 验收命令（Worktree 根目录）
```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
& $py -m pytest bot/tests -v -rs
git diff --check main
git diff --name-status main
git status --short --untracked-files=all
```
完成后更新 `02_HANDOFF.md`。
