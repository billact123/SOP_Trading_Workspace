# A1_US_150 美股吊灯封顶交接单

## P1 第 1 轮 · 2026-12-22

分支为 `feat/a1-us-150-prod`。按 [终版规格书](./01_SPEC.md) 的单阶段定义完成 1A、1B、1C。所有成交测试均使用离线替身和临时 SQLite。

### 修改文件

| 文件 | 本轮改动 |
| --- | --- |
| `bot/core/models.py` | 在 `created_at` 后追加 `entry_atr`，默认 0.0，保留原位置参数顺序。 |
| `bot/storage/state_db.py` | 新库建列，旧库按表结构幂等补列。读写清洗异常值。原子部分平仓沿用库内数值，常规更新保留 OPEN 条件，重开仓覆盖旧值。 |
| `bot/runner.py` | 引擎 A 从信号日读取 ATR，贯通提交前回调、提交收尾、重启增量对账、晚到成交、保护性平仓残仓和即时建仓。合并时保留已有有效值。 |
| `bot/core/strategy_us_v3b.py` | 增加清洗与封顶函数。池内外移损按 QQQ 日期截断后复核日线数量与末日，使用同一公式。历史模拟保留入场当日忽略高点的时序。 |
| `bot/config/settings.example.yaml` | 美股 V4 示例设为 1.5，并注明关闭方式及其对既有止损的影响。 |
| `pine/SOP_US_v4_币安24H全自动版.pine` | 本地引擎 A 从 `pend_atr` 取值，平仓清空，移损使用封顶 ATR，保留最小跳动门槛。 |
| `bot/tests/test_a1_us_150_trail_cap.py` | 新增 43 个用例，覆盖固定样例、异常值、日期截断、迁移与持仓、六条成交路径、买一价击穿、历史模拟及配置。 |
| `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` | 新增本轮交接与验收记录。 |

### 核验要点与遗留假设

- 固定样例按规格书顺序得到 99、99、106、92。池内与池外均对照物理截断后的结果，含基准日缺失、截断后为空。实盘收盘评估入场日仅更新峰值。模拟用信号日 ATR 4、入场日 ATR 8 和高点 157 验证入场日不计该高点，开启与关闭封顶的退出价分别为 99 和 92。
- 买一价 98 位于旧公式轨道 92 和新轨道 99 之间。离线复用现货适配器判定，10 股全部成交后关仓，零成交或成交 3 股后分别保留 10 股或 7 股，剩余仓止损均为 99。
- Python 未配置时倍数为 0.0。旧仓与缺少有效信号 ATR 的旧挂单按 0.0 回退，不推算历史信号值。CORE 与孤儿仓默认 0.0。倍数设回 0.0 只取消后续封顶，已经上移的止损不会放宽。
- 本轮仅更新本地源码与示例。Pine 仍需在 TradingView 云端独立编译并同步预警，正式配置启用与云端操作均待另行授权。未修改真实配置、加密策略或执行逻辑，未下实盘单、推送、打标签或部署。

### 实测记录

在工作树根目录通过 PowerShell 调用主工作区虚拟环境，Python 3.12.10，pytest 9.2.0。下列测试输出摘录收集数和结果行。

开发中两次预跑分别返回 `1 failed, 21 passed in 2.02s` 和 `3 failed, 40 passed in 9.18s`。第一次恒定 QQQ 样本因均线浮点误差进入熊市，改用缓升基准。第二次行情备注误传列表，已按接口改为字典。两处都只修正测试数据。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
& $py -m pytest bot/tests -v -rs
```

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 43 items
============================= 43 passed in 8.92s ==============================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 2.40s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 517 items
======================= 517 passed in 141.27s (0:02:21) =======================
```

三次 pytest 均返回 0，未跳过用例。另行对本地 Pine 参数、持仓状态、有效 ATR 公式和最小跳动条件做了 7 项静态检查，均通过。

### Git 验收

三条命令均返回 0。第一条标准输出为空。Git 对中文路径采用八进制转义，新增文件由最后一条命令列出。

```text
git diff --check main

git diff --name-status main
M	bot/config/settings.example.yaml
M	bot/core/models.py
M	bot/core/strategy_us_v3b.py
M	bot/runner.py
M	bot/storage/state_db.py
M	"pine/SOP_US_v4_\345\270\201\345\256\21124H\345\205\250\350\207\252\345\212\250\347\211\210.pine"

git status --short --untracked-files=all
 M bot/config/settings.example.yaml
 M bot/core/models.py
 M bot/core/strategy_us_v3b.py
 M bot/runner.py
 M bot/storage/state_db.py
 M "pine/SOP_US_v4_\345\270\201\345\256\21124H\345\205\250\350\207\252\345\212\250\347\211\210.pine"
?? bot/tests/test_a1_us_150_trail_cap.py
?? docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
```

三条命令的标准错误均提示当前账户无权读取全局忽略文件。前两条各出现一次，最后一条出现两次。未更改权限或 Git 配置。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

## P1 第 2 轮 · 2026-12-22 定向修复

基线为 `feat/a1-us-150-prod` 的 `e555d7c`。[阶段审计](./03_AUDIT_P1_R1.md) 无阻塞项，依据[独立复核](./03_GLOBAL_REVIEW_ELDER.md)及[全局返工裁决](./03_AUDIT_GLOBAL_R1.md)处理 4 项 P1、2 项 P2。无 P0。

### 逐项修复与专项验收

| 编号 | 修复说明 | 新增回归及实测结果 |
| --- | --- | --- |
| P1-01 | 引擎 A 在基准日早于入场日时跳过峰值、移损及持有日计数，入场当日仍只更新峰值。收盘任务按新旧两日期键的较晚值防重、防倒退，成功时原子写入两键。倒退返回 `skipped_regression` 和原因并告警。 | 4 项通过。池内外均无误卖。峰值 140、止损 119 后，重启并回退行情，两种日期键各自独立生效，盘口与保护性平仓均为零调用。 |
| P1-02 | 查单、报价和下单在全局锁外。锁内检查同标的退出权，冲突保留买单，扣减及止损写回前重读最新 OPEN 仓。原有份额卖完时将保护线和峰值保留在同笔已有部分成交的未决买单上，供延迟补录使用。 | 6 项通过。双线程冲突后重启补录，以及报价期间已另行提交新数量两组场景，卖出 4、0、1 股分别剩余 6、10、9 股，止损均为 99，峰值均为 120。 |
| P1-03 | `apply_pending_buy_fill_atomic` 在同一 SQLite 写事务内复核订单快照、新建或合并持仓、清理终态挂单并写入带标的、订单号和累计量幂等键的流水。写入报错回滚整个事务。 | 6 项通过。持仓更新后、挂单清理后、流水插入前后分别注入 SQLite 异常。重启保留原 4 股及挂单，重试后累计 10 股，买入流水仅为 4、6。另验证双实例争抢只提交一次，以及新仓首次入账失败后恢复为单笔 10 股。 |
| P1-04 | 最高价、持仓峰值、候选止损均须为有限正数。执行器在移损和单独更新峰值前再次验证。 | 11 项通过。池内外异常日最高价为 Inf 时持久化峰值仍为 110，次日使用恢复正常的日线后峰值为 120、止损为 99，未误卖。无效旧峰值与非正或非有限止损均被拦截。 |
| P2-01 | 移损日线无条件按基准日过滤，保留序列有重复或逆序日期时跳过并记录诊断。 | 2 项通过。池内外倒数第二根插入未来日线时结果与物理截断一致，止损为 106。保留序列逆序或重复时不移损、不更新峰值。 |
| P2-02 | 在建表脚本之后用 `BEGIN IMMEDIATE` 串行化列检查与迁移，仅容错 `entry_atr` 重复列异常。 | 1 项通过。两个实例并发初始化同一旧库，均读出 0.0，目标列只有一列。 |

### 改动范围与遗留边界

本轮修改 `bot/core/strategy_us_v3b.py`、`bot/runner.py`、`bot/storage/state_db.py`、`bot/tests/test_a1_us_150_trail_cap.py`、`bot/tests/test_audit_round6_live_hardening.py`，并追加本交接单。工作树中已有的两份全局审查文件和两个会话文件保持原状。

- P2-03 新开仓筛选按裁决留作独立任务。P3-01 长期历史样本建议未列入本次采纳清单。未改加密线、Pine、真实配置、密钥或备份，未推送、打标签、部署或触发实盘交易。
- 本轮原子化覆盖未决买单的终态增量补录。故障测试在临时磁盘 SQLite 上用触发器中止语句并重建引擎，未模拟主机断电。异常旧峰值会阻止移损并给出诊断，未自动改写历史数据。

### 实测命令与结果

工作树根目录使用主工作区 Python 3.12.10、pytest 9.2.0。开发中原有专项预跑为 `43 passed in 7.25s`，首次扩展后为 `67 passed in 11.13s`。

**历史测试日期修正**　首轮全量运行中，`test_p0_eng_1_swapped_out_open_satellite_keeps_35_atr_trailing_stop_without_new_entries` 期望在 2025-10-22 移损，但合成持仓入场日为 2026-01-01。此断言与 P1-01 禁止入场日前移损冲突。为保留原测试目的及全部断言，本轮对原规格“历史测试零改动”作一处例外，仅将该用例的入场日改为 2025-03-07（对应样本第 51 根日线，收盘价 120）。未修改行情生成器或生产防护，另以专项用例覆盖入场日之前必须跳过的行为。

原用例修正前后单独复跑的输出如下。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_audit_round6_live_hardening.py -k swapped_out -v -rs
```

```text
======================= 1 failed, 5 deselected in 0.50s =======================
======================= 1 passed, 5 deselected in 0.44s =======================
```

额外连续三次运行并发用例。下列命令使用筛选条件，仅用于重复验证，完整验收另行执行。

```powershell
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs -k 'concurrent_legacy_migration or exit_defers_concurrent_buy_reconciliation or buy_snapshot_consumed_once'
```

```text
====================== 5 passed, 68 deselected in 1.66s =======================
====================== 5 passed, 68 deselected in 1.75s =======================
====================== 5 passed, 68 deselected in 1.36s =======================
```

修正上述旧用例日期之前，三条验收命令的结果如下。全量中仅该用例失败。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
& $py -m pytest bot/tests -v -rs
```

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 73 items
============================= 73 passed in 12.64s =============================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 2.46s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 547 items
================== 1 failed, 546 passed in 143.28s (0:02:23) ==================
```

日期修正后在最终工作树重跑以上全部命令。均返回 0，原 517 项和新增 30 项全部通过，无跳过。

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 73 items
============================= 73 passed in 14.99s =============================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 2.23s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 547 items
======================= 547 passed in 136.53s (0:02:16) =======================
```

### Git 验收

以下命令均返回 0。两条空白检查的标准输出为空。相对 main 的差异包含第 1 轮已提交内容，相对 HEAD 的差异为本轮 6 个文件。

```text
git diff --check main

git diff --name-status main
M	bot/config/settings.example.yaml
M	bot/core/models.py
M	bot/core/strategy_us_v3b.py
M	bot/runner.py
M	bot/storage/state_db.py
A	bot/tests/test_a1_us_150_trail_cap.py
M	bot/tests/test_audit_round6_live_hardening.py
A	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_P1_R1.md
M	"pine/SOP_US_v4_\345\270\201\345\256\21124H\345\205\250\350\207\252\345\212\250\347\211\210.pine"

git status --short --untracked-files=all
 M bot/core/strategy_us_v3b.py
 M bot/runner.py
 M bot/storage/state_db.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M bot/tests/test_audit_round6_live_hardening.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R1.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER.md
?? docs/dev_loop/20261222_a1_us_150_prod/codex_elder_session.json
?? docs/dev_loop/20261222_a1_us_150_prod/codex_session.json

git diff --check main..HEAD

git diff --name-status HEAD
M	bot/core/strategy_us_v3b.py
M	bot/runner.py
M	bot/storage/state_db.py
M	bot/tests/test_a1_us_150_trail_cap.py
M	bot/tests/test_audit_round6_live_hardening.py
M	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
```

除 `git diff --check main..HEAD` 外，Git 命令均有下列用户级忽略文件权限警告，状态命令出现两次。未修改 Git 配置或权限。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

## P1 第 3 轮 · 2026-12-22 定向修复

分支 `feat/a1-us-150-prod`，返工基线 `257a2e6`。任务目录未发现 `03_AUDIT_R2.md`。本轮依据同任务的 [R2 全局返工指令](./03_AUDIT_GLOBAL_R2.md) 和 [R2 独立复核单](./03_GLOBAL_REVIEW_ELDER_R2.md)，并核对了 [R1 独立复核单](./03_GLOBAL_REVIEW_ELDER.md)。R2 无 P0，明确采纳 4 项 P1。架构师已确认第 2 轮历史夹具的日期例外，本轮未再修改该文件。

### 逐项修复及离线证据

| 编号 | 本轮实现 | 新增回归与实测 |
| --- | --- | --- |
| P1-01 | 首次成交和全平期间晚到的引擎 A 买单先保存回执。`apply_initial_buy_fill_atomic` 用同一写事务完成建仓或合并残仓、推进末档进度、记入有幂等键的买入流水并删除回执。恢复时先重放未入账回执。 | 6 项通过。经 `run_market_open()` 注入持仓写入后、挂单进度更新后、流水插入前三处异常。首次 4 股回滚后挂单进度为 0。重启后买入流水为 4、6，合计 10 股。普通路径持有 10 股，晚到路径已卖 1 股后持有 9 股。 |
| P1-02 | 取消独立的 `_retain_pending_buy_trail`。按标的、引擎 A 和入场日匹配所有未决买单，包括末档进度为 0 的订单。即时与延迟卖出均在事务中单调传递止损、峰值与来源日。 | 7 项通过。即时卖 4 股、先卖 0 或 1 股后确认累计 4 股，分别覆盖单档与末档未成交。重启看门狗补录后，6 股均保留止损 99、峰值 120、原始 ATR 4 和保护日期，买一价 98 触发原有守护。另验证同批次保护不放宽、其他日期或引擎不继承。 |
| P1-03 | `apply_us_trail_atomic` 在 `BEGIN IMMEDIATE` 后重读 OPEN 持仓和挂单，按真实卖出量扣减，保护状态、卖单进度、平仓历史与流水同事务提交。提交失败保留待重放回执，不标记本次收盘完成。买单查单结果按快照复核，避免过期写回复活已核销订单。 | 8 项通过。两个独立实例共享磁盘库，分别让买、卖先提交，累计买 10 卖 4 后均剩 6 股。保护写入、关仓、历史、流水四处中断均可回滚并重启恢复。另验证延迟卖出失败保留首批进度、旧查单不能复活买单，无唯一键冲突。 |
| P1-04 | 持仓末尾增加 `trail_date`，旧库在写锁内幂等补列，默认空串。随止损、峰值和补录状态提交，同一批次日期不倒退。策略和执行器拦截早于保护状态来源日的行情。 | 3 项通过。公开 `run_post_close()` 分别覆盖移损和只更新峰值。08-12 持仓已写入峰值 140、止损 119，双日期键被中断并保持 08-10。重启回退 08-11 后，移损与保护性卖出均为零。另验证旧库两次初始化、单调更新及重新开仓重置。 |

### 本轮修改文件

| 文件 | 修改内容 |
| --- | --- |
| `bot/core/models.py` | 兼容追加保护状态来源日。 |
| `bot/core/strategy_us_v3b.py` | 引擎 A 移损前检查持仓来源日。 |
| `bot/storage/state_db.py` | 共享表迁移、事务内读取与合并、回执重放、买卖入账及同批次保护传递。 |
| `bot/runner.py` | 开盘、晚到、收盘及买卖对账接入事务方法。 |
| `bot/tests/test_a1_us_150_trail_cap.py` | 新增 24 项，入场日池内外完整对象比较补充 `trail_date` 预期。 |
| `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` | 追加本轮记录，保留前两轮原文。 |

### 验证范围与遗留边界

- 测试使用离线委托、临时磁盘 SQLite、两实例交错及触发器中断。恢复以本地已保存回执或可查证的交易所挂单为前提，未模拟交易所成交到回执首次落盘之间的主机断电，也未连接生产环境。
- R2 未采纳 P2-01 累计均价差额和 P3-01 长期历史样本扩展。P2-02 新开仓领先基准日按裁决禁改。未修改加密策略与执行逻辑、初始止损、仓位、15 秒守护规则、Pine、真实配置或备份，未推送、打标签或部署。
- 两份 R2 文档和两个会话文件在开始时已存在且未跟踪，本轮未改动。

### 开发预跑

工作树根目录使用主工作区 Python 3.12.10。首次预跑两处完整对象比较仅差新增日期字段，已补齐预期。首组新增用例曾从 `runner` 引用不存在的 `OrderPlan`，改从 `bot.core.models` 导入后通过。以下为预跑命令与 pytest 摘要，筛选运行用于定位缺陷。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
```

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py bot/tests/test_pre_live_batch1_us.py bot/tests/test_write_api_hardening.py -v -rs
======================= 2 failed, 207 passed in 28.37s ========================

& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs -k 'crash_at_market_open or remaining_buy_guard or rolls_back_and_replays'
================= 6 failed, 10 passed, 73 deselected in 6.55s =================

& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs -k 'crash_at_market_open or remaining_buy_guard or rolls_back_and_replays'
====================== 16 passed, 73 deselected in 7.28s ======================

& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs -k 'two_instances_interleaved or matching_entry_batch or public_close_interrupt or trail_date_migration'
====================== 6 passed, 89 deselected in 2.28s =======================
```

另对双实例交错、延迟卖单回滚、过期查单及公开收盘中断连续复跑三次。

```powershell
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs -k 'two_instances_interleaved or delayed_sell_commit_failure or stale_buy_poll or public_close_interrupt'
```

```text
====================== 6 passed, 91 deselected in 3.02s =======================
====================== 6 passed, 91 deselected in 2.99s =======================
====================== 6 passed, 91 deselected in 2.94s =======================
```

### 最终验收

从工作树根目录复跑，以下三次 pytest 均返回 0，零失败、零跳过。全量包括原有 547 项及本轮新增的 24 项。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
& $py -m pytest bot/tests -v -rs
```

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 97 items
============================= 97 passed in 24.42s =============================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 2.10s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 571 items
======================= 571 passed in 143.73s (0:02:23) =======================
```

### Git 验收

以下命令均返回 0，两条空白检查标准输出为空。相对 main 的差异含前两轮提交，相对 HEAD 的差异为本轮 6 个文件。

```text
git diff --check main

git diff --name-status main
M	bot/config/settings.example.yaml
M	bot/core/models.py
M	bot/core/strategy_us_v3b.py
M	bot/runner.py
M	bot/storage/state_db.py
A	bot/tests/test_a1_us_150_trail_cap.py
M	bot/tests/test_audit_round6_live_hardening.py
A	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_P1_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER.md
M	"pine/SOP_US_v4_\345\270\201\345\256\21124H\345\205\250\350\207\252\345\212\250\347\211\210.pine"

git status --short --untracked-files=all
 M bot/core/models.py
 M bot/core/strategy_us_v3b.py
 M bot/runner.py
 M bot/storage/state_db.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R2.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R2.md
?? docs/dev_loop/20261222_a1_us_150_prod/codex_elder_session.json
?? docs/dev_loop/20261222_a1_us_150_prod/codex_session.json

git diff --check main..HEAD

git diff --name-status HEAD
M	bot/core/models.py
M	bot/core/strategy_us_v3b.py
M	bot/runner.py
M	bot/storage/state_db.py
M	bot/tests/test_a1_us_150_trail_cap.py
M	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
```

除 `git diff --check main..HEAD` 外，其余命令均提示用户级忽略文件读取权限不足，其中状态命令提示两次。未改动 Git 配置或权限。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

## P1 第 4 轮定向修复（2026-12-22）

本轮基线为 `910ba95`。目录中没有 `03_AUDIT_R3.md`，按同目录 `03_AUDIT_GLOBAL_R3.md` 的方案 A 及 `03_GLOBAL_REVIEW_ELDER_R3.md` 执行，已核对原独立审查单 `03_GLOBAL_REVIEW_ELDER.md`。R3 无 P0，本轮处理三项 P1。

### 修改文件与逐项复核

- `bot/runner.py`、`bot/storage/state_db.py` 实施以下三项修复。
- `bot/tests/test_a1_us_150_trail_cap.py` 新增 11 个参数化实例，保留原事务中断及回滚检查，移除依赖独立回执重放的断言。
- `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` 追加本节。

**P1-02 已关仓的未决卖单核销**

查单确认终态后，在 SQLite 写锁内复核同标的挂单快照。无开放持仓且增量不大于零时仅删除该挂单。过期订单或正增量不得走此分支。回归调用真实适配器并模拟钱包由 4 股降至 0 股、查单仍为 `NEW`，随后分别返回 `FILLED / CANCELED / EXPIRED / REJECTED` 累计 4 股。注入核销失败后保留挂单，再次对账恢复买入和退出权，平仓历史及成交流水各一笔 4 股。

**P1-03 守护隔离与单事务入账**

删除 `recover_initial_buys`、独立买入回执和 `stage_trail_sell` 及其重放分支。15 秒守护触发条件保持原样。首笔持仓、成交进度和流水同事务提交，未决买单在事务失败后由原有 `_reconcile_pending_buy_orders` 按终态累计量一次补录。前档已成交量、参考均价和晚到买入已平差额仅随原未决买单暂存，成功时同事务清除。回归覆盖损坏的旧回执与未决卖单并存时其他标的仍可止损，首次入账三个故障点回滚后重启，买入 10 股且已平 1 股时净仓为 9 股，以及前档 4 股、末档 0 或 6 股时无遗漏和重复。即时卖出失败验证整笔回滚，延迟卖出保留原有重试验证。

**P1-05 峰值归属与日期防线**

收盘评估前保存每个标的的入场日。移损及峰值写回均复核该批次，数据库事务拒绝早于入场日的保护日期，并按开放状态、入场日和信号日约束单调更新。回归模拟 08-11 旧仓评估峰值 120 后换仓，08-12 新仓仍为 100，保护日期为空，08-13 不误卖。另以新仓入场日 08-10 验证日期合法时仍须匹配原批次，并直接验证数据库拒绝入场前的移损和峰值更新。

### 边界与遗留假设

按方案 A 假设美股容器单进程单实例。P1-01 多实例抢占和 P1-04 卖出发单前意图持久化已划入独立运维任务，本轮未实施。自动恢复依赖可查询的未决订单，交易所已成交但本地首次提交失败且无未决订单时，仍需独立核对成交，不能依靠已移除的旧回执自动重放。前档参考价取适配器返回的成交均价，未扩展到 P2 的分档价差核算。未改动信号条件、策略公式、配置、Pine、加密执行逻辑或任何密钥，未推送、打标签、部署或实盘下单。

### 实测命令和输出

先用新增的 9 个场景复现三项缺陷，修改后按相同筛选条件回归。随后把钱包模拟加强为真实适配器离线测试并单独复跑。以下摘录各次实际末行，首次故障复现退出码为 1，后两次为 0。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs -k "wallet_closed or guard_ignores or old_peak or db_rejects_trail"
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs -k wallet_closed
```

```text
====================== 9 failed, 97 deselected in 2.73s =======================
====================== 9 passed, 97 deselected in 2.13s =======================
====================== 4 passed, 104 deselected in 1.79s ======================
```

最终三组验收退出码均为 0，专项 108 项、一致性 3 项、全量 582 项全部通过，无跳过。以下为执行命令及对应原始收集行和汇总行。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
& $py -m pytest bot/tests -v -rs
```

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 108 items
============================ 108 passed in 28.77s =============================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 2.41s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 582 items
======================= 582 passed in 148.72s (0:02:28) =======================
```

### Git 验收与边界核对

以下命令退出码均为 0。两次空白检查标准输出均为空。`main` 为 `4faa861`，相对其显示的删除和其他项目差异已存在于基线。`git diff --name-status main..HEAD` 与 `git diff --name-status main` 输出逐字一致，以下仅列前者命令及后者完整输出。本轮改动以 `git diff --name-status HEAD` 为准。四个未跟踪文件均为接手前已有，未改动。

```text
git diff --check main

git diff --name-status main
D	.gitattributes
D	backtest/data/defensive_metals_27y/DBC.csv
D	backtest/data/defensive_metals_27y/GOLD_27Y.csv
D	backtest/data/defensive_metals_27y/SILVER_27Y.csv
D	backtest/data/defensive_metals_27y/XLE_27Y.csv
D	backtest/data/defensive_metals_27y/metadata.json
D	backtest/data/defensive_metals_27y/raw_DBC.csv
D	backtest/data/defensive_metals_27y/raw_GC=F.csv
D	backtest/data/defensive_metals_27y/raw_GLD.csv
D	backtest/data/defensive_metals_27y/raw_SI=F.csv
D	backtest/data/defensive_metals_27y/raw_SLV.csv
D	backtest/data/defensive_metals_27y/raw_XLE.csv
D	backtest/fetch_defensive_metals_27y.py
D	backtest/results_growth_frontier_cert.json
D	backtest/run_growth_frontier_cert.py
D	backtest/test_growth_frontier_cert.py
M	bot/config/settings.example.yaml
M	bot/core/models.py
M	bot/core/strategy_us_v3b.py
M	bot/runner.py
M	bot/storage/state_db.py
A	bot/tests/test_a1_us_150_trail_cap.py
M	bot/tests/test_audit_round6_live_hardening.py
A	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R2.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_P1_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R2.md
D	docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_GLOBAL_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_P1_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_P2_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_GLOBAL_REVIEW_ELDER.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_GLOBAL_REVIEW_ELDER_R2.md
D	docs/dev_loop/20261222_growth_frontier_cert/04_SIGNOFF.md
D	docs/growth_frontier_cert_20261222.md
M	"pine/SOP_US_v4_\345\270\201\345\256\21124H\345\205\250\350\207\252\345\212\250\347\211\210.pine"

git status --short --untracked-files=all
 M bot/runner.py
 M bot/storage/state_db.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R3.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R3.md
?? docs/dev_loop/20261222_a1_us_150_prod/codex_elder_session.json
?? docs/dev_loop/20261222_a1_us_150_prod/codex_session.json

git diff --check main..HEAD

git diff --name-status HEAD
M	bot/runner.py
M	bot/storage/state_db.py
M	bot/tests/test_a1_us_150_trail_cap.py
M	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md

git diff --name-status main..HEAD
```

针对工作树的 Git 命令提示用户级忽略文件权限不足，状态命令提示两次。两条仅比较提交的命令无此提示。未修改权限和 Git 配置。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```
