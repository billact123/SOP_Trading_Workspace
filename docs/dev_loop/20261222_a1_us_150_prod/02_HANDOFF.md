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
