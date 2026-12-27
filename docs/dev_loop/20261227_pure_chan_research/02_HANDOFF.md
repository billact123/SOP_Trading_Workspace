# 纯缠论只读研究交接单

## 阶段 1（P1）第 1 轮 · 2026-12-27

分支 `feat/pure-chan-phase2`，基线 `6b2bb47`。按冻结版 `01_SPEC.md` 第 2 节、第 6 节实施，**联合验收 129/129 通过**，其中原核心 82 项、新增 47 项。最终验收退出码为 0，无警告。

### 本轮改动

| 新增文件 | 内容 |
| --- | --- |
| `backtest/pure_chan_signals.py` | 实现 `PureChanTracker`、不可变快照、脱离状态及三类买卖事件。独立去重，确认即消费。 |
| `backtest/test_pure_chan_signals.py` | 覆盖六字段隔离、多空对称、严格边界、同柱顺序、终结时序、消费去重、不可变性、全前缀重算和 BTC 四小时回归。 |
| `docs/dev_loop/20261227_pure_chan_research/02_HANDOFF.md` | 本轮实施记录、验收证据与接口约定。 |

原核心及原测试未修改。未实施阶段 2、3 的交易账本、认证矩阵、结果文件、验证器或报告。未修改禁改文件，未推送、打标签或部署。

### 接口与遗留假设

- 同一标的、周期和笔间距使用独立实例，按严格递增的原始柱索引调用 `tracker.update(engine.update(bar))`。只读取 `bar`、`fractal`、`active_bi`、`finalized_stroke`、`zhongshu`、`divergence`。仅当 `finalize_idx == bar.idx` 时处理新终结笔。
- 每个方向最多保留一个脱离态。同向更极端的确认分型更新极值并沿用脱离编号，已消费的编号不会重新触发。中枢延伸或更换时先清旧态，再依次处理当柱终结笔、新确认在途笔。原始柱反向击穿优先于回踩确认。
- 二买卖按方向各保留一个候选。先用本柱确认分型处理旧候选，再以新确认的一买卖替换同向候选。超期按确认分型的 `m_idx` 检查，间距 40 有效，41 失效。六字段契约下，无分型柱不推算合并柱编号。
- 同柱多类事件分别发布，不在信号层做组合取舍。下游即使拒单也不回滚消费。历史事件数只用于结构回归，不代表成交笔数。

### 规格书验收

在工作区根目录执行以下命令。

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py -v
```

```text
collecting ... collected 129 items
============================= 129 passed in 1.41s =============================
```

<details>
<summary>展开查看联合验收完整原始输出</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_pure_chan_research
collecting ... collected 129 items

backtest/test_chan_fib_core.py::test_empty_single_flat_and_equal PASSED  [  0%]
backtest/test_chan_fib_core.py::test_up_nested_inside_outside_and_ties PASSED [  1%]
backtest/test_chan_fib_core.py::test_down_nested_inside_outside_and_ties PASSED [  2%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[1-TOP] PASSED [  3%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[-1-BOTTOM] PASSED [  3%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-2-False] PASSED [  4%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-3-True] PASSED [  5%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-4-True] PASSED [  6%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-3-False] PASSED [  6%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-4-True] PASSED [  7%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[1] PASSED [  8%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[-1] PASSED [  9%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[1] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[-1] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[3-1] PASSED [ 11%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[3--1] PASSED [ 12%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[4-1] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[4--1] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[3-1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[3--1] PASSED [ 15%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[4-1] PASSED [ 16%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[4--1] PASSED [ 17%]
backtest/test_chan_fib_core.py::test_btc_4h_all_prefixes_remain_live[3-1300-97] PASSED [ 17%]
backtest/test_chan_fib_core.py::test_btc_4h_all_prefixes_remain_live[4-1001-77] PASSED [ 18%]
backtest/test_chan_fib_core.py::test_interval_ignores_raw_wick_removed_by_merge PASSED [ 19%]
backtest/test_chan_fib_core.py::test_zero_width_does_not_create_zone_then_sliding_window_birth PASSED [ 20%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[1] PASSED [ 20%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[-1] PASSED [ 21%]
backtest/test_chan_fib_core.py::test_reentry_discards_candidates_and_old_departure PASSED [ 22%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[1] PASSED [ 23%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[-1] PASSED [ 24%]
backtest/test_chan_fib_core.py::test_outside_zero_width_rolls_forward_and_restarts_both_directions PASSED [ 24%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[1] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[-1] PASSED [ 26%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[1] PASSED [ 27%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[-1] PASSED [ 27%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[1] PASSED [ 28%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[-1] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[1] PASSED [ 30%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[-1] PASSED [ 31%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[1] PASSED [ 31%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[-1] PASSED [ 32%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[1] PASSED [ 33%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[-1] PASSED [ 34%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[1] PASSED [ 34%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[-1] PASSED [ 35%]
backtest/test_chan_fib_core.py::test_macd_sma_seed_signal_warmup_and_zero_area PASSED [ 36%]
backtest/test_chan_fib_core.py::test_macd_custom_periods_seed_nonconstant_and_sparse_indices PASSED [ 37%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[1] PASSED [ 37%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[-1] PASSED [ 38%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[1] PASSED [ 39%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[-1] PASSED [ 40%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[1] PASSED [ 41%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[-1] PASSED [ 41%]
backtest/test_chan_fib_core.py::test_all_prefixes_extreme_future_and_immutable_publication PASSED [ 42%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-open] PASSED [ 43%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-high] PASSED [ 44%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-low] PASSED [ 44%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-close] PASSED [ 45%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-open] PASSED [ 46%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-high] PASSED [ 47%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-low] PASSED [ 48%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-close] PASSED [ 48%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-open] PASSED [ 49%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-high] PASSED [ 50%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-low] PASSED [ 51%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-close] PASSED [ 51%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-open] PASSED [ 52%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-high] PASSED [ 53%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-low] PASSED [ 54%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-close] PASSED [ 55%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change0] PASSED [ 55%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change1] PASSED [ 56%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change2] PASSED [ 57%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change3] PASSED [ 58%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change4] PASSED [ 58%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change5] PASSED [ 59%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change6] PASSED [ 60%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change7] PASSED [ 61%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change8] PASSED [ 62%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change9] PASSED [ 62%]
backtest/test_chan_fib_core.py::test_string_timestamp_strict_order_and_gaps_without_synthetic_bars PASSED [ 63%]
backtest/test_pure_chan_signals.py::test_one_strict_boundary_kind_and_current_confirmation[long] PASSED [ 64%]
backtest/test_pure_chan_signals.py::test_one_strict_boundary_kind_and_current_confirmation[short] PASSED [ 65%]
backtest/test_pure_chan_signals.py::test_one_consumes_by_zone_entry_stroke_and_side[long] PASSED [ 65%]
backtest/test_pure_chan_signals.py::test_one_consumes_by_zone_entry_stroke_and_side[short] PASSED [ 66%]
backtest/test_pure_chan_signals.py::test_finalized_stroke_alone_never_seeds_two[long] PASSED [ 67%]
backtest/test_pure_chan_signals.py::test_finalized_stroke_alone_never_seeds_two[short] PASSED [ 68%]
backtest/test_pure_chan_signals.py::test_two_strict_rebound_chronology_merged_limit_and_single_use[long] PASSED [ 68%]
backtest/test_pure_chan_signals.py::test_two_strict_rebound_chronology_merged_limit_and_single_use[short] PASSED [ 69%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-79-20-False] PASSED [ 70%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-79-20-True] PASSED [ 71%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-80-20-False] PASSED [ 72%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-80-20-True] PASSED [ 72%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-81-51-False] PASSED [ 73%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-81-51-True] PASSED [ 74%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-79-20-False] PASSED [ 75%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-79-20-True] PASSED [ 75%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-80-20-False] PASSED [ 76%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-80-20-True] PASSED [ 77%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-81-51-False] PASSED [ 78%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-81-51-True] PASSED [ 79%]
backtest/test_pure_chan_signals.py::test_two_can_finish_as_new_one_starts[long] PASSED [ 79%]
backtest/test_pure_chan_signals.py::test_two_can_finish_as_new_one_starts[short] PASSED [ 80%]
backtest/test_pure_chan_signals.py::test_three_only_new_bi_and_strict_breakout[long] PASSED [ 81%]
backtest/test_pure_chan_signals.py::test_three_only_new_bi_and_strict_breakout[short] PASSED [ 82%]
backtest/test_pure_chan_signals.py::test_three_finalization_gate_and_same_bar_pullback[long] PASSED [ 82%]
backtest/test_pure_chan_signals.py::test_three_finalization_gate_and_same_bar_pullback[short] PASSED [ 83%]
backtest/test_pure_chan_signals.py::test_three_refresh_extreme_and_consume_without_rearming[long] PASSED [ 84%]
backtest/test_pure_chan_signals.py::test_three_refresh_extreme_and_consume_without_rearming[short] PASSED [ 85%]
backtest/test_pure_chan_signals.py::test_three_opposite_breach_precedes_emission_and_allows_new_departure[long] PASSED [ 86%]
backtest/test_pure_chan_signals.py::test_three_opposite_breach_precedes_emission_and_allows_new_departure[short] PASSED [ 86%]
backtest/test_pure_chan_signals.py::test_both_new_directions_then_wick_cancels_only_one[long] PASSED [ 87%]
backtest/test_pure_chan_signals.py::test_both_new_directions_then_wick_cancels_only_one[short] PASSED [ 88%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[long-1] PASSED [ 89%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[long-2] PASSED [ 89%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[short-1] PASSED [ 90%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[short-2] PASSED [ 91%]
backtest/test_pure_chan_signals.py::test_duplicate_or_reversed_input_does_not_advance[long] PASSED [ 92%]
backtest/test_pure_chan_signals.py::test_duplicate_or_reversed_input_does_not_advance[short] PASSED [ 93%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[long-3] PASSED [ 93%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[long-4] PASSED [ 94%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[long-5] PASSED [ 95%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[short-3] PASSED [ 96%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[short-4] PASSED [ 96%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[short-5] PASSED [ 97%]
backtest/test_pure_chan_signals.py::test_btc_4h_unique_consumption_and_independent_events[3] PASSED [ 98%]
backtest/test_pure_chan_signals.py::test_btc_4h_unique_consumption_and_independent_events[4] PASSED [ 99%]
backtest/test_pure_chan_signals.py::test_btc_4h_unique_consumption_and_independent_events[5] PASSED [100%]

============================= 129 passed in 1.41s =============================
```

</details>

### 补充检查

- 编码前执行 `& $py -m pytest backtest/test_chan_fib_core.py -q`，输出 `82 passed, 1 warning in 0.56s`。首次创建缓存出现 `PytestCacheWarning`（`WinError 5`），确认临时目录为空后清理，预建工作区已忽略的 `.pytest_cache`。后续测试正常写入缓存。
- 开发中执行 `& $py -m pytest backtest/test_pure_chan_signals.py -q`，当时输出 `42 passed in 0.50s`。随后补充双向脱离与影线击穿 2 项、历史回归 3 项，均已纳入上述联合验收。
- 执行 `git diff --exit-code HEAD -- backtest/chan_fib_core.py backtest/test_chan_fib_core.py`，无差异输出。

以下统计依次为笔间距、原始柱数、三类买卖事件数、三买卖消费键数、二与三同柱次数、一与二同柱次数。

```powershell
@'
from backtest import chan_fib_core as c, pure_chan_signals as p
import csv
with open("backtest/data/v6_longterm/crypto_BTCUSDT_4h.csv", encoding='utf-8-sig') as file:
    bars = [c.BarInput(i,int(row["close_time"]),*(float(row[k]) for k in ("open","high","low","close"))) for i,row in enumerate(csv.DictReader(file))]
for gap in (3,4,5):
    e, t = c.ChanFibEngine(gap), p.PureChanTracker()
    snaps = [t.update(e.update(b)) for b in bars]
    events = [sum(getattr(s,k) is not None for s in snaps) for k in ("one_buy","two_buy","three_buy")]
    print(gap,len(snaps),events,len(snaps[-1].consumed_3b),sum(bool(s.three_buy and s.two_buy) for s in snaps),sum(bool(s.one_buy and s.two_buy) for s in snaps))
'@ | & $py -
```

```text
3 12973 [104, 70, 428] 428 3 0
4 12973 [94, 63, 377] 377 2 0
5 12973 [85, 59, 323] 323 2 0
```

## 阶段 2（P2）第 1 轮 · 2026-12-27

本轮以 `03_AUDIT_P1_R1.md` 放行为前提，按冻结版第 3 至 6 节交付认证程序与测试。工作分支为 `feat/pure-chan-phase2`。

| 文件 | 操作 | 本轮内容 |
| --- | --- | --- |
| `backtest/run_pure_chan_phase2_cert.py` | 新增 | 四条赛道、双基线配对、独立账本、门禁、归因、压测及 `pure_chan_phase2_v1` 复核入口 |
| `backtest/test_pure_chan_phase2_cert.py` | 新增 | 真实行情逐日复现、截断、活性、单项回放及构造边界测试 |
| `docs/dev_loop/20261227_pure_chan_research/02_HANDOFF.md` | 追加 | 本轮改动、验收与假设 |

### 实现与复核口径

- 正式注册 16 个中心、141 个参数点，配对两套基线共 282 组。固定数量和固定风险缩放另计 52 组，不投票。按笔间距分组，每个行情对象只缓存最近一组结构，市场投影相同的回放复用净值路径。单项和矩阵均以 `BASE_A1` 原生交易确定赢家窗口。
- 逐单以标的、方向、引擎、信号收盘时间及入场时间配对。有些历史 4H 柱提前收盘，故用行情实际收盘时间标识信号，保留开盘标签安排下根入场。门禁按主基线成交清单核对成交变化或零权重过滤。宏观以有效档位低于原生档位的交易日及连续区段计数。
- 旧版反号诊断单独回放旧止损，分母是旧路径结构拒单与主基线实际成交的交集。开发时直接将距离护栏套在所有基线成交上，CORE6 两档分母分别为 89、95。对照原审计单后修正为实际路径交集。正式赛道不采用旧版止损。
- 固定数量沿用原止损距离定仓，仍受候选止损护栏、可用资金和风险上限约束。配对后以基线数量归一固定组净损益，同退出条件下拆分数量差。未配对、未平仓、复利、槽位和核心仓变化等归入路径残差。四项之和对应候选与配对基线的期末净值差。
- 四个独立账本各自建账。美股仅做多，不持有核心仓，排除 `QQQUSDT` 和反向 ETF。加密遵守已收盘日线方向和周末限制。前 5% 集中度取按已平仓笔数向上取整的头部盈利占全部正收益的比例。零分母指标留空。`PIT_TOP30_27Y` 继承固定 99 股候选母池的残余幸存者偏差。
- `--verify` 先检查版本、字段、摘要、矩阵与行情指纹，再从原始输入重放并比较全部证据，最后重算裁决。预计耗时与全量回放同量级。P2 仅对内存样本做损坏校验和单项回放，未生成正式结果文件、执行阶段 3 的全矩阵命令或撰写终审报告。

### 实测命令与结果

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py -v
& $py -m pytest backtest/test_pure_chan_phase2_cert.py -v
```

两条命令退出码均为 0，无失败、跳过或警告。原核心与 P1 信号共 129 项，P2 专项 61 项，共 **190 项通过**。

```text
============================= 129 passed in 1.41s =============================
======================= 61 passed in 162.05s (0:02:42) ========================
```

- 双基线各 6 个单腿和 4 个联合窗口均逐日完全相等。美股 2 个截点和加密 3 个截点的前缀误差均为 0.0。美股同步检查 QQQ 预热、警报、三卖标志、中枢编号、脱离态、档位及核心仓流水。
- 笔间距 3、4、5 分别覆盖 Q4、PIT、CORE6、OOS6 和独立 QQQ，死锁均为 0。历史反号与拒单交集核对通过，CORE6 新老笔分别 71/88、68/94，OOS6 分别 29/35、38/46。
- 单项回放测试实际执行加密外沿止损的固定数量对照和 5,000 次耦合抽样。损坏文件测试用内存微型证据替代耗时的全矩阵重放，检查重复键、缺项、非有限数、篡改和过期指纹。

<details>
<summary>展开查看 P2 专项原始输出</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_pure_chan_research
collecting ... collected 61 items

backtest/test_pure_chan_phase2_cert.py::test_us_reference[Q4_NEW34-BASE] PASSED [  1%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[Q4_NEW34-BASE_A1] PASSED [  3%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[CRASHED_50-BASE] PASSED [  4%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[CRASHED_50-BASE_A1] PASSED [  6%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[LEGACY_27Y-BASE] PASSED [  8%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[LEGACY_27Y-BASE_A1] PASSED [  9%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[PIT_TOP30_27Y-BASE] PASSED [ 11%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[PIT_TOP30_27Y-BASE_A1] PASSED [ 13%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[main-BASE] PASSED [ 14%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[main-BASE_A1] PASSED [ 16%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[oos-BASE] PASSED [ 18%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[oos-BASE_A1] PASSED [ 19%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_59-BASE] PASSED [ 21%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_59-BASE_A1] PASSED [ 22%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_59-BASE] PASSED [ 24%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_59-BASE_A1] PASSED [ 26%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_89-BASE] PASSED [ 27%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_89-BASE_A1] PASSED [ 29%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_89-BASE] PASSED [ 31%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_89-BASE_A1] PASSED [ 32%]
backtest/test_pure_chan_phase2_cert.py::test_us_physical_cut_including_macro_pit[2012-12-31] PASSED [ 34%]
backtest/test_pure_chan_phase2_cert.py::test_us_physical_cut_including_macro_pit[2022-06-30] PASSED [ 36%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_physical_cut_including_btc_and_funding[2023-06-30 23:59] PASSED [ 37%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-12-31 23:59] PASSED [ 39%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-06-15 12:00] PASSED [ 40%]
backtest/test_pure_chan_phase2_cert.py::test_registry PASSED             [ 42%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[1.0-A-0.0175] PASSED [ 44%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[1.0-DC-0.0143] PASSED [ 45%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[1.0-V6-0.0143] PASSED [ 47%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.65-A-0.0175] PASSED [ 49%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.65-DC-0.0143] PASSED [ 50%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.65-V6-0.0143] PASSED [ 52%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.35-A-0.0175] PASSED [ 54%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.35-DC-0.0143] PASSED [ 55%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.35-V6-0.0143] PASSED [ 57%]
backtest/test_pure_chan_phase2_cert.py::test_stop_precedes_tp_on_crypto_entry[1] PASSED [ 59%]
backtest/test_pure_chan_phase2_cert.py::test_stop_precedes_tp_on_crypto_entry[-1] PASSED [ 60%]
backtest/test_pure_chan_phase2_cert.py::test_support_and_overhead[1] PASSED [ 62%]
backtest/test_pure_chan_phase2_cert.py::test_support_and_overhead[-1] PASSED [ 63%]
backtest/test_pure_chan_phase2_cert.py::test_v6_zone_and_raw_confirmation[1] PASSED [ 65%]
backtest/test_pure_chan_phase2_cert.py::test_v6_zone_and_raw_confirmation[-1] PASSED [ 67%]
backtest/test_pure_chan_phase2_cert.py::test_zero_v6_does_not_retry_dc_or_consume_cooldown PASSED [ 68%]
backtest/test_pure_chan_phase2_cert.py::test_macro_reset_before_new_trigger_and_strict_cap PASSED [ 70%]
backtest/test_pure_chan_phase2_cert.py::test_macro_gate[4-20-False] PASSED [ 72%]
backtest/test_pure_chan_phase2_cert.py::test_macro_gate[5-19-False] PASSED [ 73%]
backtest/test_pure_chan_phase2_cert.py::test_macro_gate[5-20-True] PASSED [ 75%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_ZS_SL_ZG] PASSED [ 77%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_OH_FILTER] PASSED [ 78%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_OH_TILT] PASSED [ 80%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_V6_ZS_POS] PASSED [ 81%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_V6_FRACTAL] PASSED [ 83%]
backtest/test_pure_chan_phase2_cert.py::test_filter_requires_actual_baseline_fill PASSED [ 85%]
backtest/test_pure_chan_phase2_cert.py::test_attribution_net_pairing_and_reasons PASSED [ 86%]
backtest/test_pure_chan_phase2_cert.py::test_seven_gates_require_stress_and_neighbor_votes[False] PASSED [ 88%]
backtest/test_pure_chan_phase2_cert.py::test_seven_gates_require_stress_and_neighbor_votes[True] PASSED [ 90%]
backtest/test_pure_chan_phase2_cert.py::test_standalone_exclusions_and_priority PASSED [ 91%]
backtest/test_pure_chan_phase2_cert.py::test_exact_legacy_diagnostic[3-expected0] PASSED [ 93%]
backtest/test_pure_chan_phase2_cert.py::test_exact_legacy_diagnostic[4-expected1] PASSED [ 95%]
backtest/test_pure_chan_phase2_cert.py::test_liveness PASSED             [ 96%]
backtest/test_pure_chan_phase2_cert.py::test_case_uses_official_winner_windows_and_fixed_attribution PASSED [ 98%]
backtest/test_pure_chan_phase2_cert.py::test_verify_rejects_corruption PASSED [100%]

======================= 61 passed in 162.05s (0:02:42) ========================
```

</details>

补充执行宏观三卖中心单项回放，依次输出试验点数、所需票数、邻点数、PIT 压测路径数和红线数。

```powershell
@'
from backtest import run_pure_chan_phase2_cert as f
m=f.CENTERS[f.SELL]
doc=f.Study().case(m)
v=doc['results']['verdicts'][f.case_id(f.paired(m,f.BASE_A1))]
print(len(doc['inputs']['trials']),v['attack']['needed'],v['attack']['neighbors'],v['stress']['PIT_59']['runs'],len(v['attack']['gates']))
assert f.canonical(doc)
'@ | & $py -u -
```

```text
6 4 5 5000 7
```

执行 `git diff --exit-code HEAD -- backtest/chan_fib_core.py backtest/audit_2adb957_cleanroom/cleanroom_core.py backtest/run_fib_chan_phase1_cert.py`，退出码 0，无差异输出。未执行推送、打标签、部署或实盘操作。

## 阶段 3（P3）第 1 轮 · 2026-12-27

分支 `feat/pure-chan-phase2`，基线 `6b2bb47`。已重读根目录规范、冻结规格 v2 和 `03_AUDIT_P2_R1.md`。沿用已放行的 P1、P2 程序与单测，无源码调整。

**验收结果**　190 项测试全部通过。全量生成和独立复核均成功。主基线 16 个中心中，9 个样本达标但未通过红线，7 个证据不足，0 个可签发。独立一二三买卖的 40 组结果只作诊断。

### 本轮交付

| 文件 | 操作 | 内容 |
| --- | --- | --- |
| [results_pure_chan_phase2_cert.json](../../../backtest/results_pure_chan_phase2_cert.json) | 新增 | `pure_chan_phase2_v1`，7099214 字节，125 个输入指纹 |
| [pure_chan_phase2_cert_20261227.md](../../pure_chan_phase2_cert_20261227.md) | 新增 | 中文终审报告，含主裁决、双基线、归因、危机复盘、固定缩放、压测与独立诊断 |
| `docs/dev_loop/20261227_pure_chan_research/02_HANDOFF.md` | 追加 | 本轮试验边界、实测命令与原始输出 |

### 规格书验收实录

在工作区根目录按下列顺序运行。为保留中文控制台输出，进程设置了 UTF-8 编码。每条命令成功后再运行下一条，四条命令退出码均为 0。

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py -v
& $py -m pytest backtest/test_pure_chan_phase2_cert.py -v
& $py backtest/run_pure_chan_phase2_cert.py
& $py backtest/run_pure_chan_phase2_cert.py --verify
```

两组单测的原始末行如下。

```text
============================= 129 passed in 1.41s =============================
======================= 61 passed in 156.44s (0:02:36) ========================
```

<details>
<summary>展开查看生成与独立复核的完整输出</summary>

```text
& $py backtest/run_pure_chan_phase2_cert.py
BASE 六单腿与四联合复现误差 0.0
BASE_A1 六单腿与四联合复现误差 0.0
已完成回放 20
已完成回放 40
已完成回放 60
已完成回放 80
已完成回放 100
已完成回放 120
已完成回放 140
已完成回放 160
已完成回放 180
已完成回放 200
已完成回放 220
已完成回放 240
已完成回放 260
已完成回放 280
已完成回放 300
已完成回放 320
BASE_A1/CHAN_ZS_SL_ZG/us_only No-Go
BASE_A1/CHAN_ZS_SL_ZG/cr_only No-Go
BASE_A1/CHAN_ZS_SL_ZG/both No-Go
BASE_A1/CHAN_ZS_SL_ZD/us_only 证据不足
BASE_A1/CHAN_ZS_SL_ZD/cr_only 证据不足
BASE_A1/CHAN_ZS_SL_ZD/both 证据不足
BASE_A1/CHAN_OH_FILTER/us_only 证据不足
BASE_A1/CHAN_OH_FILTER/cr_only No-Go
BASE_A1/CHAN_OH_FILTER/both 证据不足
BASE_A1/CHAN_OH_TILT/us_only 证据不足
BASE_A1/CHAN_OH_TILT/cr_only No-Go
BASE_A1/CHAN_OH_TILT/both 证据不足
BASE_A1/CHAN_MACRO_BREAK/us_only No-Go
BASE_A1/CHAN_MACRO_3SELL/us_only No-Go
BASE_A1/CHAN_V6_ZS_POS/cr_only No-Go
BASE_A1/CHAN_V6_FRACTAL/cr_only No-Go

& $py backtest/run_pure_chan_phase2_cert.py --verify
BASE 六单腿与四联合复现误差 0.0
BASE_A1 六单腿与四联合复现误差 0.0
已完成回放 20
已完成回放 40
已完成回放 60
已完成回放 80
已完成回放 100
已完成回放 120
已完成回放 140
已完成回放 160
已完成回放 180
已完成回放 200
已完成回放 220
已完成回放 240
已完成回放 260
已完成回放 280
已完成回放 300
已完成回放 320
独立复核通过
BASE_A1/CHAN_ZS_SL_ZG/us_only No-Go
BASE_A1/CHAN_ZS_SL_ZG/cr_only No-Go
BASE_A1/CHAN_ZS_SL_ZG/both No-Go
BASE_A1/CHAN_ZS_SL_ZD/us_only 证据不足
BASE_A1/CHAN_ZS_SL_ZD/cr_only 证据不足
BASE_A1/CHAN_ZS_SL_ZD/both 证据不足
BASE_A1/CHAN_OH_FILTER/us_only 证据不足
BASE_A1/CHAN_OH_FILTER/cr_only No-Go
BASE_A1/CHAN_OH_FILTER/both 证据不足
BASE_A1/CHAN_OH_TILT/us_only 证据不足
BASE_A1/CHAN_OH_TILT/cr_only No-Go
BASE_A1/CHAN_OH_TILT/both 证据不足
BASE_A1/CHAN_MACRO_BREAK/us_only No-Go
BASE_A1/CHAN_MACRO_3SELL/us_only No-Go
BASE_A1/CHAN_V6_ZS_POS/cr_only No-Go
BASE_A1/CHAN_V6_FRACTAL/cr_only No-Go
```

</details>

独立复核重新读取行情、核对指纹并重放全部市场。两个基线各六单腿与四联合窗口复现误差为 0.0。五个物理截点通过，五个分组在三档笔间距下均无成笔死锁。每个中心两池各做 5,000 条耦合路径，原始收益日历 2,159 日，随机种子 20261213。

<details>
<summary>展开查看从结果文件另行核对计数、邻点票数与归因的只读命令</summary>

```powershell
@'
import json, math
from pathlib import Path
from collections import Counter
doc=json.loads(Path("backtest/results_pure_chan_phase2_cert.json").read_text(encoding="utf-8"))
x,r=doc["inputs"],doc["results"]
rows=x["trials"]
roles=Counter(a["role"] for a in rows.values())
assert roles==dict(center=32,neighbor=250,control=52)
assert len(x["calendar"])==2159 and len(x["fingerprints"])==125
assert len(x["liveness"])==15 and not any(a["deadlocks"] for a in x["liveness"].values())
assert sum(map(len,x["standalone"].values()))==40
for key,ok in r["samples"].items():
    a=rows[key]
    side=a["model"]["side"]
    pools=[] if side=="cr_only" else ["Q4_NEW34","PIT_TOP30_27Y"]
    if side!="us_only": pools.append("CORE6")
    counts=[a["legs"][p]["interventions"] for p in pools]
    if "CHAN_MACRO" in key:
        assert ok==all(z["days"]>=20 and z["episodes"]>=5 for z in counts)
    else:
        assert ok==(min(counts)>=20)
assert len(r["samples"])==282
for k,v in r["verdicts"].items():
    neighbors=[row["joints"] for name,row in r["deltas"].items() if name.startswith(k+"/grid/")]
    assert len(neighbors)==(5 if "3SELL" in k else 8)
    for mode in ("attack","defense"):
        def passed(row):
            if mode=="attack": return row["cagr"]>=.3 and row["mdd"]<=.2
            return row["cagr"]>=-.3 and row["mdd"]<=-1.
        votes=sum(all(passed(a[s]) for s in ("Q4_59","PIT_59")) for a in neighbors)
        assert votes==v[mode]["votes"] and len(v[mode]["gates"])==7
        assert v[mode]["go"]==(k.startswith("BASE_A1/") and r["samples"][k] and all(v[mode]["gates"]))
    assert len(v["stress"])==2 and all(t["runs"]==5000 for t in v["stress"].values())
assert len(r["verdicts"])==32
errors=[abs(math.fsum(z[t] for t in ("gap_reject_pnl_delta","early_stop_pnl_delta","sizing_pnl_delta","path_residual_delta"))-z["total_delta"]) for a in x["fixed_qty"].values() for z in a.values()]
assert len(errors)==48 and max(errors)<1e-7
print(roles)
print("samples",len(r["samples"]),"vote_checks",2*len(r["verdicts"]),"attributions",len(errors),"max_error",max(errors))
print("standalone",sum(map(len,x["standalone"].values())),"liveness",len(x["liveness"]),"deadlocks",sum(a["deadlocks"] for a in x["liveness"].values()))
print(Counter(v["status"] for k,v in r["verdicts"].items() if k.startswith("BASE_A1/")))
'@ | & $py -
```

```text
Counter({'neighbor': 250, 'control': 52, 'center': 32})
samples 282 vote_checks 64 attributions 48 max_error 3.637978807091713e-12
standalone 40 liveness 15 deadlocks 0
Counter({'No-Go': 9, '证据不足': 7})
```

</details>

### 假设与复核边界

- 282 组正式参数配对之外，另有 52 组不投票对照。程序每 20 组打印一次进度，最后一条进度为 320，按结果文件实际计数共 334 组。
- 只用 BASE_A1 作主裁决并固定其赢家窗口。美股 PIT 沿用固定 99 股候选母池，存在残余幸存者偏差。双市场和对应单市场的固定数量分腿逐项一致，报告中合并展示。四项归因的最大绝对加总误差为 3.637978807091713e-12 个账户单位。报告按展示精度舍入，裁决和复核保留原始浮点数。
- 独立复核使用同一冻结程序从原始行情重跑。另用上面的只读命令直接核对结果文件。P3 未进行下一阶段评审，未操作禁改文件、实盘或远端，未提交、推送或打标签。
- 认证文件 SHA-256　`9c4c0a38c51c476d10b2178eb6bb60a4eb7b9554149b2ddd1662f709799dc780`
- 证据 SHA-256　`a75f6e01844768f54d9b6e8fa85768f8c8f57f84efedef2e9435148d8461fb0e`
- 抽样索引 SHA-256　`b016b58e78e22c1a9525e45c427e22772c99fb12214639b7bb4bf4396f614def`
