# S7 第六阶段交接单

2026 年 12 月 30 日，`main` 为 `08341f23b3ec8e6fbcde63a6932e17921cf49e3f`。用户直接委托，先看[实验约定](01_SPEC.md)和[结论](03_FINDINGS.md)。复算依赖尚未提交的本地[第五阶段](../20261230_s7_breakout_quality/02_HANDOFF.md)及第三、四阶段，单拉主分支不足以复现。本轮只新增研究文件，未改动已有文件、线上信号、止损、仓位、观察池、备份、Pine 或密钥。未暂存、提交、推送、部署或下单。

## 新增文件

| 路径 | 作用 |
|---|---|
| [backtest/s7_confirmation.py](../../../backtest/s7_confirmation.py) | 离线观察、失效、到期和收盘确认，独立命名空间接入冻结回放 |
| [backtest/s7_confirmation_analysis.py](../../../backtest/s7_confirmation_analysis.py) | 挂单和成交核对、风险单位、原交易与回补的窗口匹配 |
| [backtest/run_s7_confirmation.py](../../../backtest/run_s7_confirmation.py) | 主回放、旧档校验、压力、重启和联合账户 |
| [backtest/s7_confirmation_checks.py](../../../backtest/s7_confirmation_checks.py) | 失败笔数分解、按年份配对重抽、五年窗口三项检查 |
| [backtest/test_s7_confirmation.py](../../../backtest/test_s7_confirmation.py) | 边界、状态、价格、时点、物理截断与归档测试 |
| [backtest/results_s7_confirmation/](../../../backtest/results_s7_confirmation/) | `.gitattributes`、10 个主输出和独立追加的 `checks.csv` |
| `docs/dev_loop/20261230_s7_confirmation/` | `01_SPEC.md`、`02_HANDOFF.md`、`03_FINDINGS.md` |

## 对账方法

- 四个原样对照为 `S7`、`CAP2`、`CLEAR`、`LOW`。前两条是原五对、只限两对，后两条分别直接跳过 0.25、0.20 以下信号，后续强 A 仍可开仓。新增 `DELAY`、`HOLD`、`HIGH`、`TEST` 后缀 25、20 表示幅度门槛。两条事后消融为 `TIME25` 和 `GUARD25`。上轮结果散列须与交接单一致才能运行。
- [performance.csv](../../../backtest/results_s7_confirmation/performance.csv) 有 98 行，14 条路径各 7 个情景。联合账户仅报组合指标。[cohorts.csv](../../../backtest/results_s7_confirmation/cohorts.csv) 有 308 行，14 条路径各 22 个重启起点。两表中的差值为当行减去同场景基准，回撤差为正说明回撤扩大。“较跳过”默认与相应门槛的直接跳过相比，原 S7 和只限两对行默认对比 0.25。
- `daily.csv` 为 94,822 条逐日账户净值，`decisions.jsonl` 为 1,512 次季度决策。均为美股全期。按代码、原信号日、标的关联 [watches.csv](../../../backtest/results_s7_confirmation/watches.csv) 的 1,544 条观察与 [entries.csv](../../../backtest/results_s7_confirmation/entries.csv) 的 7,146 笔开仓。确认挂单还应核对结束日等于挂单日、确认成交日等于开仓日。观察中强 A 优先时，新的订单按其自身信号日记，不能归为此前弱信号的确认成交。[flow.csv](../../../backtest/results_s7_confirmation/flow.csv) 列 14 条路径的确认成交流程。
- [links.csv](../../../backtest/results_s7_confirmation/links.csv) 共 8,416 行。[matched.csv](../../../backtest/results_s7_confirmation/matched.csv) 有 32 行。两条未加门槛的基准均按两种弱信号定义配对，汇总前须固定代码和阈值。用原两对开仓日、标的识别一段，区间按原开仓至原退出含两端。相同交易可能被多种方案匹配，切勿跨方案求和。原快速失败另以原开仓日起十个市场交易日内新开仓检查，随后按新成交各自的十日快速失败定义计数。
- [checks.csv](../../../backtest/results_s7_confirmation/checks.csv) 有 38 行。快速失败减少为对照减方案，年化和失败率差为方案减对照。整年重抽使用固定种子 20261230，同一次重复含 27 个有放回抽取的年份，账户按年度对数收益和交易日数合并，已平仓交易按开仓年份归组。描述区间取 10,000 次重复的 2.5% 和 97.5% 分位数。未重置跨年仓位，未校正多次研究。

## 实测命令与输出

在工作区根目录使用项目虚拟环境。下列主任务写入与复算各运行一次。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_confirmation
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_confirmation --verify
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_confirmation_checks
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_confirmation_checks --verify
```

合并展示相同进度行，保留各次末行。

```text
全期四对照净值与逐笔成交一致，原引擎双基准一致
早段 四对照一致
近段 四对照一致
滑点10基点 四对照一致
剔除头部股 四对照一致
22个五年窗口四对照一致
2021-01-01 联合账户四对照一致
2018-01-01 联合账户四对照一致
10 个文件已写入 044df80b0feb0d2530d8c2059151cfe06c5f193b249cda4e98812c84be928cc1
10 个文件复算一致 044df80b0feb0d2530d8c2059151cfe06c5f193b249cda4e98812c84be928cc1
已写入 checks.csv be8dd7759f281b2f1b5d373e4edca54124cfaa2cde933a1bce29bbb77fd0f697
复算一致 checks.csv be8dd7759f281b2f1b5d373e4edca54124cfaa2cde933a1bce29bbb77fd0f697
```

```powershell
$testDir = Join-Path '.pytest_cache' ('s7-confirm-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest backtest/test_s7_confirmation.py backtest/test_s7_breakout_quality.py -q -p no:cacheprovider --tb=short --basetemp $testDir
git diff --check
git status --short --untracked-files=no
```

首轮专项 `17 passed in 70.98s (0:01:10)`。补充统计和对应测试后再次执行，最终输出如下。

```text
18 passed in 63.70s (0:01:03)
```

两条 Git 命令退出 0、无输出。新文件另查行尾和本地链接。测试物理截断全部美股行情至 2022 年 6 月 30 日，14 条路径在该日以前的挂单、开仓、名单和净值均与全期前缀一致。没有运行生产脚本或改动生产配置。

## 剩余限制

以修正 DELL 后条件路径为主，仍假设量化通过者可完成配对，不补造历史在架、盘口或场内成交数据。交易规则为本轮研究假设。确认未成交只统计总数。事后匹配不代表原有趋势均能完整复现，早于原交易持有的情况要看“此前已持有”列。上一轮 18 笔独立交易只检查同股同日去留。样本重叠、幸存者偏差和观察期不同均限制结论，不视为上线依据。
