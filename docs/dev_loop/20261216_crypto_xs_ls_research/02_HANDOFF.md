# 第 1 轮交接单

任务 `20261216_crypto_xs_ls_research`，分支 `feat/crypto-xs-ls-research`，基于 `53596f1`。2026-12-16 完成离线实现和本地验收。

**工程验收通过，策略裁决 No-Go。** 192 组主段结构均未满足最大回撤不超过 25% 的硬门槛，最低 25.92%。选主段基准夏普最高的 `MOM_VOLADJ_14D_K3_EQ_1D_1x` 仅作增量诊断。年化 42.76%、夏普 1.42、最大回撤 30.21%。双倍摩擦、样本外收益、相关性和组合改善均达标。两套美股池中 60/30/10 与 55/30/15 的联合卡尔玛均上升，回撤第 95 百分位均下降。未放行或启动下一期。

## 本轮新增文件

| 文件 | 内容 |
|---|---|
| `backtest/run_crypto_xs_ls_research.py` | 本地行情与费率对齐、因子和结构对照、账户撮合、原始数据截断、基线复算及耦合抽样 |
| `backtest/test_crypto_xs_ls_research.py` | 13 项测试，含全批次物理截断、资金费率现金流、入池及换手 |
| `backtest/results_crypto_xs_ls_phase1.json` | 两段矩阵、错期与情景明细、诊断净值、相关矩阵、联合结果和门禁 |
| `docs/crypto_xs_ls_phase1_research_20261216.md` | 中文研究报告及逐项裁决 |
| `docs/dev_loop/20261216_crypto_xs_ls_research/02_HANDOFF.md` | 本交接单 |

## 验收命令与实测输出

### 单元测试

```powershell
bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_research.py -v
```

退出码 0。唯一警告是当前沙箱不能写入 pytest 的节点缓存，测试已全部执行。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace
collecting ... collected 13 items

backtest/test_crypto_xs_ls_research.py::test_physical_cut_all_paths PASSED [  7%]
backtest/test_crypto_xs_ls_research.py::test_listing_and_incomplete_days PASSED [ 15%]
backtest/test_crypto_xs_ls_research.py::test_gap_volume_and_today_are_excluded PASSED [ 23%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[2-1.0-False] PASSED [ 30%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[2-1.0-True] PASSED [ 38%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[3-1.5-False] PASSED [ 46%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[3-1.5-True] PASSED [ 53%]
backtest/test_crypto_xs_ls_research.py::test_funding_sign_and_missing_penalty PASSED [ 61%]
backtest/test_crypto_xs_ls_research.py::test_midnight_old_position_and_intraday_mark PASSED [ 69%]
backtest/test_crypto_xs_ls_research.py::test_turnover_drift_and_reversal PASSED [ 76%]
backtest/test_crypto_xs_ls_research.py::test_fixed_units_funding_and_exhaustion PASSED [ 84%]
backtest/test_crypto_xs_ls_research.py::test_oos_real_funding_only PASSED [ 92%]
backtest/test_crypto_xs_ls_research.py::test_bootstrap_shared_blocks PASSED [100%]

============================== warnings summary ===============================
bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487
  C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487: PytestCacheWarning: could not create cache path C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\.pytest_cache\v\cache\nodeids: [WinError 5] 拒绝访问。: 'C:\\Users\\billl\\.gemini\\antigravity\\scratch\\SOP_Trading_Workspace\\.pytest_cache\\v\\cache'
    config.cache.set("cache/nodeids", sorted(str(n) for n in self.cached_nodeids))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================== 13 passed, 1 warning in 2.79s ========================
```

### 完整离线跑批

```powershell
bot\.venv\Scripts\python.exe backtest/run_crypto_xs_ls_research.py
```

退出码 0。

```text
main=192 standalone_pass=0 diagnostic=MOM_VOLADJ_14D_K3_EQ_1D_1x
{"truncation": {"2022-06-30": {"days": 546, "max_abs_error": {"nav": 0.0, "weights": 0.0, "target": 0.0}}, "2024-06-30": {"days": 1277, "max_abs_error": {"nav": 0.0, "weights": 0.0, "target": 0.0}}}, "runs": 5000, "decision": {"gates": {"standalone": false, "oos": true, "correlation": true, "joint": true}, "improving": {"Q4": ["60/30/10", "55/30/15"], "PIT30": ["60/30/10", "55/30/15"]}, "verdict": "No-Go"}}
```

### 分支提交差异

```powershell
git diff --name-only main..HEAD
```

退出码 0。

```text
docs/dev_loop/20261216_crypto_xs_ls_research/01_SPEC.md
```

分支原有提交包含 `01_SPEC.md`。本轮未暂存、未提交，因此上面的提交差异不含本轮新增文件。`git diff --name-only` 和 `git diff --cached --name-only` 均无输出。工作区另用 `git status --short --untracked-files=all` 核对。未修改既有回测脚本、行情、机器人、生产脚本或配置，未联网、推送或部署。

```text
?? backtest/results_crypto_xs_ls_phase1.json
?? backtest/run_crypto_xs_ls_research.py
?? backtest/test_crypto_xs_ls_research.py
?? docs/crypto_xs_ls_phase1_research_20261216.md
?? docs/dev_loop/20261216_crypto_xs_ls_research/02_HANDOFF.md
```

## 调试记录与复核

- 首次测试为 12 项通过、1 项失败。两腿抽样收到了三列收益，触发 `IndexError`。在新脚本中按配比长度选取对应收益列，保留同一日历和随机种子，重跑全部通过。
- 首次完整跑批在 Windows 创建进程间管道时遇到 `PermissionError: [WinError 5]`。沙箱外重跑请求未获批准，未在沙箱外执行。新增单线程回退后在沙箱内使用同一抽样器完成全部 8 组，每组 5,000 条五年路径。
- 用 `bot\.venv\Scripts\python.exe -` 从标准输入执行只读交叉校验，按错期账户重算各项均值、按诊断净值重算回撤，并按结果文件逐行核对报告费用和联合表，退出码 0。输出如下。

```text
main 192 valid 704 offsets
oos 144 valid 528 offsets
8 scenarios and 8 joint rows verified, 5000 runs each joint case; verdict verified
```

## 留给审计的假设与限制

1. 规格总述写四类，明细列三族八因子。趋势平滑与动量费率复合分开呈现，按八因子各 24 种指定结构执行，不追加参数。3 日、7 日按各错期等初始本金独立持有，既报告合并净值，也保留逐批指标及均值。两次截断在聚合前剔除截止日之后的价量与费率，比较全部情景净值、基准实仓权重和全部目标权重。
2. 最后完整行情日为 2026-12-02。两段独立预热，缺柱、短柱重置 30 日计数。名义等额以调仓前权益为准，逆波幅用原价单位的 14 日平均真实波幅。按实际数量变化收取成本，不在末日强制平仓。
3. 真实结算以当时可见四小时开盘价估算名义，零点先结旧仓。SOL 额外 75 笔计入。缺失常规费率以零和每次双向不利 1 基点对照。主段 DOGE 缺失，样本外常规覆盖率只有 7.19%，最多两币可算费率信号，48 组费率相关结构记为无法配对。没有替代信号。四小时权益耗尽近似无法覆盖盘中强平及分层维持保证金。
4. 静态 10 币池存在幸存者偏差，早期可做空性未经验证。诊断选择限于主段，选择偏差仍在。沿用课题一无生息基线和 30 日同步块、路径内 H1、±8 个百分点再平衡，保守要求同一配比在两个股票池均改善。完整口径和覆盖表见[研究报告](../../crypto_xs_ls_phase1_research_20261216.md)。

## 第 2 轮追加交接 · 2026-12-16

依据 [Neon 首轮审计单](03_AUDIT_R1.md) 定向返工。P0 无，P1-1 和 P2-1 已修复并通过回归。首轮记录保留供追溯，逆波幅口径、诊断配置及裁决均以本轮为准。

**裁决由 No-Go 改为 Go，仅通过第一期 A 离线可行性认证。** 192 组中有 2 组满足主段与双倍摩擦门槛，分别为 `MOM_VOLADJ_14D_K3_INV_1D_1x` 和 `MOM_VOLADJ_14D_K3_INV_3D_1x`。按原规则选取通过者中主段夏普较高的每日组。未调整门槛、筛选规则或组合参数，未启动后续扩池或实盘接入。

### 逐项修复与复现

| 编号 | 代码改动 | 回归证据 |
|---|---|---|
| P1-1 | 截至前日的 14 日平均真实波幅除以前收盘价。仅保留前收盘价和百分比波幅均为正的有效值，按 `1/ATR%` 分侧归一 | 单币四小时开高低收整体乘 10,000 后，名义权重最大绝对误差由 0.2726672799264089 降至 5.551115123125783e-17，低于 1e-12。另测前收盘价为零、为负和波幅为零均不可参与逆波幅配权 |
| P2-1 | 对调仓返回的 `new[net <= 0]` 立即清仓，与截断到零的权益一并写回。避免 NumPy 高级索引链式赋值只修改副本 | 费用恰为权益的 100% 和 110% 时，即使首柱有利也不得恢复权益。实仓权重、净值、活跃天数和后续资金费均为零，正常费用账户仍可盈利 |

修复前先执行 `bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_research.py -v -k "inverse or rebalance_fee" --tb=short`，退出码 1，末行摘要为 `4 failed, 13 deselected, 2 warnings in 0.53s`。两类缺陷均已复现。修复后四个用例与原 13 项全部通过。唯一警告为沙箱拒绝写入 pytest 节点缓存。

### 本轮修改文件

- `backtest/run_crypto_xs_ls_research.py` 修正百分比波幅传递、权重计算与扣费即时清仓。
- `backtest/test_crypto_xs_ls_research.py` 新增量纲不变性、正值过滤、扣费等于或超过权益共四个用例。
- `backtest/results_crypto_xs_ls_phase1.json` 全量重跑两段矩阵、截断和八组联合抽样，每组 5,000 次。
- `docs/crypto_xs_ls_phase1_research_20261216.md` 更新逆波幅数据、诊断账户、逐年收益、成本情景、相关矩阵、组合增量与裁决。
- `docs/dev_loop/20261216_crypto_xs_ls_research/02_HANDOFF.md` 仅追加本节。

### 全量验收命令与真实输出

命令 `bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_research.py -v` 退出码 0。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace
collecting ... collected 17 items

backtest/test_crypto_xs_ls_research.py::test_physical_cut_all_paths PASSED [  5%]
backtest/test_crypto_xs_ls_research.py::test_listing_and_incomplete_days PASSED [ 11%]
backtest/test_crypto_xs_ls_research.py::test_gap_volume_and_today_are_excluded PASSED [ 17%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[2-1.0-False] PASSED [ 23%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[2-1.0-True] PASSED [ 29%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[3-1.5-False] PASSED [ 35%]
backtest/test_crypto_xs_ls_research.py::test_neutral_and_insufficient[3-1.5-True] PASSED [ 41%]
backtest/test_crypto_xs_ls_research.py::test_inverse_weights_ohlc_scale_invariance PASSED [ 47%]
backtest/test_crypto_xs_ls_research.py::test_inverse_requires_positive_prev_and_atrp PASSED [ 52%]
backtest/test_crypto_xs_ls_research.py::test_funding_sign_and_missing_penalty PASSED [ 58%]
backtest/test_crypto_xs_ls_research.py::test_midnight_old_position_and_intraday_mark PASSED [ 64%]
backtest/test_crypto_xs_ls_research.py::test_turnover_drift_and_reversal PASSED [ 70%]
backtest/test_crypto_xs_ls_research.py::test_rebalance_fee_exhaustion_is_immediate[1.0] PASSED [ 76%]
backtest/test_crypto_xs_ls_research.py::test_rebalance_fee_exhaustion_is_immediate[1.1] PASSED [ 82%]
backtest/test_crypto_xs_ls_research.py::test_fixed_units_funding_and_exhaustion PASSED [ 88%]
backtest/test_crypto_xs_ls_research.py::test_oos_real_funding_only PASSED [ 94%]
backtest/test_crypto_xs_ls_research.py::test_bootstrap_shared_blocks PASSED [100%]

============================== warnings summary ===============================
bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487
  C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487: PytestCacheWarning: could not create cache path C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\.pytest_cache\v\cache\nodeids: [WinError 5] 拒绝访问。: 'C:\\Users\\billl\\.gemini\\antigravity\\scratch\\SOP_Trading_Workspace\\.pytest_cache\\v\\cache'
    config.cache.set("cache/nodeids", sorted(str(n) for n in self.cached_nodeids))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================== 17 passed, 1 warning in 2.76s ========================
```

命令 `bot\.venv\Scripts\python.exe backtest/run_crypto_xs_ls_research.py` 退出码 0。

```text
main=192 standalone_pass=2 diagnostic=MOM_VOLADJ_14D_K3_INV_1D_1x
{"truncation": {"2022-06-30": {"days": 546, "max_abs_error": {"nav": 0.0, "weights": 0.0, "target": 0.0}}, "2024-06-30": {"days": 1277, "max_abs_error": {"nav": 0.0, "weights": 0.0, "target": 0.0}}}, "runs": 5000, "decision": {"gates": {"standalone": true, "oos": true, "correlation": true, "joint": true}, "improving": {"Q4": ["55/30/15"], "PIT30": ["60/30/10", "55/30/15"]}, "verdict": "Go"}}
```

命令 `git diff --name-only main..HEAD` 退出码 0。

```text
docs/dev_loop/20261216_crypto_xs_ls_research/01_SPEC.md
```

上述提交差异只含原分支规格书。本轮沿用未提交的工作区文件。`git diff --name-only` 和 `git diff --cached --name-only` 均无输出。`git status --short --untracked-files=all` 与本轮开工时一致，除五个交付文件外还有原有的 `03_AUDIT_R1.md`、`codex_session.json`，两者均未修改。未推送或远程部署。

### 结果复核与遗留限制

- 比较重跑前后按键排序的矩阵子集 SHA-256，主段及样本外各 96 组等名义记录均未改变，两段逆波幅子集均已更新。用 `bot\.venv\Scripts\python.exe -` 只读核对 JSON 和报告，退出码 0，输出 `Verified 8 cost rows, 8 joint rows, 2 drawdowns and all gates.`。
- 每日组主段年化 39.26%、夏普 1.35、最大回撤 24.84%，双倍摩擦年化 23.15%、夏普 0.90。样本外累计收益 197.28%，与 v7、BTC 日收益相关系数分别为 0.1151、−0.0074。55/30/15 在 34 股池与时点 30 股池的卡尔玛分别增加 0.05、0.53，回撤第 95 百分位分别下降 2.40、2.51 个百分点。60/30/10 仅在时点 30 股池同时改善。
- 主段缺失费率按每次不利 1 基点处理时，最大回撤达 24.98%。样本外真实常规费率覆盖仍仅 7.19%，48 组费率相关结构无法配对。10 币静态池的幸存者偏差、盘中强平估算限制仍在。建议另行立项 25 币时点成分池复验。
