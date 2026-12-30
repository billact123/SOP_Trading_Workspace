# S7 第五阶段交接单

2026 年 12 月 30 日。分支 `main`，提交 `08341f23b3ec8e6fbcde63a6932e17921cf49e3f`。本阶段只新增研究文件。依赖同一工作区未提交的[第三阶段](../20261230_s7_attribution/02_HANDOFF.md)和[第四阶段](../20261230_s7_opportunity/02_HANDOFF.md)。单独拉取上述提交不足以重跑。本轮未改动已有文件、线上观察池、凭据、备份、Pine 或生产逻辑，未提交、推送、部署或下单。

[实验设计](01_SPEC.md) · [研究结论](03_FINDINGS.md) · [结果目录](../../../backtest/results_s7_breakout_quality/)

## 改动和复核入口

| 新增路径 | 用途 |
|---|---|
| [backtest/s7_breakout_quality.py](../../../backtest/s7_breakout_quality.py) | 事前特征、单股模拟、满期限制、季度评价、局部回放与候选筛选 |
| [backtest/s7_breakout_diagnostics.py](../../../backtest/s7_breakout_diagnostics.py) | 交易标签、时段分组、整年重抽、交易匹配、同股再次开仓 |
| [backtest/run_s7_breakout_quality.py](../../../backtest/run_s7_breakout_quality.py) | 旧结果校验、双基准、压力、重启、联合、随机对照及逐字节复算 |
| [backtest/test_s7_breakout_quality.py](../../../backtest/test_s7_breakout_quality.py) | 阈值、训练时点、配对、交易、费用、截断、结果和随机账户测试 |
| `backtest/results_s7_breakout_quality/` | `.gitattributes` 及以下 15 个归档文件 |
| `docs/dev_loop/20261230_s7_breakout_quality/` | `01_SPEC.md`、`02_HANDOFF.md`、`03_FINDINGS.md` |

1. [performance.csv](../../../backtest/results_s7_breakout_quality/performance.csv) 共 81 行，含原库对照及严格核验。[cohorts.csv](../../../backtest/results_s7_breakout_quality/cohorts.csv) 有 242 行，22 个起点各 11 条路径。收益与回撤差取相应方案减同场景基准，回撤差为正表示风险增加。[placebo.csv](../../../backtest/results_s7_breakout_quality/placebo.csv) 共 128 个随机拒绝账户，种子从 0 到 127。
2. `daily.csv` 为 74,503 条逐日净值，`decisions.jsonl` 为 1,188 条季度决策。仅归档全期 11 条研究路径，严格和未修正原库见汇总。主比较 `S7` 和 `CAP2`，六项预先指定的试验为 `CLOSE`、`VOLUME`、`CLEAR`、`VOTE`、`HISTORY`、`WALK`。追加的灵敏度对照为 `LOW`、`HIGH`、`FIVE`。
3. `signals.csv` 为 11,012 次原引擎收盘时实际检查到的突破，包括后续被筛掉、开盘未通过或没有空仓的信号。`entries.csv` 为 5,510 笔实际模拟成交，按方案、信号日、股票关联。每条成交附带全部信号规则的判断，滚动分为空时默认放行。按开仓日和股票核对上一轮完整季的 18 笔独立交易，不给新增订单重新认定独立性。
4. `comparisons.csv` 共 11 行，`changes.csv` 为对照两对上限的 2,000 条差异，`reentries.csv` 为 841 条被直接拒绝且原交易已平仓的再入检查。对比代码标识新账户，去留表中代码标识实际持有该笔交易的账户。直接拒绝要求重跑时同日同股确实收到了原信号，其他原因归为连锁消失。再次开仓检查限于原仓次日起至原退出日，统计其完整交易净 R。
5. `groups.csv` 共 50 行。样本为“两对固定交易”时平仓指实际模拟退出，样本为“全池63日”时该列包括到期盯市清算，不可跨样本相加。原账户分段基于开仓日，账户收益分段另起初始资金。`intervals.csv` 共 15 行，固定种子 20261230。`models.csv` 含全部 108 季和满期日，系数已转回原始特征量纲。`candidates.csv` 共 511 次候选审查。各归档散列见 `hashes.json`。

## 实测

在仓库根目录执行以下 PowerShell 命令。计算脚本仅使用现有本地数据和项目虚拟环境。首次读取前轮五年窗口时，因该文件独立归档，主清单没有 `cohorts.csv` 而报错。已按第四阶段交接单中记载的校验值独立验证。回放中的原始数据摘要、既有双基准净值和成交都须匹配。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_breakout_quality
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_breakout_quality --verify
```

两次共用的进度输出及各自最后一行如下。

```text
全期基准与原引擎逐日逐笔一致，第四阶段净值校验和及开仓一致
早段 双基准一致
近段 双基准一致
滑点10基点 双基准一致
剔除头部股 双基准一致
22个重启窗口双基准一致
2021-01-01 联合账户双基准一致
2018-01-01 联合账户双基准一致
128个随机过滤账户完成
15 个文件已写入 4cd56547c3ea4df49482cba18a75fcdf7d832614ee14503756bac9e66de4de7f
15 个文件复算一致 4cd56547c3ea4df49482cba18a75fcdf7d832614ee14503756bac9e66de4de7f
```

```powershell
$testDir = Join-Path '.pytest_cache' ('s7-quality-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest backtest/test_s7_breakout_quality.py backtest/test_s7_opportunity.py -q -p no:cacheprovider --tb=short --basetemp $testDir
git diff --check
git status --short --untracked-files=no
```

首次测试有 16 项通过、1 项失败，暴露季度模型表依赖缓存内容。改为按正式复核日逐季导出，并新增随机对照测试。第二次 17 项通过、1 项失败，原因是测试将全母池 2,644 条与两对 524 笔已平仓相加，已拆成两个独立核对。最终实测输出如下。

```text
18 passed in 65.32s (0:01:05)
```

两条 Git 命令均退出 0、无输出。新增文件未纳入索引，另以 Python 校验本次源码和文档行尾及本地链接。物理截断测试把所有本地美股日线截至 2022 年 6 月 30 日，逐项核对截断前信号、季度模型、季度筛选、交易和逐日净值。冻结引擎在局部命名空间接收筛选后的信号，原函数与生产模块不变。未运行与改动无关的实盘程序。

## 剩余限制

只讨论条件路径。原始证券身份除 DELL 外没有再做逐一审计，历史场内三项核验仍缺证。过去十年训练窗以 2,520 个交易日近似，观察期从买入次日计数。季度评分使用固定 63 日标签，组合诊断用实际退出，两者不可混用。快速失败和大赢家为本轮研究定义。相邻门槛、五对交叉、区间、全池检验、同股再入、随机对照都是追加分析。64 位浮点及本地依赖版本可能影响跨环境的逐字节复现，本机已独立重算通过。
