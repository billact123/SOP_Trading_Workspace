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

## P1 第 5 轮定向修复（2026-12-22）

工作树起点为 `9efbbd4`，任务基线为 `719b40f`。本目录未提供 `03_AUDIT_R4.md`。已完整阅读当前提交对应的 `03_AUDIT_GLOBAL_R4.md`、`03_GLOBAL_REVIEW_ELDER_R4.md` 及原独立审查单 `03_GLOBAL_REVIEW_ELDER.md`。依据 R4 方案 A 仅处理 4 项 P1，未发现需处理的 P0。

### 修改文件

- `bot/exchange/binance_equity_spot.py` 返回实际末档成交量，第二档提交前传递首档成交量、均价和待替换的订单键。
- `bot/runner.py` 调整买卖数量容差、分档委托登记及恢复，保留原有止损触发规则。
- `bot/storage/state_db.py` 处理碎股末档尾差、原子替换未决买单、复核部分平仓的批次和最新保护状态。
- `bot/tests/test_a1_us_150_trail_cap.py` 新增 13 个离线回归实例。
- `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` 追加本节。

### 逐项修复与回归证据

**P1-01　碎股卖单终态核销**

执行器将容差内的尾差归零。数据库在 `apply_us_trail_atomic` 内以 `1e-8` 为上限处理零增量，已关仓但真实增量超过容限时仍拒绝清理。真实适配器配合离线盘口、钱包和委托模拟，分别卖出 0.3 与 4.1 股，首档为 0.1 与 3 股。末档钱包补记低于终态 0.2 与 1.1 股的浮点尾差不再阻塞重启核销。买入门禁和退出权恢复，平仓历史及流水各一笔。另验有仓、无仓两种情况下恰好 `1e-8` 不重复记账。

**P1-02　分档买入数量精度**

实际的 `ExecutionResult` 定义在 `bot/core/models.py`，已有 `last_order_filled_qty: Optional[float] = None`，`bot/exchange/base.py` 直接导入该类型。复用现有字段，无须再改模型和基类。首档 1 股、末档 0.3 股、未决 0.7 股时直接使用查单成交量，兼容旧返回值的反推逻辑。重启后分别验证新记录和旧记录 `0.30000000000000004`。终态 0.29 股保留挂单，0.3 股正确核销，持仓与唯一买入流水均为 1.3 股。

**P1-03　第二档查单中断**

在仓库实际入口 `open_position_with_protection` 中延后引擎 A 首档清理。第二档发出前以 `BEGIN IMMEDIATE` 原子替换挂单，订单号回写时不重复换档。换档门禁只排除本次已终态首档，仍拦截其他未决委托。首档 4 股后在第二档真实离线查单处注入异常，重启后末档 0 或 6 股分别恢复 4 或 10 股，均仅一笔买入流水，入场 ATR 为 4、初始保护为 92。末档零成交直接采用首档均价。另验换档事务失败时首档可恢复且第二档未发送，其他在途买单阻止重试，第二档明确被拒时首档仍正确入账。

**P1-04　守护部分平仓与收盘峰值交错**

部分平仓事务重读开放持仓。引擎 A 多头拒绝跨入场日扣减，按库内最新数量减实际卖出量，保留更高止损、峰值、较新保护日期、库内保护单号和入场 ATR。其他引擎及空头沿用原更新语义。事件屏障使 10 股守护卖出暂停至 08-11 收盘写入峰值 120，随后成交 3 股。剩余 7 股保持峰值 120、保护日 08-11、ATR 4、止损 105，次日 ATR 4 时止损升至 106。另验旧批次拒写及同批次实仓 12 股卖出 3 股剩 9 股。

### 适用范围

沿用方案 A 单进程单实例假设，恢复依赖可查的未决委托。多实例争抢与发单前卖出意图持久化仍属独立运维任务。本轮未处理 P2/P3，未重新引入回执重放，未改动加密文件、开仓过滤、定仓或 15 秒守护触发条件。未推送、打标签、部署或执行实盘操作。

### 实测命令和原始结果

最初 8 个定向场景在修复前均复现缺陷，退出码 1。修复后同一命令返回 0，再补充 5 个边界实例并通过。以下依次列出修复前、修复后和扩充后的实际汇总行。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "fractional or second_poll_failure or guard_partial_close or partial_close_uses_live"
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "fractional or second_poll_failure or guard_partial_close or partial_close_uses_live or tier_replacement or tier_retry or tolerates_terminal"
```

```text
8 failed, 108 deselected in 3.21s
8 passed, 108 deselected in 3.44s
13 passed, 108 deselected in 5.19s
```

R4 审计单和规格书要求的 5 条测试命令全部返回 0。专项两次各通过 121 项，V3B/V4 历史一致性通过 3 项，全量两次各通过 595 项，均无跳过。以下保留命令、详细模式收集行及每次原始汇总行。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
& $py -m pytest bot/tests -q -rs
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
& $py -m pytest bot/tests -v -rs
```

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
121 passed in 39.74s

& $py -m pytest bot/tests -q -rs
595 passed in 180.93s (0:03:00)

& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 121 items
============================ 121 passed in 43.14s =============================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 2.08s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 595 items
======================= 595 passed in 177.37s (0:02:57) =======================
```

### Git 验收

以下命令退出码均为 0，两次空白检查的标准输出均为空。两次状态命令的输出完全相同，仅展示一次。相对 `main`（`a531cae`）的名称状态清单与 `main..HEAD` 相比只多出美股适配器一行，清单中的删除均为既有分支差异。本轮实际改动见 `git diff --name-status HEAD` 的五个文件，四个未跟踪文件为接手前已有。

```powershell
git diff --check 719b40f
git status --short
git diff --check main
git diff --name-status main
git status --short --untracked-files=all
git diff --name-status HEAD
git diff --name-status main..HEAD
```

```text
git status --short
 M bot/exchange/binance_equity_spot.py
 M bot/runner.py
 M bot/storage/state_db.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R4.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R4.md
?? docs/dev_loop/20261222_a1_us_150_prod/codex_elder_session.json
?? docs/dev_loop/20261222_a1_us_150_prod/codex_session.json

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
M	bot/exchange/binance_equity_spot.py
M	bot/runner.py
M	bot/storage/state_db.py
A	bot/tests/test_a1_us_150_trail_cap.py
M	bot/tests/test_audit_round6_live_hardening.py
A	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R2.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R3.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_P1_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R2.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R3.md
D	docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_GLOBAL_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_P1_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_P2_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_GLOBAL_REVIEW_ELDER.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_GLOBAL_REVIEW_ELDER_R2.md
D	docs/dev_loop/20261222_growth_frontier_cert/04_SIGNOFF.md
D	docs/dev_loop/20261222_track1b_h1_bear_gold/01_DESIGN_REVIEW.md
D	docs/dev_loop/20261222_track1b_h1_bear_gold/01_SPEC.md
D	docs/growth_frontier_cert_20261222.md
M	"pine/SOP_US_v4_\345\270\201\345\256\21124H\345\205\250\350\207\252\345\212\250\347\211\210.pine"

git diff --name-status HEAD
M	bot/exchange/binance_equity_spot.py
M	bot/runner.py
M	bot/storage/state_db.py
M	bot/tests/test_a1_us_150_trail_cap.py
M	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
```

工作树命令均提示用户级忽略文件读取权限不足，两条状态命令各提示两次。仅比较提交的命令无此告警。未修改 Git 配置或权限。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

## P1 第 6 轮定向修复（2026-12-22）

本轮起点为 `4eebce0`，任务基线为 `719b40f`。目录中没有 `03_AUDIT_R5.md`，依据当前提交对应的 `03_AUDIT_GLOBAL_R5.md`、`03_GLOBAL_REVIEW_ELDER_R5.md` 执行，原独立审查单 `03_GLOBAL_REVIEW_ELDER.md` 与上轮已读版本一致。R5 无 P0，本轮按方案 A 仅闭环三项 P1。

### 本轮修改

- `bot/runner.py` 处理前档即时保护、全平已卖数量和开盘回报交错，保留原有守护触发条件。
- `bot/storage/state_db.py` 在事务内同步卖出流水与已平数量，复核未决快照并幂等入账前档成交。
- `bot/tests/test_a1_us_150_trail_cap.py` 新增 12 个离线实例。原第二档异常后终态合并恢复的两例增加首档即时入账故障注入，保留原有持仓、均价、止损与单笔流水断言。
- `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` 追加本节。

### 逐项销项

**P1-01　人工全平后终态补录不再重建已卖股份**

全平按成交后重读的本地仓位区分已入账和未入账数量。超出本地仓位的成交随平仓账本或无本地仓时的卖出流水，在同一写事务内按创建顺序抵扣同标的未决买单。补录按买入总成交写流水，只有净余量超过 `1e-8` 才建仓。前档 4 股全平后末档最终成交 0 或 6 股，重启后净仓分别为 0 或 6 股。已入账 4 股、钱包卖出 6 股时单独记录 2 股抵扣，终态补齐买入流水后净仓为 0，止损未重复发单。有仓和无仓两条路径均注入抵扣写入失败，验证账本与抵扣一同回滚。

**P1-02　前档已确认成交立即受保护**

开盘查单异常时仅处理本次产生的前档成交。末档持续未决或暂时无法查单时，对账在标的锁内复核退出权，在数据库写锁内核对订单快照。按前档价格和数量写入 `US_BUY_PRIOR` 幂等流水，按净量建仓或合仓，清除已消费的前档字段，保留末档挂单和余下抵扣。开盘即时入账和首次写入失败后重启恢复均已验证。第二档连续返回 `NEW` 时，4 股以 99 入账，入场 ATR 为 4、止损为 92，仍阻止新买入。买一跌至 89 后守护卖出 4 股，随后末档成交 6 股，最终只剩 6 股，买入流水依次为 4 和 6 股。另验过期快照、退出权冲突和保护状态继承。

**P1-03　买入回报晚于人工全平时防止重复卖出**

终态回调保留有抵扣的挂单，开盘收尾在操作锁内先读取同批已卖数量再清理挂单。保留末档时，未用完的抵扣与首次入账进度同事务更新。晚到回报仅按未覆盖净量申请卖出，已部分全平时再以可卖余额为上限。使用事件屏障及真实适配器的买卖方法，钱包和外部委托均为离线模拟。10 股成交暂停回报，人工全平后恢复，全程只发出一次 10 股卖单，钱包、本地仓和未决买单均归零。另验钱包已售 6 股但买单先回报 4 股，重启核销余下 2 股后无重复持仓，以及可售余额小于待平净量时的委托上限。

### 边界及遗留假设

沿用单进程单实例和原未决委托机制。恢复依赖已持久化的订单与可核验的成交信息。若本地前档入账失败，保留挂单等待后续对账。若可卖余额复核失败，本次不追加卖单并保留可交易净仓。多实例竞争、发单前卖出意图持久化、R5 的 P2/P3 均不在本轮范围。未改动加密文件、策略公式、仓位规则、核卫逻辑、15 秒触发条件或生产配置，未推送、打标签、部署或执行实盘下单。

### 定向复现与验收

首批 6 个实例在修改前均复现故障，退出码 1。修改后用相同筛选条件复跑通过，再扩充到 14 个定向实例（含原有 2 个合并恢复实例），均返回 0。以下列出实际命令和对应的三次汇总行。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "flatten_prior or flatten_unrecorded or prior_buy_protected or flatten_during_buy_report"
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "flatten_prior or flatten_unrecorded or prior_buy_protected or flatten_during_buy_report or flatten_credit or prior_booking or limits_sale or second_poll_failure"
```

```text
6 failed, 121 deselected in 4.13s
6 passed, 121 deselected in 3.67s
14 passed, 119 deselected in 6.39s
```

R5 审计单和规格书要求的 5 条测试命令全部返回 0。专项两次各通过 133 项，V3B/V4 一致性通过 3 项，全量两次各通过 607 项，均无跳过。以下保留命令、详细模式收集行及各次原始汇总行。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
& $py -m pytest bot/tests -q -rs
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
& $py -m pytest bot/tests -v -rs
```

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
133 passed in 51.20s

& $py -m pytest bot/tests -q -rs
607 passed in 193.04s (0:03:13)

& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 133 items
============================ 133 passed in 53.52s =============================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 2.14s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 607 items
======================= 607 passed in 188.57s (0:03:08) =======================
```

### Git 验收

以下命令的退出码均为 0。两次空白检查标准输出均为空。两条状态命令输出一致，`git diff --name-status main` 与 `git diff --name-status main..HEAD` 输出也完全一致，相同结果各展示一次。相对 `main`（`06a7e44`）显示的删除为既有分支差异。本轮实际改动见 `git diff --name-status HEAD`，四个未跟踪文件均为接手前已有。

```powershell
git diff --check 719b40f
git status --short
git diff --check main
git diff --name-status main
git status --short --untracked-files=all
git diff --name-status HEAD
git diff --name-status main..HEAD
```

```text
git status --short
 M bot/runner.py
 M bot/storage/state_db.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R5.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R5.md
?? docs/dev_loop/20261222_a1_us_150_prod/codex_elder_session.json
?? docs/dev_loop/20261222_a1_us_150_prod/codex_session.json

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
D	backtest/results_track1b_h1_bear_gold.json
D	backtest/run_growth_frontier_cert.py
D	backtest/run_track1b_h1_bear_gold.py
D	backtest/test_growth_frontier_cert.py
D	backtest/test_track1b_h1_bear_gold.py
M	bot/config/settings.example.yaml
M	bot/core/models.py
M	bot/core/strategy_us_v3b.py
M	bot/exchange/binance_equity_spot.py
M	bot/runner.py
M	bot/storage/state_db.py
A	bot/tests/test_a1_us_150_trail_cap.py
M	bot/tests/test_audit_round6_live_hardening.py
A	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R2.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R3.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R4.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_P1_R1.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R2.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R3.md
A	docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R4.md
D	docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_GLOBAL_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_P1_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_P2_R1.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_GLOBAL_REVIEW_ELDER.md
D	docs/dev_loop/20261222_growth_frontier_cert/03_GLOBAL_REVIEW_ELDER_R2.md
D	docs/dev_loop/20261222_growth_frontier_cert/04_SIGNOFF.md
D	docs/dev_loop/20261222_track1b_h1_bear_gold/01_DESIGN_REVIEW.md
D	docs/dev_loop/20261222_track1b_h1_bear_gold/01_SPEC.md
D	docs/dev_loop/20261222_track1b_h1_bear_gold/02_HANDOFF.md
D	docs/dev_loop/20261222_track1b_h1_bear_gold/03_GLOBAL_REVIEW_ELDER_R1.md
D	docs/dev_loop/20261222_track1b_h1_bear_gold/04_SIGNOFF.md
D	docs/growth_frontier_cert_20261222.md
D	docs/track1b_h1_bear_gold_cert_20261222.md
M	"pine/SOP_US_v4_\345\270\201\345\256\21124H\345\205\250\350\207\252\345\212\250\347\211\210.pine"

git diff --name-status HEAD
M	bot/runner.py
M	bot/storage/state_db.py
M	bot/tests/test_a1_us_150_trail_cap.py
M	docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
```

工作树命令均提示用户级忽略文件读取权限不足，两条状态命令各提示两次。仅比较提交的命令无此告警。未修改 Git 配置或权限。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

---

## 第四阶段第 7 轮返工（2026-12-22）

分支 `feat/a1-us-150-prod`，基线 `719b40f`，接手提交 `0d89d9f`，上一轮代码提交 `c986a91`。按 [R6 审计单](03_AUDIT_GLOBAL_R6.md) 与 [老法师审查单](03_GLOBAL_REVIEW_ELDER_R6.md) 仅处理以下三项 P1。沿用方案 A 的单进程、单实例模型和现有挂单表，无新增回执重放机制。

### 销项说明

| 编号 | 处理及验证 |
| --- | --- |
| P1-01 | 即时全平和延迟确认的人工全平增量共用 `apply_manual_flatten_atomic()`。在 `BEGIN IMMEDIATE` 内复核卖单并重读最新 OPEN 仓，按实际覆盖量扣仓、记平仓历史，按完整增量记卖出流水。超出本地仓的部分累加至同标的 A 买单 `late_closed_qty`，同时推进或核销卖单。卖出 6 股时，本地 0 股抵扣 6 股，本地 4 股抵扣 2 股；买单终态后钱包和本地均清零。 |
| P1-02 | 在执行器注册的 `settled()` 回调中保留引擎 A 已发买单，收尾时将有成交的终态买单键交给 `apply_initial_buy_fill_atomic()`。同一写事务消费最新抵扣，只将净量大于 `1e-8` 的部分并仓，登记买入流水并核销终态买单。`_close_late_buy()` 取得退出权后在操作锁内重读同标的、同批次挂单。两个线程屏障场景均只卖一次，首次写库失败后重启可凭原挂单恢复。 |
| P1-03 | 引擎 A 末档 `PARTIALLY_FILLED` 返回可信累计正增量时，沿用 `apply_pending_buy_fill_atomic()` 在写事务内复核快照，消费抵扣、并入净仓并保留保护状态，写入幂等流水，推进末档累计量和剩余抵扣，保留挂单及买入门禁。首档 4 股加末档 2 股全部受现有 15 秒守护，终态仅补差额。 |

### 本轮文件

- `bot/runner.py` 处理全平、终态买单回调与收尾、晚到买入和部分成交对账。
- `bot/storage/state_db.py` 统一全平事务，扩展首次买入与未决买单增量事务。
- `bot/tests/test_a1_us_150_trail_cap.py` 新增七项回归。旧用例 `test_flatten_unrecorded_delta_cannot_reopen` 仍断言抵扣 2 股；因可信部分成交现在会立即入账，查单改为仍显示 4 股，钱包保持 6 股。
- `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` 追加本轮交接记录。

### 七项新增回归

1. P1-01 `test_delayed_flatten_before_buy_terminal`
2. P1-01 `test_delayed_flatten_exceeds_local_position`
3. P1-02 `test_flatten_after_terminal_buy_callback`
4. P1-02 `test_flatten_after_finish_buy_submission`
5. P1-02 `test_terminal_buy_initial_failure_restart`
6. P1-03 `test_last_tier_partial_guard_covers_all_shares`
7. P1-03 `test_last_tier_partial_credit_and_terminal_delta`

### 本地实测

默认终端的沙箱启动失败，改用工作区内的 PowerShell 进程执行。指定虚拟环境的启动器无法访问其依赖的 uv 基础解释器，提权请求返回 `approval request failed`。以下两条原命令均退出 103，未进入测试收集。未修改主工作区虚拟环境或系统配置。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
& $py -m pytest bot/tests -q -rs
```


```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'

& $py -m pytest bot/tests -q -rs
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
```

使用内置 Python 3.12.14 并通过进程内 `PYTHONPATH` 加载主工作区虚拟环境的依赖，已核实 pytest 9.2.0 来自该环境。Git 使用内置版本。以下为复测环境和命令。

```powershell
$env:PATH='C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\native\git\cmd;C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python;'+$env:PATH
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH=(Resolve-Path '..\SOP_Trading_Workspace\bot\.venv\Lib\site-packages').Path
python -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "delayed_flatten or flatten_after_terminal_buy_callback or flatten_after_finish_buy_submission or terminal_buy_initial_failure_restart or last_tier_partial"
python -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
python -m pytest bot/tests -q -rs
python -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
python -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
python -m pytest bot/tests -v -rs
```

七项定向回归修复前后汇总如下。

```text
7 failed, 133 deselected in 4.52s
7 passed, 133 deselected in 8.85s
```

另用临时 SQLite 库分别在延迟卖单核销、部分成交写入买入流水时注入异常。检查持仓、流水和挂单进度在失败后全部回滚，再移除故障重试，退出码 0。

```text
延迟全平核销失败回滚和重试通过
部分成交抵扣失败回滚和重试通过
卖单 NVDAUSDT(sell) 对账异常，继续禁止重复卖出: injected
```

另用离线钱包核对即时部分卖出和延迟增量衔接。两种顺序均只登记 5 股、1 股两笔卖出流水，最终本地空仓。

```text
全平先成交 5 股后累计 6 股，卖单先终态通过
全平先成交 5 股后累计 6 股，买单先终态通过
```

以下简洁模式复测均退出 0，无跳过。指定启动器仍不可用，以下通过结果来自上述兼容解释器。

```text
python -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
........................................................................ [ 51%]
....................................................................     [100%]
140 passed in 68.87s (0:01:08)

python -m pytest bot/tests -q -rs
........................................................................ [ 11%]
........................................................................ [ 23%]
........................................................................ [ 35%]
........................................................................ [ 46%]
........................................................................ [ 58%]
........................................................................ [ 70%]
........................................................................ [ 82%]
........................................................................ [ 93%]
......................................                                   [100%]
614 passed in 236.20s (0:03:56)
```

详细模式复测的收集行与汇总行如下，三次退出码均为 0。

```text
python -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 1.83s ==============================

python -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 140 items
============================ 140 passed in 59.94s =============================

python -m pytest bot/tests -v -rs
collecting ... collected 614 items
======================= 614 passed in 169.06s (0:02:49) =======================
```

本轮验证仅使用本地测试及离线委托。未处理 R6 的 P2、P3，未改动策略信号、初始止损、仓位规则、15 秒守护条件、加密文件、Pine 或生产配置。未触发实盘、推送或打标签。

### Git 验收

以下命令均退出 0。两条空白检查无输出，两条状态命令输出相同。相对 `main` 的文件清单共 91 项，包含接手前的分支差异。`git merge-base main HEAD` 为 `719b40f`，本轮相对 `HEAD` 仅修改下列四个文件。

```powershell
git diff --check 719b40f
git status --short
git diff --check main
git diff --name-status main
git status --short --untracked-files=all
```


```text
 M bot/runner.py
 M bot/storage/state_db.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
```

## 第四阶段第 8 轮靶向返工（2026-12-22）

分支 `feat/a1-us-150-prod`，基线 `719b40f`，接手提交 `e4303e3`。按 [R7 返工单](03_AUDIT_GLOBAL_R7.md) 和 [独立审查单](03_GLOBAL_REVIEW_ELDER_R7.md) 仅处理两项 P1。沿用方案 A 的单进程、单实例假设及现有入账事务。未新增回执重放机制，未处理 P2、P3，未改交易规则、守护触发条件或生产配置。

### 销项与文件

| 编号 | 改动文件 | 结果 |
| --- | --- | --- |
| P1-01 | `bot/exchange/binance_equity_spot.py` | 轮询已观察到正成交时，后续请求异常告警并返回 `UNKNOWN`、数量与均价。零成交仍抛出异常，保留 `486218` 历史回退。撤单与复查分开捕获异常，复查失败时保留本档成交和剩余预留，停止补发。现有 `apply_initial_buy_fill_atomic()` 立即登记全部已确认股份和末档进度。 |
| P1-02 | `bot/runner.py` | `_pending_order_detail()` 校验非空状态及有限非负累计量，接收历史部分成交。用活动单、详情、历史的最大观测量和对应有效价格归并，终态同时校验最大观测量及已入账量，容差 `1e-8`。忽略并告警数量回退的终态，拒绝零量 `FILLED`，保留未决买单及禁买门禁。可信增量沿用 `apply_pending_buy_fill_atomic()`，正常终态不额外查询历史。 |
| 回归 | `bot/tests/test_a1_us_150_trail_cap.py` | 追加六项离线测试及共用断言，原有用例未修改。 |
| 交接 | `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` | 追加本轮说明、命令、实测输出与环境限制。 |

### 新增回归

| 编号 | 测试名称 | 实测结果 |
| --- | --- | --- |
| R8-01 | `test_r8_01_first_tier_recheck_timeout_guard` | 首档 2 股立即入账，预留 8 股，未补发，守护一次卖出 2 股。 |
| R8-02 | `test_r8_02_last_tier_recheck_timeout_guard` | 真实轮询解析配合离线请求，首档 4 股、末档 2 股，撤单和复查异常后仍登记 6 股，入场 ATR 为 4，止损为 92，守护一次卖出 6 股。 |
| R8-03 | `test_r8_03_recheck_timeout_terminal_delta_and_credit_once` | 已入账 6 股后全平 7 股，末档累计由 2 增至 6，重启后仅补 4 股并抵扣 1 股，净仓 3 股，买入流水为 6、4。 |
| R8-04 | `test_r8_04_history_partial_after_detail_timeout_guard` | 详情超时，历史确认 2 股，连续两次看门狗只补一次，保留挂单及门禁，守护覆盖 6 股。 |
| R8-05 | `test_r8_05_regressed_history_cannot_clear_partial` | 详情部分成交 2 股，历史回报 `CANCELED 0`，告警并保留 6 股持仓、末档进度和禁买门禁。 |
| R8-06 | `test_r8_06_terminal_convergence_reopens_buy_gate` | 活动单 2 股高于详情和历史的零量终态，按 2 股入账。两接口恢复至累计 3 股后本地与钱包均为 7 股，流水为 4、2、1，核销挂单并恢复买入。 |

### 实测环境与定向验证

在工作树根目录使用指定虚拟环境，Python 3.12.15、pytest 9.2.0。首次定向测试在创建 `tmp_path` 时遇到 `PermissionError: [WinError 5]`，输出 `140 deselected, 2 warnings, 6 errors in 0.83s`。沙箱外运行的审批请求返回 `approval request failed`。尝试通过 `PYTEST_ADDOPTS` 设置临时目录时路径反斜杠被解析掉，工作树根目录误建一个不可访问的临时目录，清理审批同样失败，见下方 Git 警告。

后续每次在系统临时目录新建独立的 `PYTEST_DEBUG_TEMPROOT`，用 `PYTEST_ADDOPTS=-p no:cacheprovider` 关闭缓存。仅对该临时根目录内的 `Path.mkdir(mode=0o700)` 使用 Windows 默认继承权限，避免沙箱进程失去访问权。修复前后定向验证通过进程内 `runpy.run_module('pytest', run_name='__main__')` 执行，验收命令通过临时目录内的 `PYTEST_PLUGINS=r8_tempdirs` 加载相同处理，测试结束删除临时插件。未修改虚拟环境、测试选择规则或项目配置。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -c $run bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "test_r8_" --tb=short
```

修复前后汇总行依次如下。

```text
6 failed, 140 deselected in 3.17s
6 passed, 140 deselected in 3.79s
```

单独复测全部调用 `interrupt_second_buy` 的既有用例与六项新增回归，以及写接口加固测试。两条命令均退出 0。

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "second_poll_failure_preserves_first_buy or flatten_prior_then_terminal_buy or prior_buy_protected_while_second_new or last_tier_partial or test_r8_"
14 passed, 132 deselected in 38.25s

& $py -m pytest bot/tests/test_write_api_hardening.py -q -rs
83 passed in 41.58s
```

另用 `& $py -` 注入离线请求，核实零成交异常透传、已成交后超时与接口异常、`486218` 回退、无效数量、终态数量容差及历史请求次数，退出 0。汇总输出如下。

```text
poll: 5 passed
reconciliation: 13 passed
```

### R7 返工单四条验收命令

以下命令均退出 0。两次 pytest 均无跳过，`git diff --check 719b40f` 无输出。状态中的两份 R7 审查文件及两份会话文件均为接手前已有的未跟踪文件。

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
........................................................................ [ 49%]
........................................................................ [ 98%]
..                                                                       [100%]
146 passed in 127.74s (0:02:07)

& $py -m pytest bot/tests -q -rs
........................................................................ [ 11%]
........................................................................ [ 23%]
........................................................................ [ 34%]
........................................................................ [ 46%]
........................................................................ [ 58%]
........................................................................ [ 69%]
........................................................................ [ 81%]
........................................................................ [ 92%]
............................................                             [100%]
620 passed in 510.56s (0:08:30)

git diff --check 719b40f

git status --short
warning: could not open directory 'UsersbilllAppDataLocalTempa1_r8_a5abd63f83444441acd96eb39c3a319b/': Permission denied
 M bot/exchange/binance_equity_spot.py
 M bot/runner.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R7.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R7.md
?? docs/dev_loop/20261222_a1_us_150_prod/codex_elder_session.json
?? docs/dev_loop/20261222_a1_us_150_prod/codex_session.json
```

### 规格书补充验收

详细模式复测均退出 0，以下摘录收集行与汇总行。

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
collecting ... collected 146 items
======================= 146 passed in 182.49s (0:03:02) =======================

& $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
collecting ... collected 3 items
============================== 3 passed in 1.83s ==============================

& $py -m pytest bot/tests -v -rs
collecting ... collected 620 items
======================= 620 passed in 476.91s (0:07:56) =======================
```

`git diff --check main` 无输出，`git diff --name-status main` 共 91 项，含接手前的分支差异。`git status --short --untracked-files=all` 与上方短状态一致。相对 `HEAD` 仅修改四个授权文件。本轮使用离线委托与临时 SQLite，未执行实盘操作、提交、推送或打标签。

## 第 9 轮返工交接（2026-12-22）

分支 `feat/a1-us-150-prod`，基线 `719b40f`，接手提交 `f7be4b4`。依据 `03_AUDIT_GLOBAL_R8.md` 及 `03_GLOBAL_REVIEW_ELDER_R8.md`，本轮仅处理 4 项 P1。沿用方案 A 单进程、单实例和既有原子入账，不新增回执重放状态机。

### 改动文件与销项

| 文件 | 本轮改动 |
|---|---|
| `bot/exchange/binance_equity_spot.py` | P1-01 在二档发单前捕获钱包复查、报价、预算、可交易校验、门禁和意图登记异常。已有成交时告警并停止补单，返回已成交量、均价和零未决量，由原有首次入账事务建仓。首档异常仍抛出。P1-03 透传活动单非空的 `filledQty`、`executedQty`、`avgFilledPrice`、`avgPrice`、`limitPrice`。P1-04 轮询和撤单复查先校验终态自身累计量，拒绝倒退超过 `1e-8` 或 `FILLED` 数量不大于 `1e-8` 的回报。轮询继续等待，复查冲突则保留未决敞口并中止二档。 |
| `bot/runner.py` | P1-02 引擎 A 对非终态的有限正增量即时原子入账，包括 `UNKNOWN`。按已登记累计量去重，保持禁买。P1-03 检查活动单和历史单的原始状态，缺量部分成交沿用挂单状态保存，重复查询也不能凭零量终态核销。 |
| `bot/tests/test_a1_us_150_trail_cap.py` | 增加下列 6 项回归，参数化后 9 个用例。使用离线原始响应、真实适配器解析、执行器及磁盘临时 SQLite。仅在适配器模块内模拟轮询时间。 |
| `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md` | 追加本轮交接与验收记录。 |

### R9 回归

| 编号 | 测试名称 | 断言 |
|---|---|---|
| R9-01 | `test_r9_01_requote_failure_protects_first_fill` | 二档报价超时、空报价均只发首档。4 股以均价 99 建仓，止损 92，15 秒守护完整卖出 4 股。 |
| R9-02 | `test_r9_02_unknown_positive_delta_guard` | 末档详情确认 2 股后超时、历史为空。重复查单仍为 4、2 两笔流水，挂单和禁买保留，守护完整卖出 6 股。 |
| R9-03 | `test_r9_03_raw_open_order_blocks_zero_cancel` | 二档发送超时后按客户编号经真实 `get_open_orders()` 找回，校验五个原始字段。分别覆盖活动单成交 2 股、活动单缺量和历史单缺量，重复对账均不被 `CANCELED 0` 核销。 |
| R9-04 | `test_r9_04_history_regression_after_486218` | 部分成交 2 股后，详情报 `486218`，历史返回 `CANCELED 0`，保留末档 2 股进度、总持仓 6 股和禁买门禁。 |
| R9-05 | `test_r9_05_cancel_regression_stops_second_tier` | 首档 2 股后撤单复查为 `CANCELED 0`，仅发一次委托，2 股受保护，8 股保留预留。 |
| R9-06 | `test_r9_06_terminal_delta_matches_wallet_once` | 历史回退后忽略 `FILLED 0`，继续轮询至可信累计 3 股。仅补 1 股，流水 4、2、1，模拟钱包和持仓均为 7 股，挂单核销并解除禁买。 |

### 定向实测

在工作树根目录使用指定 Python 3.12.15。试跑既有 R8-06 时，pytest 创建临时目录后出现 `PermissionError: [WinError 5]`，汇总为 `145 deselected, 1 error in 0.37s`，沙箱外运行审批返回 `approval request failed`。沿用上轮做法，每次使用系统临时目录下独立的 `PYTEST_DEBUG_TEMPROOT`，通过临时插件 `PYTEST_PLUGINS=r9_tempdirs` 仅让该目录下的 `Path.mkdir(mode=0o700)` 使用 Windows 默认继承权限。设置 `PYTHONDONTWRITEBYTECODE=1`、`PYTEST_ADDOPTS=-p no:cacheprovider`，运行结束后移除临时插件。未改虚拟环境、测试收集规则和项目配置。R8-06 复测为 `1 passed, 145 deselected in 0.86s`。

以下为同一条定向命令的汇总行。依次为修复前、修复后，以及增加历史单缺量参数和零量全成回报后的结果。

```text
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k test_r9_ --tb=short
8 failed, 146 deselected in 4.69s
8 passed, 146 deselected in 3.93s
9 passed, 146 deselected in 5.94s
```

另用 `& $py -` 执行离线断言，覆盖二档钱包、可交易校验、门禁、登记异常及首档登记异常，逐一注入四种终态的数量回退并确认继续轮询至可信终态。汇总行如下。

```text
tier checks: 5 passed
terminal checks: 4 passed
```

### 首轮验收发现与复测

首轮专项与全量并行，汇总分别为 `1 failed, 154 passed in 168.04s (0:02:48)` 和 `2 failed, 627 passed in 518.47s (0:08:38)`。两者均触发既有 `test_tier_replacement_rollback_keeps_first_order` 的旧预期。该测试要求二档登记回滚后跳过建仓，和 P1-01 冲突。保留原 SQLite 回滚注入，增加两种情形的参数化断言。正常首次入账应立即保护 4 股且重启不重记。叠加首次入账失败时仍须保留首档订单并在重启后恢复 4 股。由此专项在原 146 例基础上增 9 个 R9 用例和 1 个回滚用例。

首轮全量另有 `test_r4_p0_b08_stale_flatten_sell_pending_cancel_and_post_close_lock` 在等待全平线程后读取空的 `out_f[0]` 触发 `IndexError`。单独复测通过，未改该测试、超时或相关全平逻辑。两项定向复测的真实输出如下。

```text
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs -k "test_tier_replacement_rollback_keeps_first_order or test_r9_" --tb=short
...........                                                              [100%]
11 passed, 145 deselected in 18.11s

& $py -m pytest bot/tests/test_simple_earn_auto_sweep.py::test_r4_p0_b08_stale_flatten_sell_pending_cancel_and_post_close_lock -q -rs
.                                                                        [100%]
1 passed in 2.57s
```

### R8 返工单规定的四条最终验收命令

四条命令均退出 0。两组 pytest 均零失败、零跳过。`git diff --check 719b40f` 无输出。

```text
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
........................................................................ [ 46%]
........................................................................ [ 92%]
............                                                             [100%]
156 passed in 172.80s (0:02:52)

& $py -m pytest bot/tests -q -rs
........................................................................ [ 11%]
........................................................................ [ 22%]
........................................................................ [ 34%]
........................................................................ [ 45%]
........................................................................ [ 57%]
........................................................................ [ 68%]
........................................................................ [ 80%]
........................................................................ [ 91%]
......................................................                   [100%]
630 passed in 412.21s (0:06:52)

git diff --check 719b40f

git status --short
warning: could not open directory 'UsersbilllAppDataLocalTempa1_r8_a5abd63f83444441acd96eb39c3a319b/': Permission denied
 M bot/exchange/binance_equity_spot.py
 M bot/runner.py
 M bot/tests/test_a1_us_150_trail_cap.py
 M docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_AUDIT_GLOBAL_R8.md
?? docs/dev_loop/20261222_a1_us_150_prod/03_GLOBAL_REVIEW_ELDER_R8.md
?? docs/dev_loop/20261222_a1_us_150_prod/codex_elder_session.json
?? docs/dev_loop/20261222_a1_us_150_prod/codex_session.json
```

状态中的 R8 临时目录访问警告、两份未跟踪审查单与两份未跟踪会话文件在接手时已存在。未清理或改动这些文件和目录，Git 无法枚举该临时目录。相对 `HEAD` 仅修改上述四个授权文件。未处理 P2/P3，未改变策略、止损规则、15 秒守护触发条件或生产配置。仅执行本地离线验证，未下单、部署、提交、推送或打标签。
