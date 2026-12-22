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

## 2026-12-22 · P2 第 1 轮 · 四中心与终审

依据 [P1 审计单](03_AUDIT_P1_R1.md) 的阶段划分，P2 完成剩余规格，不再另拆阶段。按 [冻结终稿](01_SPEC.md) 实现四中心和 32 个非中心邻点。完整测试 **101 项通过**，生成和独立只读重算均成功。**没有一个中心在同一轨道通过七项**。B2 进攻轨通过第 1、2、3、5 项，第 4、6、7 项未过。其 PIT 全期单腿年化差为 -0.076 个百分点、邻点 5/8、两池压测胜率为 72.80% 与 79.98%。详见[终审报告](../../dir_b_us_alpha_expansion_cert_20261222.md)。

### 本轮变动

| 文件 | 状态 | 内容 |
| --- | --- | --- |
| `backtest/run_dir_b_us_alpha_expansion.py` | 修改 | 注册表、第二引擎与固定止盈、动态 PIT、逐日赢家归因、双轨判定、共用索引压测和完整重算 |
| `backtest/test_dir_b_us_alpha_expansion.py` | 修改 | 扩展四截点至候选回放，覆盖撮合与换池边界、赢家隔离、轨道临界值、异常输入、独立起跑与共享抽样 |
| `backtest/results_dir_b_us_alpha_expansion.json` | 重算 | 完整基线、中心、增量、成本、窗口、邻点、压测、判定与诊断 |
| `docs/dir_b_us_alpha_expansion_cert_20261222.md` | 新增 | 全中文终审裁决、分池实测、样本限制与统计分母 |
| `docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md` | 追加 | 本轮交接与验收证据 |

开工时 `git status --short --branch` 仅显示分支 `feat/dir-b-us-alpha-expansion` 和本目录已有未跟踪文件 `codex_session.json`。该文件保持原状。未修改生产、既有认证脚本、数据、密钥或其他禁改文件，未联网抓取、推送、打标、部署或下单。

### 口径与遗留假设

- 继续以 BASE_A1 为唯一主对照。B1A、B1B、B2 的第 2 条使用 LEGACY，赢家保护和短周期邻点、压测均用 Q4 与 PIT。B3 只在 PIT 判定，第 2 条使用 2000–2016 独立历史检验段，另对 Q4 单腿及两组联合账户校验 0.0。固定 99 股母池仍有残余幸存者偏差。
- 第 6 条中心按本轨第 1 条短周期阈值校验，长周期仍单独受第 1 条约束。每个非中心邻点须在所有适用池同轨达标才计一票。双轨分别判断，禁止拼接。收益和回撤差用百分点，损伤和概率用小数，报告展示时才舍入。
- 第二引擎沿用正股范围，条件按规格所需的有效指标判断。A 与第二引擎共用同标信号冷却和四个槽位。入场柱不执行盘中退出或吊灯更新。B3 以换池日前最后一根已收盘个股柱为锚，按该日 SPY 计算 RS63。成交额使用最近 63 根价格有效、成交量非负的有限值。百分位并列取平均，单候选记 0。调出不强平。
- 赢家按已平仓生命周期的入场净值归一化。以逐日盯市变化匹配固定 A 窗口，跨引擎贡献单列。A 受挤为满槽拒绝 A 且存在新引擎持仓的次数，无法直接视为必然丢失的成交。换手和留存按成分计数，排除首次建池。
- 复用既有分块索引和路径内风控递推。5,000 条路径使用同一份 30 日块、1,825 天索引，种子 20261213，首个配对收益日为 2021-01-05。索引 SHA256 为 `b016b58e78e22c1a9525e45c427e22772c99fb12214639b7bb4bf4396f614def`。加密原始输入另与关闭降档、熔断的原版回放逐项核对。
- 用独立 JavaScript 从正式 JSON 重新计算差值、各轨邻点票数和判定，输出为“4 个中心、32 个邻点、8 组票数和 56 项判定独立核算一致，结果无空值或非有限数。”

### 实测命令与输出

在 `D:\WORKING\wt_dir_b_us_alpha_expansion` 执行。常规终端初始化失败，改由本地 Node 运行环境启动 PowerShell，使用 UTF-8 输出并关闭 Python 字节码写入。指定命令如下。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_b_us_alpha_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```

调试记录如下。单独运行 `pytest -q -k "registry or secondary or swing or matching or conflict or risk_filter or ranking or strict_history or rebalance"` 时出现 `3 failed, 18 passed, 36 deselected in 0.22s`。合成测试误用初始资金计算预算，改用首日 QQQ 成本后的开盘净值后，实际成交额 1118.8435632929802 仍比理论目标 1118.8435632929804 少一个浮点单位。原因是卖出 QQQ 补现金后按可购金额取小。仅调整该测试的下界为目标值朝零的相邻浮点值，撮合规则、双基线和加密腿零误差标准不变。重跑 `-k matching` 得到 `3 passed, 54 deselected in 0.15s`。物理截断子集 `5 passed, 52 deselected in 26.91s`，判据子集 `42 passed, 59 deselected in 0.19s`。

完整 pytest 退出码 0，原始输出如下。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0 -- D:\WORKING\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: D:\WORKING\wt_dir_b_us_alpha_expansion
collecting ... collected 101 items

backtest/test_dir_b_us_alpha_expansion.py::test_source_inventory PASSED  [  0%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[Q4_NEW34-BASE] PASSED [  1%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[Q4_NEW34-BASE_A1] PASSED [  2%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[PIT_TOP30_27Y-BASE] PASSED [  3%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[PIT_TOP30_27Y-BASE_A1] PASSED [  4%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[LEGACY_27Y-BASE] PASSED [  5%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[LEGACY_27Y-BASE_A1] PASSED [  6%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2003-06-30] PASSED [  7%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2005-06-30] PASSED [  8%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2012-12-31] PASSED [  9%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2022-06-30] PASSED [ 10%]
backtest/test_dir_b_us_alpha_expansion.py::test_crypto_clocks_and_splice PASSED [ 11%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-Q4_NEW34-BASE] PASSED [ 12%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-Q4_NEW34-BASE_A1] PASSED [ 13%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-PIT_TOP30_27Y-BASE] PASSED [ 14%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-PIT_TOP30_27Y-BASE_A1] PASSED [ 15%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-Q4_NEW34-BASE] PASSED [ 16%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-Q4_NEW34-BASE_A1] PASSED [ 17%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-PIT_TOP30_27Y-BASE] PASSED [ 18%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-PIT_TOP30_27Y-BASE_A1] PASSED [ 19%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_dates-value0] PASSED [ 20%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_times-value1] PASSED [ 21%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_eq-value2] PASSED [ 22%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_4h_eq-value3] PASSED [ 23%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_free_frac-value4] PASSED [ 24%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_eq-value5] PASSED [ 25%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_4h_eq-value6] PASSED [ 26%]
backtest/test_dir_b_us_alpha_expansion.py::test_stop_timing_and_costs PASSED [ 27%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[clean] PASSED [ 28%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[missing] PASSED [ 29%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[number] PASSED [ 30%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[type] PASSED [ 31%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[extra] PASSED [ 32%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[duplicate] PASSED [ 33%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[nan] PASSED [ 34%]
backtest/test_dir_b_us_alpha_expansion.py::test_crypto_physical_prefix PASSED [ 35%]
backtest/test_dir_b_us_alpha_expansion.py::test_registry_and_parameters PASSED [ 36%]
backtest/test_dir_b_us_alpha_expansion.py::test_secondary_requirements[B1A_US_PB_TRAIL] PASSED [ 37%]
backtest/test_dir_b_us_alpha_expansion.py::test_secondary_requirements[B1B_US_PB_SWING] PASSED [ 38%]
backtest/test_dir_b_us_alpha_expansion.py::test_secondary_requirements[B2_US_EP_GAP] PASSED [ 39%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[95-94-120-expected0] PASSED [ 40%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[96-94-120-expected1] PASSED [ 41%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[112-94-115-expected2] PASSED [ 42%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[110-94-110-expected3] PASSED [ 43%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-96-110-expected4] PASSED [ 44%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-95-105-expected5] PASSED [ 45%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-97-110-expected6] PASSED [ 46%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-97-109-None] PASSED [ 47%]
backtest/test_dir_b_us_alpha_expansion.py::test_matching_risk_and_trail[B1A_US_PB_TRAIL] PASSED [ 48%]
backtest/test_dir_b_us_alpha_expansion.py::test_matching_risk_and_trail[B1B_US_PB_SWING] PASSED [ 49%]
backtest/test_dir_b_us_alpha_expansion.py::test_matching_risk_and_trail[B2_US_EP_GAP] PASSED [ 50%]
backtest/test_dir_b_us_alpha_expansion.py::test_conflict_slots_and_cross_cooldown PASSED [ 51%]
backtest/test_dir_b_us_alpha_expansion.py::test_risk_filter[91.0] PASSED [ 52%]
backtest/test_dir_b_us_alpha_expansion.py::test_risk_filter[116.0] PASSED [ 53%]
backtest/test_dir_b_us_alpha_expansion.py::test_ranking_buffer_and_dates PASSED [ 54%]
backtest/test_dir_b_us_alpha_expansion.py::test_strict_history_and_missing_bar PASSED [ 55%]
backtest/test_dir_b_us_alpha_expansion.py::test_rebalance_pending_and_removed_position PASSED [ 56%]
backtest/test_dir_b_us_alpha_expansion.py::test_winner_engine_and_window PASSED [ 57%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B1A_US_PB_TRAIL] PASSED [ 58%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B1B_US_PB_SWING] PASSED [ 59%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B2_US_EP_GAP] PASSED [ 60%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B3_US_PIT_QMOM] PASSED [ 61%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B1A_US_PB_TRAIL] PASSED [ 62%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B1B_US_PB_SWING] PASSED [ 63%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B2_US_EP_GAP] PASSED [ 64%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B3_US_PIT_QMOM] PASSED [ 65%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[joints-Q4_59-cagr-0.29999999999999993-1] PASSED [ 66%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[joints-PIT_59-mdd-0.20000000000000004-1] PASSED [ 67%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[joints-PIT_89-cagr--1e-15-1] PASSED [ 68%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-LEGACY_27Y-trips-1-2] PASSED [ 69%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-LEGACY_27Y-mdd-0.5000000000000001-2] PASSED [ 70%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[friction-Q4_5+15-trips-1-3] PASSED [ 71%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[friction-PIT_10+10-cagr-0.0-3] PASSED [ 72%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-PIT_TOP30_27Y-trips-1-4] PASSED [ 73%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-PIT_TOP30_27Y-cagr-0.0-4] PASSED [ 74%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[winners-Q4_NEW34-loss-0.05000000000000001-5] PASSED [ 75%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[winners-PIT_TOP30_27Y-windows-value10-5] PASSED [ 76%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-PIT_59-runs-4999-7] PASSED [ 77%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-Q4_59-delta_p99-1e-16-7] PASSED [ 78%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-Q4_59-delta_trip-1e-16-7] PASSED [ 79%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-PIT_59-p_win-0.8499999999999999-7] PASSED [ 80%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[joints-PIT_59-mdd--0.9999999999999999] PASSED [ 81%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[joints-PIT_89-mdd--0.49999999999999994] PASSED [ 82%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[legs-PIT_2000_2016-trips-1] PASSED [ 83%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[legs-PIT_TOP30_27Y-cagr--0.30000000000000004] PASSED [ 84%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[friction-PIT_5+15-mdd--0.49999999999999994] PASSED [ 85%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[stress-PIT_59-delta_p50--0.49999999999999994] PASSED [ 86%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[stress-PIT_59-delta_p95--0.49999999999999994] PASSED [ 87%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[stress-PIT_59-delta_median--0.30000000000000004] PASSED [ 88%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[center] PASSED [ 89%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[duplicate] PASSED [ 90%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[missing] PASSED [ 91%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[nan] PASSED [ 92%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[inf] PASSED [ 93%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[empty] PASSED [ 94%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[crypto] PASSED [ 95%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[q4] PASSED [ 96%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[cross] PASSED [ 97%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[foreign] PASSED [ 98%]
backtest/test_dir_b_us_alpha_expansion.py::test_shared_indices_and_raw_start PASSED [ 99%]
backtest/test_dir_b_us_alpha_expansion.py::test_q4_unchanged PASSED      [100%]

============================ 101 passed in 33.25s =============================
```

正式生成与只读复核均返回 0，原始输出依次如下。

```text
B1A_US_PB_TRAIL 进攻 0 / 7 未通过
B1A_US_PB_TRAIL 防守 0 / 7 未通过
B1B_US_PB_SWING 进攻 0 / 7 未通过
B1B_US_PB_SWING 防守 0 / 7 未通过
B2_US_EP_GAP 进攻 4 / 7 未通过
B2_US_EP_GAP 防守 1 / 7 未通过
B3_US_PIT_QMOM 进攻 0 / 7 未通过
B3_US_PIT_QMOM 防守 0 / 7 未通过
P2 四中心与 32 邻点结果已写入 results_dir_b_us_alpha_expansion.json
三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。
```
```text
P2 只读复核通过，原始数据重算与 JSON 完全一致。
三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。
```

前后各执行一次 `Get-FileHash -Algorithm SHA256 -LiteralPath backtest/results_dir_b_us_alpha_expansion.json`，两次哈希均为 `FF6221D93ECCA7CB7195F17FB0F3F17F15234C83D117295E0164366C3279EF2B`。

`git diff --check main` 退出码 0，标准输出为空。标准错误如下。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: in the working copy of 'backtest/run_dir_b_us_alpha_expansion.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/test_dir_b_us_alpha_expansion.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md', LF will be replaced by CRLF the next time Git touches it
```

`git status --short --untracked-files=all` 退出码 0，标准输出和标准错误依次如下。

```text
 M backtest/results_dir_b_us_alpha_expansion.json
 M backtest/run_dir_b_us_alpha_expansion.py
 M backtest/test_dir_b_us_alpha_expansion.py
 M docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md
?? docs/dev_loop/20261222_dir_b_us_alpha_expansion/codex_session.json
?? docs/dir_b_us_alpha_expansion_cert_20261222.md
```

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

全局忽略文件读取权限与工作区换行转换提示均已保留，未改动 Git 配置。另逐行核验五个交付文件，包含未跟踪的终审报告。

## 2026-12-22 · 第四阶段第 2 轮 · P1-01 定向返工

依据 [全局返工单](03_AUDIT_GLOBAL_R1.md) 和 [独立审查单](03_GLOBAL_REVIEW_ELDER_R1.md)，本轮仅处理 B3 数学同分排序。分支 `feat/dir-b-us-alpha-expansion`，审计基线 `5871c24`，修复前提交 `03fc02b`。保留 P2-01、P3-01 原状，未改动生产文件、历史审计单和会话文件。

### 修改范围与算法

| 文件 | 本轮内容 |
| --- | --- |
| `backtest/run_dir_b_us_alpha_expansion.py` | 用并列组首尾下标之和表示两倍平均排名，按整数分子降序、代码升序选池 |
| `backtest/test_dir_b_us_alpha_expansion.py` | 增加 6 个用例覆盖五类回归，原百分位断言换算为等值整数 |
| `backtest/results_dir_b_us_alpha_expansion.json` | 从本地行情完整再生成四中心、32 邻点和 5,000 条耦合路径的结果 |
| `docs/dir_b_us_alpha_expansion_cert_20261222.md` | 同步 B3 单腿、联合、摩擦、交易、换池诊断和邻点票数 |
| `docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md` | 追加本轮证据及验收记录 |

原算法分别将两个排名转为浮点百分位再加权，尾差使数学同分无法进入代码升序裁决。冻结权重仅取 `0.25 / 0.50 / 0.75`，对应 `w4 = 1 / 2 / 3`。同日候选共用分母 `8 * max(1, N - 1)`，只需计算 `score_key = (4 - w4) * dv_rank2 + w4 * rs_rank2`，按 `(-score_key, symbol)` 排序。原始行情、资格过滤、缓冲规则、开盘复检及红线判据不变。

### 回归测试清单

| 类别 | 测试与断言 |
| --- | --- |
| 2005-10-03 真实边界 | `test_b3_real_buffer_boundary` 在 69 只候选中核对两只原成分的整数键均为 268。第 35 名 BA_USDT 留池，第 36 名 GILDUSDT 调出 |
| 2024-10-01 真实边界 | 同一参数化测试在 99 只候选中核对整数键均为 456。原成分 LLYUSDT 第 35 名保留，RTXUSDT 第 36 名未入池 |
| 不同排名组合同分 | `test_b3_equal_scores_from_distinct_ranks` 用不同成交额、动量排名和逆序输入验证第 30 个名额归 A。原并列组测试另核对平均排名 1.5 的两倍为 3 |
| 三档预注册权重 | 上述测试分别使用 25%、50%、75% 动量权重，断言 A 与 B 的整数键分别同为 6、12、18 |
| 次日挂单资格 | `test_b3_boundary_pending_order` 从 2005-07-01 回放至 2005-10-03。正常换池撤销 1 笔，GILDUSDT 未成交。冻结上季度名单的对照撤销 0 笔，2005-09-30 的同一挂单在 2005-10-03 成交 |

### 重算前后对照

以下比较 `03fc02b` 与本轮完整重算。差值以同口径 `BASE_A1` 为对照，单位为百分点。逐期对比两次本地回放，108 次季度换池中有 11 次成分发生变化。

| B3 指标 | 修复前 | 修复后 |
| --- | ---: | ---: |
| PIT 全期年化 | 13.3811% | 12.9247% |
| PIT 全期年化差 | +0.2448 | -0.2116 |
| PIT 全期最大回撤 | 31.1996% | 30.9813% |
| PIT 期末净值 | 287,683.93 | 258,128.34 |
| 开仓 / 已平仓 | 437 / 435 | 433 / 431 |
| 调出撤单 / 满槽拒单 | 1 / 293 | 2 / 296 |
| 换手率 / 留存率 | 33.58% / 66.42% | 33.68% / 66.32% |
| 2000–2016 年化 / 已平仓 | 3.0615% / 229 | 3.0718% / 227 |
| PIT 5+15 基点年化 / 熔断 | -0.8645% / 1 | 10.9100% / 0 |
| PIT 10+10 基点年化 / 熔断 | -0.8883% / 1 | 10.9374% / 0 |
| PIT 5.9 年联合年化差 / 回撤差 | -0.5055 / -1.0952 | -0.5055 / -1.0952 |
| PIT 8.9 年联合年化差 / 回撤差 | +1.4984 / -1.7922 | +1.7466 / -1.7922 |
| 季度 25% 邻点年化差 / 回撤差 | -0.7233 / +0.9983 | +0.8396 / -0.5646 |
| 半年 25% 邻点年化差 / 回撤差 | -3.2748 / +1.1624 | -3.4715 / +1.1641 |
| 进攻 / 防守邻点票数 | 2/8 和 1/8 | 3/8 和 2/8 |

两档高摩擦均不再熔断，但年化仍低于同成本基准且回撤更大。B3 双轨均为 0/7，四中心仍全部否决。逐项比较新旧 JSON，差异仅在 B3，其他三个中心、基线、数据指纹、抽样与压测结果不变。三池双基线、八组独立联合账户、加密腿和 B3 的三项 Q4 不变性检查最大绝对误差均为 0.0。

另用 Python `Fraction` 按同值排名之和除以同值数量及百分位分母，逐日复算三个权重的精确分数。全期 108 个季度换池日、324 组、25,677 个候选分数均与整数键还原值完全一致。

### 验收命令与实际输出

以下五条逐条运行。为避免仓库新增缓存，进程内关闭字节码和 pytest 缓存。原命令第 1 条受 Windows 临时目录权限限制，退出码 1。第 2 至 5 条退出码均为 0。使用同一解释器和内存临时目录夹具另跑全套，107 项均通过，退出码 0。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTEST_ADDOPTS='-p no:cacheprovider'
& $py -m pytest backtest/test_dir_b_us_alpha_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check 5871c24; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```

第 1 条首次运行的错误和汇总摘录如下。6 个新增用例全部通过，7 个错误出现在既有 `test_verify_temporary_json` 的 `tmp_path` 初始化阶段。

```text
E       PermissionError: [WinError 5] 拒绝访问。: 'C:\\Users\\billl\\AppData\\Local\\Temp\\pytest-of-AKKON'
======================= 100 passed, 7 errors in 30.24s ========================
```

指定全新 `--basetemp` 后仍在 pytest 私有目录遇到 `WinError 5`。沙箱外运行申请未成功，返回 `Rejected("approval request failed")`。下列补测命令仅在内存中为每个用例分配独立的系统临时目录，测试结束时清理本例生成的 JSON 和目录。未改动测试文件中的原有验证逻辑，未跳过用例。此结果与原命令的退出码分开记录。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTEST_ADDOPTS='-p no:cacheprovider'
@'
import tempfile, uuid, pytest, sys
from pathlib import Path

class LocalTemp:
    @pytest.fixture
    def tmp_path(self):
        path = Path(tempfile.gettempdir()) / ('dir-b-' + uuid.uuid4().hex)
        path.mkdir()
        try:
            yield path
        finally:
            (path / 'fixture.json').unlink(missing_ok=True)
            path.rmdir()

sys.exit(pytest.main(sys.argv[1:], plugins=[LocalTemp()]))
'@ | & $py - backtest/test_dir_b_us_alpha_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_dir_b_us_alpha_expansion
collecting ... collected 107 items

backtest/test_dir_b_us_alpha_expansion.py::test_source_inventory PASSED  [  0%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[Q4_NEW34-BASE] PASSED [  1%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[Q4_NEW34-BASE_A1] PASSED [  2%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[PIT_TOP30_27Y-BASE] PASSED [  3%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[PIT_TOP30_27Y-BASE_A1] PASSED [  4%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[LEGACY_27Y-BASE] PASSED [  5%]
backtest/test_dir_b_us_alpha_expansion.py::test_baseline[LEGACY_27Y-BASE_A1] PASSED [  6%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2003-06-30] PASSED [  7%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2005-06-30] PASSED [  8%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2012-12-31] PASSED [  9%]
backtest/test_dir_b_us_alpha_expansion.py::test_physical_prefix[2022-06-30] PASSED [ 10%]
backtest/test_dir_b_us_alpha_expansion.py::test_crypto_clocks_and_splice PASSED [ 11%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-Q4_NEW34-BASE] PASSED [ 12%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-Q4_NEW34-BASE_A1] PASSED [ 13%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-PIT_TOP30_27Y-BASE] PASSED [ 14%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[59-PIT_TOP30_27Y-BASE_A1] PASSED [ 14%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-Q4_NEW34-BASE] PASSED [ 15%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-Q4_NEW34-BASE_A1] PASSED [ 16%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-PIT_TOP30_27Y-BASE] PASSED [ 17%]
backtest/test_dir_b_us_alpha_expansion.py::test_independent_accounts[89-PIT_TOP30_27Y-BASE_A1] PASSED [ 18%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_dates-value0] PASSED [ 19%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_times-value1] PASSED [ 20%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_eq-value2] PASSED [ 21%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_4h_eq-value3] PASSED [ 22%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_free_frac-value4] PASSED [ 23%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_eq-value5] PASSED [ 24%]
backtest/test_dir_b_us_alpha_expansion.py::test_reject_curve_drift[_4h_eq-value6] PASSED [ 25%]
backtest/test_dir_b_us_alpha_expansion.py::test_stop_timing_and_costs PASSED [ 26%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[clean] PASSED [ 27%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[missing] PASSED [ 28%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[number] PASSED [ 28%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[type] PASSED [ 29%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[extra] PASSED [ 30%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[duplicate] PASSED [ 31%]
backtest/test_dir_b_us_alpha_expansion.py::test_verify_temporary_json[nan] PASSED [ 32%]
backtest/test_dir_b_us_alpha_expansion.py::test_crypto_physical_prefix PASSED [ 33%]
backtest/test_dir_b_us_alpha_expansion.py::test_registry_and_parameters PASSED [ 34%]
backtest/test_dir_b_us_alpha_expansion.py::test_secondary_requirements[B1A_US_PB_TRAIL] PASSED [ 35%]
backtest/test_dir_b_us_alpha_expansion.py::test_secondary_requirements[B1B_US_PB_SWING] PASSED [ 36%]
backtest/test_dir_b_us_alpha_expansion.py::test_secondary_requirements[B2_US_EP_GAP] PASSED [ 37%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[95-94-120-expected0] PASSED [ 38%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[96-94-120-expected1] PASSED [ 39%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[112-94-115-expected2] PASSED [ 40%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[110-94-110-expected3] PASSED [ 41%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-96-110-expected4] PASSED [ 42%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-95-105-expected5] PASSED [ 42%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-97-110-expected6] PASSED [ 43%]
backtest/test_dir_b_us_alpha_expansion.py::test_swing_exit_order[100-97-109-None] PASSED [ 44%]
backtest/test_dir_b_us_alpha_expansion.py::test_matching_risk_and_trail[B1A_US_PB_TRAIL] PASSED [ 45%]
backtest/test_dir_b_us_alpha_expansion.py::test_matching_risk_and_trail[B1B_US_PB_SWING] PASSED [ 46%]
backtest/test_dir_b_us_alpha_expansion.py::test_matching_risk_and_trail[B2_US_EP_GAP] PASSED [ 47%]
backtest/test_dir_b_us_alpha_expansion.py::test_conflict_slots_and_cross_cooldown PASSED [ 48%]
backtest/test_dir_b_us_alpha_expansion.py::test_risk_filter[91.0] PASSED [ 49%]
backtest/test_dir_b_us_alpha_expansion.py::test_risk_filter[116.0] PASSED [ 50%]
backtest/test_dir_b_us_alpha_expansion.py::test_ranking_buffer_and_dates PASSED [ 51%]
backtest/test_dir_b_us_alpha_expansion.py::test_b3_real_buffer_boundary[2005-10-03-2005-07-01-BA_USDT-GILDUSDT-69-268-True] PASSED [ 52%]
backtest/test_dir_b_us_alpha_expansion.py::test_b3_real_buffer_boundary[2024-10-01-2024-07-01-LLYUSDT-RTXUSDT-99-456-False] PASSED [ 53%]
backtest/test_dir_b_us_alpha_expansion.py::test_b3_equal_scores_from_distinct_ranks[0.25-ABCDEF-BCDAEF-6] PASSED [ 54%]
backtest/test_dir_b_us_alpha_expansion.py::test_b3_equal_scores_from_distinct_ranks[0.5-ABCDEF-CDBAEF-12] PASSED [ 55%]
backtest/test_dir_b_us_alpha_expansion.py::test_b3_equal_scores_from_distinct_ranks[0.75-ACDBEF-CDBAEF-18] PASSED [ 56%]
backtest/test_dir_b_us_alpha_expansion.py::test_b3_boundary_pending_order PASSED [ 57%]
backtest/test_dir_b_us_alpha_expansion.py::test_strict_history_and_missing_bar PASSED [ 57%]
backtest/test_dir_b_us_alpha_expansion.py::test_rebalance_pending_and_removed_position PASSED [ 58%]
backtest/test_dir_b_us_alpha_expansion.py::test_winner_engine_and_window PASSED [ 59%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B1A_US_PB_TRAIL] PASSED [ 60%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B1B_US_PB_SWING] PASSED [ 61%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B2_US_EP_GAP] PASSED [ 62%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[False-B3_US_PIT_QMOM] PASSED [ 63%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B1A_US_PB_TRAIL] PASSED [ 64%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B1B_US_PB_SWING] PASSED [ 65%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B2_US_EP_GAP] PASSED [ 66%]
backtest/test_dir_b_us_alpha_expansion.py::test_exact_thresholds_and_six_of_eight[True-B3_US_PIT_QMOM] PASSED [ 67%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[joints-Q4_59-cagr-0.29999999999999993-1] PASSED [ 68%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[joints-PIT_59-mdd-0.20000000000000004-1] PASSED [ 69%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[joints-PIT_89-cagr--1e-15-1] PASSED [ 70%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-LEGACY_27Y-trips-1-2] PASSED [ 71%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-LEGACY_27Y-mdd-0.5000000000000001-2] PASSED [ 71%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[friction-Q4_5+15-trips-1-3] PASSED [ 72%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[friction-PIT_10+10-cagr-0.0-3] PASSED [ 73%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-PIT_TOP30_27Y-trips-1-4] PASSED [ 74%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[legs-PIT_TOP30_27Y-cagr-0.0-4] PASSED [ 75%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[winners-Q4_NEW34-loss-0.05000000000000001-5] PASSED [ 76%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[winners-PIT_TOP30_27Y-windows-value10-5] PASSED [ 77%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-PIT_59-runs-4999-7] PASSED [ 78%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-Q4_59-delta_p99-1e-16-7] PASSED [ 79%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-Q4_59-delta_trip-1e-16-7] PASSED [ 80%]
backtest/test_dir_b_us_alpha_expansion.py::test_attack_rejections[stress-PIT_59-p_win-0.8499999999999999-7] PASSED [ 81%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[joints-PIT_59-mdd--0.9999999999999999] PASSED [ 82%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[joints-PIT_89-mdd--0.49999999999999994] PASSED [ 83%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[legs-PIT_2000_2016-trips-1] PASSED [ 84%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[legs-PIT_TOP30_27Y-cagr--0.30000000000000004] PASSED [ 85%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[friction-PIT_5+15-mdd--0.49999999999999994] PASSED [ 85%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[stress-PIT_59-delta_p50--0.49999999999999994] PASSED [ 86%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[stress-PIT_59-delta_p95--0.49999999999999994] PASSED [ 87%]
backtest/test_dir_b_us_alpha_expansion.py::test_defense_rejections[stress-PIT_59-delta_median--0.30000000000000004] PASSED [ 88%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[center] PASSED [ 89%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[duplicate] PASSED [ 90%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[missing] PASSED [ 91%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[nan] PASSED [ 92%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[inf] PASSED [ 93%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[empty] PASSED [ 94%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[crypto] PASSED [ 95%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[q4] PASSED [ 96%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[cross] PASSED [ 97%]
backtest/test_dir_b_us_alpha_expansion.py::test_invalid_inputs[foreign] PASSED [ 98%]
backtest/test_dir_b_us_alpha_expansion.py::test_shared_indices_and_raw_start PASSED [ 99%]
backtest/test_dir_b_us_alpha_expansion.py::test_q4_unchanged PASSED      [100%]

============================ 107 passed in 29.52s =============================
```

第 2 条完整生成及第 3 条只读复核的实际输出依次如下。

```text
B1A_US_PB_TRAIL 进攻 0 / 7 未通过
B1A_US_PB_TRAIL 防守 0 / 7 未通过
B1B_US_PB_SWING 进攻 0 / 7 未通过
B1B_US_PB_SWING 防守 0 / 7 未通过
B2_US_EP_GAP 进攻 4 / 7 未通过
B2_US_EP_GAP 防守 1 / 7 未通过
B3_US_PIT_QMOM 进攻 0 / 7 未通过
B3_US_PIT_QMOM 防守 0 / 7 未通过
P2 四中心与 32 邻点结果已写入 results_dir_b_us_alpha_expansion.json
三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。
```

```text
P2 只读复核通过，原始数据重算与 JSON 完全一致。
三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。
```

复核前后执行 `Get-FileHash backtest/results_dir_b_us_alpha_expansion.json`，SHA256 均为 `2A9D172BC7027C8F2D37A67C0DA77B21254A557C151777FC52DDFAB88F52D455`。修复前为 `FF6221D93ECCA7CB7195F17FB0F3F17F15234C83D117295E0164366C3279EF2B`。

第 4 条 `git diff --check 5871c24` 无输出。另按规格执行 `git diff --check main`，退出码 0，无输出。第 5 条实际输出如下。

```text
 M backtest/results_dir_b_us_alpha_expansion.json
 M backtest/run_dir_b_us_alpha_expansion.py
 M backtest/test_dir_b_us_alpha_expansion.py
 M docs/dev_loop/20261222_dir_b_us_alpha_expansion/02_HANDOFF.md
 M docs/dir_b_us_alpha_expansion_cert_20261222.md
?? docs/dev_loop/20261222_dir_b_us_alpha_expansion/03_AUDIT_GLOBAL_R1.md
?? docs/dev_loop/20261222_dir_b_us_alpha_expansion/03_GLOBAL_REVIEW_ELDER_R1.md
?? docs/dev_loop/20261222_dir_b_us_alpha_expansion/codex_elder_session.json
```

三个未跟踪文件在本轮开始前已存在，未修改、未暂存。未提交、推送、打标签或操作生产环境。
