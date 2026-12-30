# S7 第七阶段交接单

2026 年 12 月 30 日，`main` 位于 `08341f23b3ec8e6fbcde63a6932e17921cf49e3f`。[研究约定](01_SPEC.md) · [结论](03_FINDINGS.md) · [结果归档](../../../backtest/results_s7_recovery/)

依赖同一工作区未提交的[第六阶段](../20261230_s7_confirmation/02_HANDOFF.md)及前序第三至五阶段。仅拉取主分支不能复算。本轮只新增研究文件，没有改动既有文件、实盘规则、观察池、Pine、凭据、备份或生产环境。未提交、推送、部署或下单。

## 本轮文件

| 路径 | 用途 |
|---|---|
| [backtest/s7_recovery.py](../../../backtest/s7_recovery.py) | 原复核流程和失败后的补充观察，支持禁用指定的一次补买机会 |
| [backtest/run_s7_recovery.py](../../../backtest/run_s7_recovery.py) | 基准及压力回放、逐笔撤销、五年重启与联合账户 |
| [backtest/s7_recovery_audit.py](../../../backtest/s7_recovery_audit.py) | 失败原因、实际撮合、强度门槛切换、独立母池样本和原机会覆盖 |
| [backtest/test_s7_recovery.py](../../../backtest/test_s7_recovery.py) | 触发优先级、物理截断、复核归属、原交易和归档校验 |
| `backtest/results_s7_recovery/` | `.gitattributes`、主回放 7 个文件、诊断 9 个文件 |
| `docs/dev_loop/20261230_s7_recovery/` | `01_SPEC.md`、`02_HANDOFF.md`、`03_FINDINGS.md` |

## 对账入口

1. 四类新增组合 `PAIR`、`SPAN`、`BACK`、`TIGHT` 分别使用同日回踩收复、允许跨日收复、无需先回踩的收阳站回、首关须守前高再同日回踩收复。前者三项用 `DELAY` 作首关对照，最后一项用 `HOLD`。后缀 25、20 代表 0.25、0.20 倍 ATR。八条上轮对照含原 S7、CAP2 和两个门槛下的 DELAY、TEST、HOLD。
2. `performance.csv` 共 112 行，16 条路径各 7 个情景。`cohorts.csv` 共 352 行，22 个起点各 16 条。差值为该行方案减同情景的对照，回撤差为正表示风险变大。S7、CAP2 的次日与回踩参照列默认指 0.25。联合账户只报净值统计。
3. `daily.csv` 为 108,368 条全期净值，`decisions.jsonl` 为 1,728 次季度决策，`entries.csv` 有 8,200 笔卫星开仓。`attribution.csv` 共 39 行。对每个补买挂单单独关闭其原始机会，按全账户重跑，检查挂单时点及以前净值相同。新增和失去按开仓日、股票匹配，权益差含共同交易金额变化和后续复核。不同机会及重复方案不可相加。以上六个数据文件由 `hashes.json` 校验。
4. `cases.csv` 为 200 条首关失败后的处理。筛选 `PAIR25` 后核对原 14 次复核失败，按原信号日与股票关联 `trace.csv` 共 73 条逐日记录。新强 A 与补买挂单的成交标记互斥。单独次日复核已挂单未成交的股票不重试，故不进入失败表。原交易覆盖见 `coverage.csv` 的 32 行，按原 CAP2 的持有区间及快速失败另用固定十日窗口，与第六阶段口径一致。
5. `shadow.csv` 共 767 条母池观察，按方案逐次独立计算。与原观察池相同日期和股票的失败事件标为账户已观察。不同方案和重叠事件不能合计为独立样本。`pool.csv`、`reasons.csv`、`overlap.csv` 分别有 8、30、16 行，对应方案、失败原因、与所在账户是否重叠。`shifts.csv` 的 50 行限主方案，属看到结果后的追加解释。“仅因强度线提高”指当日超额介于原日与次日门槛之间，且只有相对强度一项没通过。恢复当日同时重检技术条件和收盘位置，不用后续收益作信号。上述八个数据文件由 `audit_hashes.json` 校验。

## 本地实测

从仓库根目录运行，项目虚拟环境，数据只读本地。主任务会核对上轮主清单及相应账户。下面合并重复进度行并保留各次最终输出。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_recovery
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_recovery --verify
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_recovery_audit
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_recovery_audit --verify
```

```text
八条全期对照净值、逐笔成交与原引擎双基准通过
逐一撤销补买挂单 39
早段 八条对照一致
近段 八条对照一致
滑点10基点 八条对照一致
剔除头部股 八条对照一致
22个窗口八条对照一致
2021-01-01 联合八条对照一致
2018-01-01 联合八条对照一致
7 个文件已写入 795e30a5c9455e2ab18c593cfc239fac27125076953ecc85d53d0a85bbeb0ccd
7 个文件复算一致 795e30a5c9455e2ab18c593cfc239fac27125076953ecc85d53d0a85bbeb0ccd
9 个文件已写入 3f2dc255699da8b8c1b371c71564f09265e1ddf9e55c06f5b2b2ed123eaab91e
9 个文件复算一致 3f2dc255699da8b8c1b371c71564f09265e1ddf9e55c06f5b2b2ed123eaab91e
```

```powershell
$testDir = Join-Path '.pytest_cache' ('s7-recovery-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest backtest/test_s7_recovery.py backtest/test_s7_confirmation.py -q -p no:cacheprovider --tb=short --basetemp $testDir
git diff --check
git status --short --untracked-files=no
```

```text
18 passed in 60.53s (0:01:00)
```

两条 Git 校验退出 0 且无输出。未跟踪文件另查文本行尾与本地链接。物理截断将原始行情截至 2020 年 9 月 28 日，即 SNAP 补买信号收盘当日。16 条路径此前净值、挂单、开仓及复核名单与全期前缀一致，截断时已见补买挂单、尚无次日成交。原主路径单独禁用 2020 年 9 月 22 日的 SNAP 观察后，与 DELAY25 的净值、成交、平仓和名单完全一致。

## 局限

固定母池和已反复查阅的历史数据，缺同日场内在架、点差和成交额核验。独立母池模拟按一股、相同手续费和滑点结算，不限资金、持仓、槽位和名单。相同趋势可以重复触发，回放窗口也有重叠。首关未过原因有并列的可能。主增益只有一次实际补买支撑，不能用于推断选股胜率或批准上线。
