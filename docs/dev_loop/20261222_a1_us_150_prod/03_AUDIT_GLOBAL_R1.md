# 全局审查返工指令单（03_AUDIT_GLOBAL_R1）：`A1_US_150` 老法师 R1 阻塞项定向修复

- **任务编号**：`20261222_a1_us_150_prod`
- **依据**：老法师（Astra 6.3 XHigh）全局独立审查报告 [03_GLOBAL_REVIEW_ELDER.md](./03_GLOBAL_REVIEW_ELDER.md)（`P0 = 0, P1 = 4, P2 = 3, P3 = 1`）
- **架构师裁决（Neon High）**：全量采纳 `P1-01..04` 与 `P2-01..02`，明确授权最小必要修复范围；**`P2-03` 属于既有新开仓逻辑，严禁本轮越界改动**。

## 必须修复项（逐条闭环并补齐回归单测）
1. **`P1-01`（基准日倒退防护）**：
   - `bot/core/strategy_us_v3b.py` `_evaluate_a_trail`：在计算 `new_peak` 之前显式检查 `if pos.entry_date and sig_date < pos.entry_date: return`（严禁对早于入场日的基准日更新峰值、移损或触发平仓）；保持入场当日（`sig_date == pos.entry_date`）只更新峰值、不移损的裁决；
   - `bot/runner.py` 收盘评估任务：记录/读取 `last_post_close_sig_date`，除拦截相等日期外，同步拦截基准日倒退（`sig_date < last_post_close_sig_date` 直接跳过并返回明确告警/原因），防止历史日期覆盖更新后的持久化峰值与止损；
   - 补齐池内、池外、跨日基准倒退及保护性平仓零调用回归单测。
2. **`P1-02`（收盘移损保护性平仓与未决买单增量补录并发互斥）**：
   - `bot/runner.py`：统一同标的未决买单补录与收盘移损/退出操作的互斥保护：
     - 在 `_reconcile_pending_buy_orders` 补录写仓前在锁内检查 `sym in self._active_exit_syms`，冲突时保留未决买单记录等待下一轮对账；
     - 收盘移损保护性平仓及止损写回前在 `_op_lock` 内重新读取数据库最新 `OPEN` 持仓计算扣减/保留数量，避免用过期快照整行覆盖最新 `qty`；保持全部网络下单/查单操作在 `_op_lock` 之外；
   - 补齐双线程确定性回归单测：并发补录至 10 股后，保护性卖出 4/0/1 股，最终数据库必须精确剩余 6/10/9 股且止损正确更新。
3. **`P1-03`（增量成交入账与已入账进度单事务原子化）**：
   - `bot/storage/state_db.py` + `bot/runner.py`：新增单 SQLite 事务原子入账方法（如 `apply_pending_buy_fill_atomic`），在同一事务内原子完成：① 新建/合并持仓（含 `entry_atr` 保留规则）；② 更新 `bot_state` 中的未决买单 `recorded_filled_qty` 或清理终态挂单；③ 写入 `execution_fills` 成交明细（带幂等键或同事务提交保证不重不漏）；
   - 补齐故障注入中断重启回归测试：持仓更新后中断、进度更新后中断、重跑对账后累计 10 股最终严格等于 10 股且成交流水不重不漏。
4. **`P1-04`（非有限最高价/峰值/候选止损全链防护）**：
   - `bot/core/strategy_us_v3b.py` `_evaluate_a_trail`：在计算 `new_peak` 前清洗并验证 `bars[-1].high` 与 `pos.peak_fav` 均为有限正数（当日 `high` 非有限或 `<= 0` 直接跳过峰值更新与移损）；持久化 `peak_updates` 前确保有限正数；`cand_sl` 必须为有限正数（`math.isfinite(cand_sl) and cand_sl > 0.0`）方可生成 `TrailingUpdatePlan`；
   - 补齐当日 `high=Inf` → 次日正常行情跨日回归测试，断言不污染数据库峰值且不生成 `Inf` 止损。
5. **`P2-01`（乱序日线防前瞻）**：
   - `bot/core/strategy_us_v3b.py` `_evaluate_a_trail`：无条件过滤 `[bar for bar in bars if bar.date_str <= sig_date]`，若存在日期非严格递增（倒序/乱序）则显式跳过移损并记录诊断，补齐乱序未来日线对抗单测。
6. **`P2-02`（并发初始化迁移幂等）**：
   - `bot/storage/state_db.py` `_init_schema`：将 `PRAGMA table_info` 检查与 `ALTER TABLE` 纳入写事务（`BEGIN IMMEDIATE`）并捕获 `duplicate column name` 做幂等容错，补齐并发双实例初始化旧库回归测试。

## 严格禁改红线（复申）
- 不得修改新开仓信号过滤（`P2-03` 留作独立任务）、加密线任何代码/配置、`backups/`、`.env*`。
- 完成后在 Worktree 根目录用 `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe` 复跑 `test_a1_us_150_trail_cap.py`、历史一致性测试与全套 `bot/tests`（零失败、零跳过），更新 `02_HANDOFF.md`。
