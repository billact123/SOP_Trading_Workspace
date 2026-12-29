# 第二阶段交接单 · S7 回测与跨机续接

2026 年 12 月 29 日 · 起始版本 `dc4d408122e5023b78ef8546749aeb8d3e1e88f2` · [任务范围](01_SPEC.md) · **[研究结论与数据限制](03_FINDINGS.md)**

## 明天从这里继续

本次包含[选池诊断](../20261229_universe_review/02_HANDOFF.md)、[第一阶段修复](../20261229_universe_phase1/02_HANDOFF.md)和本轮重建。前两份交接单的覆盖数和测试记录对应当时版本，最新口径以本目录为准。此前日期的未归档研究目录未纳入本次同步。

在另一台电脑的已有仓库根目录，先查看本地状态，工作区干净时按下面步骤拉取。若本机有改动或分叉，先保留本地工作，避免强制覆盖。

```powershell
git status --short --branch
git pull --ff-only origin main
git log -1 --oneline -- docs/dev_loop/20261229_s7_phase2
Get-Content -Encoding UTF8 docs/dev_loop/20261229_s7_phase2/03_FINDINGS.md
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_baseline --verify
```

- 本机使用 Windows、项目虚拟环境 Python 3.12，`core.autocrlf=true`。旧认证记录按原始文件字节校验，换机须留意旧库换行符。补充库与新结果用目录内的 `.gitattributes` 固定为 LF。已包含五股日线，验证命令不下载行情、不写结果。
- 优先查看 `conditional_2000` 与 `strict_2000`。前者仅在研究中假定合格候选通过场内核验，后者要求核验依据，两者首次建池后分别换入 259 与 0 只次。旧 `original_s7` 仅供复现。两条基准均不能视为真实成交记录。
- 如果继续研究，先解决历史在架、场内成交额、点差及审批快照缺失，再分析每次换股对实际开仓机会的贡献。不要把条件路径接入实盘。没有上线、调仓、改观察池、改策略、修改生产服务器或触发真实交易。
- 用户追加授权本次正常同步到指定的公开仓库 `main`。本次只归档 12 月 29 日的选池研究及配套代码、行情与报告。未授权强推、变更仓库可见性、部署或提交其他研究。

## 变更清单

| 路径 | 用途 |
|---|---|
| [只读筛选器](../../../bot/tools/universe_screener.py) 与 [测试](../../../bot/tests/test_universe_screener.py) | 在第一阶段修复上加入独立补充库、历史行业映射和两年窗口。分离场内核验与配对函数。正式入口仍要求通过全部核验 |
| [补数脚本](../../../backtest/fetch_s7_supplement.py) 与 [补充目录](../../../backtest/data/us_s7_supplement/) | 五只股票日线、清单、中性回放参数和换行约定。保留原美股库 109 份文件不动 |
| [历史选池](../../../backtest/s7_selection.py) | 复用只读评分、排序和配对。取前一交易日数据，按账户持仓保护，逐季保留决策 |
| [原离线引擎](../../../backtest/run_dir_b_us_alpha_expansion.py#L197) | 仅增加可选的成分回调及行业映射。调用方不传参数时走原逻辑。开盘撮合前重检成分，拒绝未知成分和移除持仓 |
| [回放与核验入口](../../../backtest/run_s7_baseline.py) 与 [专项测试](../../../backtest/test_s7_baseline.py) | 36 组回放、旧结果复算、同日比对、模拟入口、原始行情截断、持仓保护与成本情景 |
| [结果目录](../../../backtest/results_s7_baseline/) | 五份可复算文件及换行约定。本轮合同、交接单和研究报告保存在当前目录 |

### 如何查一笔换股

先在 [quarters.jsonl](../../../backtest/results_s7_baseline/quarters.jsonl) 按 `scenario` 和 `effective` 找到该期。查看 `as_of`、`before`、`held`、`pending`、`flagged`、`swaps` 与 `after`。用收盘日及代码查 [rankings.csv](../../../backtest/results_s7_baseline/rankings.csv) 的四项因子、分数及排名。默认样本为 `main`，原 99 股对照用 `original_99`，全历史预热对照用 `full_history`。再从 [entries.csv](../../../backtest/results_s7_baseline/entries.csv) 查看信号日和实际模拟开仓日，用 [daily.csv](../../../backtest/results_s7_baseline/daily.csv) 核对每日净值。[summary.json](../../../backtest/results_s7_baseline/summary.json) 含场景汇总、逐年结果、名单、输入和输出校验值。这里的开仓和平仓仅指模拟卫星仓。

## 本机执行记录

以下在仓库根目录执行。早期回放测试使用全部历史预热，后续发现联网筛选的主源只取近两年。改为两年窗口，保留全历史对照，重新跑完各项验证。没有按收益挑选窗口。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 backtest/fetch_s7_supplement.py
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_baseline
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_baseline --verify
New-Item -ItemType Directory -Path '.pytest_cache' -Force | Out-Null
$testDir = Join-Path '.pytest_cache' ('s7-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest backtest/test_s7_baseline.py backtest/test_dir_b_us_alpha_expansion.py bot/tests/test_universe_screener.py -q -p no:cacheprovider --tb=short --basetemp $testDir
$testDir = Join-Path '.pytest_cache' ('universe-suite-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest bot/tests -q -p no:cacheprovider --tb=short --basetemp $testDir
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest bot/tests/test_simple_earn_auto_sweep.py::test_b08_b09_sl_guard_executes_during_slow_market_open_and_tier2_respects_hard_cap -q -p no:cacheprovider --tb=short
git diff --check
```

- 初次下载发现 SHOP 上市前等价、零量记录，停止写入。明确剔除文件开头的零量等价记录后重新下载。复核输出 `本地补充快照已存在，校验通过，未重复联网。`
- 原有 127 份输入文件与历史散列全部一致。旧年度前 30、旧 Q4 的成交、净值、闲置资金均与旧引擎一致。原季度缓冲实验所有公开字段与旧结果相同。两段加密及拼接曲线的最大绝对误差均为 0。
- 2026-12-07 同日离线逐股核对 104 只、每只 10 个字段，0 差异。模拟联网入口只注入本地数据，排名、量化分、红黄牌及行业一致。无持仓与场内数据时不生成建议。107 次复核在测试中注入合格的模拟核验值，公开配对入口与条件回放逐对相同。真实结果文件的场内数据仍为空。
- 将行情原始文件分别物理截到 2012-12-31 和 2022-06-30，再独立初始化所有指标及账户。分别对比 3,269 日、52 季和 5,660 日、90 季。严格与条件两条路径的排名、季度记录、净值、闲置资金、开仓与平仓完全一致。此检验不能消除原始样本的幸存者偏差。
- 早版专项 `149 passed in 133.65s`，机器人全套 `663 passed in 236.03s`。补齐窗口及模拟入口测试后，最终三组专项合跑 `151 passed in 72.18s`。专项包含部分机器人用例，不与全量数字相加。
- 窗口调整后的首次全量结果 `1 failed, 663 passed in 226.93s`。测试 `test_b08_b09_sl_guard_executes_during_slow_market_open_and_tier2_respects_hard_cap` 实测 1.28 秒，超过 0.40 秒。该项单独复跑 `1 passed in 0.92s`。没有调整测试阈值或止损代码。尚不能据此判定首次超时原因。
- 最终全量复跑 `664 passed in 219.92s (0:03:39)`。执行 `git diff --check` 无输出。

### 独立复算输出

```text
原输入、旧基准、离线同日校验通过
分段复算完成 2000-01-01 2026-12-07
分段复算完成 2000-01-01 2016-12-31
分段复算完成 2017-01-01 2026-12-07
复算一致 daily.csv afb90a82b07d5cd9d03cd4745417572bafa0e6c78934400a17742d64a3e35d95
复算一致 rankings.csv 6a9d8d201db8153f51b5107fc4da415ff65292479a2fdb2a969f76075b570a6f
复算一致 quarters.jsonl b9da6e9339e6dcc14883b3e87acff469cf4fd2d347ef102908a030a5d7a28ab9
复算一致 entries.csv 96b8aa8265a9e5945d58a2fa5ce61bcfa0e5b4d806ce6b3dd39114a7740cf2db
复算一致 summary.json c9504b42c971c21bdb6f906f24c6575c63e80304a510a9d42d7ad3c877af787f
```
