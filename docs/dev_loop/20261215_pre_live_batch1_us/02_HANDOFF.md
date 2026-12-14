# 第 1 轮交接单｜实盘前整改批次 1（美股主线与共享底座）

任务 `20261215_pre_live_batch1_us`，分支 `feat/pre-live-batch1-2-hardening`，工作区起点 `c55692b`，分支基于 `main` 的 `b068256`。已阅读根目录 `AGENTS.md` 和本轮 `01_SPEC.md`。

**本轮九项已落地。** 新增专项 53 项，选跑既有回归 17 项，最终联合运行 70 项通过。此数字仅指下列本地 pytest 用例。冻结回放与全套验收仍由 Neon 在洁净室执行。

## 修改文件与行为

| 文件 | 本轮改动 |
| --- | --- |
| `bot/exchange/binance_equity_spot.py` | P0-01、P2-07。每档先以客户端编号登记 `SUBMITTING`，再发送并回填交易所订单号。登记异常不发送，明确拒绝释放预留，未知结果保留。终态释放本档。活动挂单保留 `clientOrderId` 供匹配。 |
| `bot/runner.py` | 透传回调、核算预留、按订单增量补记卫星与核心成交。增加卖单跨轮查撤、红警和退出互斥。全平查仓异常立即暂停，披露查仓失败、退出锁忙与撤单未决。启动先校验配置，开盘前对账失败阻断新增，守护任务注册后异步排队收盘补跑。 |
| `bot/storage/state_db.py` | P0-05、P1-07。增加运行模式与美股场所白名单校验。原有平仓事务增加可选参数，同步提交卖单进度、持仓及成交流水，无表结构变更。 |
| `bot/core/capital_ledger.py` | P1-08。有仓、有份额且可信权益非正时按 100% 回撤判断熔断。降级时保留上一净值。非正权益或已熔断时均禁止新增风险。 |
| `bot/tests/test_pre_live_batch1_us.py` | 新增 53 项离线测试，覆盖全部九项及二档超时、重启防重、事务回滚、休眠标记和异常配置。 |
| `docs/dev_loop/20261215_pre_live_batch1_us/02_HANDOFF.md` | 本轮交接与实测记录。 |

## 重点验收

- P0-01、P2-07、P1-06。下单超时拦截后续候选，明确 4xx 拒绝清理预留。首档终态后允许二档重试，其他未决单仍拦截。已入账 4 股、同单终态累计 10 股仅补 6 股。底仓 4 股加独立新单 4 股变为 8 股。两档合计成交和当前订单已入账量分开记录。
- P0-05。大小写、首尾空白、空串、空值、缺项和未知值均在构造数据库及适配器前被拒绝。显式提供的合法模式覆盖值优先。
- P1-05、P1-07。查仓失败在继续查挂单前已暂停。未决买单、未决卖单、退出忙和外部挂单撤单未确认均如实披露。保留 B11-01 的 `pending_orders` 与 `failed`。模拟卖单终态清除记录失败，仓位与流水同步回滚，重试仅扣增量。
- P1-08、P1-13、P1-14。可信零权益和负权益触发熔断，降级不误熔断。开盘对账异常、孤儿仓、未决买卖单均阻断卫星及 QQQ 新买单，保留退出。验证守护任务先注册，收盘漏跑通过 `DateTrigger` 延后 3 秒执行，已完成时不补跑。

## 自测环境与实测命令

在仓库根目录通过本地 Node 的 `execFile` 直接调用内置 Python 3.12.14 和 pytest 9.2.0。PowerShell 执行器初始化失败，改用可用的本地运行时。仅借用 `bot/.venv/Lib/site-packages` 依赖。以下为同参数的 PowerShell 复现方式。

```powershell
$py = 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe'
$env:PYTHONPATH = 'bot/.venv/Lib/site-packages'
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
& $py -c 'from pathlib import Path; import sys; [compile(Path(p).read_bytes(),p,"exec") for p in sys.argv[1:]]; print("OK")' bot/runner.py bot/exchange/binance_equity_spot.py bot/storage/state_db.py bot/core/capital_ledger.py bot/tests/test_pre_live_batch1_us.py
& $py -m pytest -p no:cacheprovider -q --tb=short bot/tests/test_pre_live_batch1_us.py
& $py -m pytest -p no:cacheprovider -q --tb=short bot/tests/test_equity_spot_adapter.py bot/tests/test_core_sweep_b15.py bot/tests/test_telegram_and_web.py::test_telegram_flatten_two_step_confirmation_and_cancel bot/tests/test_telegram_and_web.py::test_market_open_sends_telegram_execution_summary bot/tests/test_capital_flows_and_nav.py::test_large_withdraw_never_triggers_drawdown_breaker bot/tests/test_capital_flows_and_nav.py::test_auto_deposit_preserves_nav_and_scales_next_order bot/tests/test_audit_round6_live_hardening.py::test_p1_eng_4_client_sl_unfilled_red_alert_throttling_and_p2_defaults
& $py -m pytest -p no:cacheprovider -q --tb=short bot/tests/test_pre_live_batch1_us.py bot/tests/test_equity_spot_adapter.py bot/tests/test_core_sweep_b15.py bot/tests/test_telegram_and_web.py::test_telegram_flatten_two_step_confirmation_and_cancel bot/tests/test_telegram_and_web.py::test_market_open_sends_telegram_execution_summary bot/tests/test_capital_flows_and_nav.py::test_large_withdraw_never_triggers_drawdown_breaker bot/tests/test_capital_flows_and_nav.py::test_auto_deposit_preserves_nav_and_scales_next_order bot/tests/test_audit_round6_live_hardening.py::test_p1_eng_4_client_sl_unfilled_red_alert_throttling_and_p2_defaults
```

语法检查、最终版专项单跑、既有回归单跑、最终联合运行的实际标准输出依次如下。四次均成功，标准错误为空。

```text
OK

.....................................................                    [100%]
53 passed in 15.58s

.................                                                        [100%]
17 passed in 5.18s

......................................................................   [100%]
70 passed in 31.13s
```

过程记录：扩充前两次专项输出为 `47 passed in 16.43s`、`47 passed in 15.46s`。第二次未收集到新追加的 6 项，检查后确认写入函数仍引用旧文本，重新写入并核对文件后收集到 53 项。首次联合运行外层工具返回 `js execution timed out; kernel reset, rerun your request`，未计入通过次数。延长等待后原命令重跑，退出码 0，得到上述联合结果。

## 遗留假设与审计边界

- 未取得交易所订单号且未能通过同标的、同方向与客户端编号匹配的买单继续占用预留。发送结果未知且没有订单号的卖单不能自动查单，将持续告警并阻断该标的重复卖出，需人工核实。无可靠撤单终态时全平继续披露待处理项。
- 历史买单缺失 `recorded_filled_qty` 时按规格从 0 计算。若升级前已有部分入账的旧记录，需核对历史流水。买单仓位更新与进度标记仍是分开写库，未验证两次写入之间进程中断的恢复。
- 本轮只用离线替身与临时数据库。按规格第 2 节，未运行 `bot/.venv` 解释器、全量 pytest 或 `04_REPLAY.md`。冻结回放目标仍为 69 通过、0 失败、1 待核 B11-01、0 疑似回归，未在本轮复验。
- 未改加密线、策略参数、标的池、生产配置、Pine、备份、冻结基线及密钥文件。未执行提交、推送、部署或实盘下单。
