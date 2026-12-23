# 全局审查返工指令单（03_AUDIT_GLOBAL_R2）：`A1_US_150` R3 最终闭环

- **任务编号**：`20261222_a1_us_150_prod`
- **依据**：老法师 R2 报告 [03_GLOBAL_REVIEW_ELDER_R2.md](./03_GLOBAL_REVIEW_ELDER_R2.md)（封顶公式、`strategy_us_v3b.py`、配置、Pine 与 37 标的历史物理截断均已通过；剩 4 项执行器/事务深水区 P1）
- **架构师裁决（Neon High）**：
  - 正式确认 `bot/tests/test_audit_round6_live_hardening.py` 第 160 行夹具入场日 `2026-01-01 → 2025-03-07` 例外；
  - 授权在 `PositionRecord`（末尾 `entry_atr` 之后）与共享 `positions` 表新增 `trail_date: str = ""`（幂等 `BEGIN IMMEDIATE` 迁移，加密策略行为 100% 不变），以彻底闭环 `P1-04`；
  - 严格保留禁改红线：不改动 `P2-02`（新开仓领先基准日）、加密线任何逻辑、`backups/`、`.env*`。

## 必须精准闭环的 4 项 P1（单事务化收口）
1. **`P1-01`（首次部分成交与 `_close_late_buy` 残仓单事务原子入账）**：
   - 在 `bot/storage/state_db.py` 新增单 `BEGIN IMMEDIATE` 写事务方法（如 `apply_initial_buy_fill_atomic`）：在同一 SQLite 事务内原子完成 ① 建仓/合并持仓（含 `entry_atr`）；② 更新 `pending_buy_orders_json` 中对应买单的 `recorded_filled_qty`；③ 插入带确定性幂等键的 `execution_fills` 流水；任一步失败全量回滚。
   - 在 `bot/runner.py` 首次部分成交开仓路径（`4203-4244`）与 `_close_late_buy` 残仓入账路径（`2020-2041`）接入该原子提交。
   - 补齐离线开盘入口故障注入回归测试（持仓后中断、进度后中断、流水前中断），重启补录后 10 股严格记为 10 股、买入流水合计严格 10 股。
2. **`P1-02` + `P1-03`（平仓/移损与同批次未决买单保护状态合一单事务 + 事务内重读最新持仓）**：
   - 取消独立事务的 `_retain_pending_buy_trail` 整表写回；将「重读数据库最新 `OPEN` 持仓按实际卖出量扣减（不信任内存旧快照 `pos.qty`）」+「写入平仓历史/更新止损与峰值」+「在**同一 `BEGIN IMMEDIATE` 事务内**重新读取最新 `pending_buy_orders_json`，对所有仍存在的同批次未决买单（`symbol == sym and engine == "A" and exec_date == latest_entry_date`，无论 `recorded_filled_qty == 0` 还是 `> 0`，且无论立即全成还是后续由 `_reconcile_pending_sell_orders` 延迟全成！）单调写入 `trail_sl = max(...)`、`trail_peak = max(...)`、`trail_date = max(...)`」合并为同一个 SQLite 写事务！
   - 同步覆盖 `_reconcile_pending_sell_orders` 延迟全成路径，确保保护性卖单 0 股/1 股首次未决、后续确认全成时，同样在单事务内保留 `trail_sl=99 / trail_peak=120 / trail_date` 至同批次未决买单，且双实例交错绝不会复活已核销买单或触发 `UNIQUE constraint failed`。
   - 补齐全部回归测试：① 保护性卖单立即全成 / 0 股延迟全成 / 1 股延迟全成 / 多档买入末档 `recorded_filled_qty=0`，补录余股后严格保留 `cur_sl=99, peak_fav=120` 并在买一价 `98` 触发止损；② 双实例买卖交错（买 10 卖 4 最终严格剩 6 股且无 `IntegrityError`）；③ 保护状态/平仓写入故障注入回滚可恢复。
3. **`P1-04`（持仓级 `trail_date` 与峰值/止损同事务原子提交）**：
   - `bot/core/models.py`：`PositionRecord` 末尾追加 `trail_date: str = ""`；
   - `bot/storage/state_db.py`：`positions` 表新增 `trail_date TEXT NOT NULL DEFAULT ''`（含 `BEGIN IMMEDIATE` 幂等 `ALTER TABLE` 迁移，加密库兼容）；所有 `positions` 读写、移损更新、峰值单独更新及未决买单补录均原子维护单调不减的 `trail_date`；
   - `bot/core/strategy_us_v3b.py` `_evaluate_a_trail`：在校验 `sig_date < pos.entry_date` 后紧接校验 `if pos.trail_date and sig_date < pos.trail_date: return`（严禁早于已持久化状态来源日的行情混合计算或触发平仓）；
   - `bot/runner.py`：移损写回、`peak_updates` 写回及未决买单保护状态传递均携带 `sig_date` 写入 `trail_date`；
   - 补齐 `run_post_close()` 公开入口回归测试：08-12 峰值 140/止损 119 落库后、双日期键提交前注入中断，重启回退 08-11 行情，断言零移损、零保护性平仓。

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
