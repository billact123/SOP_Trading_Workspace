# 实盘前整改批次 2 加密主线 · 第 1 轮交接

任务 `20261215_pre_live_batch2_crypto`，分支 `feat/pre-live-batch1-2-hardening`。本地起点为 `b3819d8`，位于批次 1 的 `438b8b7` 和两次规格书提交之后。

**本轮未达到全量通过条件，暂不签发。** 备用解释器下加密专项 119 项全部通过，全量 360 项中通过 356 项，失败 4 项。项目虚拟环境在启动 pytest 前退出。下方分开记录两种运行方式。

## 改动文件

| 文件 | 改动与核验重点 |
| --- | --- |
| `bot/storage/state_db.py` | 新增 `crypto_intents`、`begin_crypto_intent`、`finish_crypto_intent`。复用 `bot_state`，事务内校验同标的在途单和增险锁。未变更表结构或既有方法。 |
| `bot/exchange/binance_futures.py` | 每档委托独立编号、终态查单与累计差额、紧急自救和普通平仓归零核验、逐单撤销、保护条件核对、账户与流水校验。 |
| `bot/crypto_runner.py` | 配置与权限检查、共用巡检快照、自动和半自动准入、重启查单、方向对账、余仓补损和统一结算、恢复事务与全平复查。 |
| `bot/tests/test_pre_live_batch2_crypto.py` | 新增加密专项，使用替身和临时 SQLite 数据库。 |
| `docs/dev_loop/20261215_pre_live_batch2_crypto/02_HANDOFF.md` | 本轮交接与验收证据。 |

## 逐项实现

| 编号 | 行为 |
| --- | --- |
| P0-02 | 买入、卖出与紧急减仓按 `clientOrderId` 先登记再发送。首档回报在途时只查单，未证明终态便冻结批次。终态有缺口时仅发差额。巡检按原编号查证，重启不重放。 |
| P0-03 | 自救要求 `FILLED`、足量成交和带方向净仓为零。普通平仓须验证净仓后才清理保护。未知、部分或反向余仓进入暂停告警与实仓复核。 |
| P0-04 | 按标的、反向侧、剩余数量、只减仓、价格与有效状态认领保护。V6 不接受普通限价单。孤儿仓先登记，再与既有仓共用一次核验，击穿转统一结算。 |
| P0-05 | 启动前校验精确模式、`execution.venue`、`bot_id` 与 `account_group`。缺文件不回退。 |
| P1-01 | 两个开仓入口共用前置巡检和 `nav.snapshot`，检查增险许可、保证金和权限。合约设置后复核，订单登记时再检查持久化锁。止损、止盈、减仓独立运行。 |
| P1-02 | 首次流水降级时不追加权益快照，不重复拉账户。复用共享账本已有的延迟建账逻辑。 |
| P1-03 | 拒绝畸形页、缺损元素、非法金额和时间、流水号冲突、满页无法推进或达到页数上限。划转跨页重读末毫秒并去重，正常空页解除降级。 |
| P1-04 | 先验证净值再解除熔断，暂停位、锁存位、峰值与试运行锚点同事务写入。降级样本不能触发试运行转移，`/status` 不结束试运行。 |
| P1-05 | 发起 `/flatten` 即暂停，枚举仓位、普通单、Algo 单和本地在途意图。按单验证撤销结果，最后重读，查证失败或仍有余仓的标的不列为已平。 |
| P1-08 | 拒绝非预期结构、缺核心字段、布尔冒充数值、非有限数及重复单向仓位。 |
| P1-12 | 仅读取加密专用交易凭据。权限不明冻结增险，提现权限启用拒绝启动。生息抵押要求严格布尔值和可用保证金。 |

## 验收记录

在工作区根目录通过本地 Node 子进程直接运行下列两条指定命令。两次均退出 103，未进入测试收集。

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests/test_pre_live_batch2_crypto.py -v
bot\.venv\Scripts\python.exe -m pytest bot/tests -v
```

两次标准错误相同，原文如下。

```text
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
```

PowerShell 沙箱初始化出现 `orchestrator_helper_launch_canceled` 和 `orchestrator_helper_exit_nonzero`，申请在沙箱外执行时工具返回 `approval request failed`。未更改虚拟环境。备用运行使用本机内置 Python 3.12.14 和项目 `bot/.venv/Lib/site-packages` 中的 pytest 9.2.0。首轮有缓存写入权限警告，最终运行关闭 pytest 缓存与字节码写入。以下是最终子进程命令的 PowerShell 等价写法。

```powershell
$py = 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe'
$env:PYTHONPATH = "$PWD\bot\.venv\Lib\site-packages"
$env:PYTEST_ADDOPTS = '-p no:cacheprovider'
& $py -B -X utf8 -m pytest bot/tests/test_pre_live_batch2_crypto.py -v
& $py -B -X utf8 -m pytest bot/tests -v
```

### 最终输出摘录

加密专项退出 0，原始摘要如下。

```text
collecting ... collected 119 items
============================ 119 passed in 28.35s =============================
```

全量测试退出 1。其中批次 1 的 `test_pre_live_batch1_us.py` 通过 53 项，`test_simple_earn_auto_sweep.py` 通过 42 项，本次加密专项通过 119 项。这些用例均包含在全量统计内。

```text
collecting ... collected 360 items
FAILED bot/tests/test_audit_p0_p3_remediation.py::test_e7_crypto_semi_auto_approve_and_reject_callbacks
FAILED bot/tests/test_audit_round2_batch2.py::test_c1_c2_c3_c4_crypto_close_before_cancel_tristate_query_emergency_orphan_and_partial_trail
FAILED bot/tests/test_audit_round2_batch3.py::test_c7_c8_c9_stop_retry_reuses_cid_security_violation_and_60s_confirm
FAILED bot/tests/test_order_safety.py::test_entry_sl_fail_triggers_emergency_flatten
================== 4 failed, 356 passed in 216.42s (0:03:36) ==================
```

较早的调试轮通过 Python 的 `pytest.main` 调用同一项目依赖。首次专项、首次全量和八项失败用例复跑的原始摘要依次如下。其后追加九项专项用例，并完成上面的最终重跑。

```text
======================= 110 passed, 1 warning in 23.70s =======================
============ 8 failed, 343 passed, 2 warnings in 178.08s (0:02:58) ============
=================== 4 failed, 4 passed, 2 warnings in 2.09s ===================
```

### 四项旧用例与新安全要求的冲突

| 旧用例 | 实际触发点 | 新专项中对应的正向验证 |
| --- | --- | --- |
| `test_e7_crypto_semi_auto_approve_and_reject_callbacks` | `FakeCryptoBroker` 缺少 `get_exchange_positions` 和 `get_open_orders`。P1-01 要求前置巡检通过，现拒绝新增仓位，旧用例仍要求 BTCUSDT 入库。 | `test_approval_with_verified_inspection_and_fresh_snapshot` |
| `test_c1_c2_c3_c4_crypto_close_before_cancel_tristate_query_emergency_orphan_and_partial_trail` | 模拟函数对所有接口都返回订单字典，未提供净仓证明。旧断言要求一次平仓请求后立即撤单，与 P0-03 冲突。这个复合用例在首段中断，后续各段未执行。 | `test_verified_close_orders_only_after_zero`、`test_watchdog_after_restart_adopts_late_fill`、`test_exchange_only_flatten_rechecks_actual` |
| `test_c7_c8_c9_stop_retry_reuses_cid_security_violation_and_60s_confirm` | 超时后查到的记录只有 `algoId` 与 `clientAlgoId`，无法证明方向、只减仓、数量、触发价和状态。P0-04 拒绝认领。后续启动配置也缺少 P0-05 要求的身份字段。该用例在首段中断。 | `test_stop_timeout_requires_same_cid_and_valid_protection`、`test_permission_unknown_blocks_only_open` |
| `test_entry_sl_fail_triggers_emergency_flatten` | 模拟成交无 `status`，后续查单与查仓返回空字典。旧断言要求自救成功且最后一个请求为市价单。P0-02、P0-03 要求先查终态并在自救后验证净仓。 | `test_emergency_only_after_verified_fill`、`test_emergency_proof` |

原规格只列出新增专项文件。本轮没有修改、屏蔽或跳过这四项旧测试。建议 Neon 核准上述夹具与断言的同步更新后再执行全量验收。

## 遗留假设与审计重点

- 正式启动要求 `execution.mode` 和 `execution.venue`。身份字段可放在 `execution` 或顶层，同时提供时必须一致。显式指定原有纸面模板可供离线回放解析，实际构建仍执行完整校验。未改模板或任何密钥文件。
- 采用单向持仓。单标的 `positionRisk` 必须给出对应记录，空列表不作为归零证据。孤儿仓沿用原有的 3% 保护距离，若存在同方向在途开仓的初始止损则优先使用它。
- `NOT_FOUND`、超时及异常回包均保留待查意图。若长期无法获得终态，需人工核对交易所和本地记录。权限异常后需重新完成启动校验。未连接真实交易所验证。
- 仅核验本地测试和受控文件。未执行推送、远程部署、真实委托或冻结目录回放。未改美股调度器、共享资本账本、既有测试、配置模板或禁改目录。
