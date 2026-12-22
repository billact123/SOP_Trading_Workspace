# 方向 B 美股扩容交接单

## 2026-12-22 · P1 第 1 轮 · 基线复现

分支 `feat/dir-b-us-alpha-expansion`。本轮 36 项测试全部通过，三池双基线、独立建账的八组联合账户及加密腿与各自参考实现的最大绝对误差均为 `0.0`。只读复核通过。

### 范围与遗留假设

- 终稿将洁净室研究统称为 Phase 1，未逐项划分开发批次。依据终稿采纳的 [设计审核建议 P2-1](01_DESIGN_REVIEW.md) 和本轮仅做 P1 的要求，按“基线复现、引擎与选池、认证矩阵与复核”的第一步交付。
- 本轮仅注册 `BASE` 和 `BASE_A1`。现有年度 PIT 仅用于冻结基线。未实现第二引擎、B3 换池、赢家判据、邻点、七条红线或耦合压测，未出终审报告或给出候选结论。JSON 保留第 5 节所需顶层字段，后续阶段的空对象无通过含义。当前 `--verify` 完整重算 P1 数据。
- 本地美股 109 个文件中有 108 个 CSV，登记 102 只并补充 4 只，共加载 106 只。Q4 34 只、LEGACY 50 只、PIT 宽池 99 只。ROKU 和 WBD 原始抓取失败，未纳入。2000–2016 为独立历史检验段，固定 99 股母池仍有残余幸存者偏差。
- 未联网抓取，未改动既有生产及认证文件，未执行推送、打标、远程部署或实盘操作。

### 新增文件

| 文件 | 本轮内容 |
| --- | --- |
| `backtest/run_dir_b_us_alpha_expansion.py` | 复用冻结 A 信号、年度 PIT 和配置，独立实现美股开盘撮合、现金结算、盯市和吊灯。逐项对照参考回放，记录输入与曲线指纹，提供只读重算 |
| `backtest/test_dir_b_us_alpha_expansion.py` | 双基线、物理截断、加密时钟、独立起跑、止损与成本、异常曲线和临时 JSON 篡改测试 |
| `backtest/results_dir_b_us_alpha_expansion.json` | P1 实测结果和 127 个本地文件的 SHA256 |
| `docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md` | 本轮范围、实测输出和假设 |

### 复现结果

美股单腿沿用本地样本至 2026-12-07。`BASE` 对照 `cleanroom_core.run_clean_us()`，`BASE_A1` 对照 `run_us_a1_h1(a1_cap_mult=1.5)`。核对逐日净值、闲置比例、日期、成交与熔断次数及开平仓记录。净值使用原始浮点，单笔损益按参考交易日志保留至美分。

联合账户分别从 2021 和 2018 独立建账，按首个共同交易日以 10,000 起跑，采用 65/35、H5B、无闲置生息。表中每格依次列年化收益率和最大回撤，误差按各自参考实现计算。

| 账户 | 起始日 | 共同终点 | BASE 年化 / 回撤 | BASE_A1 年化 / 回撤 | 最大绝对误差 |
| --- | --- | --- | --- | --- | --- |
| Q4_59 | 2021-01-04 | 2026-12-03 | 31.0084% / 19.4248% | 31.3816% / 17.6077% | 0.0 |
| PIT_59 | 2021-01-04 | 2026-12-03 | 33.4387% / 17.2162% | 33.5889% / 15.9876% | 0.0 |
| Q4_89 | 2018-01-02 | 2026-12-03 | 38.4018% / 19.3285% | 38.8861% / 19.0385% | 0.0 |
| PIT_89 | 2018-01-02 | 2026-12-03 | 41.6395% / 17.7689% | 41.7213% / 15.9876% | 0.0 |

加密腿复用 `run_dir3_cta_cert.crypto_run`，逐段对照 `run_clean_crypto`。原版未单独返回 4H 时间轴，按其合并时钟规则由原始柱重建。OOS6 共 6,560 根、CORE6 共 12,973 根，逐日与 4H 净值、闲置比例和时间轴均一致。长段按 `clean_splice_crypto` 口径拼接，短段从 CORE6 独立起跑。

四个截点为 2003-06-30、2005-06-30、2012-12-31、2022-06-30。加载器在构建指标前截断原始柱，核对日期、净值、闲置比例、开平仓及年度成分前缀。Q4 于 2017 起跑，只有第四个截点适用。加密另测 2022-06-30。

### 验收命令与真实输出

工作目录为 `D:\WORKING\wt_dir_b_us_alpha_expansion`。常规终端初始化失败，改用本地 Node 运行环境启动 PowerShell，调用指定解释器。设置 UTF-8 输出并关闭 Python 字节码写入。以下命令按顺序执行。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_b_us_alpha_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```

调试期间首轮 `1 failed, 34 passed in 23.65s`。拼接两日直接比较得到 `80962.56708371837` 与 `80962.56708371839`，修正测试为按参考算法先除后乘并逐点精确比较。新增加密截断测试后 `1 failed, 35 passed in 25.55s`，报 `ValueError: main 行情或费率不完整`。查明截点前 SUIUSDT 无柱、无费率，截断改用可见五币回放对照完整前缀。正式六币检查保留。

最终 pytest 退出码为 0，原始输出如下。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0 -- D:\WORKING\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: D:\WORKING\wt_dir_b_us_alpha_expansion
collecting ... collected 36 items

backtest/test_dir_b_us_alpha_expansion.py::test_source_inventory PASSED  [  2%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[Q4_NEW34-BASE] PASSED [  5%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[Q4_NEW34-BASE_A1] PASSED [  8%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[PIT_TOP30_27Y-BASE] PASSED [ 11%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[PIT_TOP30_27Y-BASE_A1] PASSED [ 13%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[LEGACY_27Y-BASE] PASSED [ 16%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[LEGACY_27Y-BASE_A1] PASSED [ 19%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2003-06-30] PASSED [ 22%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2005-06-30] PASSED [ 25%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2012-12-31] PASSED [ 27%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2022-06-30] PASSED [ 30%]
backtest/test_dir_b_us_alpha_expansion.py::test_crypto_clocks_and_splice PASSED [ 33%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-Q4_NEW34-BASE] PASSED [ 36%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-Q4_NEW34-BASE_A1] PASSED [ 38%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-PIT_TOP30_27Y-BASE] PASSED [ 41%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-PIT_TOP30_27Y-BASE_A1] PASSED [ 44%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-Q4_NEW34-BASE] PASSED [ 47%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-Q4_NEW34-BASE_A1] PASSED [ 50%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-PIT_TOP30_27Y-BASE] PASSED [ 52%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-PIT_TOP30_27Y-BASE_A1] PASSED [ 55%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_dates-value0] PASSED [ 58%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_times-value1] PASSED [ 61%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_eq-value2] PASSED [ 63%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_4h_eq-value3] PASSED [ 66%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_free_frac-value4] PASSED [ 69%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_eq-value5] PASSED [ 72%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_4h_eq-value6] PASSED [ 75%]
backtest/test_dir_b_us_alpha_expansion.py::test_stop_timing_and_costs PASSED [ 77%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[clean] PASSED [ 80%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[missing] PASSED [ 83%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[number] PASSED [ 86%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[type] PASSED [ 88%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[extra] PASSED [ 91%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[duplicate] PASSED [ 94%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[nan] PASSED [ 97%]
backtest/test_dir_b_us_alpha_expansion.py::test_crypto_physical_prefix PASSED [100%]

============================= 36 passed in 25.33s =============================
```

生成与只读复核均返回 0，按执行顺序输出如下。

```text
P1 双基线已写入 results_dir_b_us_alpha_expansion.json
三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。
P1 只读复核通过，原始数据重算与 JSON 完全一致。
三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。
```

使用 `Get-FileHash -Algorithm SHA256` 对结果 JSON 核验，复核前后均为 `6B45642CA4555786E5F8E6BEA6C428765574517848A3B1D766ACF01630D2D3F3`。

两条 Git 命令退出码均为 0。`git diff --check main` 标准输出为空，标准错误如下。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

`git status --short --untracked-files=all` 的标准输出与标准错误依次如下。

```text
?? backtest/results_dir_b_us_alpha_expansion.json
?? backtest/run_dir_b_us_alpha_expansion.py
?? backtest/test_dir_b_us_alpha_expansion.py
?? docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md
```

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

Git 无权读取用户全局忽略文件，未更改其权限或配置。工作树列出以上四个新增文件。因 `git diff --check main` 不检查未跟踪文件，另对四个文件逐行检查行尾空白和文件末尾换行。
