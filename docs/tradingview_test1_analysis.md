# TradingView「测试版1」布局深度分析与「测试版2」优化方案

> [!NOTE]
> **只读核验声明**：本次检查全程在 `Autosave = OFF` 状态下完成，未对您的原布局 **“测试版1”** 执行任何保存或覆盖操作；切标验证后已重新加载页面并核对原始状态完全还原（`All changes saved`、`Autosave OFF`）。账户当前允许通过 `Create new layout…` 新建布局，待您确认改动清单后即可安全另存搭建 **“测试版2”**。

---

## 一、先回答核心疑问：为什么登录后网页上看不到“策略”？

在为您打开 [测试版1 (`CBlCWqMP`)](https://www.tradingview.com/chart/CBlCWqMP/) 排查后，确认由以下 **3 个叠加原因** 共同导致：

1. **挂载的 16 个脚本全部是 `indicator(...)`（技术指标），没有 `strategy(...)`（回测策略）**
   - 底部面板的 **策略测试器（Strategy Tester）** 只识别 Pine Script `strategy()` 声明的脚本；而您当前挂载的所有脚本（包括自编的 `VCRE Pro`、`A-Wyckoff`、`WT_Signal_v5`、`SQZMOM_DIV`、`CM_Williams_Vix_Fix_v5`）全部声明为 `indicator(...)`，因此策略测试器会一直显示空白。
2. **当前默认标的 `BINANCE:TQQQUSDT.P` 的历史 K 线过短 + 32 个重脚本并发卡顿**
   - 右侧窗口周期为 `1D`（日线），而 `BINANCE:TQQQUSDT.P` 刚上线不久，日线仅有约 **4 根历史 K 线**。依赖历史长度的脚本（如 200 EMA、`SRMTF`、趋势线等）在日线极短数据时无法正常展开；同时左右双图共加载 `16 × 2 = 32` 个 Pine 实例，导致初次打开网页时出现图表主副图空白渲染卡顿（纯重新加载页面后才全部渲染出来）。
3. **布局本身保存了“折叠/隐藏/静音”状态**
   - **右图（`1D`）图例全部折叠**：主副图图例被收起为 `[v 8]`、`[v 3]`、`[v 2]` 计数器。
   - **2 个主图指标被显式关闭眼睛（Hidden）**：`A-Wyckoff` 与 `Volume Regression Channel [BOSWaves]` 在保存状态中处于静音隐藏。
   - **状态栏数值关闭**：图表设置里仅开启了指标名称（`Titles`），关闭了状态栏输入参数与实时数值显示。
   - **`RSI Overbought/Oversold+Divergence` 线条全关**：其 `Show RSI`、`Show MA`、`Show RSIMA Cloud`、`Show OB/OS Lines` 全为 `false`，仅保留了背景高亮条。
   - **副图 5 被严重压缩**：5 个副图纵向堆叠，使最底部的 `DeltaPulse Osc [ChartPrime]` 只剩一条十余像素的窄条，肉眼几乎不可见。

![测试版1 完整还原总览](C:/Users/billl/.gemini/antigravity/brain/26e66637-f569-4bd2-bfb1-f70258aeab31/test1_restored_overview.png)

---

## 二、「测试版1」现状完整档案

### 1. 基础架构与全局设置

| 项目 | 当前配置 | 诊断备注 |
| :--- | :--- | :--- |
| **布局名称 / 链接** | `测试版1`（`https://www.tradingview.com/chart/CBlCWqMP/`） | `Autosave = OFF`；账户已有 12+ 个已保存布局，无新建配额限制提示 |
| **窗口布局** | 左右双图（Chart #1：`2h`；Chart #2：`1D`） | 当前默认标的均为 `BINANCE:TQQQUSDT.P` |
| **多图同步设置** | `Symbol / Crosshair / Time / Date range` = **ON**；`Interval` = **OFF** | 切换标的会双图联动，时间周期各自独立（适合大小周期联看） |
| **K线样式与坐标** | 普通蜡烛图（Candles）、常规线性坐标（Regular）、`UTC+8 Shanghai` | 无 Heikin-Ashi K线失真，但缺乏自动/对数切换 |
| **画线与预警现状** | Object Tree 画线 **0 条**；活动预警 **4 条**（`ASML` 1D/4H、`出海游` 1D/4H）；历史 Webhook 日志 **98 条** | 日志绝大多数为 `Bullish Revarsal`（4H/1D） |

### 2. 16 个已挂载指标全清单与关键参数

| 所在窗格 | 指标名称（缩写） | 类型 / 源码状态 | 当前关键参数 | 核心问题简评 |
| :--- | :--- | :--- | :--- | :--- |
| **主图 #1** | `Reversal` (`Reversal by TechnicalLab`) | Pine v5 只读开源（88行） | `Lookback=20`, `Confirm=3`, **`Non-Repainting Mode=false`** | **开启了重绘模式**；且与 `VCRE Pro` 核心逻辑重复 |
| **主图 #2** | `SRMTF` (`by LonesomeTheBlue`) | Pine v5 只读开源 | `HTF=1D`, `Pivot=5`, `Loopback=250`, `Width%=6`, `MinStr=2`, `MaxSR=6` | 实用性强，但 `1D` 新币样本不足时易触发 `runtime.error` |
| **主图 #3** | `EMA/MA` (`7EMA_5MA by storwize`) | Pine v3 只读开源（49行） | 启用 Vegas 隧道 `EMA 144/169/288/338/576/676`；`MA` 线隐藏 | 6 条长周期均线在短历史或小级别视图中占满纵轴视野 |
| **主图 #4** | `VCRE Pro` (**自编脚本** `Crypto VCRE Pro (4H/1D)`) | Pine v5 自编（188行） | **`严格顺势=false`**（代码默认 `true`）, `EMA=200`, `Lookback=15`, `Window=5`, `AnchorVol=1.5x`, `ConfirmVol=1.2x` | **系统真正的主力核心**，但“严格顺势”被关闭导致逆势杂讯增多 |
| **主图 #5** | `A-Wyckoff` (**自编脚本** `A股反转策略 (优化版)`) | Pine v5 自编（321行，**已隐藏**） | `涨跌停=20%`, `大盘过滤=false(SSE:000001)`, `流动性过滤=false`, `MA 20/60/120`, `区间=60` | 专为 A 股威科夫逻辑编写，但与加密主布局混放 |
| **主图 #6** | `Wolfe Wave Pattern` (`by LonesomeTheBlue`) | Pine v6 只读开源 | `Base Period=5`, `Error rate%=40` | 40% 容差偏宽松，Pivot 未确立前形态线条会动态重画 |
| **主图 #7** | `TLPv27.0` (`Trend Lines Pro`) | **闭源 / 无 `{}` 源码图标** | `UTC=8`, `Pivot=4`, `Threshold=4%`, `MinStr=3`, `Trend Channel With Midline`, `Market Structure=true` | 渠道与结构线较多，且带角度/百分比文字，加剧主图视觉杂讯 |
| **主图 #8** | `Volume Regression Channel [BOSWaves]` | Pine v6 只读开源（**已隐藏**） | `RegLen=236`, `SD=1.75`, `Polynomial`, `VolSMA=15`, `CalcBars=500` | 当前已静音隐藏，却仍在后台消耗计算资源 |
| **副图1 #1** | `RSI Overbought/Oversold+Divergence` | Pine v5 只读开源 | `RSI=14 (80/70/30/20)`, `Pivot 2/2`, 仅 `Highlight Lines=true`，其余线条全关 | 多重 `request.security` 调用，且与其它震荡指标高度重叠 |
| **副图1 #2** | `MACD-V` (`by KivancOzbilgic`) | Pine v6 只读开源（41行） | `12 / 26 / 9 / ATR 26`, 柱状图关闭，阈值 `±50 / ±150` | **极佳的跨市场动量/趋势强弱指标**（经 ATR 波动率归一化） |
| **副图1 #3** | `[Ʌ] - St. MACD H-A` (`by EliCobra`) | Pine v5 只读开源 | `12 / 26 / 9`, `Hybrid`, `Reversion=100` | 与 `MACD-V` 同框且同源，属典型指标共线性冗余 |
| **副图2 #1** | `WT_Signal_v5` (**自编脚本**) | Pine v5 自编（50行） | `n1=10`, `n2=21`, `OB=60/53`, `OS=-60/-53` | 波段超买超卖交叉，但与 `SQZMOM_DIV` 同窗格叠加，量纲完全冲突 |
| **副图2 #2** | `SQZMOM_DIV` (**自编脚本**) | Pine v5 自编 | `BB=20/2.0`, `KC=20/1.5`, **`Pivot Right=2`**（默认 `5`）, 顶底背离全开 | **存在经典源码 Bug**（见下文源码审计）；量纲随标的价格变化巨大 |
| **副图3 #1** | `CM_Williams_Vix_Fix_v5` (**自编脚本**) | Pine v5 自编（36行） | `VIX=20`, `BB=20`, `Std=2.5`, `回溯=50`（默认 `100`）, 线关闭只留绿柱 | **优质的恐慌情绪/流动性洗盘探测器**，非常适合加密与大盘急跌摸底 |
| **副图4 #1** | `L1FSP` (`[blackcat] L1 Fast Scalp Profiter`) | Pine v6 只读开源（301行） | `Stoch 30/20/5`, `Bias 6/12/24`, `Power 36/30/4`, `ATR 14 (SL 2x / TP 3x)`, **`HTF Gate=false`** | 自带止损止盈面板与冷却机制，但剥头皮短周期在震荡中磨损较大 |
| **副图5 #1** | `DeltaPulse Osc [ChartPrime]` | Pine v6 只读开源（160行） | `Wave=20`, `Smooth=5`, `±25`, `MinDivGap=5` | 位于第 5 副图最底端，被压缩到完全无法读数 |

### 3. Pine Script 源码与信号机制深层审计（关键发现）

1. **【同源重复 + 重绘隐患】`Reversal` 与 `VCRE Pro` 实质是“同一策略的两代版本”**
   - 通过对比源码，`Reversal by TechnicalLab` 使用 `for` 循环统计过去 20 根收盘低于低点 / 高于高点的锚定 K 线；而您自编的 `VCRE Pro` 第 31 行明确写着：`// 算法优化: 剔除耗性能的 for 循环, 使用 Pine 原生 ta.lowest/highest 提速 10 倍`，并新增了成交量过滤、`200 EMA` 趋势开关、`1~4 ★` 评分与确认框。
   - **隐患**：当前“测试版1”中 `Reversal` 开启了 `Non-Repainting Mode = false`（源码第 65/73 行在未收盘的实时 K 线上直接触发 `vup`/`vdn`），且主图同时运行新旧两代相同逻辑，属于最高优先级的冗余。
2. **【公式 Bug】`SQZMOM_DIV` 第 22 行存在经典布林带标准差引用错误**
   - 在 `SQZMOM_DIV` 第 6 行定义了 `mult = input.float(2.0, title="BB MultFactor")`，但第 22 行计算布林带宽度时却写成了 `dev = multKC * ta.stdev(source, length)`（错误使用了 KC 的 `1.5` 倍数而非 BB 的 `2.0`）。这导致布林带偏窄，使 Squeeze 挤压状态（黑点/灰点）失真。同时 `Pivot Right = 2`（由默认 `5` 调小）增加了窄幅震荡期的假背离频率（且背离绘制仍有 2 根 K 线滞后）。
3. **【核心保护开关被关闭】`VCRE Pro` 的 `strict_trend` 被设为 `false`**
   - 您自己在代码第 8 行写了注释：`开启后，200 EMA之上的环境绝不出Sell，之下的环境绝不出Buy。完全融入你的交易体系。` 但在“测试版1”实盘配置中该项被改为了 `false`，导致单边下跌过程中频繁输出低星抄底信号、上涨过程中频出逆势卖点。
4. **【严重共线性与量纲冲突】8 个震荡/动量指标拥挤在 5 个副图**
   - 副图 1 将量纲为 `0~100` 的 `RSI`、无界波动率归一化 `MACD-V`（`±150`）与 `St. MACD H-A` 强行叠在同一坐标轴；副图 2 将固定范围 `±60` 的 `WT_Signal_v5` 与价格绝对值回归（如 BTC 上波动 `±2000`、QQQ 上波动 `±20`）的 `SQZMOM_DIV` 叠在一起，导致图形比例严重变形。
5. **【无未来函数确认】`A-Wyckoff` 的 `request.security` 用法规范**
   - `A-Wyckoff`（已静音）调用 `SSE:000001` 时已正确传入 `barmerge.gaps_off, barmerge.lookahead_off`，不存在偷取未来日线收盘价的 Lookahead 泄漏风险。

---

## 二、最适合的金融项目评估（加密 / 美股ETF / A股港股）

从您自编脚本源码注释（`Crypto VCRE Pro (4H/1D)`、`Crypto建议2.5过滤噪音`、`4H用100, 1D用50`）以及我们在 **三大目标市场** 实盘切标检验的表现来看，这套“测试版1”的核心基因是 **“高流动性、24/7 连续波动市场的波段反转 + 恐慌洗盘抄底 + 动量突破”**。

### 1. 跨市场适配度评分矩阵

| 排名 | 金融市场与代表标的 | 综合适配度 | 最佳运行周期 | 交易方向建议 | 实盘验证核心表现与关键制约 |
| :---: | :--- | :---: | :---: | :--- | :--- |
| **#1** | **加密货币主流币（现货 / 永续合约）**<br>如 `BTCUSDT`、`ETHUSDT` | **★★★★★**<br>(9.0 / 10) | **核心 `4H + 1D`**<br>(次选 `2H + 1D`) | **多空双向**<br>（严格顺势优先） | 24/7 无跳空，K 线连续性完美匹配 `VCRE Pro` 15 根锚定与 5 根确认窗；`BTCUSDT` `2H/4H` 在 $57,200–$58,000 下砸洗盘低点处，`VCRE Pro` + `RSI` + `L1FSP` 信号高度共振。 |
| **#2** | **美股宽基 ETF & 高流动性科技龙头**<br>如 `QQQ`、`SPY`、`NVDA` | **★★★☆☆**<br>(6.8 / 10) | **`2H + 1D`**<br>(不建议低于 `2H`) | **做多为主**<br>（指数/龙头慎空） | `QQQ` `2H/1D` 上 `SRMTF` 日线区间与 `VCRE Pro Buy ★3` 对波段低点把握较好；但受美股隔夜跳空影响，在 `NVDA`/`QQQ` `1H` 级别开盘跳空会打乱 `WT` 与 `Reversal` 节奏，产生开盘假信号。 |
| **#3** | **港股核心权重股 / 指数**<br>如 `HKEX:700`、`HSI` | **★★☆☆☆**<br>(5.0 / 10) | **`2H + 1D`** | **波段做多为主** | 支持 T+0 但跳空与盘整毛刺多：`HKEX:700` `1H` 在 HK\$336–352 横盘区过早频繁触发 `WT` 买点与背离；切到 `2H` 后才在 HK\$334 附近与 `VCRE Pro` 对齐。 |
| **#4** | **A股指数与个股**<br>如 `SSE:000300` 等 | **★☆☆☆☆**<br>(3.5 / 10) | **仅建议 `1D` 独立布局** | **纯多头**<br>(受 T+1 约束) | **冲突最大**：(1) A 股 T+1 且无法对冲做空，系统内大量空头信号无用且 `1H/2H` 买错当日无法止损；(2) `SSE:000300` `1H/2H` 在低于 Vegas 隧道的下跌段频繁触发假底信号与 `L1FSP` 磨损；(3) 涨跌停与午休断层破坏连续波动率假设。 |

### 2. 结论：最适合的金融项目是哪一个？

> [!IMPORTANT]
> **最终匹配结论**：**加密货币高流动性主流币（首推 `BINANCE:BTCUSDT`、`BINANCE:ETHUSDT` 现货或低杠杆永续合约）的 `4H + 1D` 双周期波段交易**，是“测试版1”逻辑契合度最高、信噪比最佳、规则磨损最低的金融项目。
>
> - **为什么不宜放在当前默认标的 `BINANCE:TQQQUSDT.P`？** 当前该代币化永续合约在币安日线历史仅约 4 根 K 线，无法支撑任何依赖 `200 EMA`、`250` 周期支撑阻力（`SRMTF`）或 `100` 周期分位数（`Vix_Fix`）的指标有效运行。
> - **如果您同时交易 A 股**：请**不要**把“测试版1”直接套用到 A 股 `1H/2H`，而是将您已编写但当前静音的 `A-Wyckoff`（自带涨跌停过滤与 `SSE:000001` 大盘过滤）单独拆分为一个纯 A 股日线布局。

---

## 三、全维度改进意见（四大核心方向）

### 维度 1：信号质量与核心逻辑修复（去重、防重绘、防逆势）

1. **淘汰 `Reversal by TechnicalLab`，仅保留升级版 `VCRE Pro`**：消除同源双信号干扰，彻底移除 `Non-Repainting Mode = false` 带来的盘中闪烁假信号。
2. **开启 `VCRE Pro` 顺势护城河（`strict_trend = true`）**：让 `200 EMA` 真正发挥牛熊分水岭作用；若保留逆势信号（如只做恐慌摸底），也应严格要求 `VCRE Pro ≥ ★3` 且必须同时有 `CM_Williams_Vix_Fix_v5` 绿柱恐慌极值配合。
3. **修复 `SQZMOM_DIV` 第 22 行布林带公式 Bug**：将 `dev = multKC * ta.stdev(source, length)` 修正为 `dev = mult * ta.stdev(source, length)`，并将 `Pivot Right` 从 `2` 调回 `3` 或 `5`，避免震荡期密集输出假背离箭头。
4. **移除高开销冗余脚本**：主图关闭并移除已静音却占资源的 `Volume Regression Channel [BOSWaves]` 与不适配加密主图环境的 `A-Wyckoff`；`EMA/MA` 的 6 条 Vegas 隧道可精简为核心 `EMA 144 / 169` + `VCRE Pro` 自带的 `200 EMA`，避免均线海遮挡 K 线。

### 维度 2：视觉精简与“三层信号层级”重构

将当前 **16 个指标 / 5 个副图** 精简为 **6 个核心指标 / 2 个副图**，让主图价格视野从 ~45% 恢复至 ~68% 以上：

```mermaid
flowchart LR
    L1["第一层：结构与趋势过滤（定方向）<br/>SRMTF 日线 S/R + 200 EMA / Vegas 144-169 + MACD-V (±50强弱区)"] --> L2["第二层：核心入场触发（扣扳机）<br/>VCRE Pro 锚定+放量突破确认 (★1~★4 评分)"]
    L2 --> L3["第三层：情绪与动量共振（辨真伪/调仓位）<br/>CM_Williams_Vix_Fix_v5 恐慌绿柱 + 修复版 SQZMOM_DIV 挤压/背离"]
```

- **保留清单（共 6 个）**：
  - **主图（4 个）**：`VCRE Pro`（核心触发 + 200 EMA + 止损框）、`SRMTF`（日线 S/R 关键位）、`EMA/MA`（精简只显示 `EMA 144/169`）、`TLPv27.0`（可选保留，建议关闭 Weak Trend Lines 与多余角度文字，仅作辅助通道参考）。
  - **副图 1（1 个独立指标）**：`MACD-V`（建议开启柱状图 `Histogram`，用 `±50` 区分趋势强弱、用 `±150` 警惕极端均值回归；**移除**同框的 `RSI` 残留背景与 `[Ʌ] - St. MACD H-A`）。
  - **副图 2（上下分置或仅留 1–2 个不冲突指标）**：若保留 `SQZMOM_DIV`（修复版）与 `CM_Williams_Vix_Fix_v5`，建议二者**分置两个独立浅副图**（各自独立纵轴，不共用坐标），总副图控制在 2 个（如把 `MACD-V` 与 `Vix_Fix` 单独分栏，或按个人习惯二选一：`MACD-V` 侧重趋势持续性，`Vix_Fix` 侧重恐慌左侧）。
- **建议移出本布局的冗余指标**：`Reversal`、`Wolfe Wave Pattern`、`Volume Regression Channel [BOSWaves]`、`A-Wyckoff`（移至专门 A 股布局）、`RSI Overbought/Oversold+Divergence`、`[Ʌ] - St. MACD H-A`、`WT_Signal_v5`、`L1FSP`、`DeltaPulse Osc [ChartPrime]`。

### 维度 3：止损 / 止盈规则与跨市场参数预设

当前“测试版1”最大的执行短板是：**除了 `L1FSP` 副图表格里带有一个静态 `2×ATR / 3×ATR` 参考外，主图主力信号 `VCRE Pro` 只有入场框没有止盈与时间失效机制。** 建议明确以下交易规则：

1. **硬性止损（Invalidation）**：以 `VCRE Pro` 触发的绿色/红色确认盒子的极值边为基准，多单止损设于 `bull_low - 0.5 × ATR(14)`（或结构跌破盒子下沿收盘离场），单笔风险控制在总资金的 `1%–1.5%`。
2. **时间止损**：`VCRE Pro` 发出 `Buy` 后若连续 **5 根 K 线**无法推动价格脱离成本区且 `MACD-V` 始终受压于 `0` 轴下方，主动减半或平仓。
3. **分批止盈**：
   - **TP1（减半推保本）**：到达上方最近一层 `SRMTF` 日线阻力带，或盈利达 `1.5R–2.0R` 时平仓 50%，剩余仓位止损上移至开仓价。
   - **TP2（趋势跟踪出局）**：当 `MACD-V` 突破 `+150` 极端区后向下拐头、或价格收盘跌破 `EMA 20` / `VCRE Pro` 出现反向 `★3~★4` 信号时全部止盈。

**跨市场差异化参数预设表：**

| 市场类型 | 推荐周期（左/右） | `VCRE Pro` 参数调整 | `CM_Williams_Vix_Fix_v5` | `MACD-V` 关注阈值 |
| :--- | :---: | :--- | :--- | :--- |
| **加密货币（BTC/ETH）** | **`4H` + `1D`** | `strict_trend=true`, `Lookback=15`, `Window=5`, `AnchorVol=1.5`, `ConfirmVol=1.2` | `Std=2.5`, `回溯=100(4H) / 50(1D)` | `±50` 启动 / `±150` 极值 |
| **美股 ETF / 科技龙头** | **`2H` + `1D`** | `strict_trend=true`, `Lookback=12`, `Window=4`, `AnchorVol=1.3`, `ConfirmVol=1.1` | `Std=2.0`, `回溯=50` | `+50` 顺势做多；谨慎在 `EMA 200` 上方做空 |
| **A股 / 港股波段** | **`1D` 独立布局** | 改用 **`A-Wyckoff`**（开启 `大盘过滤=true`、`涨跌停过滤=true`、`流动性过滤=true`） | `Std=2.0`, `回溯=50`（仅作大盘情绪辅助） | 只做右侧多头趋势确认，不做 `1H/2H` T+1 短线 |

### 维度 4：人工看盘 + 预警（Alerts）实操配置

您当前预警日志里累积了 **98 条**历史提醒（主要是旧版 `Reversal` 的 `Bullish Revarsal`），容易造成“预警疲劳”。重构建议如下：

1. **必须关闭旧版 `Reversal` 预警**：因其当前设置了 `Non-Repainting Mode = false`，盘中波动即会推送假预警。
2. **所有预警统一严守 `Once Per Bar Close`（仅每根 K 线收盘触发）**：`VCRE Pro` 第 185/188 行代码已内置 `alert.freq_once_per_bar_close`，在 TradingView 创建预警弹窗时直接选 `VCRE Pro -> Any alert() function call` 即可保证绝不盘中闪烁误报。
3. **只设 2 类高信噪比预警**：
   - **核心进场预警**：在重点标的（如 `BTCUSDT` `4H`、`ETHUSDT` `4H`、`QQQ` `2H`）设置 `VCRE Pro` 触发预警，人工只执行 **★3 和 ★4** 信号（★1–★2 直接忽略）。
   - **左侧观察哨预警**：在 `CM_Williams_Vix_Fix_v5` 出现高亮绿柱时推送“市场进入恐慌洗盘区”提示，提醒您打开图表等待主图 `VCRE Pro` 出现右侧突破盒子后再动手，避免盲目接飞刀。
4. **预警触发后 30 秒人工复核 Checklist**：
   - [ ] 信号星级是否 ≥ `★3`？（或是否处于 `SRMTF` 日线支撑/阻力位附近？）
   - [ ] 是否顺应 `200 EMA` 与 `MACD-V` 零轴大方向？（若逆势，是否有 `Vix_Fix` 绿柱恐慌背书？）
   - [ ] 止损位（确认盒对侧极值）距离当前收盘价是否过大（> 3×ATR 则降仓或放弃）？

---

## 四、「测试版2」具体改动清单（待您确认）

请您审阅以下 **9 项拟执行改动**。回复时只需告诉我 **“全部采纳”** 或指定保留/调整哪些编号，我就会基于 **“测试版1” 另存新布局 `测试版2`** 并为您逐项配置完成（全程绝不改动“测试版1”）：

1. **[安全建新]** 通过 `Make a copy…` 将“测试版1”完整复制另存为 **`测试版2`**，并将默认测试标的从历史过短的 `TQQQUSDT.P` 切换为代表标的 `BINANCE:BTCUSDT`（或您指定的常用核心标的），周期默认设为左 **`4H`** + 右 **`1D`**。
2. **[清理冗余]** 删除主图重复且重绘的 `Reversal by TechnicalLab`，并移除已隐藏占资源的 `A-Wyckoff`、`Volume Regression Channel [BOSWaves]` 以及高视觉杂讯的 `Wolfe Wave Pattern`。
3. **[核心强化]** 保留 **`VCRE Pro`** 作为主图核心触发引擎，将其参数 `严格顺势模式 (strict_trend)` 恢复开启为 **`true`**（若您希望偶尔捕捉恐慌摸底，也可保持 `false` 并用星级区分，请告知偏好）。
4. **[简化均线与通道]** 保留 `SRMTF`（日线 S/R 支撑阻力）与 `EMA/MA`（精简为只显示核心 Vegas `144/169`，隐藏其余重叠均线）；`TLPv27.0` 建议关闭弱趋势线（`Enable Weak Trend Lines = false`）以保持画面整洁。
5. **[修复并精简副图 1]** 在副图 1 **仅保留 `MACD-V`**（开启 `Histogram` 柱状图与 `±50 / ±150` 阈值线），移除量纲冲突且共线的 `RSI Overbought/Oversold+Divergence` 与 `[Ʌ] - St. MACD H-A`。
6. **[拆解并修复副图 2]** 若您希望保留挤压背离与恐慌探测：将 `SQZMOM_DIV`（修复第 22 行 `mult` 公式 Bug 并调回 `Pivot Right = 3~5`）与 `CM_Williams_Vix_Fix_v5`（恢复 `4H` 推荐 `回溯 = 100`）独立分置或择一保留，**移除**同质化的 `WT_Signal_v5`、`L1FSP` 与被压扁的 `DeltaPulse Osc [ChartPrime]`。
7. **[开启图例与状态栏读数]** 在 `测试版2` 中展开左右双图图例，开启状态栏指标数值显示，确保一眼看清实时 `MACD-V`、星级评分与 `ATR` 波动率。
8. **[规范预警]** （需您确认是否清理）建议停用旧版 `Reversal` 预警，改为针对核心标的创建 `VCRE Pro (4H/1D)` 收盘触发预警。
9. **[独立 A 股布局建议]** 若您仍需看 A 股，确认是否顺带将 `A-Wyckoff`（开启大盘与涨跌停过滤）单独配置到一个新的 `A股专用1` 日线布局中，实现“加密/美股”与“A股”彻底隔离。
