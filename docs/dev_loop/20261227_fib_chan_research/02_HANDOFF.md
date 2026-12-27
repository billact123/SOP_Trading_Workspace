# 斐波那契与缠论研究交接单

## 2026-12-27 · P1 第 1 轮 · 因果核心与病理单测

分支 `feat/fib-chan-phase1`，基线 `d86ed30`。按冻结版 `01_SPEC.md` 第 2 节与第 5 节阶段 1 交付。**本阶段 74 项测试全部通过，退出码 0。** 测试使用合成柱，未验证真实行情收益或签发实验结论。

### 本轮新增文件

| 文件 | 内容 |
| --- | --- |
| `backtest/chan_fib_core.py` | 仅依赖标准库。逐柱校验、方向合并、确认分型、在途与终结笔、中枢、脱离、三买三卖、MACD 面积与背驰、单次追踪收紧的纯计算及不可变快照 |
| `backtest/test_chan_fib_core.py` | 八类病理测试，含多空镜像、缺柱、极端未来替换和逐前缀独立重算 |
| `docs/dev_loop/20261227_fib_chan_research/02_HANDOFF.md` | 本轮文件、验收记录和接口约定 |

原有 `01_SPEC.md`、`01_DESIGN_REVIEW.md` 保持原样。未修改实盘、生产脚本、洁净室基准模块、备份或密钥。未推送、打标签、合并、部署或下单。

### 验收记录

在工作树根目录执行以下命令。

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py -v
```

| 类别 | 通过数 | 核验要点 |
| --- | ---: | --- |
| 包含处理 | 3 | 空、单柱、连续内外包、相等、平局索引、零振幅 |
| 分型确认 | 2 | 顶底镜像、连续反包、极值时刻与确认时刻分离 |
| 成笔 | 12 | 间距 2、3、4，首锚替换、同向延伸、反向忽略、合并柱开区间、末笔不终结 |
| 中枢 | 7 | 零宽、相触、延伸、再进入、末三笔滚动、新旧替换与入笔选择 |
| 斐波那契 | 14 | 同柱击穿、极值刷新、一次消费、分母为零、比例端点、容差、缺失波幅、极小中枢、多空镜像 |
| MACD | 8 | 起始均值、第 34 根生效、原始闭区间、零面积、严格阈值、延伸后重判与单次收紧 |
| 防重绘 | 1 | 每个前缀独立重算、替换未来、递归检查快照及历史对象冻结 |
| 数据异常 | 27 | 缺柱不补、重复逆序、首柱残缺、非有限价、区间错误、拒绝后状态不变 |

<details>
<summary>正式验收完整原始输出</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_fib_chan_research
collecting ... collected 74 items

backtest/test_chan_fib_core.py::test_empty_single_flat_and_equal PASSED  [  1%]
backtest/test_chan_fib_core.py::test_up_nested_inside_outside_and_ties PASSED [  2%]
backtest/test_chan_fib_core.py::test_down_nested_inside_outside_and_ties PASSED [  4%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[1-TOP] PASSED [  5%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[-1-BOTTOM] PASSED [  6%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-2-False] PASSED [  8%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-3-True] PASSED [  9%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-4-True] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-3-False] PASSED [ 12%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-4-True] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[-1] PASSED [ 16%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[1] PASSED [ 17%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[-1] PASSED [ 18%]
backtest/test_chan_fib_core.py::test_invalid_merged_intermediate_blocks_reversal_and_extension[1] PASSED [ 20%]
backtest/test_chan_fib_core.py::test_invalid_merged_intermediate_blocks_reversal_and_extension[-1] PASSED [ 21%]
backtest/test_chan_fib_core.py::test_interval_ignores_raw_wick_removed_by_merge PASSED [ 22%]
backtest/test_chan_fib_core.py::test_zero_width_does_not_create_zone_then_sliding_window_birth PASSED [ 24%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[1] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[-1] PASSED [ 27%]
backtest/test_chan_fib_core.py::test_reentry_discards_candidates_and_old_departure PASSED [ 28%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[1] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[-1] PASSED [ 31%]
backtest/test_chan_fib_core.py::test_outside_zero_width_rolls_forward_and_restarts_both_directions PASSED [ 32%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[1] PASSED [ 33%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[-1] PASSED [ 35%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[1] PASSED [ 36%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[-1] PASSED [ 37%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[1] PASSED [ 39%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[-1] PASSED [ 40%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[1] PASSED [ 41%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[-1] PASSED [ 43%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[1] PASSED [ 44%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[-1] PASSED [ 45%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[1] PASSED [ 47%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[-1] PASSED [ 48%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[1] PASSED [ 50%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[-1] PASSED [ 51%]
backtest/test_chan_fib_core.py::test_macd_sma_seed_signal_warmup_and_zero_area PASSED [ 52%]
backtest/test_chan_fib_core.py::test_macd_custom_periods_seed_nonconstant_and_sparse_indices PASSED [ 54%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[1] PASSED [ 55%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[-1] PASSED [ 56%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[1] PASSED [ 58%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[-1] PASSED [ 59%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[1] PASSED [ 60%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[-1] PASSED [ 62%]
backtest/test_chan_fib_core.py::test_all_prefixes_extreme_future_and_immutable_publication PASSED [ 63%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-open] PASSED [ 64%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-high] PASSED [ 66%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-low] PASSED [ 67%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-close] PASSED [ 68%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-open] PASSED [ 70%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-high] PASSED [ 71%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-low] PASSED [ 72%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-close] PASSED [ 74%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-open] PASSED [ 75%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-high] PASSED [ 77%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-low] PASSED [ 78%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-close] PASSED [ 79%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-open] PASSED [ 81%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-high] PASSED [ 82%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-low] PASSED [ 83%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-close] PASSED [ 85%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change0] PASSED [ 86%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change1] PASSED [ 87%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change2] PASSED [ 89%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change3] PASSED [ 90%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change4] PASSED [ 91%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change5] PASSED [ 93%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change6] PASSED [ 94%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change7] PASSED [ 95%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change8] PASSED [ 97%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change9] PASSED [ 98%]
backtest/test_chan_fib_core.py::test_string_timestamp_strict_order_and_gaps_without_synthetic_bars PASSED [100%]

============================= 74 passed in 0.21s ==============================
```

</details>

开发中另执行 `& $py -m pytest backtest/test_chan_fib_core.py -q`。首次输出 `4 failed, 29 passed, 2 warnings in 0.20s`。首锚样例在替换前已成笔，容差样例的收盘价刚好等于边界。调整合成柱并保留边界拒绝断言。两条警告来自测试缓存目录创建权限，已清理本轮遗留空目录并预建本地缓存。复测输出 `33 passed in 0.11s`，扩充后为 `69 passed in 0.23s`。补齐同柱与滚动交集用例后的最终结果见上方正式输出。

### 接口与遗留假设

- `update(bar)` 返回当柱冻结快照。`fractal`、`finalized_stroke`、`three_buy`、`divergence` 仅在事件当柱出现。完整历史从引擎的 `merged_bars`、`fractals`、`finalized_strokes` 以元组读取。合并柱从 0 编号，终结笔、中枢、脱离事件从 1 编号，多空方向分别为 `+1`、`-1`。
- 原始索引允许跳号，按实际收到的柱数预热。时间戳在同一序列内类型一致，字符串须使用可按字典序排序的统一时间格式。MACD 柱按 `DIF - DEA` 计算，预热期使用 `macd_valid=False` 和 `NaN`。
- 同柱先更新中枢，延伸或更换时清除旧脱离态，再依次检查本柱新终结笔和刚确认的在途笔。两个方向独立记录。若本柱击穿反向边界，先销毁对应脱离态再判断回调。新脱离使用新编号，每个编号至多消费一次。
- 三买条件默认取 `delta=0.0`、`[0.382, 0.618]`。构造器可用关键字 `delta`、`f_lo`、`f_hi` 指定，分别实例化以隔离消费状态。正容差需调用 `update(bar, atr14=...)` 传入当柱已知值，缺失时不触发。
- 每个持仓独立保存 `TrailGuard`。`advance` 返回收盘后新状态，`next_stop` 计算下一根止损，仅启用美股 A1 时传入 `a1_entry_atr`。当前阶段仅校验数值和状态，旧止损先判及实际撮合时序留待阶段 2 接入验证。

### 后续阶段边界

第 5 节其余三条命令依赖尚不存在的 `backtest/run_fib_chan_phase1_cert.py` 与 `backtest/test_fib_chan_phase1_cert.py`。按本轮仅限阶段 1 的要求，未执行生成、认证专项单测或 `--verify`，未创建占位脚本、回测结果或终审报告。

## 2026-12-27 · P2 第 1 轮 · 双基线、覆盖率与实验引擎

依据冻结版 `01_SPEC.md` 第 1、3、4、5 节及 `03_AUDIT_P1_R1.md` 的放行结论。在 `feat/fib-chan-phase1` 工作树内实施，保留原有 P1 文件及交接记录。

### 本轮文件

| 路径 | 变动及用途 |
| --- | --- |
| `backtest/run_fib_chan_phase1_cert.py` | 新增。严格加载与指纹、按收盘切片、两套基线与联合独立建账、实验参数和对照、干预统计、前六条红线、阶段生成与校验 |
| `backtest/test_fib_chan_phase1_cert.py` | 新增。基准逐日比对、五截点独立重载、风险上限、交易时序、来源隔离、门禁及损坏缓存对抗 |
| `docs/dev_loop/20261227_fib_chan_research/02_HANDOFF.md` | 追加本节 |

生成命令另写可再生的本地缓存 `backtest/__pycache__/fib_chan_p2.json`，已由仓库忽略。缓存包含 124 份 CSV 和 1 份美股元数据清单的 SHA-256、双基线及 24 组配对中心的门禁市场统计。未创建阶段 3 的正式结果或终审报告，未运行 5,000 次压测，未签发。禁改目录和基准源码保持原样，未推送、打标签、合并、部署或下单。

### 复现与取值约定

- 基线在各自窗口从头建账。美股分别对照 `run_clean_us` 与 `run_us_a1_h1(a1_cap_mult=1.5)`，加密两段对照 `run_clean_crypto`。联合按洁净室口径拼接独立样本外段和主段，再调用 `run_clean_joint`。六单腿逐日净值、交易数、熔断次数，加密 4 小时净值及四联合净值、再平衡次数完全相等。关闭原始降档与熔断后的两池收益日历均为 2,159 日。
- 美股截点为 2012-12-31 和 2022-06-30，重建宏观及年度成交额选池。加密按 UTC 收盘时间截取，23:59 包含该分钟末，2024-06-15 12:00 仅纳入截至 11:59:59.999 的 4 小时柱。未结束的 UTC 日在聚合前排除。逐项比较时间轴、快照、信号、入场与退出、拒单、核心仓流水、持仓状态和净值，日内净值按同一已收盘前缀重算。
- 复用洁净室与 `run_dir3_cta_cert.py` 的原生信号、交易及资金费函数。美股三买仅做多，沿用 A 引擎、宏观、预热、行业与年度选池限制。加密三买三卖沿用 DC 执行、周末过滤和同向槽位。两者均标记 `CHAN_3BUY`，原生优先，同标的不加仓。加密信号内部按开盘标签索引，订单的 `signal_time` 记录确认收盘时刻。赢家仅统计原生窗口归一化净损益。
- 先算动态风险与实验系数，再执行降档后的上限，最后应用名义和现金约束。原生乘除顺序下，成交数量反算风险百分比的正向浮点尾差实测最大约 `3.47e-18`。纯基线与未受影响市场保留原生顺序以实现零误差。实验影响市场所有订单均对预算与实际数量反算值执行严格上限，必要时向零方向取相邻浮点值。截断次数统计成交中理论百分比超过上限的笔数。
- 实际干预按标的和成交时点去重。风险倾斜仅计实际压低成交额的交易，结构止损按实际替换且成交统计，追踪按持仓首次消费统计。拒单和零权重未成交不计独立成交生命周期。成熟度按 3、4–5、至少 6 笔分组，规格未定的高度分档采用小于 1、1 至不足 2、至少 2 倍 ATR。
- `Study.case` 支持单项回放、邻点、摩擦及攻守判定。高摩擦和去偏差沿用增长前沿的受影响单腿门槛，邻点两池按第 1 条短窗标准计票。固定缩放按对应引擎应用。阶段缓存只生成双基线和中心覆盖率。`--verify` 检查内容校验和、数据指纹、字段完整性、重复键、非有限值、日期及样本门禁。独立重算全部增量、赢家、邻点及七项裁决属于阶段 3。

### 主基线中心覆盖率

下表仅列 `BASE_A1` 下实际干预的独立交易笔数。横线表示不考核该市场。10 个正式中心有 4 个达到门槛，两个探索中心均不足。

| 实验 | 范围 | Q4_NEW34 | PIT_TOP30_27Y | CORE6 | 样本门禁 |
| --- | --- | ---: | ---: | ---: | --- |
| `A_ZS_SL` | 双市场 | 3 | 15 | 9 | 证据不足 |
| `A_ZS_SL` | 仅加密 | — | — | 9 | 证据不足 |
| `A_ZS_SL` | 仅美股 | 3 | 15 | — | 证据不足 |
| `A_ZS_TILT` | 双市场 | 214 | 254 | 277 | 达到 |
| `A_ZS_TILT` | 仅加密 | — | — | 277 | 达到 |
| `A_ZS_TILT` | 仅美股 | 214 | 254 | — | 达到 |
| `B_FIB_3BUY` | 仅加密 | — | — | 9 | 证据不足 |
| `B_FIB_3BUY` | 仅美股 | 8 | 33 | — | 证据不足 |
| `C_TRAIL_GUARD` | 双市场 | 0 | 5 | 0 | 证据不足 |
| `C_TRAIL_GUARD` | 仅加密 | — | — | 0 | 证据不足 |
| `C_TRAIL_GUARD` | 仅美股 | 0 | 5 | — | 证据不足 |
| `D_V6_FIB_TILT` | 仅加密 | — | — | 297 | 达到 |

### 本轮实测命令和输出

工作树根目录执行，以下四条命令退出码均为 0。P1 回归 74 项、P2 专项 57 项，均无跳过、无失败。

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py -v
& $py backtest/run_fib_chan_phase1_cert.py
& $py -m pytest backtest/test_fib_chan_phase1_cert.py -v
& $py backtest/run_fib_chan_phase1_cert.py --verify
```

<details>
<summary>第 1 条命令的完整输出</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_fib_chan_research
collecting ... collected 74 items

backtest/test_chan_fib_core.py::test_empty_single_flat_and_equal PASSED  [  1%]
backtest/test_chan_fib_core.py::test_up_nested_inside_outside_and_ties PASSED [  2%]
backtest/test_chan_fib_core.py::test_down_nested_inside_outside_and_ties PASSED [  4%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[1-TOP] PASSED [  5%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[-1-BOTTOM] PASSED [  6%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-2-False] PASSED [  8%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-3-True] PASSED [  9%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-4-True] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-3-False] PASSED [ 12%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-4-True] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[-1] PASSED [ 16%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[1] PASSED [ 17%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[-1] PASSED [ 18%]
backtest/test_chan_fib_core.py::test_invalid_merged_intermediate_blocks_reversal_and_extension[1] PASSED [ 20%]
backtest/test_chan_fib_core.py::test_invalid_merged_intermediate_blocks_reversal_and_extension[-1] PASSED [ 21%]
backtest/test_chan_fib_core.py::test_interval_ignores_raw_wick_removed_by_merge PASSED [ 22%]
backtest/test_chan_fib_core.py::test_zero_width_does_not_create_zone_then_sliding_window_birth PASSED [ 24%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[1] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[-1] PASSED [ 27%]
backtest/test_chan_fib_core.py::test_reentry_discards_candidates_and_old_departure PASSED [ 28%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[1] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[-1] PASSED [ 31%]
backtest/test_chan_fib_core.py::test_outside_zero_width_rolls_forward_and_restarts_both_directions PASSED [ 32%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[1] PASSED [ 33%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[-1] PASSED [ 35%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[1] PASSED [ 36%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[-1] PASSED [ 37%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[1] PASSED [ 39%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[-1] PASSED [ 40%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[1] PASSED [ 41%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[-1] PASSED [ 43%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[1] PASSED [ 44%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[-1] PASSED [ 45%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[1] PASSED [ 47%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[-1] PASSED [ 48%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[1] PASSED [ 50%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[-1] PASSED [ 51%]
backtest/test_chan_fib_core.py::test_macd_sma_seed_signal_warmup_and_zero_area PASSED [ 52%]
backtest/test_chan_fib_core.py::test_macd_custom_periods_seed_nonconstant_and_sparse_indices PASSED [ 54%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[1] PASSED [ 55%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[-1] PASSED [ 56%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[1] PASSED [ 58%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[-1] PASSED [ 59%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[1] PASSED [ 60%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[-1] PASSED [ 62%]
backtest/test_chan_fib_core.py::test_all_prefixes_extreme_future_and_immutable_publication PASSED [ 63%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-open] PASSED [ 64%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-high] PASSED [ 66%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-low] PASSED [ 67%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-close] PASSED [ 68%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-open] PASSED [ 70%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-high] PASSED [ 71%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-low] PASSED [ 72%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-close] PASSED [ 74%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-open] PASSED [ 75%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-high] PASSED [ 77%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-low] PASSED [ 78%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-close] PASSED [ 79%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-open] PASSED [ 81%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-high] PASSED [ 82%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-low] PASSED [ 83%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-close] PASSED [ 85%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change0] PASSED [ 86%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change1] PASSED [ 87%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change2] PASSED [ 89%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change3] PASSED [ 90%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change4] PASSED [ 91%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change5] PASSED [ 93%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change6] PASSED [ 94%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change7] PASSED [ 95%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change8] PASSED [ 97%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change9] PASSED [ 98%]
backtest/test_chan_fib_core.py::test_string_timestamp_strict_order_and_gaps_without_synthetic_bars PASSED [100%]

============================= 74 passed in 0.13s ==============================
```

</details>

<details>
<summary>第 2 条命令的完整输出</summary>

```text
阶段2 生成并校验通过 基线=2 配对中心=24 输入指纹=125 逐日复现误差=0.0 未签发
```

</details>

<details>
<summary>第 3 条命令的完整输出</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_fib_chan_research
collecting ... collected 57 items

backtest/test_fib_chan_phase1_cert.py::test_us_reference[Q4_NEW34-BASE] PASSED [  1%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[Q4_NEW34-BASE_A1] PASSED [  3%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[CRASHED_50-BASE] PASSED [  5%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[CRASHED_50-BASE_A1] PASSED [  7%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[LEGACY_27Y-BASE] PASSED [  8%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[LEGACY_27Y-BASE_A1] PASSED [ 10%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[PIT_TOP30_27Y-BASE] PASSED [ 12%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[PIT_TOP30_27Y-BASE_A1] PASSED [ 14%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[main-BASE] PASSED [ 15%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[main-BASE_A1] PASSED [ 17%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[oos-BASE] PASSED [ 19%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[oos-BASE_A1] PASSED [ 21%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_59-BASE] PASSED [ 22%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_59-BASE_A1] PASSED [ 24%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_59-BASE] PASSED [ 26%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_59-BASE_A1] PASSED [ 28%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_89-BASE] PASSED [ 29%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_89-BASE_A1] PASSED [ 31%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_89-BASE] PASSED [ 33%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_89-BASE_A1] PASSED [ 35%]
backtest/test_fib_chan_phase1_cert.py::test_us_physical_cut_including_macro_pit[2012-12-31] PASSED [ 36%]
backtest/test_fib_chan_phase1_cert.py::test_us_physical_cut_including_macro_pit[2022-06-30] PASSED [ 38%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2023-06-30 23:59] PASSED [ 40%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-12-31 23:59] PASSED [ 42%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-06-15 12:00] PASSED [ 43%]
backtest/test_fib_chan_phase1_cert.py::test_frozen_grid_and_controls PASSED [ 45%]
backtest/test_fib_chan_phase1_cert.py::test_input_files_and_missing_file PASSED [ 47%]
backtest/test_fib_chan_phase1_cert.py::test_raw_calendar PASSED          [ 49%]
backtest/test_fib_chan_phase1_cert.py::test_center_end_to_end_without_stress PASSED [ 50%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-A-0.0175] PASSED [ 52%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-DC-0.0143] PASSED [ 54%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-V6-0.0143] PASSED [ 56%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-A-0.0175] PASSED [ 57%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-DC-0.0143] PASSED [ 59%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-V6-0.0143] PASSED [ 61%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-A-0.0175] PASSED [ 63%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-DC-0.0143] PASSED [ 64%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-V6-0.0143] PASSED [ 66%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[Q4_NEW34] PASSED [ 68%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[PIT_TOP30_27Y] PASSED [ 70%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[CORE6] PASSED [ 71%]
backtest/test_fib_chan_phase1_cert.py::test_gap_rejection_stop_buffer_and_fixed_qty[1] PASSED [ 73%]
backtest/test_fib_chan_phase1_cert.py::test_gap_rejection_stop_buffer_and_fixed_qty[-1] PASSED [ 75%]
backtest/test_fib_chan_phase1_cert.py::test_three_buy_native_priority_and_no_pyramiding[1] PASSED [ 77%]
backtest/test_fib_chan_phase1_cert.py::test_three_buy_native_priority_and_no_pyramiding[-1] PASSED [ 78%]
backtest/test_fib_chan_phase1_cert.py::test_winner_protection_excludes_displaced_native PASSED [ 80%]
backtest/test_fib_chan_phase1_cert.py::test_legacy_v6_dc_isolation_and_tilt_boundaries[1] PASSED [ 82%]
backtest/test_fib_chan_phase1_cert.py::test_legacy_v6_dc_isolation_and_tilt_boundaries[-1] PASSED [ 84%]
backtest/test_fib_chan_phase1_cert.py::test_stop_precedes_tp_on_crypto_entry[1] PASSED [ 85%]
backtest/test_fib_chan_phase1_cert.py::test_stop_precedes_tp_on_crypto_entry[-1] PASSED [ 87%]
backtest/test_fib_chan_phase1_cert.py::test_guard_single_lifecycle_us_entry_exclusion_and_a1 PASSED [ 89%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[us_only] PASSED [ 91%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[cr_only] PASSED [ 92%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[both] PASSED [ 94%]
backtest/test_fib_chan_phase1_cert.py::test_unrounded_redlines_plateau_and_no_signature[False] PASSED [ 96%]
backtest/test_fib_chan_phase1_cert.py::test_unrounded_redlines_plateau_and_no_signature[True] PASSED [ 98%]
backtest/test_fib_chan_phase1_cert.py::test_corrupt_json_rejected PASSED [100%]

======================== 57 passed in 79.99s (0:01:19) ========================
```

</details>

<details>
<summary>第 4 条命令的完整输出</summary>

```text
阶段2 校验通过 基线=2 配对中心=24 输入指纹=125 未签发
```

</details>

开发中首次执行部分专项用例时，输出 `1 failed, 27 passed in 58.50s`。日内前缀预期误纳 12:00 刚开盘的柱，已按开盘标签和实际收盘时刻分别比较。另执行 `& $py -m pytest backtest/test_fib_chan_phase1_cert.py -q -k "not reference and not physical and not raw_calendar and not corrupt and not input_files"`，首次为 `4 failed, 21 passed, 28 deselected in 0.34s`，构造样例传入已加工订单使原生信号字段重复，改用 `d.Signal` 后为 `25 passed, 28 deselected in 0.16s`。全套专项随后为 `54 passed in 75.09s (0:01:15)`。增加三个门禁市场逐笔风险反算检查后重新生成、执行专项与校验，最终结果见上。

## 2026-12-27 · P3 第 1 轮 · 全量结果与独立复核

按冻结规格第 5 节与 `03_AUDIT_P2_R1.md` 放行范围，在 `feat/fib-chan-phase1` 的 `d86ed30` 基线上完成。**4 条验收命令退出码均为 0，合计 136 项通过，无跳过。** 主基线下 10 项正式实验有 4 项未通过、6 项证据不足。2 项探索均证据不足。无可签发候选。

### 本轮文件

| 路径 | 变动 |
| --- | --- |
| `backtest/run_fib_chan_phase1_cert.py` | 续接 P2 入口，新增全量矩阵、市场回放复用、共享索引压测、独立重算与严格校验。原阶段缓存校验保留为 `verify_cache` |
| `backtest/test_fib_chan_phase1_cert.py` | 原阶段缓存测试改用对应入口。增加 5 项矩阵、压测、门禁、赢家排序及损坏裁决对抗测试 |
| `backtest/results_fib_chan_phase1_cert.json` | 新增未舍入回放证据、125 个输入指纹、双基线、242 个配对模型、收益序列、赢家窗口损益、增量和裁决 |
| `docs/fib_chan_phase1_cert_20261227.md` | 根据本轮正式结果编制中文终审报告，含主裁决、两池压测、风险与拆分、成熟度、等宽对照、老笔、参数明细、TradingView 看盘需求 |
| `docs/dev_loop/20261227_fib_chan_research/02_HANDOFF.md` | 追加本轮记录，保留前两阶段内容 |

### 实测命令与原始输出

工作树根目录运行。终端输出编码设为 UTF-8，生成与专项测试使用独立进程，专项测试不读取正在生成的结果。

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py -v
& $py backtest/run_fib_chan_phase1_cert.py
& $py -m pytest backtest/test_fib_chan_phase1_cert.py -v
& $py backtest/run_fib_chan_phase1_cert.py --verify
```

<details>
<summary>第 1 条命令的完整输出，退出码 0</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_fib_chan_research
collecting ... collected 74 items

backtest/test_chan_fib_core.py::test_empty_single_flat_and_equal PASSED  [  1%]
backtest/test_chan_fib_core.py::test_up_nested_inside_outside_and_ties PASSED [  2%]
backtest/test_chan_fib_core.py::test_down_nested_inside_outside_and_ties PASSED [  4%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[1-TOP] PASSED [  5%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[-1-BOTTOM] PASSED [  6%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-2-False] PASSED [  8%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-3-True] PASSED [  9%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-4-True] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-3-False] PASSED [ 12%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-4-True] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[-1] PASSED [ 16%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[1] PASSED [ 17%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[-1] PASSED [ 18%]
backtest/test_chan_fib_core.py::test_invalid_merged_intermediate_blocks_reversal_and_extension[1] PASSED [ 20%]
backtest/test_chan_fib_core.py::test_invalid_merged_intermediate_blocks_reversal_and_extension[-1] PASSED [ 21%]
backtest/test_chan_fib_core.py::test_interval_ignores_raw_wick_removed_by_merge PASSED [ 22%]
backtest/test_chan_fib_core.py::test_zero_width_does_not_create_zone_then_sliding_window_birth PASSED [ 24%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[1] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[-1] PASSED [ 27%]
backtest/test_chan_fib_core.py::test_reentry_discards_candidates_and_old_departure PASSED [ 28%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[1] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[-1] PASSED [ 31%]
backtest/test_chan_fib_core.py::test_outside_zero_width_rolls_forward_and_restarts_both_directions PASSED [ 32%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[1] PASSED [ 33%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[-1] PASSED [ 35%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[1] PASSED [ 36%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[-1] PASSED [ 37%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[1] PASSED [ 39%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[-1] PASSED [ 40%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[1] PASSED [ 41%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[-1] PASSED [ 43%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[1] PASSED [ 44%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[-1] PASSED [ 45%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[1] PASSED [ 47%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[-1] PASSED [ 48%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[1] PASSED [ 50%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[-1] PASSED [ 51%]
backtest/test_chan_fib_core.py::test_macd_sma_seed_signal_warmup_and_zero_area PASSED [ 52%]
backtest/test_chan_fib_core.py::test_macd_custom_periods_seed_nonconstant_and_sparse_indices PASSED [ 54%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[1] PASSED [ 55%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[-1] PASSED [ 56%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[1] PASSED [ 58%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[-1] PASSED [ 59%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[1] PASSED [ 60%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[-1] PASSED [ 62%]
backtest/test_chan_fib_core.py::test_all_prefixes_extreme_future_and_immutable_publication PASSED [ 63%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-open] PASSED [ 64%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-high] PASSED [ 66%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-low] PASSED [ 67%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-close] PASSED [ 68%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-open] PASSED [ 70%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-high] PASSED [ 71%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-low] PASSED [ 72%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-close] PASSED [ 74%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-open] PASSED [ 75%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-high] PASSED [ 77%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-low] PASSED [ 78%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-close] PASSED [ 79%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-open] PASSED [ 81%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-high] PASSED [ 82%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-low] PASSED [ 83%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-close] PASSED [ 85%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change0] PASSED [ 86%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change1] PASSED [ 87%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change2] PASSED [ 89%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change3] PASSED [ 90%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change4] PASSED [ 91%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change5] PASSED [ 93%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change6] PASSED [ 94%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change7] PASSED [ 95%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change8] PASSED [ 97%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change9] PASSED [ 98%]
backtest/test_chan_fib_core.py::test_string_timestamp_strict_order_and_gaps_without_synthetic_bars PASSED [100%]

============================= 74 passed in 0.11s ==============================
```

</details>

<details>
<summary>第 2 条命令的完整输出，退出码 0</summary>

```text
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
回放完成，开始共享索引耦合压测
全量生成完成
模型配对 242 中心 24 每池路径 5000 输入指纹 125
BASE_A1/D_V6_FIB_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/us_only No-Go
BASE_A1/A_ZS_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/both No-Go
BASE_A1/A_ZS_SL/us_only 证据不足
BASE_A1/A_ZS_SL/cr_only 证据不足
BASE_A1/A_ZS_SL/both 证据不足
BASE_A1/C_TRAIL_GUARD/us_only 证据不足
BASE_A1/C_TRAIL_GUARD/cr_only 证据不足
BASE_A1/C_TRAIL_GUARD/both 证据不足
BASE_A1/B_FIB_3BUY/us_only 证据不足
BASE_A1/B_FIB_3BUY/cr_only 证据不足
```

</details>

<details>
<summary>第 3 条命令的完整输出，退出码 0</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_fib_chan_research
collecting ... collected 62 items

backtest/test_fib_chan_phase1_cert.py::test_us_reference[Q4_NEW34-BASE] PASSED [  1%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[Q4_NEW34-BASE_A1] PASSED [  3%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[CRASHED_50-BASE] PASSED [  4%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[CRASHED_50-BASE_A1] PASSED [  6%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[LEGACY_27Y-BASE] PASSED [  8%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[LEGACY_27Y-BASE_A1] PASSED [  9%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[PIT_TOP30_27Y-BASE] PASSED [ 11%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[PIT_TOP30_27Y-BASE_A1] PASSED [ 12%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[main-BASE] PASSED [ 14%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[main-BASE_A1] PASSED [ 16%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[oos-BASE] PASSED [ 17%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[oos-BASE_A1] PASSED [ 19%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_59-BASE] PASSED [ 20%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_59-BASE_A1] PASSED [ 22%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_59-BASE] PASSED [ 24%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_59-BASE_A1] PASSED [ 25%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_89-BASE] PASSED [ 27%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_89-BASE_A1] PASSED [ 29%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_89-BASE] PASSED [ 30%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_89-BASE_A1] PASSED [ 32%]
backtest/test_fib_chan_phase1_cert.py::test_us_physical_cut_including_macro_pit[2012-12-31] PASSED [ 33%]
backtest/test_fib_chan_phase1_cert.py::test_us_physical_cut_including_macro_pit[2022-06-30] PASSED [ 35%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2023-06-30 23:59] PASSED [ 37%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-12-31 23:59] PASSED [ 38%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-06-15 12:00] PASSED [ 40%]
backtest/test_fib_chan_phase1_cert.py::test_frozen_grid_and_controls PASSED [ 41%]
backtest/test_fib_chan_phase1_cert.py::test_input_files_and_missing_file PASSED [ 43%]
backtest/test_fib_chan_phase1_cert.py::test_raw_calendar PASSED          [ 45%]
backtest/test_fib_chan_phase1_cert.py::test_center_end_to_end_without_stress PASSED [ 46%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-A-0.0175] PASSED [ 48%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-DC-0.0143] PASSED [ 50%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-V6-0.0143] PASSED [ 51%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-A-0.0175] PASSED [ 53%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-DC-0.0143] PASSED [ 54%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-V6-0.0143] PASSED [ 56%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-A-0.0175] PASSED [ 58%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-DC-0.0143] PASSED [ 59%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-V6-0.0143] PASSED [ 61%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[Q4_NEW34] PASSED [ 62%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[PIT_TOP30_27Y] PASSED [ 64%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[CORE6] PASSED [ 66%]
backtest/test_fib_chan_phase1_cert.py::test_gap_rejection_stop_buffer_and_fixed_qty[1] PASSED [ 67%]
backtest/test_fib_chan_phase1_cert.py::test_gap_rejection_stop_buffer_and_fixed_qty[-1] PASSED [ 69%]
backtest/test_fib_chan_phase1_cert.py::test_three_buy_native_priority_and_no_pyramiding[1] PASSED [ 70%]
backtest/test_fib_chan_phase1_cert.py::test_three_buy_native_priority_and_no_pyramiding[-1] PASSED [ 72%]
backtest/test_fib_chan_phase1_cert.py::test_winner_protection_excludes_displaced_native PASSED [ 74%]
backtest/test_fib_chan_phase1_cert.py::test_legacy_v6_dc_isolation_and_tilt_boundaries[1] PASSED [ 75%]
backtest/test_fib_chan_phase1_cert.py::test_legacy_v6_dc_isolation_and_tilt_boundaries[-1] PASSED [ 77%]
backtest/test_fib_chan_phase1_cert.py::test_stop_precedes_tp_on_crypto_entry[1] PASSED [ 79%]
backtest/test_fib_chan_phase1_cert.py::test_stop_precedes_tp_on_crypto_entry[-1] PASSED [ 80%]
backtest/test_fib_chan_phase1_cert.py::test_guard_single_lifecycle_us_entry_exclusion_and_a1 PASSED [ 82%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[us_only] PASSED [ 83%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[cr_only] PASSED [ 85%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[both] PASSED [ 87%]
backtest/test_fib_chan_phase1_cert.py::test_unrounded_redlines_plateau_and_no_signature[False] PASSED [ 88%]
backtest/test_fib_chan_phase1_cert.py::test_unrounded_redlines_plateau_and_no_signature[True] PASSED [ 90%]
backtest/test_fib_chan_phase1_cert.py::test_corrupt_json_rejected PASSED [ 91%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_registry_disjoint_and_complete PASSED [ 93%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_seven_gates_require_stress_and_neighbor_votes[False] PASSED [ 95%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_seven_gates_require_stress_and_neighbor_votes[True] PASSED [ 96%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_recomputes_top_k_from_native_ranking PASSED [ 98%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_rejects_duplicate_keys_nonfinite_and_tampered_decisions PASSED [100%]

======================== 62 passed in 94.91s (0:01:34) ========================
```

</details>

<details>
<summary>第 4 条命令的完整输出，退出码 0</summary>

```text
独立复核通过
模型配对 242 中心 24 每池路径 5000 输入指纹 125
BASE_A1/D_V6_FIB_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/us_only No-Go
BASE_A1/A_ZS_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/both No-Go
BASE_A1/A_ZS_SL/us_only 证据不足
BASE_A1/A_ZS_SL/cr_only 证据不足
BASE_A1/A_ZS_SL/both 证据不足
BASE_A1/C_TRAIL_GUARD/us_only 证据不足
BASE_A1/C_TRAIL_GUARD/cr_only 证据不足
BASE_A1/C_TRAIL_GUARD/both 证据不足
BASE_A1/B_FIB_3BUY/us_only 证据不足
BASE_A1/B_FIB_3BUY/cr_only 证据不足
```

</details>

开发中还运行 `& $py -m pytest backtest/test_fib_chan_phase1_cert.py -k phase3 -q`，输出 `5 passed, 57 deselected in 0.24s`。额外以 `& $py -` 运行以下内存破坏测试。过期指纹、缺失候选两例同时重算输入校验和，确保校验能发现结构与源数据不符。未覆盖磁盘正式文件。

<details>
<summary>内存破坏测试与实际输出</summary>

```python
from backtest.run_fib_chan_phase1_cert import *
from types import SimpleNamespace
doc=json.loads(RESULT.read_text(encoding='utf-8'))
data=doc['inputs']
k=case_id(paired(CENTERS[TILT],BASE_A1))
def reject(label, obj):
    try:
        verify(SimpleNamespace(read_text=lambda encoding: json.dumps(obj)))
    except ValueError as exc:
        print(label, str(exc),flush=True)
    else:
        raise AssertionError(label)
for label,key,new in [('过期指纹','fingerprints',{}),('缺失实验','trials',{a:b for a,b in data['trials'].items() if a != k})]:
    alt={**data,key:new}
    reject(label,{**doc,'inputs':alt,'inputs_sha256':digest(alt)})
doc['results']['verdicts'][k]['attack']['votes']+=1
reject('修改票数',doc)
```

```text
过期指纹 原始数据指纹已变
缺失实验 实验缺项或重复
修改票数 独立重算不符
```

</details>

### 口径、遗留假设与审计边界

- 基线与全部 24 个配对中心执行两池 5,000 路耦合压测与相应高摩擦测试。148 个邻点和 70 个对照均回放六单腿、四联合窗口。邻点仅按两池短窗计票，拆分与敏感性不投票。两套基线分别继承 A1 开关，第 5 条一律固定主基线原生赢家。第 6 条要求中心其余六项通过且邻点达票。
- 沿用 P2 的市场级独立建账、风险上限、成交干预计数及分档。完全相同市场输入和参数按市场复用，未受影响市场直接取对应基线腿并核对净值指纹。加密腿不受 A1 开关影响。压测输入均关闭原始降档与熔断，复用同一组索引。同一逐日收益输入只模拟一次。
- 年化与回撤变化以百分点计，胜率、平局率、熔断概率变化和赢家损伤在 JSON 中存小数。压测严格比较路径终值，试验市场反算风险上限与原生乘法顺序产生的浮点尾差可改变平局计数，极小差异不应解读成经济优势。详见报告第五节。
- `--verify` 读取当前数据指纹，核验完整注册表和证据，再从未舍入输入重算增量、主基线前 5% 排序及窗口合计损伤、票数、共享路径和整套裁决。候选窗口净损益来自生成阶段的原生逐柱流水。复核不从 CSV 重新撮合或重新构造窗口内逐笔损益。全量重放使用生成命令，报告为本次输出的单独归档。
- 禁改目录、P1 源码及洁净室基准保持原样，未执行推送、打标签、合并、远程部署或实盘操作。

## 第四阶段定向返工 · 第 2 轮 · P1-01

本轮按 §2.4 v2.1 修复成笔永久死锁。R1 旧数据仅用于前后对照，研究裁决以本轮重跑为准。未修改 P2-01、P2-02、P3-01，未改交易规则、生产文件或禁改目录，未推送、合并、打标签或部署。

### 修改清单

- `backtest/chan_fib_core.py` 同向严格更极端即替换首锚或延伸在途笔。反向只检查合并柱间距和严格方向，移除区间极值约束，保留确认时刻和不可变快照。
- `backtest/test_chan_fib_core.py` 覆盖间距 3、4 的多空镜像双边越界与短尖刺后区间反转，修订旧规则关联断言，新增 BTCUSDT 4 小时全前缀回归。
- `backtest/run_fib_chan_phase1_cert.py` 在 `inputs.liveness` 记录逐标的、逐池活性及停滞。生成和 `--verify` 都从原始行情重算并校验。
- `backtest/test_fib_chan_phase1_cert.py` 检查八组活性、模拟被阻断的延伸及反转、补测老笔五截点，并让结构止损样本断言按实际干预笔数校验既有门槛。
- `backtest/results_fib_chan_phase1_cert.json` 全量重放并重算压测、票数与裁决。
- `docs/fib_chan_phase1_cert_20261227.md` 更新结果表和结论，新增状态机活性与停滞诊断。
- `docs/dev_loop/20261227_fib_chan_research/02_HANDOFF.md` 追加本轮交接。

### 销项依据

BTCUSDT 4 小时行情的 2021-01-23 至 25 日触发段已恢复延伸和反转。至 2026-12-03，新笔终结笔数由 11 增至 1,300，老笔由 20 增至 1,001，末次中枢编号分别为 97 和 77。两个间距各检查 12,973 个前缀，逐个快照严格相等。2021 至 2026 年每年均有终结笔和新生中枢。美股两截点、加密三截点物理截断后，结构、信号、订单、持仓及净值前缀严格一致，最大净值差为 0.0。

四池新老笔八组均为零死锁。按新笔、老笔顺序，Q4_NEW34（34 个标的）最长停滞 84、86 日柱，PIT_TOP30_27Y（99 个）为 84、95 日柱，CORE6（6 个）为 57、60 根 4 小时柱，OOS6（6 个）为 49、71 根 4 小时柱。各组终结笔最小值与中位数见[终审报告](../../fib_chan_phase1_cert_20261227.md#状态机活性与停滞诊断)。

两套基线复现误差均为 0.0。242 个模型配对、24 个中心、每池 5,000 条路径重跑并独立复核通过。按 Q4、PIT、CORE6 顺序，结构止损干预数从 3、15、9 变为 31、51、125，背驰追踪从 0、5、0 变为 81、118、161。10 个正式实验从 4 个未通过、6 个证据不足变为 10 个均未通过。双市场结构止损两池短窗年化分别提高 3.677、2.730 个百分点，但 Q4 回撤扩大 1.179 个百分点，PIT 压测胜率仅 77.78%。两个三买探索组均转为仅对照。P1-01 本轮实现及自测完成，未产生可签发候选。

### 遗留假设与边界

- 规格未指定以等待多少柱判死锁。本轮以漏掉任一 v2.1 必须转移的事件即报错，另要求每个标的至少产生一笔终结笔。最长停滞按原始柱连续计数，含预热及首尾。各池独立统计，重叠标的不合并。活性结论仅覆盖冻结样本。
- BTC 前缀检查用单独的增量实例，每次只喂到本前缀末端，随即与全量历史逐字段比较。五个物理截点沿用原新笔实验，老笔补测美股中枢降权与加密 V6。
- 仍沿用原有撮合、干预统计和门禁口径。独立核验重算活性、收益增量、压测及裁决，未重新撮合所有订单。其他 R1 问题留待单独处理。

### 实测命令与输出

在工作树根目录复用主仓解释器。首次运行核心测试，首锚替换及脱离极值刷新两组多空用例还依赖旧区间限制。修订样本间距和合法反转预期后重跑。首次失败摘要如下。

```text
FAILED backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[1]
FAILED backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[-1]
FAILED backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[1]
FAILED backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[-1]
======================== 4 failed, 78 passed in 0.67s =========================
```

另执行 `& $py -m pytest backtest/test_fib_chan_phase1_cert.py -k liveness_detects -q`，结果为 `1 passed, 63 deselected in 0.18s`。以下为四条验收命令及最终实测输出。

```powershell
$py = "..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe"
& $py -m pytest backtest/test_chan_fib_core.py -v
& $py backtest/run_fib_chan_phase1_cert.py
& $py -m pytest backtest/test_fib_chan_phase1_cert.py -v
& $py backtest/run_fib_chan_phase1_cert.py --verify
```

<details>
<summary>第 1 条命令的完整输出，退出码 0</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_fib_chan_research
collecting ... collected 82 items

backtest/test_chan_fib_core.py::test_empty_single_flat_and_equal PASSED  [  1%]
backtest/test_chan_fib_core.py::test_up_nested_inside_outside_and_ties PASSED [  2%]
backtest/test_chan_fib_core.py::test_down_nested_inside_outside_and_ties PASSED [  3%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[1-TOP] PASSED [  4%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[-1-BOTTOM] PASSED [  6%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-2-False] PASSED [  7%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-3-True] PASSED [  8%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-4-True] PASSED [  9%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-3-False] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-4-True] PASSED [ 12%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[1] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[-1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[1] PASSED [ 15%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[-1] PASSED [ 17%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[3-1] PASSED [ 18%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[3--1] PASSED [ 19%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[4-1] PASSED [ 20%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[4--1] PASSED [ 21%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[3-1] PASSED [ 23%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[3--1] PASSED [ 24%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[4-1] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[4--1] PASSED [ 26%]
backtest/test_chan_fib_core.py::test_btc_4h_all_prefixes_remain_live[3-1300-97] PASSED [ 28%]
backtest/test_chan_fib_core.py::test_btc_4h_all_prefixes_remain_live[4-1001-77] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_interval_ignores_raw_wick_removed_by_merge PASSED [ 30%]
backtest/test_chan_fib_core.py::test_zero_width_does_not_create_zone_then_sliding_window_birth PASSED [ 31%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[1] PASSED [ 32%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[-1] PASSED [ 34%]
backtest/test_chan_fib_core.py::test_reentry_discards_candidates_and_old_departure PASSED [ 35%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[1] PASSED [ 36%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[-1] PASSED [ 37%]
backtest/test_chan_fib_core.py::test_outside_zero_width_rolls_forward_and_restarts_both_directions PASSED [ 39%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[1] PASSED [ 40%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[-1] PASSED [ 41%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[1] PASSED [ 42%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[-1] PASSED [ 43%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[1] PASSED [ 45%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[-1] PASSED [ 46%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[1] PASSED [ 47%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[-1] PASSED [ 48%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[1] PASSED [ 50%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[-1] PASSED [ 51%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[1] PASSED [ 52%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[-1] PASSED [ 53%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[1] PASSED [ 54%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[-1] PASSED [ 56%]
backtest/test_chan_fib_core.py::test_macd_sma_seed_signal_warmup_and_zero_area PASSED [ 57%]
backtest/test_chan_fib_core.py::test_macd_custom_periods_seed_nonconstant_and_sparse_indices PASSED [ 58%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[1] PASSED [ 59%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[-1] PASSED [ 60%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[1] PASSED [ 62%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[-1] PASSED [ 63%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[1] PASSED [ 64%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[-1] PASSED [ 65%]
backtest/test_chan_fib_core.py::test_all_prefixes_extreme_future_and_immutable_publication PASSED [ 67%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-open] PASSED [ 68%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-high] PASSED [ 69%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-low] PASSED [ 70%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-close] PASSED [ 71%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-open] PASSED [ 73%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-high] PASSED [ 74%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-low] PASSED [ 75%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-close] PASSED [ 76%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-open] PASSED [ 78%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-high] PASSED [ 79%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-low] PASSED [ 80%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-close] PASSED [ 81%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-open] PASSED [ 82%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-high] PASSED [ 84%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-low] PASSED [ 85%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-close] PASSED [ 86%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change0] PASSED [ 87%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change1] PASSED [ 89%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change2] PASSED [ 90%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change3] PASSED [ 91%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change4] PASSED [ 92%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change5] PASSED [ 93%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change6] PASSED [ 95%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change7] PASSED [ 96%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change8] PASSED [ 97%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change9] PASSED [ 98%]
backtest/test_chan_fib_core.py::test_string_timestamp_strict_order_and_gaps_without_synthetic_bars PASSED [100%]

============================= 82 passed in 0.57s ==============================
```

</details>

<details>
<summary>第 2 条命令的完整输出，退出码 0</summary>

```text
成笔活性检查通过，四池新老笔均无死锁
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
回放完成，开始共享索引耦合压测
全量生成完成
模型配对 242 中心 24 每池路径 5000 输入指纹 125
BASE_A1/D_V6_FIB_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/us_only No-Go
BASE_A1/A_ZS_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/both No-Go
BASE_A1/A_ZS_SL/us_only No-Go
BASE_A1/A_ZS_SL/cr_only No-Go
BASE_A1/A_ZS_SL/both No-Go
BASE_A1/C_TRAIL_GUARD/us_only No-Go
BASE_A1/C_TRAIL_GUARD/cr_only No-Go
BASE_A1/C_TRAIL_GUARD/both No-Go
BASE_A1/B_FIB_3BUY/us_only 仅对照
BASE_A1/B_FIB_3BUY/cr_only 仅对照
```

</details>

<details>
<summary>第 3 条命令的完整输出，退出码 0</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_fib_chan_research
collecting ... collected 64 items

backtest/test_fib_chan_phase1_cert.py::test_us_reference[Q4_NEW34-BASE] PASSED [  1%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[Q4_NEW34-BASE_A1] PASSED [  3%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[CRASHED_50-BASE] PASSED [  4%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[CRASHED_50-BASE_A1] PASSED [  6%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[LEGACY_27Y-BASE] PASSED [  7%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[LEGACY_27Y-BASE_A1] PASSED [  9%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[PIT_TOP30_27Y-BASE] PASSED [ 10%]
backtest/test_fib_chan_phase1_cert.py::test_us_reference[PIT_TOP30_27Y-BASE_A1] PASSED [ 12%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[main-BASE] PASSED [ 14%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[main-BASE_A1] PASSED [ 15%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[oos-BASE] PASSED [ 17%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_reference[oos-BASE_A1] PASSED [ 18%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_59-BASE] PASSED [ 20%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_59-BASE_A1] PASSED [ 21%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_59-BASE] PASSED [ 23%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_59-BASE_A1] PASSED [ 25%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_89-BASE] PASSED [ 26%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[Q4_89-BASE_A1] PASSED [ 28%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_89-BASE] PASSED [ 29%]
backtest/test_fib_chan_phase1_cert.py::test_joint_independent_reference[PIT_89-BASE_A1] PASSED [ 31%]
backtest/test_fib_chan_phase1_cert.py::test_us_physical_cut_including_macro_pit[2012-12-31] PASSED [ 32%]
backtest/test_fib_chan_phase1_cert.py::test_us_physical_cut_including_macro_pit[2022-06-30] PASSED [ 34%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2023-06-30 23:59] PASSED [ 35%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-12-31 23:59] PASSED [ 37%]
backtest/test_fib_chan_phase1_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-06-15 12:00] PASSED [ 39%]
backtest/test_fib_chan_phase1_cert.py::test_v21_all_symbol_liveness PASSED [ 40%]
backtest/test_fib_chan_phase1_cert.py::test_liveness_detects_blocked_extension_and_reversal PASSED [ 42%]
backtest/test_fib_chan_phase1_cert.py::test_frozen_grid_and_controls PASSED [ 43%]
backtest/test_fib_chan_phase1_cert.py::test_input_files_and_missing_file PASSED [ 45%]
backtest/test_fib_chan_phase1_cert.py::test_raw_calendar PASSED          [ 46%]
backtest/test_fib_chan_phase1_cert.py::test_center_end_to_end_without_stress PASSED [ 48%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-A-0.0175] PASSED [ 50%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-DC-0.0143] PASSED [ 51%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[1.0-V6-0.0143] PASSED [ 53%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-A-0.0175] PASSED [ 54%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-DC-0.0143] PASSED [ 56%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.65-V6-0.0143] PASSED [ 57%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-A-0.0175] PASSED [ 59%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-DC-0.0143] PASSED [ 60%]
backtest/test_fib_chan_phase1_cert.py::test_risk_order_and_caps[0.35-V6-0.0143] PASSED [ 62%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[Q4_NEW34] PASSED [ 64%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[PIT_TOP30_27Y] PASSED [ 65%]
backtest/test_fib_chan_phase1_cert.py::test_real_fills_never_exceed_cap[CORE6] PASSED [ 67%]
backtest/test_fib_chan_phase1_cert.py::test_gap_rejection_stop_buffer_and_fixed_qty[1] PASSED [ 68%]
backtest/test_fib_chan_phase1_cert.py::test_gap_rejection_stop_buffer_and_fixed_qty[-1] PASSED [ 70%]
backtest/test_fib_chan_phase1_cert.py::test_three_buy_native_priority_and_no_pyramiding[1] PASSED [ 71%]
backtest/test_fib_chan_phase1_cert.py::test_three_buy_native_priority_and_no_pyramiding[-1] PASSED [ 73%]
backtest/test_fib_chan_phase1_cert.py::test_winner_protection_excludes_displaced_native PASSED [ 75%]
backtest/test_fib_chan_phase1_cert.py::test_legacy_v6_dc_isolation_and_tilt_boundaries[1] PASSED [ 76%]
backtest/test_fib_chan_phase1_cert.py::test_legacy_v6_dc_isolation_and_tilt_boundaries[-1] PASSED [ 78%]
backtest/test_fib_chan_phase1_cert.py::test_stop_precedes_tp_on_crypto_entry[1] PASSED [ 79%]
backtest/test_fib_chan_phase1_cert.py::test_stop_precedes_tp_on_crypto_entry[-1] PASSED [ 81%]
backtest/test_fib_chan_phase1_cert.py::test_guard_single_lifecycle_us_entry_exclusion_and_a1 PASSED [ 82%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[us_only] PASSED [ 84%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[cr_only] PASSED [ 85%]
backtest/test_fib_chan_phase1_cert.py::test_sample_gate_19_20[both] PASSED [ 87%]
backtest/test_fib_chan_phase1_cert.py::test_unrounded_redlines_plateau_and_no_signature[False] PASSED [ 89%]
backtest/test_fib_chan_phase1_cert.py::test_unrounded_redlines_plateau_and_no_signature[True] PASSED [ 90%]
backtest/test_fib_chan_phase1_cert.py::test_corrupt_json_rejected PASSED [ 92%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_registry_disjoint_and_complete PASSED [ 93%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_seven_gates_require_stress_and_neighbor_votes[False] PASSED [ 95%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_seven_gates_require_stress_and_neighbor_votes[True] PASSED [ 96%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_recomputes_top_k_from_native_ranking PASSED [ 98%]
backtest/test_fib_chan_phase1_cert.py::test_phase3_rejects_duplicate_keys_nonfinite_and_tampered_decisions PASSED [100%]

======================= 64 passed in 125.47s (0:02:05) ========================
```

</details>

<details>
<summary>第 4 条命令的完整输出，退出码 0</summary>

```text
独立复核通过
模型配对 242 中心 24 每池路径 5000 输入指纹 125
BASE_A1/D_V6_FIB_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/us_only No-Go
BASE_A1/A_ZS_TILT/cr_only No-Go
BASE_A1/A_ZS_TILT/both No-Go
BASE_A1/A_ZS_SL/us_only No-Go
BASE_A1/A_ZS_SL/cr_only No-Go
BASE_A1/A_ZS_SL/both No-Go
BASE_A1/C_TRAIL_GUARD/us_only No-Go
BASE_A1/C_TRAIL_GUARD/cr_only No-Go
BASE_A1/C_TRAIL_GUARD/both No-Go
BASE_A1/B_FIB_3BUY/us_only 仅对照
BASE_A1/B_FIB_3BUY/cr_only 仅对照
```

</details>
