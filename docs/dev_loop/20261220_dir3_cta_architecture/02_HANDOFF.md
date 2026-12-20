# 方向 3 CTA 架构第二阶段交接单

2026-12-21 · 任务 `20261220_dir3_cta_architecture` · [放行审计](03_AUDIT_P1_R1.md) · [中文终审报告](../../dir3_cta_phase1_research_cert_20261220.md) · [原始结果](../../../backtest/results_dir3_cta_cert.json)

**执行结果**　十个中心全部为 `No-Go`，无进攻型或防守型晋级项。主程序完成 24 组回放及 49 点高原，计算用时 89.78 秒。复跑 53 项测试全部通过。未改动生产或参考实现，未推送、操作 VPS 或执行实盘脚本。

## 本轮文件

| 文件 | 改动 |
| :--- | :--- |
| `backtest/run_dir3_cta_cert.py` | 添加严格对照、诊断计数、全量矩阵、共享抽样、门禁汇总、耗时与结果写入 |
| `backtest/results_dir3_cta_cert.json` | 主程序生成未舍入结果，含四组对照、十中心、十组交互、各邻点和分项判定 |
| `docs/dir3_cta_phase1_research_cert_20261220.md` | 终审结论、20 张中文表格、局限与方向 4 衔接 |
| `docs/dev_loop/20261220_dir3_cta_architecture/02_HANDOFF.md` | 增补本轮交接并保留第一阶段实测记录 |

## 审计回复与复核

- `P2-BRIDGE` 已落实。关闭分档和削峰的 `STRICT_BASE` 与 `BASE` 在新池、动态池、加密主段、样本外的净值最大绝对差依次为 1902.76、5443.58、987.50、7.06 美元，交易数及金额复现审计记录。3A/3B 对比严格时序，3C/3D 对比兼容时序。增加 `STRICT_A1` 隔离同一时序下的 A1 边际贡献。交互和邻点没有晋级资格。
- 结果落盘后用独立的 JavaScript 校验逻辑复算 24 × 21 组年化、回撤及熔断增量，核对 10 × 2 × 7 个门禁位置（含不适用）、49 个参数点及 39 个邻点分母，均一致。核对所有压力输入的起点、降档、锁存、样本数和两组差额。3C/3D 及其 A1 交互在加密主段、样本外、拼接与两种摩擦下相对基线最大误差均为 0.0。报告 20 张表格列数及 6 个链接核对通过。
- 代表性结论为 `3B-2` 两池短期联合年化提高 1.19、0.65 个百分点，但动态池回撤增 0.26 个百分点，加密样本外年化降 5.99 个百分点，路径胜率为 68.28% 与 90.98%。按固定赢家窗仅第 4 条进攻红线通过。未从参数邻点挑选替代方案。

## 口径与保留假设

1. 第 1 条及邻点用 2021 年独立起跑且正常降档和锁存的双池联合回放。8.9 年从 2018 年独立起跑，另存从 2017 年开始美股腿的两期限参考，键名后缀为 `_from2017`。第 7 条另用 `independent_59(..., raw=True)`。所有组合共享一个 `block_indices` 矩阵，固定日历，基准路径只模拟一次。胜率只计严格胜出。
2. 第 5 条对四美股池和加密两段按各自原生 `BASE` 固定完整窗口，任一损伤超过 5% 否决。`winners_matched` 另列同一时序对照，供拆解时序影响。第 6 条进攻邻点要求两池年化正增且回撤不增，防守邻点要求回撤降至少 1 个百分点且年化损失至多 0.30 个百分点。第 7 条防守沿用第一阶段保守口径。
3. 分档率含未平仓生命周期。削峰下限次数按实际成交后达到原数量四分之一计，换手按每次减仓成交额相对该生命周期首笔净值累加。切换按相邻目标档位变化计。3D 回退按配对数统计，相关性缩放均值按信号统计。数据资格限于动态排名因果一致，退市与固定归档偏差仍在。
4. 计算耗时截至序列化前，未包含另行执行的测试。测试和矩阵后段有部分并行，计时仅代表本机本次运行。未改变项目虚拟环境。

## 实测命令与输出

本会话实际尝试指定测试命令，虚拟环境启动器找不到基础 Python，退出码 103。与架构师会话的解释器可用性有差异。

```text
bot\.venv\Scripts\python.exe -m pytest backtest/test_dir3_cta_cert.py -v
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
```

按本轮授权使用备用 Python 3.12.14，加载项目 NumPy 2.5.5 和 pytest 9.2.0。以下为项目根目录下的等效 PowerShell 命令。环境变量只传入子进程。两条命令退出码均为 0。

```powershell
$env:PYTHONPATH = (Resolve-Path 'bot\.venv\Lib\site-packages').Path
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_ADDOPTS = '-p no:cacheprovider'
$env:PYTHONUTF8 = '1'
$python = 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe'
& $python backtest/run_dir3_cta_cert.py
& $python -m pytest backtest/test_dir3_cta_cert.py -v
```

### 矩阵运行日志

```text
BASE  用时 2.82 秒，累计 7.66 秒
STRICT_BASE  用时 2.79 秒，累计 10.45 秒
A1_ONLY  用时 2.87 秒，累计 13.32 秒
STRICT_A1  用时 2.81 秒，累计 16.13 秒
3A1_2T  用时 3.83 秒，累计 19.96 秒
3A1_3T  用时 4.06 秒，累计 24.01 秒
3A2_2T  用时 5.34 秒，累计 29.35 秒
3A2_3T  用时 5.96 秒，累计 35.31 秒
3B-1  用时 4.32 秒，累计 39.63 秒
3B-2  用时 3.40 秒，累计 43.03 秒
3C-1  用时 3.15 秒，累计 46.19 秒
3C-2  用时 2.12 秒，累计 48.31 秒
3D-1  用时 5.45 秒，累计 53.76 秒
3D-2  用时 5.33 秒，累计 59.09 秒
A1+3A1_2T  用时 3.24 秒，累计 62.32 秒
A1+3A1_3T  用时 3.39 秒，累计 65.72 秒
A1+3A2_2T  用时 2.90 秒，累计 68.62 秒
A1+3A2_3T  用时 3.00 秒，累计 71.62 秒
A1+3B-1  用时 2.86 秒，累计 74.48 秒
A1+3B-2  用时 2.97 秒，累计 77.46 秒
A1+3C-1  用时 2.56 秒，累计 80.02 秒
A1+3C-2  用时 2.19 秒，累计 82.20 秒
A1+3D-1  用时 3.86 秒，累计 86.06 秒
A1+3D-2  用时 3.72 秒，累计 89.78 秒
分模块耗时（秒） {'load': 4.836693499935791, 'controls': 4.855886700039264, 'friction': 21.4551903999527, 'stress': 16.661396999901626, 'statistics': 1.3732561999931931, '3A': 5.444367399963085, 'grid': 12.853527600003872, '3B': 2.432890199997928, '3C': 2.0254803000134416, '3D': 3.5723345000878908, 'interactions': 13.958560200117063, 'total': 89.78176390001317}
```

### 测试运行日志

```text
============================= test session starts =============================
platform win32 -- Python 3.12.14, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe
rootdir: C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace
collecting ... collected 53 items

backtest/test_dir3_cta_cert.py::test_us_compat[BASE-Q4_NEW34] PASSED     [  1%]
backtest/test_dir3_cta_cert.py::test_us_compat[BASE-CRASHED_50] PASSED   [  3%]
backtest/test_dir3_cta_cert.py::test_us_compat[BASE-LEGACY_27Y] PASSED   [  5%]
backtest/test_dir3_cta_cert.py::test_us_compat[BASE-PIT_TOP30_27Y] PASSED [  7%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-Q4_NEW34] PASSED [  9%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-CRASHED_50] PASSED [ 11%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-LEGACY_27Y] PASSED [ 13%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-PIT_TOP30_27Y] PASSED [ 15%]
backtest/test_dir3_cta_cert.py::test_crypto_compat[True] PASSED          [ 16%]
backtest/test_dir3_cta_cert.py::test_crypto_compat[False] PASSED         [ 18%]
backtest/test_dir3_cta_cert.py::test_us_physical_cuts[2012-12-31] PASSED [ 20%]
backtest/test_dir3_cta_cert.py::test_us_physical_cuts[2022-06-30] PASSED [ 22%]
backtest/test_dir3_cta_cert.py::test_crypto_physical_cuts[2023-06-30] PASSED [ 24%]
backtest/test_dir3_cta_cert.py::test_crypto_physical_cuts[2024-12-31] PASSED [ 26%]
backtest/test_dir3_cta_cert.py::test_independent_pit59 PASSED            [ 28%]
backtest/test_dir3_cta_cert.py::test_T01_risk_never_refunds[1] PASSED    [ 30%]
backtest/test_dir3_cta_cert.py::test_T01_risk_never_refunds[-1] PASSED   [ 32%]
backtest/test_dir3_cta_cert.py::test_T02_reject_retry_gap_cancels_add PASSED [ 33%]
backtest/test_dir3_cta_cert.py::test_T03_one_external_fill_and_caps[m0] PASSED [ 35%]
backtest/test_dir3_cta_cert.py::test_T03_one_external_fill_and_caps[m1] PASSED [ 37%]
backtest/test_dir3_cta_cert.py::test_T04_merge_or_independent_and_a1[-1] PASSED [ 39%]
backtest/test_dir3_cta_cert.py::test_T04_merge_or_independent_and_a1[1] PASSED [ 41%]
backtest/test_dir3_cta_cert.py::test_T05_deadzone_floor_minimum_and_profit PASSED [ 43%]
backtest/test_dir3_cta_cert.py::test_T06_updated_stop_and_raw_atr PASSED [ 45%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[True-1] PASSED [ 47%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[True--1] PASSED [ 49%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[False-1] PASSED [ 50%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[False--1] PASSED [ 52%]
backtest/test_dir3_cta_cert.py::test_T08_multicut_financing_identity PASSED [ 54%]
backtest/test_dir3_cta_cert.py::test_T09_no_future_open_missing_bar_and_ordering[-1] PASSED [ 56%]
backtest/test_dir3_cta_cert.py::test_T09_no_future_open_missing_bar_and_ordering[1] PASSED [ 58%]
backtest/test_dir3_cta_cert.py::test_T10_v6_priority_and_isolation PASSED [ 60%]
backtest/test_dir3_cta_cert.py::test_T11_hysteresis_and_boundary PASSED  [ 62%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[80-90-28-expected0] PASSED [ 64%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[80-90-None-expected1] PASSED [ 66%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[80-90-27-expected2] PASSED [ 67%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[95-90-27-expected3] PASSED [ 69%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[110-105-28-expected4] PASSED [ 71%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[110-105-27-expected5] PASSED [ 73%]
backtest/test_dir3_cta_cert.py::test_T13_adjacent_returns_and_neutral PASSED [ 75%]
backtest/test_dir3_cta_cert.py::test_T14_no_self_no_qqq_no_duplicate PASSED [ 77%]
backtest/test_dir3_cta_cert.py::test_T15_winner_window_marked_loss_and_miss PASSED [ 79%]
backtest/test_dir3_cta_cert.py::test_T16_unrounded_gates_center_only PASSED [ 81%]
backtest/test_dir3_cta_cert.py::test_T17_scalar_vs_vector_all_paths PASSED [ 83%]
backtest/test_dir3_cta_cert.py::test_T04_live_add_does_not_reset_entry_or_use_slot[m0] PASSED [ 84%]
backtest/test_dir3_cta_cert.py::test_T04_live_add_does_not_reset_entry_or_use_slot[m1] PASSED [ 86%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[True-1] PASSED [ 88%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[True--1] PASSED [ 90%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[False-1] PASSED [ 92%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[False--1] PASSED [ 94%]
backtest/test_dir3_cta_cert.py::test_T11_signal_day_and_next_open PASSED [ 96%]
backtest/test_dir3_cta_cert.py::test_T14_pit_median_strictly_before_signal PASSED [ 98%]
backtest/test_dir3_cta_cert.py::test_T11_neutral_macro_preserves_execution_order PASSED [100%]

============================= 53 passed in 41.79s =============================
```

---

# 方向 3 CTA 架构第一阶段交接单

2026-12-21 · 任务 `20261220_dir3_cta_architecture`

## 交付范围

- `backtest/run_dir3_cta_cert.py` 提供十个中心、49 个预注册参数点、双市场回放、持仓与成交账本、联合及拼接曲线、四个危机窗口、赢家归因、未舍入门禁和向量化抽样。保留 `main()` 空入口。
- `backtest/test_dir3_cta_cert.py` 提供真实归档回归、合成事件、门禁、独立标量对照。
- 本文件记录测试、计时和桥接。只读取冻结规格与两份指定实现及其行情数据。未修改生产、参考实现、备份或密钥配置，未推送、接触 VPS 或执行下单脚本。未执行第二阶段全矩阵，也未生成结果文件或认证报告。

## 调用与口径

- `us_run` 使用 `ref.make_us_pools`，`crypto_run` 接收 `ref.load_crypto_bundle()`。模型用 `BASE`、`A1_US_150`、`CENTERS[code]` 或 `grid(code)`，交互用 `replace(m, a1=True)`。配置工厂只面向冻结配置和规定的费率、滑点、降档、锁存变体。A1 只封顶美股追踪 ATR。合并追踪以首档为锚，独立追踪各取自身入场 ATR。统一追踪仍分笔保存资金费起点，外部订单按同根合并。
- `_journal.orders/exits/lives/changes` 依次记录外部开仓单、分段退出、完整生命周期及逐根损益增量。计划风险以所有历史初始风险之和计，穿透损失取实际净亏损超出已投计划风险的正值。加密按入场名义记账，每份被减数量从原成交至本次退出结算一次，余量延至退出。原生熔断保留底座锁存语义。
- `independent_59(data, bundle, raw=True)` 分别从 2021 年起初始化美股两池与加密，关闭原始降档和熔断，历史只用于预热。设 `raw=False` 得到常规独立回放。用 `joint`、`splice` 和 `crisis_windows` 生成统计输入。PIT 按年取严格早于排名日的 126 日成交额上中位数，缺失估值回退入场价。归档母池和退市清盘价流有限，仅保证排名因果性。
- `winner_check` 按 A1 参考的入场净值归一收益排序，按各自生命周期首笔净值归一，另可设 `normalized=False` 查美元口径。窗口含两端，匹配同标的、方向、引擎的已实现加未实现变化，错失计零。以底座的费用确认时点为准。空基准或无正分母不通过。
- `difference` 从原始净值重算增量。向 `redlines` 传入百分点增量、受影响池的赢家损伤率列表、两组压力结果和按邻点模型索引的同向改善布尔值。未受影响的加密腿需传入跨段最大绝对误差。仅中心具备资格。防守标签单列，摩擦下的显著改善及防守型 PIT 同向按回撤至少下降 1 个百分点且年化损失不超 0.30 个百分点处理，进攻型 PIT_59 同向取年化正增量。防守标签也保守检查第七条。相关性等于阈值时进入较低仓位档。
- `block_indices` 用 NumPy 默认随机生成器与种子 20261213，含最后合法起点。相同日历下可对所有模型复用一个矩阵。`coupled` 同步抽取两腿与基准、候选，初始总额 10000 美元。路径内按划转前独立净值判断降档及永久锁存，锁存腿后续收益为零，账户余额仍参与 H5B。胜率按期末总额严格大于基准计，平局单列，P99 取排序后下标 `int(0.99*N)`。概率和损伤均以小数传入。

## 兼容与时序桥接

四个美股池的 `BASE` 和 `A1_US_150` 分别对照 `run_clean_us` 与 `run_us_a1_h1(a1_cap_mult=1.5)`。加密主段与样本外段对照 `run_clean_crypto`，兼容层仍以次根到达才读取开盘价。兼容层按原顺序先处理入场再判旧仓，开盘跳空沿用原根收盘资金费截止。新增 3A/3B 先处理旧仓跳空、撤无效指令，再处理削峰及入场，加密跳空按开盘时间结算，排序同分按代码。V6 保留原生信号、优先级、止盈和止损，不分层、不削峰，仍共享账户及严格时序。3C/3D 保留原成交顺序，另测关闭模块影响后与基线逐日相等。

为分离时序影响，诊断时临时将 `3B-1` 的触发阈值置为正无穷，确认四组削峰成交均为零。下表比较严格时序与兼容回放，不计入候选或高原。顺序会影响可用资金、槽位、手续费及后续路径，第二阶段应将这部分差异单列。

| 回放 | 兼容完整交易数 | 严格完整交易数 | 首个不同日期 | 日净值最大绝对差（美元） |
|---|---:|---:|---|---:|
| Q4_NEW34 | 239 | 238 | 2017-07-05 | 1902.76 |
| PIT_TOP30_27Y | 352 | 353 | 2000-08-16 | 5443.58 |
| CORE6 | 862 | 863 | 2023-08-18 | 987.50 |
| OOS6 | 403 | 403 | 2018-09-21 | 7.06 |

## 测试编号与计时

冻结规格第 5 节只列编号范围，按用户限定未另读设计审核文件。以下为本轮按冻结条款自编的映射，不保证对应原审核编号。

| 编号 | 对抗场景 |
|---|---|
| T01–T04 | 冻结风险不返还、拒单重试与跳空撤单、同根单次成交、独立和合并追踪、补档不重置免止损或占槽 |
| T05–T08 | 盈利、死区与底仓、原始波动率与移损、跳空及盘中先后、多次削峰费用与资金费恒等式 |
| T09–T10 | 后一根不可访问、缺根取消、同分排序、入场根止损、V6 优先与隔离 |
| T11–T14 | 双向滞回和开盘滞后、显式五档、相邻有效配对、排除自身和 QQQ、行业下限、PIT 历史边界 |
| T15–T17 | 固定赢家窗口、空分母及未舍入红线、高原计数、共享抽样与独立标量逐路径对照 |

本机一次 `time.perf_counter()` 实测，载入完整美股与加密数据 4.8564 秒。缓存行情后调用 `independent_59`，BASE 用时 0.2638 秒，3A2_3T 用时 0.4208 秒。两者 PIT_59 联合曲线调用一次 `coupled`，含索引生成和两组 5000 × 1825 路径，用时 0.4940 秒。按同机串行、每次重算基准粗估，十中心两池共 20 次耦合比较约 9.88 秒，仅含抽样计算，不含全池回放、交互、高原、摩擦与报告。

## 实测命令和原始输出

在工作区根目录直接执行指定命令。当前会话访问不到虚拟环境指向的基础解释器，启动器退出码 103，未进入 pytest。未重建虚拟环境，未改动 bot 目录。

```text
bot\.venv\Scripts\python.exe -m pytest backtest/test_dir3_cta_cert.py -v
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
```

备用运行使用本机 Python 3.12.14，进程内指定项目依赖目录，使用项目的 pytest 9.2.0 和 NumPy 2.5.5，禁用字节码和 pytest 缓存。等效 PowerShell 命令如下，退出码 0。

```powershell
$env:PYTHONPATH = (Resolve-Path 'bot\.venv\Lib\site-packages').Path
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_ADDOPTS = '-p no:cacheprovider'
$env:PYTHONUTF8 = '1'
& 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe' -m pytest backtest/test_dir3_cta_cert.py -v
```

最终输出如下。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.14, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe
rootdir: C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace
collecting ... collected 53 items

backtest/test_dir3_cta_cert.py::test_us_compat[BASE-Q4_NEW34] PASSED     [  1%]
backtest/test_dir3_cta_cert.py::test_us_compat[BASE-CRASHED_50] PASSED   [  3%]
backtest/test_dir3_cta_cert.py::test_us_compat[BASE-LEGACY_27Y] PASSED   [  5%]
backtest/test_dir3_cta_cert.py::test_us_compat[BASE-PIT_TOP30_27Y] PASSED [  7%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-Q4_NEW34] PASSED [  9%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-CRASHED_50] PASSED [ 11%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-LEGACY_27Y] PASSED [ 13%]
backtest/test_dir3_cta_cert.py::test_us_compat[A1_US_150-PIT_TOP30_27Y] PASSED [ 15%]
backtest/test_dir3_cta_cert.py::test_crypto_compat[True] PASSED          [ 16%]
backtest/test_dir3_cta_cert.py::test_crypto_compat[False] PASSED         [ 18%]
backtest/test_dir3_cta_cert.py::test_us_physical_cuts[2012-12-31] PASSED [ 20%]
backtest/test_dir3_cta_cert.py::test_us_physical_cuts[2022-06-30] PASSED [ 22%]
backtest/test_dir3_cta_cert.py::test_crypto_physical_cuts[2023-06-30] PASSED [ 24%]
backtest/test_dir3_cta_cert.py::test_crypto_physical_cuts[2024-12-31] PASSED [ 26%]
backtest/test_dir3_cta_cert.py::test_independent_pit59 PASSED            [ 28%]
backtest/test_dir3_cta_cert.py::test_T01_risk_never_refunds[1] PASSED    [ 30%]
backtest/test_dir3_cta_cert.py::test_T01_risk_never_refunds[-1] PASSED   [ 32%]
backtest/test_dir3_cta_cert.py::test_T02_reject_retry_gap_cancels_add PASSED [ 33%]
backtest/test_dir3_cta_cert.py::test_T03_one_external_fill_and_caps[m0] PASSED [ 35%]
backtest/test_dir3_cta_cert.py::test_T03_one_external_fill_and_caps[m1] PASSED [ 37%]
backtest/test_dir3_cta_cert.py::test_T04_merge_or_independent_and_a1[-1] PASSED [ 39%]
backtest/test_dir3_cta_cert.py::test_T04_merge_or_independent_and_a1[1] PASSED [ 41%]
backtest/test_dir3_cta_cert.py::test_T05_deadzone_floor_minimum_and_profit PASSED [ 43%]
backtest/test_dir3_cta_cert.py::test_T06_updated_stop_and_raw_atr PASSED [ 45%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[True-1] PASSED [ 47%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[True--1] PASSED [ 49%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[False-1] PASSED [ 50%]
backtest/test_dir3_cta_cert.py::test_T07_gap_before_cut_before_intrabar[False--1] PASSED [ 52%]
backtest/test_dir3_cta_cert.py::test_T08_multicut_financing_identity PASSED [ 54%]
backtest/test_dir3_cta_cert.py::test_T09_no_future_open_missing_bar_and_ordering[-1] PASSED [ 56%]
backtest/test_dir3_cta_cert.py::test_T09_no_future_open_missing_bar_and_ordering[1] PASSED [ 58%]
backtest/test_dir3_cta_cert.py::test_T10_v6_priority_and_isolation PASSED [ 60%]
backtest/test_dir3_cta_cert.py::test_T11_hysteresis_and_boundary PASSED  [ 62%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[80-90-28-expected0] PASSED [ 64%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[80-90-None-expected1] PASSED [ 66%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[80-90-27-expected2] PASSED [ 67%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[95-90-27-expected3] PASSED [ 69%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[110-105-28-expected4] PASSED [ 71%]
backtest/test_dir3_cta_cert.py::test_T12_five_scores[110-105-27-expected5] PASSED [ 73%]
backtest/test_dir3_cta_cert.py::test_T13_adjacent_returns_and_neutral PASSED [ 75%]
backtest/test_dir3_cta_cert.py::test_T14_no_self_no_qqq_no_duplicate PASSED [ 77%]
backtest/test_dir3_cta_cert.py::test_T15_winner_window_marked_loss_and_miss PASSED [ 79%]
backtest/test_dir3_cta_cert.py::test_T16_unrounded_gates_center_only PASSED [ 81%]
backtest/test_dir3_cta_cert.py::test_T17_scalar_vs_vector_all_paths PASSED [ 83%]
backtest/test_dir3_cta_cert.py::test_T04_live_add_does_not_reset_entry_or_use_slot[m0] PASSED [ 84%]
backtest/test_dir3_cta_cert.py::test_T04_live_add_does_not_reset_entry_or_use_slot[m1] PASSED [ 86%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[True-1] PASSED [ 88%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[True--1] PASSED [ 90%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[False-1] PASSED [ 92%]
backtest/test_dir3_cta_cert.py::test_T07_end_to_end_cut_and_stop[False--1] PASSED [ 94%]
backtest/test_dir3_cta_cert.py::test_T11_signal_day_and_next_open PASSED [ 96%]
backtest/test_dir3_cta_cert.py::test_T14_pit_median_strictly_before_signal PASSED [ 98%]
backtest/test_dir3_cta_cert.py::test_T11_neutral_macro_preserves_execution_order PASSED [100%]

============================= 53 passed in 41.09s =============================
```

上述兼容回归最大绝对误差均严格等于 0.0。美股在 2012-12-31、2022-06-30，加密在 2023-06-30、2024-12-31 从 CSV 物理截断并重建指标，截断测试关闭硬锁存以覆盖晚期事件，前缀长度与日期一致，逐日及加密逐根净值最大误差为 0.0。独立起跑对照通过。T17 使用全部 5000 条 1825 天合成路径，期末金额、最大回撤、两腿锁存和划转次数与独立标量实现逐条相等，年化收益用绝对容差 1e-12 比较。早期合成数据周末标记和宏观初态曾与用例预期冲突，修正测试输入后重跑通过。
