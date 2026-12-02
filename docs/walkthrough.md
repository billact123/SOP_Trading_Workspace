# Walkthrough：SOP v3 A/B 对比测试与 `[T1]` 误报消除验证

> [!NOTE]
> **环境完全隔离**：本次全部开发与实盘测试均在全新克隆布局 **[测试版3 (`DCIeXyPA`)](https://www.tradingview.com/chart/DCIeXyPA/)** 中进行。原 **[测试版2 (`BqVPeGYG`)](https://www.tradingview.com/chart/BqVPeGYG/)**、**[测试版1 (`CBlCWqMP`)](https://www.tradingview.com/chart/CBlCWqMP/)**、**[A股专用1 (`iLiJKsSb`)](https://www.tradingview.com/chart/iLiJKsSb/)**、`SOP_Resonance_Engine_v2` 源码及 4 条运行中的 `SOP v2.1` 服务器预警**均 100% 保持原样未动**。

---

## 一、交付产物清单

| 项目 | 位置 / 名称 | 核心特性 |
| :--- | :--- | :--- |
| **独立测试布局** | [测试版3 (`DCIeXyPA`)](https://www.tradingview.com/chart/DCIeXyPA/) | `OKX:BTCUSDT.P`（左 `4h` / 右 `1D`），已保存 (`All changes saved`)；默认显示 `SOP v3A 动量`，隐藏 `SOP v3B 结构` 与 `SOP Engine v2`，可随时点图例“眼睛”秒切对比 |
| **测试版 A 脚本** | [SOP_v3_TestA_动量双门槛.pine](file:///C:/Users/billl/.gemini/antigravity/brain/26e66637-f569-4bd2-bfb1-f70258aeab31/SOP_v3_TestA_动量双门槛.pine)<br>（TradingView：`SOP_v3_TestA_动量双门槛`） | **中期均线 + MACD-V 动量双门槛**：`close > EMA50` 且 (`EMA20 > EMA50` 或 `EMA50` 走平向上)，且 `MACD-V > 0`（金叉或 `>= 50` 向上）；多空对称，含 `彻底屏蔽 / 降级为 [T3]` 开关 |
| **测试版 B 脚本** | [SOP_v3_TestB_纯结构过滤.pine](file:///C:/Users/billl/.gemini/antigravity/brain/26e66637-f569-4bd2-bfb1-f70258aeab31/SOP_v3_TestB_纯结构过滤.pine)<br>（TradingView：`SOP_v3_TestB_纯结构过滤`） | **纯均线斜率 + 拒绝下降高点结构**：`close > EMA20 > EMA50` 且 `EMA20` 向上，且不处于未突破前高的 Lower High 结构（Pivot `3/2`）；多空对称，含 `彻底屏蔽 / 降级为 [T3]` 开关 |

![测试版3 保存总览](C:/Users/billl/.gemini/antigravity/brain/26e66637-f569-4bd2-bfb1-f70258aeab31/test3_verified_overview.png)

---

## 二、实盘 A/B 对比验收结果（`OKX:BTCUSDT.P`，`加密 (4H/1D)` 预设）

在您原红框区域与前后主升/主跌波段上的实测结果对比如下：

| 验收测试点 | 原版 `SOP Engine v2` | **Test A（`SOP v3A 动量`）** | **Test B（`SOP v3B 结构`）** |
| :--- | :--- | :--- | :--- |
| **红框误报 1：`10月11日` (`$83,716`)** | ❌ 触发 `[T1] SOP A多 ★3` | ✅ **已拦掉**（彻底屏蔽） | ✅ **已拦掉**（彻底屏蔽） |
| **红框误报 2：`11月04日` (`$80,466`)** | ❌ 触发 `[T1] SOP A多 ★4` | ✅ **已拦掉**（`降级为 [T3]` 时可转为橙色 `[T3] SOP A降级(趋势转弱)`） | ✅ **已拦掉** |
| **防误杀 1：`1D` 9 月下旬真实启动波段（`$73.7k -> $87.5k`）** | ✅ `[T1] SOP A+R共振多 ★4` (`SL 73702.6 \| TP1 93789.8`) | ⚠️ **被过度过滤**（转成 `[T3]` 降级；因当时 `MACD-V` 刚翻正尚未过金叉/`+50`） | ✅ **完整保留 `[T1] SOP A+R共振多 ★4`** |
| **防误杀 2：`4H` 11 月 24 日顺势高空波段（`$65.3k -> $56k`）** | ✅ `[T1] SOP A+R共振空 ★3` (`SL 65327.7 \| TP1 51261.4`) | ⚠️ **被过度过滤**（因反抽高点拐头初期 `MACD-V` 滞后尚未跌破零轴） | ✅ **完整保留 `[T1] SOP A+R共振空 ★3`** |
| **底部 `[T2]` / `[T3]` 信号（`4H` 挤压空、`1D` 恐慌反抽）** | ✅ 正常 | ✅ 正常 | ✅ 正常 |
| **编译与运行报错** | 0 报错 | ✅ **0 编译/运行报错** | ✅ **0 编译/运行报错** |

---

## 三、直观对比结论与使用指引

> [!TIP]
> **初步实测结论**：在 `OKX:BTCUSDT.P` 的 **`1D` 与 `4H`** 双周期对比中，**`Test B（SOP v3B 结构）` 表现明显更优**：
> - 它同时干掉了 `10/11` 与 `11/04` 两笔假 `[T1]` 多头；
> - 又因为不卡 `MACD-V` 零轴滞后，**完整保住了 9 月 `1D` 真启动买点（`★4`）和 11 月 24 日 `4H` 真高空卖点（`★3`）**。
>
> 而 `Test A（动量双门槛）` 防假信号极严，但在大反转刚启动的 1–2 根 K 线上会因 `MACD-V` 仍滞后于零轴而漏掉部分早期 `[T1]` 机会。

### 如何在「测试版3」里亲自对比切换？
1. **一键切换 A / B**：在 [测试版3 (`DCIeXyPA`)](https://www.tradingview.com/chart/DCIeXyPA/) 左/右图图例栏，只需交替点击 **`SOP v3A 动量`** 和 **`SOP v3B 结构`** 旁边的 **小眼睛（显示/隐藏）**，即可原地对比两套方案在任意币种、美股上的历史表现。
2. **查看“哪些信号被拦截了”**：点开任一测试版的设置（齿轮）-> 第 2 组 **`被拦截 [T1] 信号处理`** -> 从 `彻底屏蔽` 切为 **`降级为 [T3]`**，图上会立刻用橙色标出原本被拦截掉的位置。
3. **拍板升级**：当您对比完其他标的（如 `SOLUSDT.P`、`NVDA`、`QQQ`）并选定最终胜出版本后，告诉我 **选 A 还是选 B（或微调参数）**，我即可为您正式合并升级到 **`测试版2`** 并同步刷新 4 条预警。

---

## 四、2026-12-01 ~ 02 A+B 止血纠偏、回测勘误与统一收尾

### 1. Phase A-1：回测脚本 1 根错位 Bug 修复与零未来函数重算
- 修复 [run_backtest.mjs](file:///C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/backtest/run_backtest.mjs) 与 [run_backtest_v3c.mjs](file:///C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/backtest/run_backtest_v3c.mjs) 漏插 `events[0]` 导致的 1 根 K 线未来函数错位（已加 `events.length === bars.length && events[k].i === k` 强制断言），同步更新 [v3_1year_backtest_report.md](file:///C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/v3_1year_backtest_report.md) 第六节。
- 实测明确正期望落在 **美股 `1D` 纯多（严格同向 `PF 1.50`, T1 分批 `PF 1.85`）** 与 **加密 `4H`**；美股 `2H` 突破追高在真实次根开盘口径下为负期望（`PF 0.58–0.71`）。

### 2. Phase A-2：`SOP v3C 极简 v2.1`（TradingView `v28`）升级与全端统一
- 升级 [SOP_v3C_极简版.pine](file:///C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/pine/SOP_v3C_%E6%9E%81%E7%AE%80%E7%89%88.pine)（621 行，TV 编译为 `v28`，0 报错）：
  - 默认锁死 **`严格同向 (仅大小周期共振)`**（消除 ~40% 逆 `1D` 假顺势杂单）；
  - 新增 **`启用均线顺排过滤 (EMA50/200同向)`**（默认开）；
  - 新增 **`美股永续 24x7 (4H/1D)`** 预设与 **`屏蔽周末新开仓信号`**（UTC 周六/周日停开新仓，保留多空 `⚠️ 止盈区`）；
  - 仪表盘第 1/7 行同步补充 `均线反排`、`周末低流动性暂停开仓` 大白话提示。
- 在 **`测试版3` (`DCIeXyPA`)** 完成前后台全面统一（刷新重载验证截图：[test3_20261202_unified_verified.png](file:///C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/images/test3_20261202_unified_verified.png)）：
  - **收藏模板**：刷新 **`SOP v3C 美股实盘`**（`美股永续 24x7`, 严格同向, 均线顺排=开, 屏蔽周末=开）与 **`SOP v3C 加密1D极简`**（`加密 (4H/1D)`, 严格同向, 均线顺排=开, 屏蔽周末=关）均指向 `v28`；
  - **6 条 Active 预警**（4/5 自选配额未超）：`出海游-美股USDT [4H]`、`QQQUSDT [4H]`（原 `2H` 升 `4H`）、`QQQUSDT 1D`、`BTCUSDT 1D` 全部切绑 `v28`；2 条加密 `4H`（`SOP v3C 温和`）保持 `Active` 未动；
  - **前台布局**：`测试版3` 左右两屏（`4h` / `1D`）均已套用 `SOP v3C 美股实盘`（`v28`）并完成显式保存（`Autosave = OFF` 保持开启保护）。

### 3. Phase B-1：`SOP v4` 顺大势回踩引擎零未来函数盲测（未达门槛、暂缓上线）
- 新建 [run_backtest_pullback.mjs](file:///C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/backtest/run_backtest_pullback.mjs)（IS 前 6 个月 / OOS 后 6 个月切分）及 [v4_pullback_backtest_report.md](file:///C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/v4_pullback_backtest_report.md)：
  - 美股 `2H` `M1_LS_1.8R`（`MACD-V` 回零轴拐头）虽然将 `PF` 从 `v3C` 的 `0.58` 翻正至 `1.11`（7/10 股盈利，OOS `1.40`），加密 `4H` `M2_LS_1.5R` 达 `WR 47.3%, PF 1.28`（去 TP Warn 达 `1.33`），但 9 组原型均未同时达到硬性门槛（`1Y L1 PF >= 1.35` 且 `OOS PF >= 1.25`），严格按纪律 **暂不上线 `SOP v4` 脚本**。

### 4. `/learn` 实盘复盘硬纪律沉淀
- 已将 5 条实盘看盘与风控硬纪律写入 `.agents/rules/sop-trading-context.md` 第 5 节（精确反推信号收盘价、周末 `*.P` 流动性检验、日线阻击墙 vs 2H 减速带、高空浅回调时间止损、止盈区预警定位）。

![测试版3 2026-12-02 统一保存后刷新实测](images/test3_20261202_unified_verified.png)

