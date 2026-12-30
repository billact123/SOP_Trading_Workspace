# S7 第四阶段交接单

2026 年 12 月 30 日，`main` 为 `08341f23b3ec8e6fbcde63a6932e17921cf49e3f`。本轮依赖同一台机器上尚未提交的[第三阶段文件](../20261230_s7_attribution/02_HANDOFF.md)。仅拉取远端该版本无法复算第三、四阶段。本轮也只保存在本地，未暂存、提交、推送、部署、访问生产服务或更改实盘。

[实验约定](01_SPEC.md) · [结论和限制](03_FINDINGS.md) · [结果目录](../../../backtest/results_s7_opportunity/)

## 新增内容

| 文件 | 内容 |
|---|---|
| [s7_opportunity.py](../../../backtest/s7_opportunity.py) | 复用 A 信号、S7 打分、配对及原账户，按开盘日截断事实，六个研究方案 |
| [s7_opportunity_trials.py](../../../backtest/s7_opportunity_trials.py) | 逐对撤销、复选四季、同季逐名试换。输出 `trials.jsonl`，共 1,752 行 |
| [run_s7_opportunity.py](../../../backtest/run_s7_opportunity.py) | 账户、分段、滑点、去主要贡献股、联合账户、候选和效率汇总 |
| [s7_opportunity_diagnostics.py](../../../backtest/s7_opportunity_diagnostics.py) | 首轮后追加的独立五年重启、同季与同季同排名组配对差 |
| [test_s7_opportunity.py](../../../backtest/test_s7_opportunity.py) | 9 项测试，覆盖物理截断、历史窗口边界、持仓与行业限制、独立定义、单一配对互证和归档核验 |
| [结果目录](../../../backtest/results_s7_opportunity/) | `.gitattributes` 固定换行。主输出文件散列见 [hashes.json](../../../backtest/results_s7_opportunity/hashes.json)，两份额外诊断散列见下文 |
| [本目录](./) | 研究约定、交接单、研究报告 |

## 复核入口

1. [performance.csv](../../../backtest/results_s7_opportunity/performance.csv) 有 58 行。选择“全期”复核修正 DELL 后的同口径账户。“未修正原库”与第二阶段对齐。联合账户和压力情景各自独立运行。[daily.csv](../../../backtest/results_s7_opportunity/daily.csv) 和 [entries.csv](../../../backtest/results_s7_opportunity/entries.csv) 分别提供修正后八条全期路径的 54,184 条每日权益、4,171 笔模拟开仓。
2. [decisions.jsonl](../../../backtest/results_s7_opportunity/decisions.jsonl) 有 864 条季度记录。用 `method` 和 `effective` 定位。按方案、日期、换出、候选四列关联 [pairs.csv](../../../backtest/results_s7_opportunity/pairs.csv) 的 1,274 条决策记录。8 条单独撤销会破坏行业约束，显示“不可比”。[efficiency.csv](../../../backtest/results_s7_opportunity/efficiency.csv) 分含截尾与完整季度两个口径。
3. [candidates.csv](../../../backtest/results_s7_opportunity/candidates.csv) 使用主对照当时的原池，逐人试换，不复用前一名候选的交易结果。478 条中 441 条可单独配对。[groups.csv](../../../backtest/results_s7_opportunity/groups.csv) 只汇总完整季度。[paired.csv](../../../backtest/results_s7_opportunity/paired.csv) 只纳入同季两类候选都有可比观测的分组。汇总时对同一比较和匹配方式的行取简单平均。
4. [cohorts.csv](../../../backtest/results_s7_opportunity/cohorts.csv) 共 154 行。每个起点七条路径，年化和回撤均与同起点 S7 相减。正的回撤差表示风险增加。窗口重叠，不能按独立样本做显著性判断。
5. 交叉核对独立机会时，在 `pairs.csv` 中筛“完整当季”为“是”，按空格拆开“独立开仓日”，与候选代码组成集合。再与另一个方案 `entries.csv` 的（标的，开仓日）集合做差。账户相同开仓日期但金额不同按一次机会处理。

## 本地执行

在仓库根目录使用既有虚拟环境执行。最初版本主表冗余输出一行同股 S7 对照，候选分组表带无意义的四季空统计。整理这两处导出后重新生成和核验。交易引擎、既有行情与此前结果均未改动。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_opportunity_trials --workers 3
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_opportunity
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_opportunity_diagnostics
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_opportunity_trials --workers 2 --verify
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_opportunity --verify
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_opportunity_diagnostics --verify
$testDir = Join-Path '.pytest_cache' ('s7-opportunity-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest backtest/test_s7_opportunity.py backtest/test_s7_attribution.py backtest/test_s7_baseline.py -q -p no:cacheprovider --tb=short --basetemp $testDir
git diff --check
git status --short --branch
```

核验命令均返回 0。终端实际输出摘录如下。

```text
复算一致 trials.jsonl 97d416ccf2acc76b1718a5d43637d408cfb802cb877554135f7eaddd81adc81b
原版条件与严格路径核对通过
修正后对照及逐日净值通过
分段、成本及剔除主要贡献股回放完成
复算一致 performance.csv be0246917a352cb08e74e579c1b57787726fb465e423f8b2a927420821ea00a5
复算一致 daily.csv f1158d0f27b24b3fe0381d33e1efe1b506e59d5c9655d39b10d16b55688dcbd5
复算一致 entries.csv 88bf76f002b1978ff9bb1a1ccaeff9f99facff0a82eec8f7ee79d0077335fb7b
复算一致 efficiency.csv 180411678b121c0703cb325f4420eec5308ed9d1226573726a4a845ebc266012
复算一致 pairs.csv 5d6fdbd52b758da27489236f0e0909cf58850becf9d47df346c93309e310037c
复算一致 candidates.csv 13a2c36eb3c61529860210e9c1a4f97080272cddcac03d1de4ac698c2b244120
复算一致 groups.csv 65fd0f6abd14b5fb5f493127dc5a440cd0de05d8f3626f029cb0c8728aa855ce
复算一致 decisions.jsonl c6f7031e351e4335f9e61687ac9fb072f873b17be27ce6599de302f369342243
复算一致 hashes.json 33b0efee1f2bfe3f140069926aaaf0121a59c8c4ad40398c1d1317208d20dcc0
复算一致 paired.csv c90eaa8e73abe8e294f8dd0d18eb51a8bc61d91b508291f972e5b98376fc9273
复算一致 cohorts.csv f148a3d37f390d4689e0680aa372078d219780455517f40633f711ac9916783e
29 passed in 83.61s (0:01:23)
```

原版与修正基准逐日权益、开平仓记录、持仓名单散列核对通过。修正 S7 的 258 对当季和四季增量与上一轮一致。将输入行情物理截到 2022 年 6 月 30 日后，八条路径截至该日的信号日历、决策、开仓、净值均一致。`git diff --check` 无输出。未执行机器人全套或线上核验。保留原有未跟踪目录。

主要限制为固定母池、历史场内证据缺失、当前策略条件假设和已看过的历史样本。近期突破筛选使用有效信号日，未回填当时持仓或资金。独立开仓只按本轮指定的交易和挤出标准计算，不保证盈利。所有研究结果仍待后续独立时段观察。
