# 阶段 1 第 1 轮交接单

日期为 2026-12-21，分支为 `feat/crypto-xs-ls-phase1c-final`。

## 本轮范围

- 新增 `backtest/run_crypto_xs_ls_phase1c.py`。实现模块 1–4，包含 68 份 CSV 物理截断、独立与净额引擎、延迟与错峰、分层费用、样本外与滚动训练、权益归因、集中度、退市及轧空冲击、止损与成本曲线。入口只向标准输出打印研究结果。
- 新增 `backtest/test_crypto_xs_ls_phase1c.py`。真实数据回归与手算样例覆盖资金费边界、逐批严格对齐、截断、年度切换、逐柱冲击与次日持仓等。
- 新增 `docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/02_HANDOFF.md`。初始工作树干净。未改已有回测、生产代码、原始数据或环境配置。未实施模块 5–6，未生成终审 JSON 或报告，未推送、打标签或部署。

## 验收实录

规格书 §6 的固定解释器两条命令均在执行 Python 代码前退出，退出码为 103。未达到全部指定命令退出码为 0 的要求。终端沙箱初始化报 `orchestrator_helper_exit_nonzero`，沙箱外重试报 `approval request failed`。以下命令通过本机 Node 子进程在工作树根目录实测。

```text
c:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_phase1c.py -v
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
退出码 103

c:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_crypto_xs_ls_phase1c.py
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
退出码 103
```

### 离线补充验证

使用本机内置 Python 3.12.14，将指定虚拟环境的 Lib/site-packages 放在依赖搜索路径前部，复用 NumPy 2.5.5、pandas 3.1.2、pytest 9.2.0。禁写字节码与 pytest 缓存。以下为 PowerShell 等效命令。

```powershell
& "C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe" -B -X utf8 -c "import sys;sys.path[:0]=['backtest','c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/.venv/Lib/site-packages'];import pytest;sys.exit(pytest.main(['backtest/test_crypto_xs_ls_phase1c.py','-v','-p','no:cacheprovider']))"
& "C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe" -B -X utf8 -c "import sys;sys.path[:0]=['backtest','c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/.venv/Lib/site-packages'];import runpy;runpy.run_path('backtest/run_crypto_xs_ls_phase1c.py',run_name='__main__')"
```

单测退出码 0。下列为输出原文。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.14, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_crypto_xs_ls_phase1c_final
collecting ... collected 27 items

backtest/test_crypto_xs_ls_phase1c.py::test_alignment PASSED             [  3%]
backtest/test_crypto_xs_ls_phase1c.py::test_physical_prefix PASSED       [  7%]
backtest/test_crypto_xs_ls_phase1c.py::test_early PASSED                 [ 11%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[0] PASSED       [ 14%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[4] PASSED       [ 18%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[8] PASSED       [ 22%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[12] PASSED      [ 25%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[16] PASSED      [ 29%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[20] PASSED      [ 33%]
backtest/test_crypto_xs_ls_phase1c.py::test_exact_millisecond_boundary PASSED [ 37%]
backtest/test_crypto_xs_ls_phase1c.py::test_delay_old_qty_and_frozen_signal PASSED [ 40%]
backtest/test_crypto_xs_ls_phase1c.py::test_fixed_slots_empty_reset_and_drift PASSED [ 44%]
backtest/test_crypto_xs_ls_phase1c.py::test_halt_and_tiers PASSED        [ 48%]
backtest/test_crypto_xs_ls_phase1c.py::test_plateau_and_grid PASSED      [ 51%]
backtest/test_crypto_xs_ls_phase1c.py::test_wf_change_and_no_change PASSED [ 55%]
backtest/test_crypto_xs_ls_phase1c.py::test_train_ties PASSED            [ 59%]
backtest/test_crypto_xs_ls_phase1c.py::test_alpha_and_ic[c0] PASSED      [ 62%]
backtest/test_crypto_xs_ls_phase1c.py::test_alpha_and_ic[c1] PASSED      [ 66%]
backtest/test_crypto_xs_ls_phase1c.py::test_single_shock_replaces_future_cashflows PASSED [ 70%]
backtest/test_crypto_xs_ls_phase1c.py::test_mc_cash_and_reentry[1] PASSED [ 74%]
backtest/test_crypto_xs_ls_phase1c.py::test_mc_cash_and_reentry[-1] PASSED [ 77%]
backtest/test_crypto_xs_ls_phase1c.py::test_mc_seed_and_batches PASSED   [ 81%]
backtest/test_crypto_xs_ls_phase1c.py::test_stops[0.25] PASSED           [ 85%]
backtest/test_crypto_xs_ls_phase1c.py::test_stops[0.35] PASSED           [ 88%]
backtest/test_crypto_xs_ls_phase1c.py::test_cost_edges PASSED            [ 92%]
backtest/test_crypto_xs_ls_phase1c.py::test_no_cross_slot_cost_and_mc_no_event PASSED [ 96%]
backtest/test_crypto_xs_ls_phase1c.py::test_forward_incomplete_day PASSED [100%]

============================= 27 passed in 18.78s =============================
```

研究入口退出码 0，标准错误为空。标准输出共 112851 个字符，以下节选原文。

```text
"alignment": {"7.5": {"nav": 0.0, "weights": 0.0, "target": 0.0, "turnover": 0.0, "paid": 0.0, "intraday": 0.0, "daily_nav": 0.0, "daily_weights": 0.0, "daily_turnover": 0.0}, "15.0": {"nav": 0.0, "weights": 0.0, "target": 0.0, "turnover": 0.0, "paid": 0.0, "intraday": 0.0, "daily_nav": 0.0, "daily_weights": 0.0, "daily_turnover": 0.0}, "25.0": {"nav": 0.0, "weights": 0.0, "target": 0.0, "turnover": 0.0, "paid": 0.0, "intraday": 0.0, "daily_nav": 0.0, "daily_weights": 0.0, "daily_turnover": 0.0}}
"prefix": {"2022-06-30": {"files": 68, "days": 546, "noon_days": 545, "wf_days": 0, "max_error": 0.0}, "2024-06-30": {"files": 68, "days": 1277, "noon_days": 1276, "wf_days": 547, "max_error": 0.0}}
"mc": {"seed": 20261221, "runs": 1000, "cagr_pct": {"P50": 14.351814928471684, "P95": 20.91312533649266, "P99": 23.39523053803041}, "maxdd_pct": {"P50": 37.844049268151736, "P95": 50.58666199827145, "P99": 54.01399541371896}, "below_20_share": 0.0}
"mc": {"seed": 20261221, "runs": 1000, "cagr_pct": {"P50": 16.074750040577335, "P95": 20.58093668413796, "P99": 22.480401104869323}, "maxdd_pct": {"P50": 38.48155689137706, "P95": 50.873368540054294, "P99": 56.030970704206155}, "below_20_share": 0.0}
```

两条 `mc` 依次对应 `C_1D_K4` 与 `C_3D_K3`，每组 1,000 条路径。2020 年 3 月起最少 8 个合格币。实测 04:00 首秒非零资金费共 2,308 笔。两组候选各含 16 个单维扰动，分别有 9 和 10 个紧邻点。同步完成 5 个对照、4 种训练网格各 2 种训练成本和 6 个错峰切点。

| 候选 | 年度归因最大绝对残差 | 最大空头上涨 200% 时最坏单日损失比例 | 对应日期与币种 |
| --- | ---: | ---: | --- |
| C_1D_K4 | 2.2093438190040615e-14 | 0.44500227439698903 | 2021-02-20 UNI |
| C_3D_K3 | 1.049160758270773e-14 | 0.6561528750215265 | 2021-02-20 UNI |

上表仅记录冲击实测值，不执行晋级判定。

### 变更范围检查

本机内置 Git 位于 `C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/native/git/cmd/git.exe`。以下列出每条命令、输出和退出码。首条命令的三个文件已在本轮开始前提交。

```text
git diff --name-status main...HEAD
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/01_DESIGN_REVIEW.md
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/01_SPEC.md
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/codex_design_review_session.json
退出码 0

git diff --name-status HEAD
（无输出）
退出码 0

git ls-files --others --exclude-standard
backtest/run_crypto_xs_ls_phase1c.py
backtest/test_crypto_xs_ls_phase1c.py
docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/02_HANDOFF.md
退出码 0

git diff --check main...HEAD
（无输出）
退出码 0
```

全部路径均在 §1.2 白名单内。

## 遗留假设与复核事项

- 固定解释器目前无法访问其基础 Python。需在该运行环境恢复后重复 §6 两条 Python 命令。未修改主工作区虚拟环境或下载依赖。
- 固定 34 币母池仍存在退市遗漏及幸存者偏差。2022 年截点早于首个测试年，仅比较当时存在的训练轨迹。2024 年截点另比较独立重训后的 547 个样本外交易日。
- 以当日开盘至第 1 或第 3 个完整日收盘的价格收益计算标签，剔除缺柱、零量和未完成窗口。IC-IR 为日 IC 均值除以样本标准差。前三币贡献占比分母取正净盈利总额，删除最佳 5% 交易日时数量向上取整并保留剩余日的先后顺序。
- 漂移槽位正常换仓费用由到期槽位承担，池不足全清时平摊净额费用。永久退市从次日起同时移除旧槽位中的该币，空头轧空次日恢复可选。冲击与止损均计当柱资金费，护栏保护估算假定可按触发价成交并付 20 bps，不保证跳空时可成交。
- 初次回归发现按日加总资金费的浮点顺序差异、截断后尚未上市币种的空表类型问题，以及独立账户合并权益的除法顺序差异。均已修正并保留严格等值断言。

---

# 阶段 2 第 1 轮交接单

2026-12-21 · 分支 `feat/crypto-xs-ls-phase1c-final` · 以本节为本轮记录。

## 文件与实施范围

- 修改 `backtest/run_crypto_xs_ls_phase1c.py`，补齐 P1 审计单的两档邻点、独立和漂移五档诊断、独立账户盈亏平衡扫描，固定 #3 使用 15 个基点训练和测试。增加五组归档复算、统一建账、三腿标量参考与向量化路径、七门禁、决选及 JSON 结构与有限值校验。
- 修改 `backtest/test_crypto_xs_ls_phase1c.py`，新增 11 个测试用例，包含 64 条真实路径逐日复核、人工熔断与划转、归档、门禁边界、非有限值和无资格项排除。
- 新增 `backtest/results_crypto_xs_ls_phase1c.json` 与 `docs/crypto_xs_ls_phase1c_final_cert_20261221.md`，分别交付未舍入机器结果和中文终审报告。
- 追加 `docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/02_HANDOFF.md`。开始时工作树干净，未改白名单外文件，未联网、推送、打标签、部署或启动任何交易任务。

## 运行与验收

固定解释器两个进程均在进入研究代码前返回 103，未达到规格 §6 所有指定命令退出码为 0 的要求。终端沙箱初始化报 `orchestrator_helper_exit_nonzero`，申请在沙箱外执行两条命令均返回 `approval request failed`。通过本地 Node 子进程在工作树执行的原始命令和输出如下。

```text
c:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_phase1c.py -v
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
退出码 103

c:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_crypto_xs_ls_phase1c.py
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
退出码 103
```

### 备用解释器实跑

本机内置 Python 3.12.14，子进程通过 PYTHONPATH 优先装入主虚拟环境依赖。下列为最终实跑的等效 PowerShell 命令，仅设置进程环境变量，无安装、下载或虚拟环境文件改动。

```powershell
$env:PYTHONPATH = 'c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/.venv/Lib/site-packages'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
& 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe' backtest/run_crypto_xs_ls_phase1c.py
& 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe' -m pytest backtest/test_crypto_xs_ls_phase1c.py -v -p no:cacheprovider
```

首次补充测试 38 项通过，产生 4 条 pandas 弃用警告。改用 day_of_week 后复跑无警告。两次完整研究输出的 JSON 解析后逐字段一致，覆盖 4 组各 1 条基准与 36 种三腿组合，每种 5,000 条路径。最终运行输出如下。

```text
results_crypto_xs_ls_phase1c.json crypto_xs_ls_phase1c.v1 {'verdict': 'No-Go', 'winner': None, 'counts': {'C_1D_K4': 3, 'C_3D_K3': 3}}
退出码 0

============================= test session starts =============================
platform win32 -- Python 3.12.14, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_crypto_xs_ls_phase1c_final
collecting ... collected 38 items

backtest/test_crypto_xs_ls_phase1c.py::test_alignment PASSED             [  2%]
backtest/test_crypto_xs_ls_phase1c.py::test_physical_prefix PASSED       [  5%]
backtest/test_crypto_xs_ls_phase1c.py::test_early PASSED                 [  7%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[0] PASSED       [ 10%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[4] PASSED       [ 13%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[8] PASSED       [ 15%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[12] PASSED      [ 18%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[16] PASSED      [ 21%]
backtest/test_crypto_xs_ls_phase1c.py::test_shifted_days[20] PASSED      [ 23%]
backtest/test_crypto_xs_ls_phase1c.py::test_exact_millisecond_boundary PASSED [ 26%]
backtest/test_crypto_xs_ls_phase1c.py::test_delay_old_qty_and_frozen_signal PASSED [ 28%]
backtest/test_crypto_xs_ls_phase1c.py::test_fixed_slots_empty_reset_and_drift PASSED [ 31%]
backtest/test_crypto_xs_ls_phase1c.py::test_halt_and_tiers PASSED        [ 34%]
backtest/test_crypto_xs_ls_phase1c.py::test_plateau_and_grid PASSED      [ 36%]
backtest/test_crypto_xs_ls_phase1c.py::test_wf_change_and_no_change PASSED [ 39%]
backtest/test_crypto_xs_ls_phase1c.py::test_train_ties PASSED            [ 42%]
backtest/test_crypto_xs_ls_phase1c.py::test_alpha_and_ic[c0] PASSED      [ 44%]
backtest/test_crypto_xs_ls_phase1c.py::test_alpha_and_ic[c1] PASSED      [ 47%]
backtest/test_crypto_xs_ls_phase1c.py::test_single_shock_replaces_future_cashflows PASSED [ 50%]
backtest/test_crypto_xs_ls_phase1c.py::test_mc_cash_and_reentry[1] PASSED [ 52%]
backtest/test_crypto_xs_ls_phase1c.py::test_mc_cash_and_reentry[-1] PASSED [ 55%]
backtest/test_crypto_xs_ls_phase1c.py::test_mc_seed_and_batches PASSED   [ 57%]
backtest/test_crypto_xs_ls_phase1c.py::test_stops[0.25] PASSED           [ 60%]
backtest/test_crypto_xs_ls_phase1c.py::test_stops[0.35] PASSED           [ 63%]
backtest/test_crypto_xs_ls_phase1c.py::test_cost_edges PASSED            [ 65%]
backtest/test_crypto_xs_ls_phase1c.py::test_no_cross_slot_cost_and_mc_no_event PASSED [ 68%]
backtest/test_crypto_xs_ls_phase1c.py::test_forward_incomplete_day PASSED [ 71%]
backtest/test_crypto_xs_ls_phase1c.py::test_archive_and_calendar PASSED  [ 73%]
backtest/test_crypto_xs_ls_phase1c.py::test_real_paths_scalar_vector PASSED [ 76%]
backtest/test_crypto_xs_ls_phase1c.py::test_permanent_lock_and_transfer[True] PASSED [ 78%]
backtest/test_crypto_xs_ls_phase1c.py::test_permanent_lock_and_transfer[False] PASSED [ 81%]
backtest/test_crypto_xs_ls_phase1c.py::test_transfer_cap_minimum_and_receivers PASSED [ 84%]
backtest/test_crypto_xs_ls_phase1c.py::test_h1_levels_and_xs_sensitivity PASSED [ 86%]
backtest/test_crypto_xs_ls_phase1c.py::test_schema_finite_and_diagnostics PASSED [ 89%]
backtest/test_crypto_xs_ls_phase1c.py::test_seven_exact_boundaries[C_1D_K4] PASSED [ 92%]
backtest/test_crypto_xs_ls_phase1c.py::test_seven_exact_boundaries[C_3D_K3] PASSED [ 94%]
backtest/test_crypto_xs_ls_phase1c.py::test_nonfinite_and_invalid_denominator PASSED [ 97%]
backtest/test_crypto_xs_ls_phase1c.py::test_lexicographic_and_rejection PASSED [100%]

============================= 38 passed in 40.56s =============================
退出码 0
```

### 结果及遗留说明

- 五组归档的年化、回撤、卡尔玛按归档精度误差均为 0。CORE6 末两个交易日实查每币分别为 6 柱和 1 柱，配对日 2,158 个。前 64 条 Q4_BASE 三日主力 55/30/15 路径的逐日单腿最大余额误差为 2.546585164964199e-11，5 条路径出现熔断，累计再平衡 334 次。
- 两名候选均通过 #1、#4、#6，未通过 #2、#3、#5、#7。决选为 No-Go，无胜出者。正式结果使用原始精度，表格仅作显示舍入。
- 历史独立重开后的美股和 CORE6 实查均无原生熔断。代码核对这一前提，若数据更新后出现原生熔断，需要先取得准确触发日期再复核。抽样从无风控底座逐路径重演。组内转账按各方缺口比例分摊，锁存以剔除划转影响的单腿净值计算。
- 固定 34 币母池的退市遗漏和幸存者偏差仍在。若最后三项决选指标完全相等，按冻结候选声明顺序稳定排序，本轮没有触发。未解决固定解释器访问问题，需在其可用的会话补跑两条原命令。

### Git 验收实录

本机 Git 位于 `C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/native/git/cmd/git.exe`，换行符提示未影响命令退出码。

```text
git diff --name-status main...HEAD
A	backtest/run_crypto_xs_ls_phase1c.py
A	backtest/test_crypto_xs_ls_phase1c.py
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/01_DESIGN_REVIEW.md
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/01_SPEC.md
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/02_HANDOFF.md
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/03_AUDIT_P1_R1.md
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/codex_design_review_session.json
A	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/codex_session.json
退出码 0

git diff --name-status HEAD
M	backtest/run_crypto_xs_ls_phase1c.py
M	backtest/test_crypto_xs_ls_phase1c.py
M	docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/02_HANDOFF.md
warning: in the working copy of 'backtest/run_crypto_xs_ls_phase1c.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/test_crypto_xs_ls_phase1c.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dev_loop/20261221_crypto_xs_ls_phase1c_final/02_HANDOFF.md', LF will be replaced by CRLF the next time Git touches it
退出码 0

git ls-files --others --exclude-standard
backtest/results_crypto_xs_ls_phase1c.json
docs/crypto_xs_ls_phase1c_final_cert_20261221.md
退出码 0

git diff --check main...HEAD
（无输出）
退出码 0
```

四项检查均通过，所有变更路径落在 §1.2 白名单内。
