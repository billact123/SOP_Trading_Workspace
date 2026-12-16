# 一期 B 第 1 轮交接单

任务编号 `20261216_crypto_xs_ls_phase1b_pit25`，分支 `feat/crypto-xs-ls-phase1b-pit25`，接手时与交付时的分支头均为 `786956b`。本轮以工作区新增文件交接，未提交、未推送、未联网、未部署。未读取密钥配置，未修改既有脚本、数据或生产文件。

## 交付与裁决

**离线 Go。** 日频和三日两条候选均在前 15 池使用 `MOM_VOLADJ_14D`、逆百分比波幅、0.75 倍、零缓冲、无护栏。两者在 55/30/15 下都令 34 股与时点 30 股两池的联合卡尔玛上升、五年回撤第 95 百分位下降。日频每侧 4 币，基准净年化 37.81%、夏普 1.61、最大回撤 17.89%。三日每侧 3 币，分别为 36.38%、1.39、20.97%。本结论仅限离线门槛。

| 新增文件 | 内容 |
|---|---|
| `backtest/run_crypto_xs_ls_phase1b.py` | 选池、资金费、错期持仓、护栏、极值、切盘、双池耦合抽样与裁决 |
| `backtest/test_crypto_xs_ls_phase1b.py` | 15 项离线测试，含原抽样器对照与零量占位结算 |
| `backtest/results_crypto_xs_ls_phase1b.json` | 全部三档成本、年度、独立批次、覆盖、截断误差、两条日净值和双池结果 |
| `docs/crypto_xs_ls_phase1b_pit25_report_20261216.md` | 中文研究报告、年度同区间对照及五项门禁 |
| `docs/dev_loop/20261216_crypto_xs_ls_phase1b_pit25/02_HANDOFF.md` | 本交接单及原始验收输出 |

## 实测与边界

在工作区根目录用 PowerShell 执行下列三条原命令，均退出 0。下方保留终端原文。两次物理截断分别对 68 个原始 CSV 逐行复制到自动关闭的临时文件后再读取，2022-06-30 和 2024-06-30 的三项误差均为 0.0。

- 首轮 14 项测试通过，单日样例计算样本标准差产生两条警告。已扩为两日并增加零量结算回归。最终 15 项通过，余一条 `PytestCacheWarning`，当前环境拒绝写入 pytest 缓存，计算、断言及 JSON 写入均正常。
- `git diff --name-only main..HEAD` 只列出接手前分支已提交的 72 个文件，包含 35 份行情、34 份费率、清单、采集脚本和规格书。该命令不显示本轮未跟踪的新增文件。原数据含 TRX 行情但无对应费率，研究按清单排除。用 `git status --short` 和工作树差异另核本轮范围。

## 未指定口径与复核重点

1. 主段为 2021-01-01 至 2026-12-07，2020 年只预热。联合对照与三腿共同截止到 12 月 3 日，一期 A 年度比较截止到 12 月 2 日。基线另按归档全期校验。34 币内按历史时点选池，仍有清单之外退市币缺失和样本内筛选风险。
2. 主因子限定 54 个池宽、配对、周期和缓冲组合，每个成对测两档名义。开发初检先看了 1 倍与前 20 池每侧 3 币的降杠杆对照，随后补齐规格要求的两档配对。另在前 20 池每侧 3 币、1 倍下做 18 个固定护栏对照，三池各做 3 个核心权重或因子对照，共 135 组。未按联合结果调参。日频按基准夏普、三日和五日按双倍摩擦夏普选择单腿合格者，平手取换手低者。两组都通过五项才给总体 Go，一组通过为 Conditional-Go。
3. 真实资金费按时间戳分配，零点首秒内的毫秒抖动归旧仓。含 SOL 的 2 小时及 AXS 的 1 小时间隔。只用真实费率，结算名义用所在柱开盘价估算。TON 自 2026-06-23 12:00 起连续零量、定价不变，观察首根零量柱收盘后以末价结清并扣费，次日退出池。无法验证真实结算价。
4. 独立批次以等初始本金合并，护栏按前日合并净值或前 20 日实际净收益在各档费用下独立计算，仅作用于当日到期批次。盘中最低权益相对昨收，单柱最大浮亏相对上一柱末。合并或任何批次触及 20% 均不放行。同步极值仅作压力审计，缺少真实标记价和保证金阶梯。
5. 环境不允许创建进程池管道，改用向量化方式复现原抽样器。固定种子 20261213，每条路径 1,825 日、同步抽 30 日块，双池各配比 5,000 次，组间共用基线。两腿及三腿分别用 25 条路径核对原引擎的年化中位数与三档回撤分位，显示精度一致。

## 验收命令及原始输出

### 一、单元测试

```powershell
bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_xs_ls_phase1b.py -v
```

退出码 `0`。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace
collecting ... collected 15 items

backtest/test_crypto_xs_ls_phase1b.py::test_physical_cut_all_accounts PASSED [  6%]
backtest/test_crypto_xs_ls_phase1b.py::test_real_universe_and_funding PASSED [ 13%]
backtest/test_crypto_xs_ls_phase1b.py::test_rolling_rank_and_missing_day PASSED [ 20%]
backtest/test_crypto_xs_ls_phase1b.py::test_six_complete_bars_and_turnover PASSED [ 26%]
backtest/test_crypto_xs_ls_phase1b.py::test_irregular_funding_timestamp_buckets PASSED [ 33%]
backtest/test_crypto_xs_ls_phase1b.py::test_inverse_atrp_units_and_neutrality PASSED [ 40%]
backtest/test_crypto_xs_ls_phase1b.py::test_buffer_keep_fill_and_exit PASSED [ 46%]
backtest/test_crypto_xs_ls_phase1b.py::test_guard_previous_close_and_volatility PASSED [ 53%]
backtest/test_crypto_xs_ls_phase1b.py::test_intrabar_extremes_and_warning PASSED [ 60%]
backtest/test_crypto_xs_ls_phase1b.py::test_zero_volume_settlement_only_after_observation PASSED [ 66%]
backtest/test_crypto_xs_ls_phase1b.py::test_midnight_old_position_and_intra_new_position PASSED [ 73%]
backtest/test_crypto_xs_ls_phase1b.py::test_offsets_hold_then_flatten_all PASSED [ 80%]
backtest/test_crypto_xs_ls_phase1b.py::test_coupling_matches_original[w0] PASSED [ 86%]
backtest/test_crypto_xs_ls_phase1b.py::test_coupling_matches_original[w1] PASSED [ 93%]
backtest/test_crypto_xs_ls_phase1b.py::test_joint_requires_same_allocation_and_strict_corr PASSED [100%]

============================== warnings summary ===============================
bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487
  C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487: PytestCacheWarning: could not create cache path C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\.pytest_cache\v\cache\nodeids: [WinError 5] 拒绝访问。: 'C:\\Users\\billl\\.gemini\\antigravity\\scratch\\SOP_Trading_Workspace\\.pytest_cache\\v\\cache'
    config.cache.set("cache/nodeids", sorted(str(n) for n in self.cached_nodeids))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================== 15 passed, 1 warning in 6.30s ========================
```

### 二、完整回测

```powershell
bot\.venv\Scripts\python.exe backtest/run_crypto_xs_ls_phase1b.py
```

退出码 `0`。

```text
{"2022-06-30": {"days": 546, "csv_files": 68, "max_abs_error": {"nav": 0.0, "weights": 0.0, "target": 0.0}}, "2024-06-30": {"days": 1277, "csv_files": 68, "max_abs_error": {"nav": 0.0, "weights": 0.0, "target": 0.0}}}
matrix=135 selected={"daily": {"key": "PIT_TOP15_MOM_VOLADJ_14D_K4_INV_1D_B0_0.75x_NO_GUARD", "passed": ["PIT_TOP15_MOM_VOLADJ_14D_K4_INV_1D_B0_0.75x_NO_GUARD"], "diagnostic_only": false}, "slow": {"key": "PIT_TOP15_MOM_VOLADJ_14D_K3_INV_3D_B0_0.75x_NO_GUARD", "passed": ["PIT_TOP15_MOM_VOLADJ_14D_K3_INV_3D_B0_0.75x_NO_GUARD", "PIT_TOP15_MOM_VOLADJ_14D_K3_INV_5D_B0_0.75x_NO_GUARD", "PIT_TOP15_MOM_VOLADJ_14D_K4_INV_3D_B0_0.75x_NO_GUARD", "PIT_TOP15_MOM_VOLADJ_14D_K5_INV_3D_B0_1x_NO_GUARD", "PIT_TOP15_MOM_VOLADJ_14D_K5_INV_3D_B0_0.75x_NO_GUARD", "ALL_DYNAMIC_MOM_VOLADJ_14D_K5_INV_3D_B0_0.75x_NO_GUARD"], "diagnostic_only": false}}
Q4 daily runs=5000 end=2026-12-03
Q4 slow runs=5000 end=2026-12-03
PIT30 daily runs=5000 end=2026-12-03
PIT30 slow runs=5000 end=2026-12-03
{"decision": {"daily": {"gates": {"base": true, "double": true, "intraday": true, "correlation": true, "joint": true}, "improving": {"Q4": ["60/30/10", "55/30/15"], "PIT30": ["60/30/10", "55/30/15"]}, "common": ["55/30/15", "60/30/10"], "verdict": "Go"}, "slow": {"gates": {"base": true, "double": true, "intraday": true, "correlation": true, "joint": true}, "improving": {"Q4": ["55/30/15"], "PIT30": ["60/30/10", "55/30/15"]}, "common": ["55/30/15"], "verdict": "Go"}}, "verdict": "Go"}
```

### 三、已提交分支差异

```powershell
git diff --name-only main..HEAD
```

退出码 `0`。

```text
backtest/data/crypto_xs_25_pit/fapi_AAVEUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_ADAUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_ALGOUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_APTUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_ARBUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_ATOMUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_AVAXUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_AXSUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_BCHUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_BNBUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_BTCUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_CRVUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_DOGEUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_DOTUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_ETCUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_ETHUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_FILUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_ICPUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_INJUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_LINKUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_LTCUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_NEARUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_OPUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_SANDUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_SEIUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_SOLUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_SUIUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_THETAUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_TIAUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_TONUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_TRXUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_UNIUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_VETUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_XLMUSDT_4h.csv
backtest/data/crypto_xs_25_pit/fapi_XRPUSDT_4h.csv
backtest/data/crypto_xs_25_pit/funding_AAVEUSDT.csv
backtest/data/crypto_xs_25_pit/funding_ADAUSDT.csv
backtest/data/crypto_xs_25_pit/funding_ALGOUSDT.csv
backtest/data/crypto_xs_25_pit/funding_APTUSDT.csv
backtest/data/crypto_xs_25_pit/funding_ARBUSDT.csv
backtest/data/crypto_xs_25_pit/funding_ATOMUSDT.csv
backtest/data/crypto_xs_25_pit/funding_AVAXUSDT.csv
backtest/data/crypto_xs_25_pit/funding_AXSUSDT.csv
backtest/data/crypto_xs_25_pit/funding_BCHUSDT.csv
backtest/data/crypto_xs_25_pit/funding_BNBUSDT.csv
backtest/data/crypto_xs_25_pit/funding_BTCUSDT.csv
backtest/data/crypto_xs_25_pit/funding_CRVUSDT.csv
backtest/data/crypto_xs_25_pit/funding_DOGEUSDT.csv
backtest/data/crypto_xs_25_pit/funding_DOTUSDT.csv
backtest/data/crypto_xs_25_pit/funding_ETCUSDT.csv
backtest/data/crypto_xs_25_pit/funding_ETHUSDT.csv
backtest/data/crypto_xs_25_pit/funding_FILUSDT.csv
backtest/data/crypto_xs_25_pit/funding_ICPUSDT.csv
backtest/data/crypto_xs_25_pit/funding_INJUSDT.csv
backtest/data/crypto_xs_25_pit/funding_LINKUSDT.csv
backtest/data/crypto_xs_25_pit/funding_LTCUSDT.csv
backtest/data/crypto_xs_25_pit/funding_NEARUSDT.csv
backtest/data/crypto_xs_25_pit/funding_OPUSDT.csv
backtest/data/crypto_xs_25_pit/funding_SANDUSDT.csv
backtest/data/crypto_xs_25_pit/funding_SEIUSDT.csv
backtest/data/crypto_xs_25_pit/funding_SOLUSDT.csv
backtest/data/crypto_xs_25_pit/funding_SUIUSDT.csv
backtest/data/crypto_xs_25_pit/funding_THETAUSDT.csv
backtest/data/crypto_xs_25_pit/funding_TIAUSDT.csv
backtest/data/crypto_xs_25_pit/funding_TONUSDT.csv
backtest/data/crypto_xs_25_pit/funding_UNIUSDT.csv
backtest/data/crypto_xs_25_pit/funding_VETUSDT.csv
backtest/data/crypto_xs_25_pit/funding_XLMUSDT.csv
backtest/data/crypto_xs_25_pit/funding_XRPUSDT.csv
backtest/data/crypto_xs_25_pit/manifest.json
backtest/fetch_crypto_xs_pit25_data.py
docs/dev_loop/20261216_crypto_xs_ls_phase1b_pit25/01_SPEC.md
```
