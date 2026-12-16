# 第一轮交接单 · QQQ 波动率控仓离线认证

2026-12-17 · `feat/us-qqq-vol-cap-cert` · 起始提交 `0a170a3` · [立项规格](01_SPEC.md)

**开发验收通过，策略裁决 No-Go。** 两次截断误差为 0.0，主候选通过四池摩擦门禁。老牌池最长水下期 85.5 → 45.3 个月，动态池 128.4 → 126.6 个月，后者缩短 1.41%。Q4 主段任一账号触及硬熔断由 105/5,000 增至 106/5,000，动态池主段 P99 回撤 25.788% → 25.819%。Q4 全周期 P95 回撤上升，动态池全周期历史卡尔玛下降。未修改实盘。

## 一、改动清单

| 新增文件 | 用途 |
| :--- | :--- |
| [backtest/run_us_qqq_vol_cap_cert.py](../../../backtest/run_us_qqq_vol_cap_cert.py) | 四池网格、QQQ 成交计量、生息对照、逐日复盘、双池联合抽样、物理截断及门禁 |
| [backtest/test_us_qqq_vol_cap_cert.py](../../../backtest/test_us_qqq_vol_cap_cert.py) | 16 项因果、计量、截断、计息、耦合与裁决回归 |
| [backtest/results_us_qqq_vol_cap_cert.json](../../../backtest/results_us_qqq_vol_cap_cert.json) | 180 个网格池结果、96 个摩擦与死区组合及其生息对照、16 段逐日数据、双池联合历史和抽样结果 |
| [docs/us_qqq_vol_cap_cert_20261217.md](../../us_qqq_vol_cap_cert_20261217.md) | 中文认证报告、完整高原矩阵、危机和尾部风险分析、接线边界 |
| [docs/dev_loop/20261217_us_qqq_vol_cap_cert/02_HANDOFF.md](02_HANDOFF.md) | 本交接单 |

全部为本地新增文件，未暂存或提交。未修改既有脚本、生产目录、原始数据或项目规则。全程离线，未读取密钥配置，未推送、部署或下单。

## 二、验收实录

以下命令在项目根目录执行。完整脚本连续两次成功生成同一结果，JSON 的 SHA-256 均为 `85B0E02CBCECD6CC41A404DAF5DA27AA04D7E0A95EF3F8D274A20683591EC79F`。策略未获放行属于实验结果。

### 离线单测

```powershell
bot\.venv\Scripts\python.exe -m pytest backtest/test_us_qqq_vol_cap_cert.py -v
```

退出码为 0，终端输出如下。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace
collecting ... collected 16 items

backtest/test_us_qqq_vol_cap_cert.py::test_sample_window_and_future_mutation PASSED [  6%]
backtest/test_us_qqq_vol_cap_cert.py::test_bear_floor_and_threshold[0.0-2.0-0.6-0.0] PASSED [ 12%]
backtest/test_us_qqq_vol_cap_cert.py::test_bear_floor_and_threshold[0.5-0.8-0.6-0.5] PASSED [ 18%]
backtest/test_us_qqq_vol_cap_cert.py::test_bear_floor_and_threshold[0.5-0.8-0.35-0.35] PASSED [ 25%]
backtest/test_us_qqq_vol_cap_cert.py::test_bear_floor_and_threshold[1.0-0.4-0.5-0.625] PASSED [ 31%]
backtest/test_us_qqq_vol_cap_cert.py::test_bear_floor_and_threshold[1.0-None-0.5-1.0] PASSED [ 37%]
backtest/test_us_qqq_vol_cap_cert.py::test_bear_floor_and_threshold[1.0-0.25-0.5-1.0] PASSED [ 43%]
backtest/test_us_qqq_vol_cap_cert.py::test_grid_and_pools PASSED         [ 50%]
backtest/test_us_qqq_vol_cap_cert.py::test_physical_cuts PASSED          [ 56%]
backtest/test_us_qqq_vol_cap_cert.py::test_measured_engine_and_lag PASSED [ 62%]
backtest/test_us_qqq_vol_cap_cert.py::test_deadband_and_deep_bear_exit PASSED [ 68%]
backtest/test_us_qqq_vol_cap_cert.py::test_yield_uses_prior_idle_rate_and_calendar_days PASSED [ 75%]
backtest/test_us_qqq_vol_cap_cert.py::test_coupled_matches_topic_one PASSED [ 81%]
backtest/test_us_qqq_vol_cap_cert.py::test_paired_crash_counts_union_once_and_recomputes_h1[0.3-0.0] PASSED [ 87%]
backtest/test_us_qqq_vol_cap_cert.py::test_paired_crash_counts_union_once_and_recomputes_h1[0.45-100.0] PASSED [ 93%]
backtest/test_us_qqq_vol_cap_cert.py::test_gate_rejects_even_small_tail_deterioration PASSED [100%]

============================== warnings summary ===============================
bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487
  C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487: PytestCacheWarning: could not create cache path C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\.pytest_cache\v\cache\nodeids: [WinError 5] 拒绝访问。: 'C:\\Users\\billl\\.gemini\\antigravity\\scratch\\SOP_Trading_Workspace\\.pytest_cache\\v\\cache'
    config.cache.set("cache/nodeids", sorted(str(n) for n in self.cached_nodeids))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================= 16 passed, 1 warning in 16.34s ========================
```

### 完整认证

```powershell
bot\.venv\Scripts\python.exe backtest/run_us_qqq_vol_cap_cert.py
```

退出码为 0，终端输出如下。

```text
baseline_sync=OK {'Q4_NEW34': 34, 'CRASHED_50': 50, 'LEGACY_27Y': 50, 'PIT_TOP30_27Y': 99}
cuts=OK ('2012-12-31', '2022-06-30')
grid {'total': 45, 'passed': 45, 'pass_pct': 100.0, 'significant': 0, 'no_loss_passed': 28} {'total': 27, 'passed': 27, 'pass_pct': 100.0, 'significant': 0, 'no_loss_passed': 16}
friction_and_crises=OK 24 16
bootstrap=OK {'runs': 5000, 'seed': 20261213, 'block_days': 30, 'horizon_days': 1825}
gates {'zero_lookahead': True, 'plateau': False, 'friction': True, 'joint': False} No-Go
```

### 分支差异

```powershell
git diff --name-only main..HEAD
```

退出码为 0，终端输出如下。

```text
docs/dev_loop/20261217_us_qqq_vol_cap_cert/01_SPEC.md
```

分支命令只比较已有提交，列出任务派单时已提交的规格书。另以 `git status --short --untracked-files=all` 核对新增交付物，工作区范围以上表为准。

## 三、排错与复核重点

- 初次试跑在系统临时目录写入副本时遇到 `PermissionError`。改为在工作区以随机目录名创建独立副本，完成后清理。两次分别物理裁剪 106 份 CSV 后重新加载，45 组上限信号与基线、主候选的所有可用池净值重叠误差均为 0.0。2012 年只覆盖两个长池。
- 加密早段初次同源检查出现 `AssertionError: ('cagr_pct', 99.04, 100.22)`。用本地 `git diff --name-status e373fd1..HEAD -- backtest/data/crypto_v8_audit` 查证归档后补入了 ADA、XRP 和 AVAX 的资金费文件，其中前两者属于该早段池。归档门禁使用当时的空费率序列，并保留现有完整数据复算的 `8.9Y_updated` 两池历史与抽样。补费不改变主段未过门禁的事实。
- 首次单测为 `1 failed, 13 passed, 2 warnings`。合成路径连续两天原始收益 −30%，第二天经 H1 缩放后累计回撤为 37.35%，原测试误判加密也触及 40%。修正预期并增加第二日 −45% 的双腿触及样本以及未舍入门禁回归。最终 16 项通过。仅剩 pytest 缓存目录写入权限警告，未更改其权限或缓存配置。
- 原洁净室固定 5% 死区且无 QQQ 成交流水。网格与联合直接复用原引擎。摩擦实验在新脚本中保留其固定配置下的执行逻辑，默认档 16 条日期、净值、闲置比例和交易计数逐项核对。单独提高 QQQ 单边费率，卫星维持 5 个基点，按对照双方同成本比较纯交易年化。
- 规格未量化短池容差与“显著缩短”。本轮分别使用 0.50 个百分点和 10% 相对缩短，属于经济幅度假设。普通通过 45/45，若两短池均不允许年化下滑则为 28/45。即使取消等待期幅度要求，联合门禁仍未通过。邻点固定为 20 日、下限 50%、目标 22% 和 28%。
- 生息按上一交易日闲置比例及当时最近的本地 IRX 年率八折，缺失前史按零，利息不反向改变撮合。危机按日历年或指定月份计入首日涨跌，生效以额外约束 H1 后的目标上限为准，实际成交仍受死区制约。
- 抽样对两腿同日成块，取未应用 H1 的配对收益，沿用课题一的随机起点及路径内收益缩放、H5b 与触及计数。各样本及方案均为 5,000 条路径，样本间不得合并作独立观察。用小样本与课题一原函数交叉验证。历史卡尔玛和路径卡尔玛中位数均按未舍入数值比较。单条路径仅占 0.02 个百分点，严格不劣化门禁与统计显著性应分开理解。
