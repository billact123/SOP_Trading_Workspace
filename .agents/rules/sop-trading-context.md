---
trigger: always_on
description: "SOP TradingView strategy live state, layout safety boundaries, and backtest baseline"
---

# SOP 策略工作区强约束规则

当在当前工作区协助用户继续调整 TradingView SOP 策略或跑本地回测时，必须遵守以下规则：

1. **先读背景不重问 & 全中文表格输出红线**：
   - 全部背景、历史回测与实盘快照已记录在根目录 `GEMINI.md`、方案 B 进取档终极综合收益报告 `docs/scheme_b_aggressive_master_report_20261208.md`、跨赛道路线 1+2 联合回溯报告 `docs/cross_asset_r1_r2_backtest_20261208.md`、美股云端独立审计报告 `docs/us_v4_cloud_independent_audit_20261207.md`、加密 A/B/C 决赛独立审计报告 `docs/crypto_abc_champions_independent_audit_20261207.md`、`SOP_Crypto_v7` 升级路线 A / B / C 综合大 PK 完整报告 `docs/crypto_abc_grand_pk_20261207.md`、`SOP_Crypto_v8` 核卫认证报告 `docs/crypto_v8_core_sweep_cert_20261207.md`、`SOP_Crypto_v7` 六维独立深度审计报告 `docs/crypto_v7_independent_audit_20261207.md`、`SOP_US_v4` 27 年独立审计与核卫 `B 1.5%` 升级认证报告 `docs/v4_independent_audit_and_b15_upgrade_20261207.md`、`SOP_US_v4` 财报护栏认证报告 `docs/v4_earnings_guardrail_cert_20261206.md`、`SOP_US_v4` 优化认证报告 `docs/us_v3b_optimization_certification_20261206.md`、海外 VPS 部署手册 `docs/cloud_vps_deployment_guide_20261206.md`、`SOP_US_v3B` 24H 连续撮合与滑点压测报告 `docs/us_v3b_24h_verification_20261204.md`、`SOP_US_v3` 37 标的 10 年 1:1 验算报告 `docs/us_v3_pine_full_verification_20261204.md`、Walk-Forward 单票择优 vs 统一动态规则盲测报告 `docs/wf_per_symbol_vs_unified_report_20261204.md`、`SOP_US_v2` 37 标的 1:1 全量验算报告 `docs/us_v2_pine_full_verification_20261204.md`、`SOP_US_v2` 演化报告 `docs/us_core_v2_evolution_report_20261203.md`、`V5 vs V6` 全历史对比报告 `docs/v5_vs_v6_longterm_comparison_20261203.md`、`SOP v7` 进化研究报告 `docs/v7_evolution_research_20261203.md`、`SOP v6` 长周期 6 年压测报告 `docs/v6_longterm_stress_report_20261203.md`、`SOP v6` 进化报告 `docs/v5_evolution_report_20261203.md`、`SOP v5/v4` 68 标的实证报告 `docs/v4_scale_backtest_report_20261202.md`、`SOP v4` 操作手册 `docs/sop_v4_binance_playbook_20261202.md`、`SOP v4` 基线报告 `docs/v4_binance_4h_backtest_report.md` / `docs/v4_upgrades_backtest_report.md`、`v3C` 手册 `docs/sop_live_trading_playbook_20261130.md`、`docs/v3_1year_backtest_report.md`、`docs/v4_pullback_backtest_report.md`、`docs/ashare_star_chinext_backtest_report.md` / `docs/forensics_002046_t3_analysis.md`，以及源码 `bot/` 核卫自动化机器人、`pine/SOP_US_v4_币安24H全自动版.pine`、`pine/SOP_US_v3B_币安24H实盘版.pine`、`pine/SOP_US_v3_美股动态全天候版.pine`、`pine/SOP_US_v2_美股全天候核心版.pine`、`pine/SOP_US_v1_美股趋势核心版.pine`、`pine/SOP_v6_状态自适应版.pine`、`pine/SOP_v5_币安智选版.pine`、`pine/SOP_v4_币安极简版.pine`、`pine/SOP_v3C_温和过滤.pine`、`pine/SOP_v3C_极简版.pine`、`pine/SRMTF_极速版.pine`、`pine/SOP_A股版本1.pine`、`pine/SOP_A股版本1B_死叉过滤.pine`。
   - **向用户汇报的所有表格内容（表头、方案名、参数描述、方向、原因、样本区间等）必须统一用中文呈现**（标的代码与原始文件名除外）。

2. **TradingView 布局保护红线**：
   - `SOP 美股v4 / v3B / v3` 及加密 `SOP v7 / v6 / v5 / v4` 实验与看盘仅在独立单屏布局 **`测试版4` (`https://www.tradingview.com/chart/ckt1ey0k/`)** 进行；`v3C` 看盘与模板只在 **`测试版3` (`https://www.tradingview.com/chart/DCIeXyPA/`)** 进行；A股策略迭代与双版本对比只在 **`A股版本1` (`https://cn.tradingview.com/chart/M6w6lgSp/`)** 进行。
   - **绝对禁止修改** `测试版1` (`CBlCWqMP`)、`测试版2` (`BqVPeGYG`)、`A股专用1` (`iLiJKsSb`)、`SOP_Resonance_Engine_v2` 源码与基准版 `SOP_A股版本1`（本地及云端），除非用户本次对话明确指令升级这些布局或脚本。
   - 仅更新服务器**预警**而不改布局时，必须先将 `测试版3` / `测试版4` 的 `Autosave` 设为 `OFF`，创建完预警后**不保存并刷新页面**复原；账号观察列表预警总上限为 5 条，禁止点任何付费升级弹窗。

3. **现网配置基线（2026-12-08 核验）**：
   - **东京 VPS `SOP_US_v4` 核卫自动化机器人（`B 1.5%` 档，2026-12-08 核验）**：Docker 双容器（`sop-us-v4-bot` + 物理隔离只读 `sop-us-v4-web`）已于 `2026-12-08` 同步至 `6667507` 重建稳定运行（`FRED VIXCLS` T+1 滞后校验回退与 Telegram 告警已上线，容器内 `34/34` 实盘单元测试全过）；`venue: "equity_spot"`（`0%` 费率、`equity_tokenize: false`、`15s` 客户端实时止损守护）+ `mode: "paper"`、`proxy_url: ""`、`risk_per_trade=0.015`、`max_total_leverage=1.0`、`max_dd_breaker_pct=0.35`、`enable_b=false`、`cap_a=4/cap_b=0/cap_c=2`、`core_sweep` 动态扫入 `QQQUSDT`（宏观三态 `1.0/0.5/0.0`、`5%` 调仓死区、卫星优先腾挪现金）。
   - **东京 VPS `SOP_Crypto_v7` 加密多空自动化机器人（方案 B 进取档，2026-12-08 核验上线）**：物理隔离独立双容器（`sop-crypto-v7-bot` + `:8081` 只读看板 `sop-crypto-v7-web`、独立加密 Telegram Bot、独立 `bot/data_crypto/sop_crypto.db` 与 `bot/.env.crypto`），`mode: "paper"`、`capital_cap_usdt=0.0`（任意资金无上限复利）、`risk_per_trade=0.0143`、`dd_warn_pct=0.35`、`max_dd_breaker_pct=0.40`、连续 30 笔止损均滑点 `>0.30%` 告警；`inspect_crypto` 6 核永续全 `TRADING`、Telegram `/status` 与 `:8081` 看板全通过。
   - **`测试版4`（`ckt1ey0k`, 2026-12-08 核验）与加密 6 条 `4H` 预警**：单屏前台已同步为 **`SOP 美股v4` (`SOP_US_v4 核卫B1.5%`, `b15_core_mode=true`)**，与东京 VPS `B 1.5%` 完全对齐（`NASDAQ:NVDA` `1D`、`Autosave = OFF`、0 报错、34 只官方观察池 **`SOP 美股v4`**），**隐藏保留** `SOP 美股v3B`、`SOP 美股v3`、`SOP v6 自适应`、`SOP v5 智选`、`SOP v4 极简`。云端 Personal Scripts 已新增 **`SOP 加密v7 (4H双引擎多空)`**（`pine/SOP_Crypto_v7_币安4H双引擎版.pine`，0 报错），且现网 6 条加密 `4H` 单标的预警已于 2026-12-08 全部由 `[v6加密]` 升级为 **`[v7加密] <BTC/ETH/SOL/BNB/LINK/SUI>USDT.P 4H - SOP 加密v7`**（`Active`、`Any alert() function call`、`Notify in app=ON`, `Webhook=OFF`），与东京 VPS `sop-crypto-v7-bot` 100% 同频；原 6 条 `[v6加密]` 预警已清理，所有旧观察池与 `v3C`/`v2.1` 预警原样保留。原 21 条 `[v5*]` 预警已全部清理，`SOP v5-美股主力`（10 只）与 `SOP v5-美股基金`（5 只）保留作手动观察池（暂不建预警）。
   - **加密/美股 `v3C` 3 个星标模板与 6 条生效预警（2026-12-02 凌晨已完成 `v28` 前后台统一，全部含 `SRMTF 极速` `Chart`、关闭 `Remember Symbol`/`Remember Interval`，预警 `Notify in app=ON`, `Webhook=OFF`，自选配额 `4/5`）**：
     - 加密 `4H`（做 `[T3]`）：模板 `SOP v3C 加密实盘` ↔ 预警 `出海游-加密USDT [4H] - SOP v3C预警`、`BTCUSDT 4H - SOP v3C预警 (加密)` 均采用 **`SOP v3C 温和`**（`加密 (4H/1D)`、`极简防雷`、`降级为 [T3]`、`允许空头=ON`）。
     - 加密 `1D`（做极简）：模板 **`SOP v3C 加密1D极简`** ↔ 预警 **`BTCUSDT 1D - SOP v3C极简预警 (加密宏观)`** 均采用 **`SOP v3C 极简` `v28` (v2.1)**（`加密 (4H/1D)`、`极简执行=ON`、`严格同向 (仅大小周期共振)`、`均线顺排=ON`、`屏蔽周末=OFF`、`极简防雷`、`允许空头=ON`）。
     - 美股 `4H/1D`（全极简 · 严格同向）：模板 **`SOP v3C 美股实盘`** ↔ 3 条预警 **`出海游-美股USDT [4H] - SOP v3C极简预警`**、**`QQQUSDT [4H] - SOP v3C极简预警（美股）`**、**`QQQUSDT 1D - SOP v3C极简预警（美股宏观）`** 均采用 **`SOP v3C 极简` `v28` (v2.1)**（`美股永续 24x7 (4H/1D)`、`极简执行=ON`、`严格同向 (仅大小周期共振)`、`均线顺排=ON`、`屏蔽周末新开仓信号=ON`、`极简防雷`、`允许空头=ON`）。
   - **加密/美股 `测试版3` 前台界面**：左右双窗格均已统一保存为 **`SOP v3C 美股实盘` (`v28`)** + **`SRMTF 极速`** + `EMA/MA` + `TLPv27.0` + 3 副图（`SOP v3C 温和` 隐藏保留），`Autosave = OFF`。
   - **A股对比实验（`A股版本1`，暂未建预警）**：右图 `1D` 与左图 `2H`（`SZSE:002466`）并列挂载基准 **`SOP A股v1`**（`Top Right`）与重构版 **`SOP A股v1B`**（`Bottom Right`，**方案 B** 默认参数：`A股精简防雷`、超宽止损 `12%` 与 `MACD-V<-50` 深空死叉直接屏蔽、`R逆底 = OFF`、`C` 需金叉或底背离、标签下移至 `low - atr14 * 2.1`）。

4. **双机协作与本地回测约定**：
   - 双机同步主方案为 **Git 私有仓库**（开/收工先 `git pull` / 后 `git commit & push`；禁止提交 `backups/`、`*.zip`、WPS `-副本*` 冲突文件）；若兼顾 WPS 云盘，须启用「保持离线可用」。
   - **`SOP_US_v4` 自动化机器人与风险缩放回测**：`bot\.venv\Scripts\python.exe -m pytest bot/tests -v`、`bot\.venv\Scripts\python.exe -m bot.runner --job inspect_equity`、`powershell -ExecutionPolicy Bypass -File backtest\run_v4_risk_scaling.ps1`。
   - **`SOP_Crypto_v7` 加密永续 `4H` 双引擎认证**（Windows PowerShell 5.1 + 内联 C#）：`powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v7_cert.ps1`、`backtest\run_backtest_crypto_1d_vs_4h.ps1`、`backtest\run_backtest_crypto_v7_short_upgrade.ps1`。
   - **`SOP v4` 币安合约 `4H` 回测与抓包**（Windows PowerShell 5.1 + 内联 C#，免 Node/Python）：使用 `backtest\fetch_binance_tradifi_4h.ps1`、`backtest\run_backtest_v4_report.ps1`、`backtest\run_backtest_v4_upgrades.ps1` 验证（数据源为 `backtest\data\bn_*_4h.csv` 19 份真实币安合约 K 线）。
   - 加密/美股 `v3C` 与回踩研发脚本位于 `backtest/*.mjs`（零外部依赖，已修复 `events[0]` 1 根对齐并强制零未来函数断言），用 `node backtest/run_backtest_v3c.mjs` / `node backtest/run_backtest_pullback.mjs` 运行验证。
   - A股回测与尸检脚本位于 `backtest/*ashare*.ps1` 与 `backtest/forensics_*.ps1`（Windows PowerShell 5.1 + 内联 C#），用 `powershell -ExecutionPolicy Bypass -File backtest\run_backtest_ashare.ps1` 等运行验证。

5. **看盘分析与风控硬纪律（实盘复盘沉淀）**：
   - **真实入场价必须公式反推**：分析任何 `[T1]/[T2]` 信号时，禁止肉眼估测阳/阴线脚部作为入场价；必须用收盘确认公式反推精确收盘价（`close = (TP1 + 1.8 * SL) / 2.8`，或核对次根开盘价），再以此计算真实 `1R` 与前方阻力空间。
   - **美股永续（`*.P`）周末效应必查**：分析币安美股永续合约（`NVDAUSDT.P`、`HDUSDT.P`、`TSMUSDT.P`、`TQQQUSDT.P`、`QQQUSDT.P` 等）时，必须核对信号日期是否落在周六/周日（美股休市薄流动性时段）；周末信号一律提示降档或等周一正盘确认。
   - **`1D` 承重墙 vs `2H/4H` 减速带 + `1.5R` / `50%` 回踩法则**：同时核查 `1D` 与执行周期的 `SRMTF 极速` 红/绿带；若真实入场价离执行周期最近阻力 `< 1R`（如偏长突破 K 线贴脸红带），严禁建议满仓市价追，优先给「突破 K 线 50% 中点回踩挂单」建议（若 `1D` 也贴红带则直接放弃）。
   - **区分高位悬空浅洗盘 `[T1]` 与时间止损**：刚出完 `⚠️ 止盈区`、价格仍远离 `EMA 144/200` 且 `MACD-V` 仍在死叉下方急弹的 `[T1]` 须标注高位双顶风险；顺势单进场后横盘 `8–10` 根不破前高且新出 `Bear/Bull` 背离须提示时间止损提前撤离。
   - **`⚠️ 止盈区 / 空头止盈区` 严格定位**：一律定性为“反向持仓止盈/准备观察的左侧闹钟”，绝不单独作为直接重仓开反向单的依据。
