# 第 1 轮交接单 · 加密分钟级挂单执行认证

2026-12-17 · `feat/crypto-1m-maker-microstructure` · [立项规格书](01_SPEC.md)

## 本轮结论

**有条件通过（`Conditional-Go`），维持现网 IOC。** 首选 `POST_ONLY_IOC_FB`，等待 10 分钟、偏置 0 基点。入场冲击 5 个基点时四道门禁全过，止损滑点 20 与 30 个基点下年化较分钟吃单分别增加 7.034、8.434 个百分点。零冲击时虽分别增加 0.572、1.219 个百分点，正收益差邻点只有 1/5、2/5，门禁 2 未通过。须待实盘 `/slippage` 累计样本证实平均入场滑点至少 5 个基点才满足规格中的启用前提。本轮仅做离线认证。

## 新增文件

| 路径 | 内容 |
|---|---|
| [backtest/run_crypto_1m_maker_microstructure.py](../../../backtest/run_crypto_1m_maker_microstructure.py) | 原始信号与归档核验、双基线、分钟撮合、压力网格、分组配对、截断、联合抽样与门禁 |
| [backtest/test_crypto_1m_maker_microstructure.py](../../../backtest/test_crypto_1m_maker_microstructure.py) | 合成路径、真实截断、原基线及标量抽样一致性、裁决边界等 32 项 |
| [backtest/results_crypto_1m_maker_microstructure.json](../../../backtest/results_crypto_1m_maker_microstructure.json) | 18 条基线、576 条矩阵、270 条消融、63 组归因、12 次截断和 8 组联合结果 |
| [docs/crypto_1m_maker_microstructure_20261217.md](../../crypto_1m_maker_microstructure_20261217.md) | 中文认证报告及方法限制 |
| [docs/dev_loop/20261217_crypto_1m_maker_microstructure/02_HANDOFF.md](02_HANDOFF.md) | 本交接单 |

未修改已有脚本、数据、规格、生产与密钥文件，未提交、推送、部署或调用交易接口。开工时已存在的 `bot/exchange/binance_futures.py`、`bot/tests/test_futures_account_settings.py` 变动未由本轮处理。期间工作树曾由外部切到 `main`，现已回到派单分支。最终版只读取工作区归档，不依赖切换分支。

## 最终验收命令与实测输出

在工作区根目录运行，两条命令退出码均为 0。单测标准输出如下。

```powershell
bot\.venv\Scripts\python.exe -m pytest backtest/test_crypto_1m_maker_microstructure.py -v
```

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace
collecting ... collected 32 items

backtest/test_crypto_1m_maker_microstructure.py::test_zero_offset_requires_trade_through[1] PASSED [  3%]
backtest/test_crypto_1m_maker_microstructure.py::test_zero_offset_requires_trade_through[-1] PASSED [  6%]
backtest/test_crypto_1m_maker_microstructure.py::test_nonzero_touch_and_strict[1] PASSED [  9%]
backtest/test_crypto_1m_maker_microstructure.py::test_nonzero_touch_and_strict[-1] PASSED [ 12%]
backtest/test_crypto_1m_maker_microstructure.py::test_timeout_uses_open_not_extreme[1] PASSED [ 15%]
backtest/test_crypto_1m_maker_microstructure.py::test_timeout_uses_open_not_extreme[-1] PASSED [ 18%]
backtest/test_crypto_1m_maker_microstructure.py::test_skip_never_reads_timeout_bar PASSED [ 21%]
backtest/test_crypto_1m_maker_microstructure.py::test_fallback_rechecks_actual_distance[95] PASSED [ 25%]
backtest/test_crypto_1m_maker_microstructure.py::test_fallback_rechecks_actual_distance[96] PASSED [ 28%]
backtest/test_crypto_1m_maker_microstructure.py::test_fallback_rechecks_actual_distance[96.9] PASSED [ 31%]
backtest/test_crypto_1m_maker_microstructure.py::test_fallback_rechecks_actual_distance[106] PASSED [ 34%]
backtest/test_crypto_1m_maker_microstructure.py::test_reprice_sizing_tp_and_bounds PASSED [ 37%]
backtest/test_crypto_1m_maker_microstructure.py::test_fill_minute_ignores_take_profit[1] PASSED [ 40%]
backtest/test_crypto_1m_maker_microstructure.py::test_fill_minute_ignores_take_profit[-1] PASSED [ 43%]
backtest/test_crypto_1m_maker_microstructure.py::test_stop_precedes_tp[0-1] PASSED [ 46%]
backtest/test_crypto_1m_maker_microstructure.py::test_stop_precedes_tp[0--1] PASSED [ 50%]
backtest/test_crypto_1m_maker_microstructure.py::test_stop_precedes_tp[1-1] PASSED [ 53%]
backtest/test_crypto_1m_maker_microstructure.py::test_stop_precedes_tp[1--1] PASSED [ 56%]
backtest/test_crypto_1m_maker_microstructure.py::test_pre_fill_range_excluded_and_last_minute_included PASSED [ 59%]
backtest/test_crypto_1m_maker_microstructure.py::test_hybrid_dispatch[HYBRID_V6_MAKER_DC_TAKER-V6] PASSED [ 62%]
backtest/test_crypto_1m_maker_microstructure.py::test_hybrid_dispatch[HYBRID_DC_MAKER_V6_TAKER-DC] PASSED [ 65%]
backtest/test_crypto_1m_maker_microstructure.py::test_group_stats_exclude_aborts_from_realized_r PASSED [ 68%]
backtest/test_crypto_1m_maker_microstructure.py::test_pairing_includes_missed_signals PASSED [ 71%]
backtest/test_crypto_1m_maker_microstructure.py::test_all_windows_are_reconciled PASSED [ 75%]
backtest/test_crypto_1m_maker_microstructure.py::test_4h_daily_parity PASSED [ 78%]
backtest/test_crypto_1m_maker_microstructure.py::test_physical_truncation[2022-06-30-546-559] PASSED [ 81%]
backtest/test_crypto_1m_maker_microstructure.py::test_physical_truncation[2024-06-30-1277-1214] PASSED [ 84%]
backtest/test_crypto_1m_maker_microstructure.py::test_bootstrap_matches_scalar_reference PASSED [ 87%]
backtest/test_crypto_1m_maker_microstructure.py::test_neighbors_exclude_self_at_edge PASSED [ 90%]
backtest/test_crypto_1m_maker_microstructure.py::test_dc_trail_updates_only_after_entry_bar_close PASSED [ 93%]
backtest/test_crypto_1m_maker_microstructure.py::test_short_stop_slippage_and_funding_time PASSED [ 96%]
backtest/test_crypto_1m_maker_microstructure.py::test_gate4_uses_bootstrap_and_rejects_any_tail_increase PASSED [100%]

============================== warnings summary ===============================
bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487
  C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487: PytestCacheWarning: could not create cache path C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\.pytest_cache\v\cache\nodeids: [WinError 5] 拒绝访问。: 'C:\\Users\\billl\\.gemini\\antigravity\\scratch\\SOP_Trading_Workspace\\.pytest_cache\\v\\cache'
    config.cache.set("cache/nodeids", sorted(str(n) for n in self.cached_nodeids))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================== 32 passed, 1 warning in 5.60s ========================
```

全量研究标准输出如下。

```powershell
bot\.venv\Scripts\python.exe backtest/run_crypto_1m_maker_microstructure.py
```

```text
windows 2221 exact 2219
4H parity 9 matrix 576 best (10, 0)
ablation 270 physical 12 max_abs_eq_diff 0.0
joint 8 runs 5000 verdict Conditional-Go
```

结果文件另经回读校验，63 组费率、价格改善、追价、选择及漏单成本加总与净额相符。14 组含逐笔明细，共 12,134 行，逐组重算平均净优势与汇总差均小于 `1e-10` 个基点。回读输出为 `paired ok`。

## 排错与遗留

- 首次临时目录因 Windows 权限报 `PermissionError`。改用继承工作区权限的独立目录后，临时副本均能正常重载并在结束时清理。首次试跑在写入首个文件前被拒绝，遗留空目录 `backtest/micro_cut_ln61zbev/`，沙箱拒绝读取和删除，提权清理请求返回 `Rejected("approval request failed")`，故 `git status` 有访问警告。另有上方 pytest 缓存警告，测试未跳过。
- 工作树临时切换曾导致 `manifest.json` 缺失。恢复后直接读取六份 CSV，逐份核对清单哈希和原始信号集合。首次九档核对中，10 基点冲击、20 基点止损的净值差约 `1.82e-12`，已按原引擎次序累加资金费，九档均精确一致。
- 初版把历史卡尔玛也列入门禁 4 且沿用美股档案末日，初判为 `No-Go`。复核规格后，双腿统一截至 2026-12-03，门禁 4 只比较 5,000 次抽样的尾部、熔断概率及卡尔玛，补了回归测试并重跑全部验收。历史指标仍单列，5 基点冲击下 PIT_TOP30 的历史回撤加深约 1.00 个百分点，历史卡尔玛从 2.023 降至 1.978。

## 待审计假设

1. 以严格穿透主矩阵在 5 基点冲击、20 与 30 基点止损下较小的年化增量最大化选点，同一候选贯穿全部门禁。相邻含对角、排除自身。零冲击“微负”暂按年化不低于 −0.5 个百分点，两档实测均为正。
2. 开盘按原分数预留槽位。分钟挂单以穿越即全额成交建模，成交分钟禁止止盈，分钟出场按触发价、止损另计滑点。成交时间取分钟初、平仓时间取分钟末。后续柱及期末盯市沿用原 4 小时引擎。
3. 相同信号按等名义本金配对，单侧成交的另一侧记零。5 基点冲击、20 基点止损下，共同成交 859 笔每笔 +7.901 个基点，含各自独有 4 笔后全集为 +12.119。选择成本含退出路径、资金费及归一化残差，无法单独识别队列效应。
4. 联合抽样从关闭 H1 的两腿日收益出发，按主回测算法重算 H1 和 H5b，5 年 30 日块，统一种子 20261213。抽样卡尔玛沿用年化中位数与回撤中位数之比。首选为样本内筛选，真实排队、拒单和部分成交仍未验证。

