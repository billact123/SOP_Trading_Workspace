# 独立复核交接单

本轮只研究美股盘中和隔夜动量、加密成交量分时标准化、双线执行成本。基于 `codex/exploration-20261223` 的 `2104de44a73f6c19cf4cfa7f80d686ef847cb0a7` 和本机已有甲二文件。工作在本地完成，未发布新提交，未运行生产交易程序。

先读[独立研究结论](05_INDEPENDENT_RESEARCH.md)和[成交字典](06_EXECUTION_TRACE.md)。实际联合回放均未支持改动信号或风险。保守挂单在吃单滑点 5 基点情景只有 0.243 基点共同平仓净改善。美股缺少开盘分钟数据，双线均缺毫秒级实盘事件，实际成本待测。

## 文件范围

| 相对仓库根目录的路径 | 本轮用途 |
|---|---|
| `backtest/run_exp_jia1_intraday_overnight.py` | 新增默认 0 的 `extra_satellite_entry_bps`，只改变卫星买入成交价及其成本记账 |
| `backtest/run_exp_independent_three.py` | 新增独立信号核对、入场月重采样、基线划转日期归因、美股单边压力、分钟撮合与物理截断 |
| `backtest/results_exp_independent_three.json` | 新增全量结果。51 行登记，按家族写明每项用途与未晋级原因 |
| `backtest/independent_execution_cost.py`、`backtest/test_exp_independent_three.py` | 新增脱敏逐笔计算和 27 个参数化测试用例 |
| 本目录 `01_SPEC.md`、`02_HANDOFF.md`、`05_INDEPENDENT_RESEARCH.md`、`06_EXECUTION_TRACE.md`、`synthetic_trace.jsonl` | 新增本轮契约、交接、报告、数据字典与合成样例 |
| 根目录 `SOP_Study_20261224.zip` | 另机复算所需脚本、历史输入、报告和快照，压缩包内附入口与文件指纹。无机器人运行环境 |

本机已有 `backtest/run_exp_jia2_crypto_tod_volume.py`、配套结果和测试、同目录 `04_JIA2_CRYPTO_TOD_VOLUME_CERT_REPORT.md`，尚未跟踪。本轮直接复算，保留原件并随本地包附带。原分钟引擎在尝试加入参数时触发旧归档指纹校验，已撤回该修改。最终通过独立函数命名空间替换撮合，原模块全局状态和 142 份校验输入保持原样。无实盘、Pine、密钥、备份或 VPS 操作。

## 本机实测

以下命令使用 Windows PowerShell，在工作区根目录执行。环境为 Python 3.12.15、NumPy 2.5.5、pytest 9.2.0、tzdata 2026.6。已有快照用 `--verify` 校验，不需先写入。最后一行单独演示合成订单输入。

```powershell
$python = ".\bot\.venv\Scripts\python.exe"
& $python -B -X utf8 docs/explorations/20261223_us_crypto/reproduce.py --verify
& $python -B -X utf8 backtest/run_exp_jia1_intraday_overnight.py --verify
& $python -B -X utf8 backtest/run_exp_jia2_crypto_tod_volume.py --verify
& $python -B -X utf8 backtest/run_exp_independent_three.py --verify
& $python -B -X utf8 -m pytest -q -p no:cacheprovider backtest/test_exp_jia1_intraday_overnight.py backtest/test_exp_jia2_crypto_tod_volume.py backtest/test_crypto_1m_maker_microstructure.py backtest/test_exp_independent_three.py
& $python -B -X utf8 backtest/independent_execution_cost.py docs/dev_loop/20261224_exploration_batch1/synthetic_trace.jsonl
```

| 核验 | 实际输出摘要 |
|---|---|
| 旧探索快照 | 输入校验通过 142 份，复算与冻结快照一致。美股 242 / 355 / 568，已平仓加密 862，分钟窗口 2,221 |
| 甲一、甲二 | 分别显示全部字段与快照完全一致。四个美股中心、三个加密中心均未通过 |
| 新研究结果 | 首次执行 `.\bot\.venv\Scripts\python.exe -B -X utf8 -u backtest/run_exp_independent_three.py --write`，随后 `--verify` 输出“独立复核 逐字段通过 登记 51 行”。以 UTF-8 和 LF 序列化的 SHA256 为 `75a1f9dabd004efe8b0ab981719030c148b0b657487b0b0e79fffd3e6ea38cfc` |
| 分钟物理截断 | 2023-06-30、2024-12-31 分别去掉 337,200、187,680 行未来分钟数据，同时截短 4 小时与资金费文件。保留 816、1,439 个窗口。各 5 条路径在吃单 5、止损 20 基点时信号与成交相同，净值最大误差 0.0 |
| 合并单测 | `94 passed in 174.48s (0:02:54)` |
| 三行合成样例 | 加密多、空和美股多的总价差分别约 +160、−160、+160 基点，手续费均为 5 基点 |
| 工作区检查 | `git diff --check` 通过。与本研究无关的既有本地会话文件未纳入 |

## 复现边界

离线包解压到单独空目录。若无环境，使用 `py -3.12 -m venv .venv`，再执行 `.\.venv\Scripts\python.exe -m pip install numpy==2.5.5 pytest==9.2.0 tzdata==2026.6`。安装依赖需要可用软件源。将上面第一行改成 `$python = ".\.venv\Scripts\python.exe"` 即可复算。脚本运行不需要行情下载或交易凭据。分钟物理截断会在 `backtest` 下创建临时文件，需可写空间。

本轮不把已看过的历史标为样本外。固定日期只解释路径，分钟穿透仅为成交情景，合成样例只验证代码。若获得真实脱敏样本，继续按同一口径核对两线，禁止将零成交当零滑点。
