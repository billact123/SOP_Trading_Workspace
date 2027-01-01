# 美股现货 486405 修复交接单

**2027-01-01 · Codex dev S2 R1**
任务 `20270101_us_equity_spot_486405_fix`，分支 `feat/us-equity-spot-486405-fix`，基线 `08341f2`。依据 `01_SPEC.md` v2.1 第 5 节、`03_GLOBAL_REVIEW_ELDER.md` 和 `03_AUDIT_GLOBAL_R1.md` 实施。上一轮全量结果不作为本轮验收依据。

## 一、改动文件与行号

行号按工作树当前内容标注。生产源码仅涉及以下三个文件。兼容测试清单包含前轮已有差异。

| 文件 | 行号和用途 |
|---|---|
| `bot/exchange/binance_equity_spot.py` | L33–61、379、492、2074 步长、序列化、协议异常，L2319、2386 钱包与两档买入，L2714、2886 卖出及撤单确认 |
| `bot/runner.py` | L332–403、524–661 买单交接与恢复，L851 试运行再熔断，L2105–2327 核卫买卖与晚到成交，L2346、2493–2582 深熊与熔断，L2879 结案，L3351、3567–3616 看门狗，L3991、4045–4193、4620 开盘与待办，L4470–4530 卫星换档与首次入账 |
| `bot/storage/state_db.py` | L12 引入 Decimal，L1457–1497 首次分类，L1508–1557 恢复增量及合并门槛，L1691、1742–1766 移损剩余量与同事务核销。零表结构变化 |
| `bot/tests/test_equity_spot_486405_fix.py` | L1–648 事故与原矩阵，L650–909 返工用例。R1-16、R1-18 在原函数内扩展 |
| `bot/tests/test_a1_us_150_trail_cap.py` | L846、954–977、1256、1430 钱包分次回放及精确余量 |
| `bot/tests/test_equity_spot_adapter.py` | L299、332 明确协议拒单的 HTTP 400 和有状态钱包 |
| `bot/tests/test_pre_live_batch1_us.py` | L37、96 离线钱包及委托金额类型适配 |
| `bot/tests/test_simple_earn_auto_sweep.py` | L839–851、1188–1190、1396–1398、1571、1649–1652、1679–1691 离线余额与十进制委托 |
| `bot/tests/test_audit_round3_remediation.py` | L232、247 前轮增加读取次数断言，本轮未再改 |
| `bot/tests/test_write_api_hardening.py` | L369、481–484、688 前轮隔离依赖，保留真实 1+2+3=6，本轮未再改 |
| `docs/dev_loop/20270101_us_equity_spot_486405_fix/02_HANDOFF.md` | 全文更新返工证据及验收边界 |

### S2 R1 强制返工销项

| 编号 | 实施与验证结果 | 专项测试函数 |
|---|---|---|
| P0-01 | 卖前与卖后均须命中钱包行。补发重锚，零成交撤销、拒绝、过期均不补记。买前缺行且买后超出可能成交量时跳过补记 | `test_p0_01_zero_sell_no_phantom_ledger`、`test_p0_01_buy_wallet_evidence`、`test_r1_01_reanchor_before_zero_fill` |
| P0-02 | CORE、B 继承首档成交与价格。门禁仅豁免本次换档键。首次入账、晚到反手和 CORE 二档查询异常复用原子事务。SQLite 注入持仓写前、写后、进度更新后、流水写前、写后五个中断点，另测正常提交。每组重新创建两次引擎，均恢复 5 股、均价 99.2、单笔 CORE 流水 | `test_p0_02_core_atomic_crash_two_restarts`、`test_p0_02_second_poll_exception_books_prior` |
| P1-01 | 恢复和写库均按 Decimal 大于 1e-12 入账。5e-9 截断，6e-9 与 1e-8 保留。事务返回 False 时不核销 | `test_p1_01_terminal_increment_and_failed_apply` |
| P1-02 | 旧单按已登记量加剩余预留重建，记录日志并保存本档原量，部分成交不误截断 | `test_p1_02_legacy_remaining_reconstruction`、`test_r1_12_legacy_intent_historical_roundup` |
| P1-03 | 协议 502、超时、运行时异常均先识别来源。买入释放明确拒单意图后抛出原异常，卖出明确拒绝。真实下单未知仍防重 | `test_p1_03_disclaimer_never_pending`、`test_r1_04_unknown_never_replays` |
| P1-04 | 买卖盘价格 100 美元时，9.98 股成交后保留锁定 0.02 股及待办。覆盖卖前、补发、卖后和撤单未确认 | `test_p1_04_locked_below_minimum_keeps_open` |
| P1-05 | 发卡成功当场按旧值比较清除。看门狗透传尝试与成功标记。真实开盘覆盖深熊、半配和发卡时写新待办，均只卖一次、只发一张 | `test_r1_16_breaker_single_card_cas` |
| P1-06 | 目标完成且无未决才结案。调用级诊断经脱敏告警，限频 60 秒。覆盖 NEW 满量、已有未决、部分成交和连续拒绝 | `test_r1_16_breaker_incomplete_keeps_switch`、`test_p1_06_breaker_rejection_throttled`、`test_p1_06_pending_blocks_even_empty_core` |
| P1-07 | Decimal 扣减，旧残尘随同批次终态原子关闭。NEW 转 FILLED 后连续两次看门狗，双表各一条且无 OPEN。另测关闭失败回滚 | `test_r1_18_satellite_exits`、`test_p1_07_legacy_trail_dust_atomic_cleanup` |
| P2-02 | 余额、补发、现金及名义预算四路上限 67108864.00000019，实际发送字符串均未上进位 | `test_p2_02_large_wire_never_rounds_up` |
| P2-03 | 深熊退出不依赖完整账户快照。真实开盘快照抛错时仍卖出 QQQUSDT，新增风险受阻，保留待办 | `test_p2_03_bear_exits_despite_snapshot_failure` |

## 二、冻结要求与设计评审销项

下表测试编号对应第三节的具体测试函数。

| 编号 | 状态 | 实现位置与核验依据 |
|---|---|---|
| U486-1 | 完成 | `_effective_order_step`、`_floor_decimal`、`_fmt_qty`、`_normalize_buy_fill` 统一精度与回报保护。R1-11、12 |
| U486-2 | 完成 | `_get_funding_symbol_balance`、`close_position_protective` 实施卖前门禁及有界自愈。事故复盘、R1-01 至 10、13、18 |
| U486-3 | 完成 | `_sell_core_position`、`_rebalance_core_sweep`、`_handle_open_earn_advice` 实现分态告警与待办保护。R1-08 至 10、14 至 17 |
| U486-4 | 完成 | 专项文件共 141 项用例，完成六个既有测试文件的兼容适配 |
| P0-1 | 完成 | `close_position_protective` L2840、2869，补发前重设钱包总量与累计成交基线。R1-01、02 |
| P0-2 | 完成 | `_sell_core_position` 独立返回 `fully_closed`、`pending`、`remaining_qty`、`target_met`。R1-08 至 10、16 |
| P0-3 | 完成 | `_place_equity_order` 标记协议异常，平仓仅允许确定性 4xx 余额拒绝缩量补发。R1-03 至 06 |
| P1-1 | 完成 | `_common_step` 计算共同合法步长，覆盖预算、钱包补记、止盈和最终序列化。R1-11 |
| P1-2 | 完成 | `_normalize_buy_fill` 与 `_reconcile_pending_buy_orders` 共用精确半步边界，独立保存 `leg_qty`。R1-12 |
| P1-3 | 完成 | `_get_funding_symbol_balance` 严格区分缺行、畸形响应、真实零及锁定余额。R1-08、13 |
| P1-4 | 完成 | `close_position_protective` 保留原目标、累计成交与末档成交，夜盘先取整再校验。R1-02、03、07 |
| P1-5 | 完成 | 六个既有测试文件完成最小适配，保留真实 `1+2+3=6` 汇总及重启后不重复记账断言 |
| P1-6 | 完成 | `_sell_core_position` 使用调用级 `failure_info` 和短锁诊断，避免并发污染。R1-14 |
| P1-7 | 完成 | `_handle_open_earn_advice` 按目标完成条件发送，成功后比较原始值清除待办。R1-15 至 17 |
| P2-1 | 完成 | 卖前及拒单重查使用 3 秒超时、一次网络尝试，兼容旧签名替身。R1-05、13 |
| P2-2 | 完成 | `_alert_core_sell_failure` 执行脱敏、截断及 HTML 转义，卖出诊断保留九位小数。补充告警测试 |
| P2-3 | 完成 | 严格区别本地差额与交易所残尘，验证无孤儿仓、无残尘重卖。事故复盘 |

## 三、事故复盘与 R1 测试矩阵

全部测试位于 `bot/tests/test_equity_spot_486405_fix.py`。

| 编号 | 测试函数与行号 | 实测结论 |
|---|---|---|
| 实盘复盘 | L112 `test_incident_qqq_20261230` | 通过。`8.61721913` 对 `8.617219126`，实际卖出 `8.61721912`，双表精确入账 |
| R1-01 | L149 `test_r1_01_reanchor_before_zero_fill` | 通过。两档重查前的余额下降均未误记为成交 |
| R1-02 | L161 `test_r1_02_http_second_leg_shrink` | 通过。累计 7、末档 3、原目标 10，部分成交正确 |
| R1-03 | L174 `test_r1_03_retry_unknown_tracks_new_cid` | 通过。补发超时或 502 保留首档 4 股，以新编号登记未决 |
| R1-04 | L191 `test_r1_04_unknown_never_replays` | 通过。HTTP 502 携带 486405 或无 HTTP 状态，仅提交一次 |
| R1-05 | L208 `test_r1_05_each_leg_has_one_retry`、L617 `test_r1_05_http_consecutive_rejections_and_unusable_balance` | 通过。每档最多补发一次，确定性拒绝无脏未决 |
| R1-06 | L221 `test_r1_06_disclaimer_isolated` | 通过。协议异常不会触发下单余额自愈 |
| R1-07 | L236 `test_r1_07_integer_before_notional` | 通过。夜盘取整后低于最低金额不补发 |
| R1-08 | L246 `test_partial_liquidation_keeps_switch[R1-08]` | 通过。可用 4、锁定 6，保留剩余仓位及待办 |
| R1-09 | L246 `test_partial_liquidation_keeps_switch[R1-09]` | 通过。首档成交、次档拒绝，仅登记实际成交 |
| R1-10 | L246 `test_partial_liquidation_keeps_switch[R1-10]` | 通过。次档 NEW 保留防重，不误报清零 |
| R1-11 | L278 `test_r1_11_specs_and_common_grid`、L288 `test_r1_11_invalid_steps`、L294 `test_r1_11_invalid_wire_qty_never_sent`、L301 `test_r1_11_buy_wire_budget_wallet_and_tp` | 通过。八位精度、非标准步长、名义和现金预算、钱包补记、止盈均覆盖 |
| R1-12 | L322 `test_r1_12_recheck_and_restart_preserve_nonterminal`、L637 `test_r1_12_legacy_intent_historical_roundup` | 通过。4e-9、5e-9、6e-9 边界、前档隔离、未决保护及重启恢复正确 |
| R1-13 | L365 `test_r1_13_degrade_without_blocking_stop`、L380 `test_r1_13_hard_zero`、L628 `test_r1_13_fast_query_skips_unrelated_assets_and_sums_matching_rows` | 通过。异常降级、明确零余额拦截及多行汇总正确 |
| R1-14 | L389 `test_r1_14_market_open_and_watchdog`、L426 `test_r1_14_diagnostics` | 通过。同标的无双卖，调用级失败原因独立 |
| R1-15 | L475 `test_r1_15_unfinished_keeps_advice` | 通过。全部未完成、未决及不可信分支保留待办 |
| R1-16 | L494 `test_r1_16_breaker_single_card_cas`、L525 `test_r1_16_breaker_incomplete_keeps_switch` | 通过。熔断已发送时不重复发卡，不覆盖新待办 |
| R1-17 | L541 `test_r1_17_keep_switch_after_failure_then_recover`、L562 `test_r1_17_open_cas_preserves_newer_switch` | 通过。降级、异常、发送失败及待办并发更新均保护 |
| R1-18 | L576 `test_r1_18_satellite_exits` | 通过。收盘移损、15 秒守护、紧急全平分别覆盖 FILLED 与 NEW，移损续测终态与两轮看门狗 |
| 补充告警 | L435 `test_bear_failure_step_and_redaction`、L447 `test_bear_unavailable`、L456 `test_half_allocation_requires_sell_target` | 通过。异常分类、脱敏、演练静默及降档目标验证正确 |

HTTP 核验通过替换 `session.request` 回放响应，实际执行原有签名请求、HTTP 状态解析及协议重发逻辑。

## 四、本轮快速专项验收

按派单仅运行下列六文件命令。补充对抗用例前同一命令返回 `258 passed in 56.73s`，退出码 0。最终运行如下。

```bash
bot/.venv/bin/python -m pytest \
  bot/tests/test_equity_spot_486405_fix.py \
  bot/tests/test_equity_spot_adapter.py \
  bot/tests/test_manual_earn_advice.py \
  bot/tests/test_write_api_hardening.py \
  bot/tests/test_audit_round3_remediation.py \
  bot/tests/test_pre_live_batch1_us.py -q
```

```text
........................................................................ [ 24%]
........................................................................ [ 48%]
........................................................................ [ 72%]
........................................................................ [ 96%]
............                                                             [100%]
300 passed in 67.73s (0:01:07)
```

最终退出码 `0`，失败数 `0`。本轮未运行八文件验收和全量套件。`test_simple_earn_auto_sweep.py`、`test_a1_us_150_trail_cap.py` 的兼容改动待主流程沙盒外验证。跨年基线文件 `test_slippage_and_yield_attribution.py` 未改。

## 五、改动边界与延期项

- `git status -suall`、`git diff --numstat`、`git diff --cached --stat` 和 `git diff --check` 已核对，暂存区为空，空白检查通过。任务目录内原有契约和会话文件未写入，仅更新本交接单。
- **P2-01 延期**。`bot/notify/telegram_bot.py` 保持原样。生产异步队列满 200 条关键消息时，普通建议卡可能被丢弃而调用仍返回 `True`，因此待办仍可能被清除。本轮验证到通知调用返回，无法保证实际入队或送达。按仲裁后续独立立项，签发时须在 `04_SIGNOFF.md` 再披露。
- 未修改交易信号、仓位系数、止损止盈价格公式、生产配置及其他禁改路径。未提交、推送、操作 VPS 或执行实盘、测试网交易。

## 六、2027-01-04 周一开盘现网存量自愈说明

以下为代码部署并签发后的预期行为，尚未执行现网部署。

若下周一开盘仍满足深熊清零条件，且现网余额与事故样本一致，预期处理如下。

| 环节 | 预期结果 |
|---|---|
| 本地 `QQQUSDT` 核心仓 | `8.61721913` 股 |
| Funding 实际可用余额 | `8.617219126` 股 |
| 有效委托步长 | `0.00000001` 股 |
| 卖前向下截断 | `8.61721912` 股 |
| 预期实际成交 | `8.61721912` 股 |
| 钱包精度残尘 | `0.000000006` 股 |
| 本地账面差额 | `0.000000010` 股 |
| 本地持仓 | 确认成交并满足结案条件后无 `OPEN` |
| `trade_history` | 精确记录 `8.61721912` 股 |
| `execution_fills` | 精确记录 `8.61721912` 股 |
| 后续看门狗 | 残尘低于识别门槛，无孤儿仓告警 |
| 后续调仓 | 不重复提交残尘卖单 |
| 活期建议 | 确认完成目标且无未决卖单后，按可信快照发送 |

无需手工修正 SQLite 持仓数量，无需数据库迁移，无需清除既有未决记录。

若钱包余额发生变化，适配器按当时真实可用量重新计算。若交易所明确返回 HTTP 400、业务码 `486405`，仅在重查后存在合法且更小的可卖量时允许本档补发一次。若提交超时、返回 5xx 或结果未知，则保留客户编号进入未决对账，禁止重复卖出。

## 七、遗留假设与交接结论

1. 旧记录优先使用 `leg_qty`，缺失时只有原始提交意图或已登记量与剩余预留量可辨认才重建。证据不足时记录诊断并保留回报。
2. 钱包差额仍假定核对期间没有其他同标的独立交易或人工划转。三秒快查仅约束单次 Funding 请求，校时、撤单和轮询各自计时。
3. 本轮仅用离线回放及临时 SQLite，未验证真实交易所延迟及 Telegram 送达。大额委托验证到 HTTP 数量字符串，既有 SQLite 数量字段仍为浮点。

11 项强制返工已完成快速专项验证。下一阶段由主流程在沙盒外执行规格第 4 节两条验收命令，再进入独立终审 R2。本轮未签发或部署。


---

## 补充记录：主流程沙盒外全量验收与 1 行兼容修复（2027-01-01）

- **1 行断言兼容修复**：在 `bot/tests/test_simple_earn_auto_sweep.py:1701`（`test_r4_p0_b11_flatten_while_working_command_open_orders_and_pause_before_redeem`），因 `P2-02` 将 `_place_equity_order(qty=...)` 改为直接传递 `Decimal`，首次全量 `ACCEPT1` 报 `506 passed, 1 failed`（`TypeError: unsupported operand type(s) for *: 'decimal.Decimal' and 'float'`）。主流程已按最小兼容将 `placed[0][1] * br.qqq_px` 改为 `float(placed[0][1]) * br.qqq_px`（未削弱任何断言，同文件 `L1691` 已为 `float(placed[-1][1])`）。
- **沙盒外独立验收实测（具备完整本机回环 TCP 权限，退出码均为 `0`）**：
  1. `bot/.venv/bin/python -m pytest bot/tests/test_simple_earn_auto_sweep.py -q` → **`42 passed in 21.53s`**
  2. `ACCEPT1`（8 个专项文件）→ **`507 passed in 165.59s (0:02:45)`**（`0 failed`）
  3. `ACCEPT2`（`bot/tests --ignore=bot/tests/test_slippage_and_yield_attribution.py -q`）→ **`788 passed in 226.23s (0:03:46)`**（`0 failed`，全部 4 项本地 HTTP 看板用例均真实通过）
  4. `git diff --check` → 退出码 `0`；`git diff --stat` → `9 files changed, 663 insertions(+), 377 deletions(-)`（含 `bot/exchange/binance_equity_spot.py`、`bot/runner.py`、`bot/storage/state_db.py` 与 6 个授权测试文件，另加新增未跟踪 `bot/tests/test_equity_spot_486405_fix.py`）。

---

## S3 R1 返工交接章节

**2027-01-01 · 任务 `20270101_us_equity_spot_486405_fix` · 分支 `feat/us-equity-spot-486405-fix`**

本轮依据 `01_SPEC.md` v2.2 第 5、6 节和 `03_AUDIT_GLOBAL_R2.md`，逐项对照 `03_GLOBAL_REVIEW_ELDER_R2.md` 的复现条件。以下记录仅覆盖 S3 R1。开工时已有 S2 差异，六个既有兼容测试文件本轮均未改动。

### 改动文件与函数

| 文件 | 本轮改动 |
|---|---|
| `bot/exchange/binance_equity_spot.py` | `_normalize_buy_fill`、`_normalize_buy_fill_decimal`、`_poll_order_detail`、`open_position_with_protection` 及内层 `wallet_increase` 处理精确回报、钱包基线和拒单证据。`close_position_protective`、`replace_stop_loss_atomic` 区分并透传外部锁定证据。 |
| `bot/runner.py` | `_reconcile_pending_buy_orders` 恢复明确拒单。`_buy_core_position`、`_run_market_open_locked` 在首次入账的同一操作锁内复核全平批次，释放操作锁后执行 `_close_late_buy`。 |
| `bot/runner.py` | `_sell_protect_remainder`、`_track_pending_sell`、`_record_trail_result`、`_apply_trail_sell`、`_reconcile_pending_sell_orders`、`flatten_all_positions` 贯通即时成交和未决卖单终态。 |
| `bot/runner.py` | `_apply_breaker_core_action`、`_ensure_breaker_core_liquidated` 固定和清除目标。`_check_probation_relatch`、`run_watchdog`、`_run_market_open_locked`、`_handle_telegram_update_locked` 在新锁存或确认恢复时重置目标。 |
| `bot/storage/state_db.py` | 仅改 `_credit_flatten_in_tx`、`apply_initial_buy_fill_atomic`、`apply_manual_flatten_atomic`、`apply_us_trail_atomic`。沿用原表结构、事务和流水接口。 |
| `bot/tests/test_equity_spot_486405_fix.py` | 新增 `test_s3_*` 离线用例。原 `test_p1_07_legacy_trail_dust_atomic_cleanup` 在终态复核时回放卖后真实残尘 `6e-9`，保留原回滚、重试和双表流水断言。 |
| `docs/dev_loop/20270101_us_equity_spot_486405_fix/02_HANDOFF.md` | 追加本章节，保留前轮记录。 |

### 六项销项表

| 编号 | 修复和离线验证 | 对应用例 |
|---|---|---|
| `P0-01` | 买前缺行或不可用时告警并直接返回零增量。存量 10 股，委托 5、10、15 股，`NEW 0` 保留未决，`CANCELED 0` 后两次重启均保持 10 股且无新增流水。完整开盘两档仅记首档 4 股，最终 14 股。 | `test_s3_missing_pre_balance_no_inventory_credit`、`test_s3_market_open_missing_inventory_between_legs` |
| `P0-02` | 全平按时间抵扣同标的各引擎在途买单。每单容量计入前档，并取 `qty` 和 `leg_qty` 较大值。反手卖出以 `US_LATE_CLOSE` 幂等键与首次买入同事务提交。`CORE` 和 `B` 各四组双线程交错，两次重启后钱包为零、无持仓和未决，买卖流水各 5 股，分次卖出精确为 4 和 1 股。另注入反手流水写入中断，验证回滚与重复提交。 | `test_s3_flatten_during_buy`、`test_s3_atomic_reverse_fill_rolls_back_and_replays_once` |
| `P1-04` | 扣除本单自身锁定，持久化外部锁定或撤单未确认的证据。常规平仓、移损、全平和熔断覆盖即时终态及 `NEW 0/4/9.98 → FILLED 9.98`。10 股按 100 美元卖出 9.98 股，剩余 0.02 股保持 `OPEN`，两轮看门狗无孤儿仓，清零熔断未完成。无保护证据时仅对超过 `1e-8` 的低名义或低数量残仓锁外快查一次。QQQ 从 `8.61721913` 卖出 `8.61721912` 正常结案，终态无额外钱包请求。 | `test_s3_locked_remainder_survives_terminal_and_watchdog`、`test_s3_terminal_verifies_unprotected_dust_once_outside_lock`、`test_s3_qqq_own_lock_does_not_protect_rounding_dust` |
| `P1-06` | `breaker_core_target_qty` 存放本轮绝对保留股数。10 股半配，首次累计 0 或 5 股、重启后终态 5 股，两轮看门狗均无额外卖出，完成后清空目标。首笔成交 2 股时下轮仅补卖 3 股。`/resume` 确认后 20 股新仓再次锁存，目标重锚为 10 股。 | `test_s3_breaker_half_pending_restart`、`test_s3_breaker_half_partial_then_sell_only_gap`、`test_s3_breaker_resume_reanchors` |
| R2 新增 `P1` | 明确拒单先写 `REJECTED`、`rejected_unsubmitted` 和零预留，再通知结算。仅无订单号且两项证据齐全时跳过找单。首档 4 股、二档 1 股返回 HTTP 400 `486405`，首次流水写入中断后重启两次，各引擎仅一条 4 股 `CORE` 或 `ENTRY` 流水，预留为零并解除防重。超时、502、无 HTTP 状态仍保留 `UNKNOWN` 和 100 美元预留。 | `test_s3_second_submit_crash_recovery`，协议拒单另由原 `test_p1_03_disclaimer_never_pending` 覆盖 |
| `P2-02` | 懒初始化缓存按订单保留原始十进制最大成交量，限 64 条。分档累计、加权金额和止盈数量使用 `Decimal`，轮询返回签名与止盈价公式不变。真实解析离线 JSON 以及浮点替身均验证止盈数量字符串为 `67108864.00000019`。 | `test_s3_large_native_tp_decimal_wire`、`test_s3_poll_cache_bounded_max_without_init` |

### 沙盒实测记录

本轮只运行以下四文件命令。每次均从工作区根目录执行。

```bash
bot/.venv/bin/python -m pytest bot/tests/test_equity_spot_486405_fix.py bot/tests/test_equity_spot_adapter.py bot/tests/test_a1_us_150_trail_cap.py bot/tests/test_write_api_hardening.py -q
```

首次运行退出码为 `1`。四个移损用例均保留了仓位，但实测数量为 `0.019999999999999574`，未通过精确等于 `0.02` 的断言。原始摘要如下。

```text
=========================== short test summary info ============================
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s3_locked_remainder_survives_terminal_and_watchdog[NEW-0-trail]
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s3_locked_remainder_survives_terminal_and_watchdog[NEW-4-trail]
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s3_locked_remainder_survives_terminal_and_watchdog[NEW-full-trail]
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s3_locked_remainder_survives_terminal_and_watchdog[immediate-trail]
4 failed, 442 passed in 124.25s (0:02:04)
```

通用平仓方法会对引擎 A 按写锁内数量重新做浮点减法。该方法保持原样。移损与人工全平两个授权事务在同一写锁内比较结果，仅对仍为 `OPEN` 且出现尾差的 A 仓写回十进制差额。复测保留精确断言，并补充 A 仓全平、反手流水回滚与幂等、无初始化缓存上限及大额非满量回报用例。

修复后用同一命令复测，退出码为 `0`，完整输出如下。

```text
........................................................................ [ 15%]
........................................................................ [ 31%]
........................................................................ [ 47%]
........................................................................ [ 63%]
........................................................................ [ 79%]
........................................................................ [ 95%]
.....................                                                    [100%]
453 passed in 123.03s (0:02:03)
```

`git diff --check` 退出码为 `0`，标准输出和错误输出均为空。另检查未跟踪的专项测试和交接单新增行，未发现行尾空白。暂存区为空。

### 遗留假设与验收边界

1. 离线回放使用合成行情、临时 SQLite 和受控双线程交错。未连接交易所，未操作生产 VPS，未执行真实下单、提交或推送。沙盒内按派单未运行全量 pytest，沙盒外 `ACCEPT1`、`ACCEPT2` 和独立复审仍待执行。本文不作部署签发。
2. 钱包增量仍依赖核对窗口内没有同标的独立交易或划转。买前缺行时以订单回报为准。若完整钱包查询持续缺行，既有看门狗仍可能按估算价格关仓，本轮未调整该机制。
3. `breaker_core_target_qty` 仅在本轮熔断首次有效读取时锚定。升级时已处于非零比例减仓途中且没有历史目标的旧锁存，只能从当时可见持仓起算。大额成交精确缓存仅用于进程内委托，数据库数量字段仍使用原有浮点类型。
4. 已知延期 `P2-01` 维持原裁决。Telegram 队列被 200 条关键告警占满时，普通建议仍可能丢失并被视为发送成功。`bot/notify/telegram_bot.py` 未改动。

### 沙盒外完整验收结果（主 VM，含完整回环 TCP）

已于 `2027-01-01T08:10:26Z ~ 08:17:54Z` 在主 VM 沙盒外顺序执行 `01_SPEC.md` 第 4 节全部两条正式验收命令，均以退出码 `0` 零失败通过：

| 验收命令 | 实测结果 | 日志文件 |
|---|---|---|
| `ACCEPT1`（8 专项文件） | `564 passed in 180.98s (0:03:00)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept1_s3.log` |
| `ACCEPT2`（`bot/tests --ignore=bot/tests/test_slippage_and_yield_attribution.py -q`） | `845 passed in 265.88s (0:04:25)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept2_s3.log` |

- `git diff --check`：退出码 `0`，无格式/冲突问题。
- 改动边界：`git status -s` 仅包含白名单文件（`bot/exchange/binance_equity_spot.py`、`bot/runner.py`、`bot/storage/state_db.py`、`bot/tests/test_equity_spot_486405_fix.py` 及此前 S2 已适配的 6 个既有测试文件，S3 R1 未改动该 6 个文件），无禁改文件变更。

## S4 R1 靶向收口交接章节

2027-01-01，分支 `feat/us-equity-spot-486405-fix`。依据 `01_SPEC.md` v2.3 冻结版第 5 至 7 节及 `03_AUDIT_S4_HARDENING.md` 执行。本轮只改下表涉及的三个生产文件、专项测试 `bot/tests/test_equity_spot_486405_fix.py` 和本交接单。数据库表结构未变，前轮六个兼容测试文件的工作树差异原样保留。

### 五项销项表

| 编号 | 改动文件与函数 | 验证结果 |
|---|---|---|
| S4-01 | `bot/exchange/binance_equity_spot.py` 的 `close_position_protective()` 按本档缺口是否大于 `_ORDER_GRID` 复核钱包 | 通过。委托 10 股、成交 9.99 股后撤单，常规平仓、全平、收盘移损、熔断均保留锁定的 0.01 股。两轮看门狗均无孤儿仓或误关仓，熔断完成标记为 `0`。满量成交未增加查钱包次数 |
| S4-02 | 同文件 `get_exchange_positions()` 按标的汇总 `locked + freeze`，仅在锁定量不超过 `1e-7` 时过滤低市值仓位 | 通过。每股 100 美元时保留 0.004 股锁仓，过滤未锁定的 0.004 股和 `6e-9` 股。跨行锁定与冻结量合计越界时保留，两轮巡检未提前完成熔断 |
| S4-03 | `bot/storage/state_db.py` 的 `apply_close_position_atomic()` 在写锁内用十进制扣减引擎 A 实仓，删除 `apply_manual_flatten_atomic()` 和 `apply_us_trail_atomic()` 的二次写回 | 通过。15 秒止损守护在单价 250 美元时卖出 9.98 股后精确剩 0.02 股，在单价 100 美元时卖出 0.65 股后精确剩 0.05 股。两组解锁后均在下一轮卖完 |
| S4-04 | `bot/runner.py` 的 `_close_late_buy()` 有界重试并成对保存抵扣量和反手成交。`bot/storage/state_db.py` 的 `apply_initial_buy_fill_atomic()`、`apply_pending_buy_fill_atomic()` 在写事务内弹出恢复字段，复用 `_record_reverse_sell_in_tx()` | 通过。`CORE`、`B` 均在全平 4 股后反手卖出晚到的 1 股。首次及恢复事务写入 `US_LATE_CLOSE` 时注入中断均完整回滚。解除故障后连续两次重启，买入仅 5 股，卖出仅 4 加 1 股，钱包归零，无持仓或未决单 |
| S4-05 | `bot/runner.py` 的 `SopBotEngine.__init__()`、`_ensure_breaker_core_liquidated()`、`_run_breaker_core_liquidation()` 将非演练熔断处理串行化，锁内复核完成标记 | 通过。开盘与看门狗双线程同时请求半仓熔断，初始 10 股，仅卖 1 笔 5 股、发 1 张建议卡。后到线程返回 `BREAKER_CORE_ALREADY_DONE`，余仓 5 股，`breaker_core_done` 为 `1`，`breaker_core_target_qty` 为空串 |

### 并发与恢复核对

- 已逐处核读 `_check_probation_relatch()`、`run_watchdog()` 的首次和重试分支、`_run_market_open_locked()`。四处调用清仓入口前均已释放 `_op_lock`。非演练调用先取 `_breaker_core_lock`，再短取 `_op_lock`。卖出和通知期间持有熔断锁，网络等待不占操作锁。演练不取熔断锁。
- 晚到买入仅在同标的正在退出且没有未决卖单、记录未损坏时等待，间隔 0.02 秒，最多 1 秒。模拟时钟验证超时共等待 50 次，未决和损坏两组均未等待。等待期间不持有操作锁。
- `patch_pending_buy()` 比对原快照并一次保存 `late_closed_qty` 与 `pending_reverse_sell`。后者保留原入场日期、引擎、数量、成交价、期望价、手续费、备注和 `US_LATE_CLOSE:{symbol}:{entry_date}:{pending_key}`。首次入账优先使用直接传入的完整成交，重启使用已保存记录。买入、反手流水和挂单变更共用同一个 `BEGIN IMMEDIATE` 事务。
- 补测反手卖出首档成交 3 股、未决末档已成交 1 股的情况。首次成功时一次记 4 股并推进末档进度。若首次事务失败，恢复记录仅含已结算的 3 股，末档 1 股由未决卖单对账登记，合计仍为 4 股。

### 实测命令与完整输出

本轮仅运行以下四文件命令。首次和复测使用相同参数。

```bash
bot/.venv/bin/python -m pytest bot/tests/test_equity_spot_486405_fix.py bot/tests/test_equity_spot_adapter.py bot/tests/test_a1_us_150_trail_cap.py bot/tests/test_write_api_hardening.py -q
```

首次运行退出码为 `1`。四处失败均为新增测试误要求全平返回时待处理项为空。全平快照形成时二档买单仍在途，按既有语义应报告待处理。修正为核对首笔已平 4 股且唯一待处理项为 `buy-2`，保留最终钱包、流水和未决状态断言。复测前另补两例反手卖出末档独立对账测试。

<details>
<summary>首次运行完整输出（仅清理空行的行尾空格）</summary>

```text
........................................................................ [ 15%]
........................................................................ [ 30%]
..............................................................FFFF...... [ 46%]
........................................................................ [ 61%]
........................................................................ [ 76%]
........................................................................ [ 92%]
.....................................                                    [100%]
=================================== FAILURES ===================================
_ test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[False-CORE] _

engine = <bot.runner.SopBotEngine object at 0x7fb49d7701a0>
broker = <bot.exchange.binance_equity_spot.BinanceEquitySpotAdapter object at 0x7fb49d7bbb60>
tmp_path = PosixPath('/tmp/pytest-of-antigravity/pytest-23/test_s4_late_buy_waits_for_inf0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x7fb49d71b1a0>
eng = 'CORE', crash = False

    @pytest.mark.parametrize("eng", ["CORE", "B"])
    @pytest.mark.parametrize("crash", [False, True])
    def test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill(
        engine, broker, tmp_path, monkeypatch, eng, crash,
    ):
        buy = prepare_five_share_buy(engine, broker, monkeypatch, eng)
        sym = CORE if eng == "CORE" else trail.SYM
        second_leg, flattened, waiting, released = Event(), Event(), Event(), Event()
        wallet_qty = 0
        buys, sells = [], {}
        broker.get_exchange_positions.side_effect = lambda: {sym: {"qty": wallet_qty}} if wallet_qty else {}
        broker._get_funding_symbol_balance.side_effect = lambda *a, **kw: balance(wallet_qty)
        broker._lookup_order_in_history = Mock(return_value=None)

        def submit(**kw):
            nonlocal wallet_qty
            assert not engine._op_lock._is_owned()
            if kw["side"] == "BUY":
                buys.append(kw["qty"])
                return f"buy-{len(buys)}"
            if kw["time_in_force"] == "GTC":
                return "tp"
            oid = f"sell-{len(sells)}"
            sells[oid] = float(kw["qty"])
            wallet_qty -= sells[oid]
            return oid

        def poll(oid, timeout_sec):
            nonlocal wallet_qty
            if oid in sells:
                return "FILLED", sells[oid], 100
            if oid == "buy-1":
                wallet_qty = 4
                return "CANCELED", 4, 100
            assert oid == "buy-2"
            if not second_leg.is_set():
                second_leg.set()
                assert flattened.wait(5)
                wallet_qty += 1
            elif not flattened.is_set():  # 全平撤查时二档仍在途
                return "NEW", 0, 0
            return "FILLED", 1, 100

        end_exit = engine._end_symbol_exit

        def finish_exit(symbol):
            if not flattened.is_set():
                # 全平已入账 4 股，仍持有退出权时放行二档。
                assert wallet_qty == 0 and symbol in engine._active_exit_syms
                flattened.set()
                try:
                    assert waiting.wait(5)
                finally:
                    end_exit(symbol)
                    released.set()
            else:
                end_exit(symbol)

        def wait_for_exit(seconds):
            if seconds == 0.02:
                assert not engine._op_lock._is_owned()
                waiting.set()
                assert released.wait(5)

        monkeypatch.setattr(runner.time, "sleep", wait_for_exit)
        engine._end_symbol_exit = finish_exit
        broker._place_equity_order = Mock(side_effect=submit)
        broker._poll_order_detail.side_effect = poll
        if crash:
            trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.idempotency_key GLOB 'US_LATE_CLOSE:*'")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(buy)
            assert second_leg.wait(5), future.result(timeout=1)
            key, = engine._get_pending_buy_orders()
>           assert not engine.flatten_all_positions()["failed"]
E           AssertionError: assert not [{'symbol': 'QQQUSDT', 'order_id': 'buy-2', 'status': 'NEW', 'reason': '存在在途未决买单(oid=buy-2)，尚未确认撤单终态，晚到成交将自动二次全平或需复核'}]

bot/tests/test_equity_spot_486405_fix.py:1467: AssertionError
_ test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[False-B] _

engine = <bot.runner.SopBotEngine object at 0x7fb49d812540>
broker = <bot.exchange.binance_equity_spot.BinanceEquitySpotAdapter object at 0x7fb49d71e6f0>
tmp_path = PosixPath('/tmp/pytest-of-antigravity/pytest-23/test_s4_late_buy_waits_for_inf1')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x7fb49d7bb230>
eng = 'B', crash = False

    @pytest.mark.parametrize("eng", ["CORE", "B"])
    @pytest.mark.parametrize("crash", [False, True])
    def test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill(
        engine, broker, tmp_path, monkeypatch, eng, crash,
    ):
        buy = prepare_five_share_buy(engine, broker, monkeypatch, eng)
        sym = CORE if eng == "CORE" else trail.SYM
        second_leg, flattened, waiting, released = Event(), Event(), Event(), Event()
        wallet_qty = 0
        buys, sells = [], {}
        broker.get_exchange_positions.side_effect = lambda: {sym: {"qty": wallet_qty}} if wallet_qty else {}
        broker._get_funding_symbol_balance.side_effect = lambda *a, **kw: balance(wallet_qty)
        broker._lookup_order_in_history = Mock(return_value=None)

        def submit(**kw):
            nonlocal wallet_qty
            assert not engine._op_lock._is_owned()
            if kw["side"] == "BUY":
                buys.append(kw["qty"])
                return f"buy-{len(buys)}"
            if kw["time_in_force"] == "GTC":
                return "tp"
            oid = f"sell-{len(sells)}"
            sells[oid] = float(kw["qty"])
            wallet_qty -= sells[oid]
            return oid

        def poll(oid, timeout_sec):
            nonlocal wallet_qty
            if oid in sells:
                return "FILLED", sells[oid], 100
            if oid == "buy-1":
                wallet_qty = 4
                return "CANCELED", 4, 100
            assert oid == "buy-2"
            if not second_leg.is_set():
                second_leg.set()
                assert flattened.wait(5)
                wallet_qty += 1
            elif not flattened.is_set():  # 全平撤查时二档仍在途
                return "NEW", 0, 0
            return "FILLED", 1, 100

        end_exit = engine._end_symbol_exit

        def finish_exit(symbol):
            if not flattened.is_set():
                # 全平已入账 4 股，仍持有退出权时放行二档。
                assert wallet_qty == 0 and symbol in engine._active_exit_syms
                flattened.set()
                try:
                    assert waiting.wait(5)
                finally:
                    end_exit(symbol)
                    released.set()
            else:
                end_exit(symbol)

        def wait_for_exit(seconds):
            if seconds == 0.02:
                assert not engine._op_lock._is_owned()
                waiting.set()
                assert released.wait(5)

        monkeypatch.setattr(runner.time, "sleep", wait_for_exit)
        engine._end_symbol_exit = finish_exit
        broker._place_equity_order = Mock(side_effect=submit)
        broker._poll_order_detail.side_effect = poll
        if crash:
            trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.idempotency_key GLOB 'US_LATE_CLOSE:*'")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(buy)
            assert second_leg.wait(5), future.result(timeout=1)
            key, = engine._get_pending_buy_orders()
>           assert not engine.flatten_all_positions()["failed"]
E           AssertionError: assert not [{'symbol': 'NVDAUSDT', 'order_id': 'buy-2', 'status': 'NEW', 'reason': '存在在途未决买单(oid=buy-2)，尚未确认撤单终态，晚到成交将自动二次全平或需复核'}]

bot/tests/test_equity_spot_486405_fix.py:1467: AssertionError
_ test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[True-CORE] _

engine = <bot.runner.SopBotEngine object at 0x7fb49d7b9490>
broker = <bot.exchange.binance_equity_spot.BinanceEquitySpotAdapter object at 0x7fb49d7bbb60>
tmp_path = PosixPath('/tmp/pytest-of-antigravity/pytest-23/test_s4_late_buy_waits_for_inf2')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x7fb49d7b9580>
eng = 'CORE', crash = True

    @pytest.mark.parametrize("eng", ["CORE", "B"])
    @pytest.mark.parametrize("crash", [False, True])
    def test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill(
        engine, broker, tmp_path, monkeypatch, eng, crash,
    ):
        buy = prepare_five_share_buy(engine, broker, monkeypatch, eng)
        sym = CORE if eng == "CORE" else trail.SYM
        second_leg, flattened, waiting, released = Event(), Event(), Event(), Event()
        wallet_qty = 0
        buys, sells = [], {}
        broker.get_exchange_positions.side_effect = lambda: {sym: {"qty": wallet_qty}} if wallet_qty else {}
        broker._get_funding_symbol_balance.side_effect = lambda *a, **kw: balance(wallet_qty)
        broker._lookup_order_in_history = Mock(return_value=None)

        def submit(**kw):
            nonlocal wallet_qty
            assert not engine._op_lock._is_owned()
            if kw["side"] == "BUY":
                buys.append(kw["qty"])
                return f"buy-{len(buys)}"
            if kw["time_in_force"] == "GTC":
                return "tp"
            oid = f"sell-{len(sells)}"
            sells[oid] = float(kw["qty"])
            wallet_qty -= sells[oid]
            return oid

        def poll(oid, timeout_sec):
            nonlocal wallet_qty
            if oid in sells:
                return "FILLED", sells[oid], 100
            if oid == "buy-1":
                wallet_qty = 4
                return "CANCELED", 4, 100
            assert oid == "buy-2"
            if not second_leg.is_set():
                second_leg.set()
                assert flattened.wait(5)
                wallet_qty += 1
            elif not flattened.is_set():  # 全平撤查时二档仍在途
                return "NEW", 0, 0
            return "FILLED", 1, 100

        end_exit = engine._end_symbol_exit

        def finish_exit(symbol):
            if not flattened.is_set():
                # 全平已入账 4 股，仍持有退出权时放行二档。
                assert wallet_qty == 0 and symbol in engine._active_exit_syms
                flattened.set()
                try:
                    assert waiting.wait(5)
                finally:
                    end_exit(symbol)
                    released.set()
            else:
                end_exit(symbol)

        def wait_for_exit(seconds):
            if seconds == 0.02:
                assert not engine._op_lock._is_owned()
                waiting.set()
                assert released.wait(5)

        monkeypatch.setattr(runner.time, "sleep", wait_for_exit)
        engine._end_symbol_exit = finish_exit
        broker._place_equity_order = Mock(side_effect=submit)
        broker._poll_order_detail.side_effect = poll
        if crash:
            trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.idempotency_key GLOB 'US_LATE_CLOSE:*'")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(buy)
            assert second_leg.wait(5), future.result(timeout=1)
            key, = engine._get_pending_buy_orders()
>           assert not engine.flatten_all_positions()["failed"]
E           AssertionError: assert not [{'symbol': 'QQQUSDT', 'order_id': 'buy-2', 'status': 'NEW', 'reason': '存在在途未决买单(oid=buy-2)，尚未确认撤单终态，晚到成交将自动二次全平或需复核'}]

bot/tests/test_equity_spot_486405_fix.py:1467: AssertionError
_ test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[True-B] _

engine = <bot.runner.SopBotEngine object at 0x7fb49d71de50>
broker = <bot.exchange.binance_equity_spot.BinanceEquitySpotAdapter object at 0x7fb49d71c3b0>
tmp_path = PosixPath('/tmp/pytest-of-antigravity/pytest-23/test_s4_late_buy_waits_for_inf3')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x7fb49d7b93a0>
eng = 'B', crash = True

    @pytest.mark.parametrize("eng", ["CORE", "B"])
    @pytest.mark.parametrize("crash", [False, True])
    def test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill(
        engine, broker, tmp_path, monkeypatch, eng, crash,
    ):
        buy = prepare_five_share_buy(engine, broker, monkeypatch, eng)
        sym = CORE if eng == "CORE" else trail.SYM
        second_leg, flattened, waiting, released = Event(), Event(), Event(), Event()
        wallet_qty = 0
        buys, sells = [], {}
        broker.get_exchange_positions.side_effect = lambda: {sym: {"qty": wallet_qty}} if wallet_qty else {}
        broker._get_funding_symbol_balance.side_effect = lambda *a, **kw: balance(wallet_qty)
        broker._lookup_order_in_history = Mock(return_value=None)

        def submit(**kw):
            nonlocal wallet_qty
            assert not engine._op_lock._is_owned()
            if kw["side"] == "BUY":
                buys.append(kw["qty"])
                return f"buy-{len(buys)}"
            if kw["time_in_force"] == "GTC":
                return "tp"
            oid = f"sell-{len(sells)}"
            sells[oid] = float(kw["qty"])
            wallet_qty -= sells[oid]
            return oid

        def poll(oid, timeout_sec):
            nonlocal wallet_qty
            if oid in sells:
                return "FILLED", sells[oid], 100
            if oid == "buy-1":
                wallet_qty = 4
                return "CANCELED", 4, 100
            assert oid == "buy-2"
            if not second_leg.is_set():
                second_leg.set()
                assert flattened.wait(5)
                wallet_qty += 1
            elif not flattened.is_set():  # 全平撤查时二档仍在途
                return "NEW", 0, 0
            return "FILLED", 1, 100

        end_exit = engine._end_symbol_exit

        def finish_exit(symbol):
            if not flattened.is_set():
                # 全平已入账 4 股，仍持有退出权时放行二档。
                assert wallet_qty == 0 and symbol in engine._active_exit_syms
                flattened.set()
                try:
                    assert waiting.wait(5)
                finally:
                    end_exit(symbol)
                    released.set()
            else:
                end_exit(symbol)

        def wait_for_exit(seconds):
            if seconds == 0.02:
                assert not engine._op_lock._is_owned()
                waiting.set()
                assert released.wait(5)

        monkeypatch.setattr(runner.time, "sleep", wait_for_exit)
        engine._end_symbol_exit = finish_exit
        broker._place_equity_order = Mock(side_effect=submit)
        broker._poll_order_detail.side_effect = poll
        if crash:
            trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.idempotency_key GLOB 'US_LATE_CLOSE:*'")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(buy)
            assert second_leg.wait(5), future.result(timeout=1)
            key, = engine._get_pending_buy_orders()
>           assert not engine.flatten_all_positions()["failed"]
E           AssertionError: assert not [{'symbol': 'NVDAUSDT', 'order_id': 'buy-2', 'status': 'NEW', 'reason': '存在在途未决买单(oid=buy-2)，尚未确认撤单终态，晚到成交将自动二次全平或需复核'}]

bot/tests/test_equity_spot_486405_fix.py:1467: AssertionError
------------------------------ Captured log call -------------------------------
ERROR    sop_bot:runner.py:4676 开盘候选单标异常(NVDAUSDT)，继续处理其余候选: injected
=========================== short test summary info ============================
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[False-CORE]
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[False-B]
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[True-CORE]
FAILED bot/tests/test_equity_spot_486405_fix.py::test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill[True-B]
4 failed, 465 passed in 150.90s (0:02:30)
```

</details>

复测退出码为 `0`。本轮新增 7 个测试函数，参数化后共 18 例，涵盖指定五组及等待上限、未决卖单拦截、反手末档独立对账。

```text
........................................................................ [ 15%]
........................................................................ [ 30%]
........................................................................ [ 45%]
........................................................................ [ 61%]
........................................................................ [ 76%]
........................................................................ [ 91%]
.......................................                                  [100%]
471 passed in 139.35s (0:02:19)
```

```bash
git diff --check
```

退出码为 `0`，标准输出和错误输出均为空。另将未跟踪的专项测试、交接单与本轮开始时的副本逐行比较，确认只在末尾新增内容，新增行无行尾空白。暂存区为空。

### 遗留假设与验收边界

1. 恢复依赖未决买单存在、反手成交快照已成功持久化且重启后能查到买单成交。交易所成交至本地快照提交之间的进程中断仍需人工核对。未决末档独立恢复时沿用反手汇总均价估算已结算部分费用，未新增逐档成交价字段。
2. 熔断互斥范围为同一引擎实例内的线程。晚到买入超过等待上限、存在未决卖单或未决记录损坏时不会强行接管退出权，剩余实仓需继续对账。
3. 本轮使用离线行情、临时 SQLite 和受控线程交错。未运行全量 pytest，主机沙盒外完整验收及独立复审待执行。前轮验收不替代本轮。未提交、推送、操作生产服务器或触发真实下单。

### S4 R1 沙盒外完整验收结果（主 VM，含完整回环 TCP）

已于 `2027-01-01T08:48:15Z ~ 08:55:40Z` 在主 VM 沙盒外顺序执行 `01_SPEC.md` 第 4 节全部两条正式验收命令，均以退出码 `0` 零失败通过：

| 验收命令 | 实测结果 | 日志文件 |
|---|---|---|
| `ACCEPT1`（8 专项文件） | `582 passed in 178.62s (0:02:58)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept1_s4.log` |
| `ACCEPT2`（`bot/tests --ignore=bot/tests/test_slippage_and_yield_attribution.py -q`） | `863 passed in 264.49s (0:04:24)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept2_s4.log` |

- `git diff --check`：退出码 `0`，无格式/冲突问题。
- 禁改文件核查：`git diff 08341f2 --exit-code -- bot/core bot/crypto_runner.py bot/exchange/binance_futures.py bot/notify/telegram_bot.py bot/tests/test_slippage_and_yield_attribution.py pine/ backtest/ backups/ bot/config/ '.env*' '**/.env*'` 退出码 `0`，全部禁改文件零差异。

## S5 R1 终局收口交接章节

本轮按 `03_AUDIT_GLOBAL_R3.md` 和 `03_GLOBAL_REVIEW_ELDER_R3.md` 第五节复现条件返工。分支为 `feat/us-equity-spot-486405-fix`，基线为 `08341f2`，保留前轮未提交改动。

### 三项销项表

| 编号 | 修改内容 | 四文件离线回归结果 |
|---|---|---|
| `R3-P1-01` | `bot/exchange/binance_equity_spot.py` 的 `close_position_protective()` 在本档缺口大于一格时复核卖后锁仓。非终态扣除本单锁定量，仅有可信卖前基线时按钱包差额补记成交。 | 通过。卖前缺行或查询异常时，深熊开盘、默认熔断、收盘移损、`/flatten` 均保留 `0.01` 股 `OPEN`，双表仅记 `9.99` 股，无建议卡，待办保留。默认熔断未完成，两轮看门狗无孤儿仓。满量及仅差一格均无额外快查。 |
| `R3-P1-02` | 同文件 `get_exchange_positions()` 将空值按零解析，用 `Decimal` 按标的汇总总量及锁定、冻结量，再应用 `1e-7` 股和低于 0.50 美元的过滤条件。 | 通过。合计锁定 `9.9e-8`、`1e-7` 股时过滤低市值仓位，`1.01e-7` 股时保留 `0.004` 股，两轮看门狗未关仓、未完成熔断。未锁定的 `6e-9` 股仍过滤。 |
| `R3-P2-01` | `bot/runner.py` 的 `_apply_breaker_core_action()` 读取本次卖出诊断，仅当目标系数大于 `0.001`、卖出返回 `None` 且原因为 `below_minimum` 时按 `BREAKER_CORE_TARGET_MET` 收尾。 | 通过。半仓即时成交和未决重启恢复均只卖一次 `4.99` 股，保留 `5.01` 股，两轮看门狗后完成标记为 `"1"`、目标清空，无失败告警。默认清零下锁定 `0.02` 股仍为 `"0"`。 |

### 测试与实测输出

仅在 `bot/tests/test_equity_spot_486405_fix.py` 末尾追加三组 `test_s5_*`，按表中顺序分别为 24、3、3 例，共 30 例。

```bash
bot/.venv/bin/python -m pytest bot/tests/test_equity_spot_486405_fix.py bot/tests/test_equity_spot_adapter.py bot/tests/test_a1_us_150_trail_cap.py bot/tests/test_write_api_hardening.py -q
```

退出码为 `0`，原始输出如下。

```text
........................................................................ [ 14%]
........................................................................ [ 28%]
........................................................................ [ 43%]
........................................................................ [ 57%]
........................................................................ [ 71%]
........................................................................ [ 86%]
.....................................................................    [100%]
501 passed in 155.43s (0:02:35)
```

```bash
git diff --check
```

退出码为 `0`，无输出。专项测试与本交接单均为未跟踪文件，已另行逐字节核对原内容及检查追加行的行尾空白。开工前后 `bot/storage/state_db.py`、`01_SPEC.md` 和六个既有测试文件的校验值一致。其余禁改路径相对基线无差异，暂存区为空。

### 遗留事项与验收边界

- 卖后锁仓识别依赖钱包返回可信的目标行。卖前无基线时，成交量以订单回报为准。
- 已知延期项 `P2-01` 仍保留。通知队列被 200 条关键告警占满时，普通活期建议可能丢失。本轮未改通知模块。
- 本轮仅运行指定四文件离线单测，全量验收留给主虚拟机在沙盒外执行。未提交、推送、操作生产服务器或触发实盘下单。

### S5 R1 沙盒外完整验收结果（主 VM，含完整回环 TCP）

已于 `2027-01-01T09:12:00Z ~ 09:20:11Z` 在主 VM 沙盒外顺序执行 `01_SPEC.md` 第 4 节全部两条正式验收命令，均以退出码 `0` 零失败通过：

| 验收命令 | 实测结果 | 日志文件 |
|---|---|---|
| `ACCEPT1`（8 专项文件） | `612 passed in 199.37s (0:03:19)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept1_s5.log` |
| `ACCEPT2`（`bot/tests --ignore=bot/tests/test_slippage_and_yield_attribution.py -q`） | `893 passed in 290.27s (0:04:50)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept2_s5.log` |

- `sha256sum -c /tmp/u486_s5_baseline.sha256`：全部通过（`bot/storage/state_db.py` 与六个既有测试文件在 S5 轮零变动）。
- `git diff --check`：退出码 `0`；禁改路径差异退出码 `0`。

## S6 R1 单点终局收口交接章节

本轮按 `03_AUDIT_GLOBAL_R4.md` 修复唯一阻断项 `R4-P1-01`。分支为 `feat/us-equity-spot-486405-fix`，基线为 `08341f2`，保留前轮未提交改动。

### 改动与验证

- `bot/runner.py` 的 `_sell_core_position()` 新增关键字参数 `allow_dust_sweep: bool = True`。卖量按步长向下取整，余仓价值、最小数量和卖出名义金额均用 `Decimal` 比较。用 `math.isfinite` 和正值检查拦截无效买一价，按审计要求返回 `below_minimum`。
- `_apply_breaker_core_action()` 显式传入 `allow_dust_sweep=(target_mult <= 0.001)`。有保留目标时禁止扩大卖量，低于起卖门槛的缺口沿用 `BREAKER_CORE_TARGET_MET` 收尾。默认清零仍要求实际剩余股数归零。
- `bot/tests/test_equity_spot_486405_fix.py` 末尾追加 `test_s6_breaker_half_never_sweeps_retained_core`，共 9 例。最低名义金额为 5 美元，退出滑点为零。

| 场景 | 实测结果 |
|---|---|
| 半仓熔断，初始 0.04 股，单价 250 或 251 美元，首笔成交 0.01 股 | 两种价格均覆盖即时撤单和 `NEW 0 → 重启 → CANCELED`。仅委托一次 0.02 股，两轮看门狗后保留 0.03 股。 |
| 半仓熔断，初始 0.10 股，单价 100 美元，首笔成交 0.029 股 | 即时与重启路径均仅委托一次 0.05 股，两轮看门狗后保留 0.071 股。 |
| 半仓熔断，初始 0.08 股，单价 100 美元 | 初始待卖金额为 4 美元，零委托，保留 0.08 股。 |
| 默认清零，锁定 0.02 股，单价 100 美元 | 返回 `below_minimum`，零委托，持仓保留，`breaker_core_done == "0"`。 |
| 普通宏观降档，初始 0.03 股，单价 250 美元 | 计划卖出 0.01 股，预计余仓恰好 5 美元。待卖金额仅 2.50 美元，返回 `SELL_SKIPPED`，零委托，保留 0.03 股。 |

全部半仓用例最终均为 `breaker_core_done == "1"`、`breaker_core_target_qty == ""`，无未决卖单。六个部分成交用例的 `trade_history` 和 `execution_fills` 均仅记录首笔实际成交。

### 四文件精准单测与格式检查

```bash
bot/.venv/bin/python -m pytest bot/tests/test_equity_spot_486405_fix.py bot/tests/test_equity_spot_adapter.py bot/tests/test_a1_us_150_trail_cap.py bot/tests/test_write_api_hardening.py -q
```

退出码为 `0`，实测输出如下。

```text
........................................................................ [ 14%]
........................................................................ [ 28%]
........................................................................ [ 42%]
........................................................................ [ 56%]
........................................................................ [ 70%]
........................................................................ [ 84%]
........................................................................ [ 98%]
......                                                                   [100%]
510 passed in 150.94s (0:02:30)
```

```bash
git diff --check
```

退出码为 `0`，无输出。

### 验收边界

- 按 R4 指令，无效买一价与低名义缺口共用 `below_minimum`。有保留目标时两者都会按达标收尾。本轮新增用例使用有效报价。
- 本轮仅运行指定四文件离线单测，全量验收留给主虚拟机在沙盒外执行。已知延期项 `P2-01` 保持原状。未提交、推送、操作生产服务器或触发真实下单。

### S6 R1 沙盒外完整验收结果（主 VM，含完整回环 TCP）

已于 `2027-01-01T09:32:34Z ~ 09:40:33Z` 在主 VM 沙盒外顺序执行 `01_SPEC.md` 第 4 节全部两条正式验收命令，均以退出码 `0` 零失败通过：

| 验收命令 | 实测结果 | 日志文件 |
|---|---|---|
| `ACCEPT1`（8 专项文件） | `621 passed in 200.20s (0:03:20)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept1_s6.log` |
| `ACCEPT2`（`bot/tests --ignore=bot/tests/test_slippage_and_yield_attribution.py -q`） | `902 passed in 277.81s (0:04:37)`（退出码 `0`） | `docs/dev_loop/20270101_us_equity_spot_486405_fix/logs/accept2_s6.log` |

- `sha256sum -c /tmp/u486_s6_baseline.sha256`：全部 9 项锁定文件（`binance_equity_spot.py`、`state_db.py`、`01_SPEC.md` 与六个既有测试文件）校验通过，S6 轮零改动。
- `git diff --check`：退出码 `0`；禁改路径差异退出码 `0`。
