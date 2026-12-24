# 突破失败与回撤降档研究交接

[查看完整报告](03_FINDINGS.md)　[设计与追加假设](01_SPEC.md)　[初筛数据](results.json)　[延后恢复数据](restore.json)

本轮从 2026 年 12 月 24 日延续至 25 日。五项事先限定的重放与一项事后追加的账户对照均未获上线认证。建议保留原规则。延后恢复的四池常规成本美股年化均有改善，动态池短段与加密联合后出现反转，且高成本压力池恶化。该候选只值得在未看过的数据上继续积累证据。

## 文件范围

所有新增内容限本目录。`equity.py` 基于既有甲四美股回放器独立派生，加入新仓预算、逐笔恢复、额外买入与 QQQ 现金流水记录。`study.py` 计算初筛、分叉与首小时退出。`restore.py` 单独登记事后延后恢复，逐日重建股票与核心交易账。`test_study.py` 检查时序、边界、空头镜像、股数限制及数据快照。其余文件为本交接、设计、报告及两份结果文件。未修改原账本、实盘、Pine、凭据或备份。

换机复现请获取完整的 [独立研究分支](https://github.com/billact123/SOP_Trading_Workspace/tree/codex/exploration-20261223)。该分支自 `29c5cdd` 起已包含本轮依赖的 `backtest/run_exp_independent_three.py` 和 `backtest/run_exp_jia2_crypto_tod_volume.py`。只下载本目录会缺少原始行情、甲四回放器、分钟撮合和其他认证模块。此前创建的离线压缩包不含本轮新增内容。

在新目录复现时使用 Python 3.12，原环境为 Python 3.12.15、NumPy 2.5.5、pytest 9.2.0、tzdata 2026.6。可用 `py -3.12 -m venv .venv` 和 `.\.venv\Scripts\python.exe -m pip install numpy==2.5.5 pytest==9.2.0 tzdata==2026.6` 准备独立环境，将下方解释器路径换为 `.\.venv\Scripts\python.exe`。离线研究不需要交易凭据。

## 本机实测

工作区根目录 PowerShell 下实际执行了以下等效命令。重新验证只用 `--verify` 和单测，`--write` 用于生成对应快照。

```powershell
$python = ".\bot\.venv\Scripts\python.exe"
$d = "docs/dev_loop/20261224_breakout_risk"
& $python -B -X utf8 -u "$d/study.py" --write
& $python -B -X utf8 -u "$d/study.py" --verify
& $python -B -X utf8 -u "$d/restore.py" --write
& $python -B -X utf8 -u "$d/restore.py" --verify
& $python -B -X utf8 -m pytest -q -p no:cacheprovider "$d/test_study.py"
```

- `study.py` 输出“复算一致 142 份输入”，窗口 2,221，完全对齐 2,219，沿用原清单两例差异。五项原始登记见 `results.json` 的 `experiment_registry`。四池独立原账户与基线逐点一致，五项研究美股账本最大误差约 `1.46e-10`。
- 2012-12-31 与 2022-06-30 两次按截止日读取美股行情并重建特征，动态池净值、成交和恢复标记相同。2023-06-30 与 2024-12-31 分别删除未来 337,200 与 187,680 行分钟数据，同时截短 4 小时及资金费副本并重建特征，基线和候选的分钟回放净值最大误差均为 0，4 小时净值及资金可用比例一致。分钟截断仅测 5 基点情景。
- `restore.py` 输出“复算一致”，事后单列 1 项。5 与 15 基点情景均为进攻首关动态短段失败，防守四窗失败。按股票和 QQQ 逐笔重建现金、头寸与权益，两个成本情景所有账户最大误差约 `1.75e-10`。两截断、两成本的动态池恢复交易记录和日净值完全一致。
- 合并测试输出 `22 passed in 0.26s`。测试使用合成边界与已复算的快照。首轮曾因原甲四回放器不输出赢家窗口所需逐日损益而中断，已在本目录派生脚本补齐并重新通过对账。

## 限制

研究沿用历史开盘成交与固定费率假设。开盘时点可用价与实盘稍后到达的盘口可能存在差距。恢复旧仓按有效止损价覆盖成本不代表能避免跳空亏损。前 5% 赢家以原路径固定，美股与 4 小时加密按原生命周期的损益变化衡量，分钟对照另用同一信号净损益，口径不混用。早期加密为代理，未补造早期分钟数据。重复研究的旧历史不构成新盲测。没有通过首关的候选不继续调阈值，未宣称做完七项全认证。
