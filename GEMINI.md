# SOP Trading Strategy Workspace (`SOP_Trading_Workspace`)

本工作区包含 TradingView **SOP 多指标共振交易系统** 的全部本地源码、回测引擎、历史数据集及实盘操作规范。在新电脑上通过 Git 私有仓库拉取（或打开本文件夹作为 Antigravity Workspace）后，请优先依据本文档与 `.agents/rules/sop-trading-context.md` 继续迭代。

---

## 1. 目录结构

- `bot/` — **`SOP_US_v4` 美股核卫 + `SOP_Crypto_v7` 加密多空双引擎全自动交易机器人**（美股线：`B 1.5%` 核卫架构，普通美股现货 `equity_spot` 零杠杆 + 闲钱无上限动态扫入 `QQQUSDT` + 宏观三态护盾 `100%/50%/0%` + `5%` 调仓死区 + 关引擎 B + `35%` 锁存熔断联动同步清零 `QQQ` (`breaker_core_target_mult=0.0`) + `23/5` 实时止损守护 + 模板默认 `capital_cap_usdt=0.0` 全额复利；**加密线（2026-12-08 落地）**：`bot/crypto_runner.py` + `bot/core/strategy_crypto_v7.py` + `bot/deploy/docker-compose.crypto.yml`，与美股 100% 物理隔离独立容器 `sop-crypto-v7-bot` & `127.0.0.1:8081` 只读看板 `sop-crypto-v7-web`，默认按「方案 B 进取档：总资金 `65%` 美股 + `35%` 加密 @ `1.43%` 风险 / `40%` 锁存熔断 / `capital_cap_usdt=0` 全额无上限复利」运行；**2026-12-09 一轮/二轮/三轮审计全面整改闭环**：修复 P0 全部 7 项执行缺陷 `E1–E7`、二轮审计 `P0-1`（建账纪元 `nav_init_ms` 与基线归档）+ 17 项 P1（`U-1..7` / `C-1..5` / `L-1..5`）及三轮审计全部 6 项 P1（`R3-P1-1..6`：流水降级禁更 `peak_nav` 与禁熔断、存量 `nav_init_ms` 自愈与未建账 `/deposit` 防重、统一 `USD_CASH_ASSETS` 与 `freeze`、15s 止损异常隔离 + 钱包股数差额防重卖、未初始化宏观禁买 `QQQ`、卫星腾挪 `minNotional` 下限与卖后 `maxAfford` 截断）+ 12 项 P2（`R3-P2-1..12`：美股 3 日冷却接线持久化、单标日期对齐/TwelveData 未收盘柱剔除/`16:25 ET` 补跑、加密 `userTrades` 最新 `orderId` 隔离、`TelegramNotifier.flush()` 与首启积压保护、`SQLite` 自动关闭与看板 `503` 降级等）+ 8 项 P3（调度心跳探活与单事务幂等平仓等）；**2026-12-09 实盘门禁 1/2/3A/3B 全通关**：东京 VPS 无缓存重建 + 密钥轮换 + UFW 关 8080/8081 + 升级币安 2026 Algo Order API 并在 `demo-fapi.binance.com` 完成 7/7 真单闭环（[verify_futures_testnet.py](bot/verify_futures_testnet.py)）；美股 `equity_spot` 完成 `$10 QQQ` 真实买卖闭环（[verify_equity_spot_micro.py](bot/verify_equity_spot_micro.py)）；**2026-12-10 第四轮独立洁净室深度审计与策略升级闭环**：全量修复 18 项 `P0–P3` 工程缺陷并落地 `H1` 渐进式动态回撤降档（美股 `15%/22%`、加密 `18%/28%`）与 `H5b` 跨赛道 `65/35` `±8%` 偏离度再平衡 `/rebalance`，独立 Compose 项目名 `sop-us-v4` / `sop-crypto-v7` 隔离，东京 VPS `2e84ba7` 四容器均已重建上线；**2026-12-10 第五轮审计整改与美股简化**：关闭美股引擎 C（`enable_c=false, cap_c=0`）、落地跨赛道再平衡兄弟库告警与单次 `≤15%` 上限、`/resume` 按 `NAV/0.90` 重锚与 `-15%` 试运行二次锁存、`live` 连续 3 次对账不一致自动 `/pause`、美东 `19:00–20:00` 清算空窗禁单及关键路径降级标志；**2026-12-12 第六轮现网实盘工程加固与方案 2 纯仓位风控系数升级**：修复 `P0-ENG-1` 美股池外持仓估值抹零防幽灵熔断与调出池存量仓 `3.5×ATR` 移损保护、`P1-ENG-1` 流水降级连续红警与永续 `>85` 天自动分片、`P1-ENG-2` 美股休市/清算窗最近收盘只读估值回退、`P1-ENG-3` 美股 `get_recent_exit_fill()` 真实成交回填、`P1-ENG-4` 15s 止损未成交紧急红警及 `P2-1` 默认 `proxy_url=""`（东京 VPS `5eff797` 线上验通），并按洁净室终审落地**方案 2 纯开仓风险系数**——加密线默认启用 `C1_BTCVOL_HIGH`（严格因果已收盘 UTC 日线 `BTC ATR14/Close > 6.0%` 乘 `0.70×`）+ `C3_SHORT_RISK_085`（空头 `0.85×`，不含 `C2` 保本）、美股线默认启用 `U1_SECSCALE_80`（同业开盘实证成交后动态阶梯 `1.00×/0.80×/0.60×`）+ `U4_RS_TILT_MILD`（`RS63` 温和三档 `1.75%/1.50%/1.20%` 及 `H1` 硬上限护栏），以及第六轮池外持仓估值防幽灵熔断、调出池存量仓移损保护、休市只读估值回退、`get_recent_exit_fill` 真实成交回填、流水降级红警与 15s 止损未成交红警（原运行 `a96ebae`，现已升级）；**2026-12-13 Phase 3 实盘观测与账本强化 + 独立洁净室终审全量闭环（P0-1 / P1-1..6 / P2-1..6 / P3-1..2）+ 东京 VPS `e373fd1` 线上验收通关**（零改动交易信号、止损/止盈、仓位乘数与 TV 预警）：根治加密空头滑点反号漏洞并内置存量库一次性历史方向/滑点迁移、上线五维滑点统计（SQL 原生按分类 `LIMIT` 防高频截断）与 `/slippage [recent|all|YYYY-MM]`、美股 15s 止损统一以 `cur_sl` 为基准并严格限定开盘首跳跨休市才归 `GAP_SL`、告警函数全异常隔离后置，新增独立 `passive_yield` 账本（美股 `Simple Earn` 28 天双端分片/5s 快超时/30m TTL 节流且移出 `_op_lock` 防阻塞止损、加密 `FAPI` 满 1000 条游标翻页 + `SAPI bfusd/rewardsHistory` 双源兜底、`/yield [金额] [日期] [备注]` 防注入上限校验与 `/yield_undo` 撤销、无快照月份/休眠重入金新纪元/空仓残差恒等式全修复、接口异常完全隔离于 `flow_sync_degraded` 绝不干扰主净值与硬熔断、`--reset-ledger` 白名单重置），全套 **`140/140`** 单测 100% 通过；**东京 VPS 已升级上线 `e373fd1`**（四容器 `healthy`，3 条真实币安子账号只读探针——美股 Simple Earn 持仓与 28 天派息、加密 FAPI+SAPI 双源生息、加密联合保证金快照——全部返回 `HTTP 200` 通关，并确认加密子账号当前 `multiAssetsMargin=False`，切真盘买生息保证金前须先开启联合保证金模式）；**2026-12-14 东京 VPS 已无真空升级并验通至 `3fe3b8c`，并完成美股 `Simple Earn` 活期 `USDC` 全自动扫钱引擎一审 32 项、二审 27 项及三审剩余 21 项（7 P0 / 11 P1 / 3 P2）整改**（四容器 `healthy`、8080/8081 `/health` 正常、美股 34 池已按新版 `S7` 纯客观在线 514 股实测完成终版 5 出 5 进、三审时本地单测 **`169/169`** 通过；落地 `allow_new_risk` 开盘中途二次快照禁买闸门、单调 `simple_earn_op_epoch` 防跨钱包撕裂读与双向有界余额收敛、未解释活期突降（`>15%`）永不自动转信、非阻塞按标的平仓互斥防 `15s` 止损与 `/flatten` 双卖/死锁及 `/status` 移出 `_op_lock`、一档未终态禁发二档与 `inspect.signature` 零 `TypeError` 重发、`get_book_ticker` 后最终买单门禁、挂起手工与同批官方流水 1-to-1 去重、5xx 优先于 `-1021` 重试、申赎历史核验与残页保护、看板生息过滤对齐与单事务结案原子化、严格逐字段 `$2` 微额验证器 `bot/verify_simple_earn_micro.py` 与 `settings.example.yaml` 默认 `enabled: false` 安全关闭））
  **美股 Simple Earn（2026-12-14 研发闭环 / 2026-12-15 东京 VPS 实盘微额实测与方案 1 拍板）**
  - **本地单测**　项目虚拟环境 `bot\.venv`（Python 3.12.15）全套 `188/188` 通过。测试数量不构成实盘上线许可。
  - **独立风险验收**　R4 修复版 `4d08eb6` 在第五轮冻结样例中为 57 通过、12 失败、1 待核。R5 已在 `feat/simple-earn-r5-closure` 提交 `b14d972` 完成七项修复与 `B26` 文档校准，正式提交级冻结回放实测为 **69 通过、0 失败、1 待核（`B11-01`）、0 疑似回归**；`B11-01` 保留在途披露，晚到成交清零证据见 `docs/dev_loop/20261214_simple_earn_r5_closure/` 交接与审计签发单。
  - **2026-12-15 东京 VPS 升级与 `$2` 微额实测结论**　东京 VPS 已零真空热升级至 **`b068256`**（四容器 `healthy`、8080/8081 `/health` 正常、容器内 `test_simple_earn_auto_sweep.py` `42/42` 通过）。执行 `verify_simple_earn_micro.py --amount 2.0` 时，`[1/6]–[3/6]` 通过（实测 `USDC001` 实时年化 `APR = 1.234%`），`[4/6]` 被币安美股子账号同步拒单：`BinanceAPIError(-6040): 'sourceAccount' parameter only accepts 'SPOT'.`（`unknown_outcome=False`，0 资金变动），实锤子账号不支持免万向划转直连 `Funding ↔ Simple Earn`。
  - **上线边界（已拍板方案 1）**　长期保持 `simple_earn_auto_sweep.enabled: false`，不放开「万向划转」权限；维持现有只读 `Funding + Spot + Simple Earn` 净值汇总与 28 天派息自动同步，按宏观天气执行明确数字标准的手动申赎（深熊 `0%` Funding 留 `20 USDC`，其余可全转 `Spot → Simple Earn`；半配 `50%` 买完 QQQ 后 Funding 至少留 `有效本金 × 25%`，仅当可转额 `>= 1,000 USDC` 时动手；牛市 `100%` 全额归位 Funding）。
  - **2026-12-15 双线正式切入全自动实盘（`main` `2a8df41`，本地单测 `369/369` 通过）**　已完成批次 1（美股主线）+ 批次 2（加密主线）实盘前安全门禁整改与手动 `/earn` 建议卡片合并入 `main`（`2a8df41`），东京 VPS 已零停机热升级至 `2a8df41` 并补齐加密配置防串号身份字段（`venue/bot_id/account_group`）；双线均已一致性归档模拟盘旧库（`20261215_221439`）并正式切换 `mode: "live"` + `capital_cap_usdt: 0.0` 全额自动复利（默认方案 B 档位：美股 `1.5%` / 加密 `1.43%`、`simple_earn_auto_sweep.enabled: false`）；Telegram `/status` 与 `/rebalance` 实盘验收通关：美股 Funding 实盘净值 `11,669.09 USDC`（`65.0%`，`NAV=1.0000`，回撤 `0.00%`），加密联合保证金 `multiAssetsMargin=True`（`5,496.5 BFUSD` + `791.3 USDT`，有效合约保证金 `6,276.10 U`，`35.0%`，`NAV=1.0000`，回撤 `0.00%`），组合总净值 `17,945.19 U`（偏离 `-0.0%`），四容器 `healthy`、双看板 `:8080/:8081` 正常、双线 API 权限（禁提现 + IP 白名单）均已现场核验。
  - **2026-12-17 实盘 `-4067` 复盘与双线写接口（批次 1+2）靶向排雷闭环（`main` 合并 `f39240a`，本地单测 `474/474` 通过，东京 VPS 双线四容器已零真空热升级上线 `4668741`：四容器 `healthy`、`:8080/:8081 /health` 正常、容器内专项单测 `104/104` 通过）**　针对 `2026-12-16` 加密实盘多槽 `-4067`（已先在 `bc58f8e` 热修上线），完成双线全部 `21` 处 `POST/DELETE` 写接口只读排雷并通过 Neon + Codex（`gpt-6.3-astra` / `xhigh`）R1+R2 洁净室闭环（归档 `docs/dev_loop/20261217_write_api_hardening/`，零改动交易信号、止损/止盈公式、仓位系数与配置）：加密线闭环 `C-P0-1`（补传 `http_status` 且确定性 4xx 不锁死 `crypto_intent`）、`C-P1-1..4`（开/平仓二档校验、`leverage`/`marginType` 先 `GET` 后 `POST`、`-2021` 分流与 `MARK_PRICE` 预检、看门狗撤单异常隔离）及 `C-P2-1..4`/`C-P3`；美股线闭环 `U-P0-1..3`（15s 止损异常分级与卖单 `clientOrderId` 自愈、`status=="F"` 传 `400` + `pending_buy` 查 `order/history`、收盘移损与看门狗试运行二次锁存移出 `_op_lock` + 退出锁）、`U-P1-1..5`（全平仓入口统一未决追踪含孤儿仓核销、两档卖单 `last_order_filled_qty` 与防覆写成交、RTH 市价兜底重检时段与 10s 终态、卖 `QQQ` 腾挪有界等待 Funding 收敛、`/flatten` 先核销 `pending_buy`）及 `U-P2-1..5`/`U-P3`；新增真实 HTTP 层与契约级单测 `bot/tests/test_write_api_hardening.py`（+89 项），全套本地单测 **`474/474`** 通过。
  - **2026-12-23 `A1_US_150` 美股吊灯 `1.5×ATR` 封顶正式上线（`main` 合并 `7977cd2`，本地全量单测 `639/639`、专项 `165/165` 通过，老法师 R12 双审放行 `P0=0, P1=0`；东京 VPS 美股双容器已零真空热升级至 `c1a6e05`）**　完成 `strategy_us_v4.dc_trail_atr_cap_mult: 1.5` 生产落地与持久化 `entry_atr` 状态机（零改动加密线、开仓信号、初始止损、`U1/U4`、`H1_US` 与 `core_sweep`；回退方式：设为 `0.0` 并重启 `sop-us-v4-bot`，已单调上移的存量止损不自动放宽）；东京 VPS 美股双容器 `sop-us-v4-bot`/`sop-us-v4-web` `healthy`、`:8080/health` `{"ok":true,"readonly":true,"db":"ok"}`、容器内 `test_a1_us_150_trail_cap.py` **`165 passed`**（`sop-crypto-v7` 双容器 `Up 6 days (healthy)` 全程零扰动）；TradingView `测试版4` 云端 `SOP_US_v4` 已同步编译至版本 `7`（0 报错）并重建 `[v4美股]` 预警。
  - **2026-12-26 加密条件单撤单异步延迟与看门狗防抖误暂停热修上线（`main` `5f0eb2b`，本地全量单测 `644/644`、专项 `12/12` 通过；东京 VPS 加密双容器已热升级至 `5f0eb2b`）**　针对 `2026-12-25` 加密实盘 3 笔 `V6` 空单错峰原生止损时 `DELETE /fapi/v1/algoOrder` 返 `code=200`（无 `algoStatus`）零等待回查撞上异步延迟并叠加首轮防抖计数触发误 `/pause`（0 丢单、0 孤儿仓、账目恒等式 `6276.10 - 376.29 + 3.93 = 5903.74U` 核验一致），完成两处靶向修复（零改动交易信号、止损/止盈公式、仓位系数与美股线）：① `BinanceFuturesAdapter.cancel_verified` 新增 `_cancel_poll_delays=(0.3, 0.6, 1.2, 2.0)` 退避轮询、兼容 `CANCELLED` 拼写并安全处理超 3 天归档 `-2013`（仅在 `DELETE` 确认且 `get_open_orders` 实证消失时放行）；② `CryptoBotEngine.run_watchdog` 剔除正常防抖等待态 `debouncing_missing_syms` 免误计 `mismatch_syms` 并清理外部平仓残留防抖键（真实孤儿仓/数量分歧/持续撤单失败仍保持连续 3 次自动 `/pause`）；东京 VPS 加密双容器 `sop-crypto-v7-bot`/`sop-crypto-v7-web` 已重建上线且四容器全 `healthy`（美股双容器 `Up 2 days (healthy)` 零扰动），归档见 `docs/crypto_algo_cancel_watchdog_fix_20261226.md`。
- `pine/` — Pine Script v5 源码备份（云端主版本也在 TradingView Personal Scripts）
  - **`SOP_Crypto_v7_币安4H双引擎版.pine`**：2026-12-08 落地并已上传 TradingView Personal Scripts（0 编译/运行报错，简称 `SOP 加密v7`）：死锁核心 6 主流币白名单、严格因果已收盘 UTC 日线 `EMA10/34` + `ADX14≥25` + `RS63`、双引擎多空对称（`V6+ADX25` `1.15R` 固定止盈 + `DC40` 放量 `≥1.2×` `3.5×ATR` 追踪止损）、UTC 周末禁开新仓与 4 根冷却，**已全面接管替换原 6 条 `[v6加密]` 4H 单标的预警为 6 条 `[v7加密]` 4H 预警**；2026-12-08 夜间完成主图标签升级（全面改用 `%` 百分比显示、放大至 `small` 并支持参数面板切 `normal`、`🏆/🎯/🛑` 区分止盈与止损并带开仓→平仓虚线连线，已同步绑定保存至 `测试版4`）
  - **`SOP_US_v4_币安24H全自动版.pine`**：2026-12-06 经 6 大方向 37 项单变量消融 + 五重反过拟合门禁认证通过的稳健全能王升级版，**2026-12-08 新增默认开启的 `B 1.5% 核卫模式` (`b15_core_mode=true`) 并同步部署至 `测试版4` 前台**（简称 `SOP 美股v4`，0 报错，原 `SOP 美股v3B` 隐藏保留，并同步新建 34 只官方美股/正向 ETF 观察池 `SOP 美股v4`；`+648.7%` / 最大回撤 `12.49%` / 卡尔玛 `1.80` / 夏普 `1.35` / `9/10` 年正收益 / 2022 熊市 `-4.1%`，纯多头 + 深熊空仓避险；内置 `sd≥0.5ATR` 护栏、早警 `RS≥+15%`、突破放量 `≥1.2×` 独立开关；**2026-12-10 第五轮升级**：默认关闭引擎 C (`enable_eng_c=false`, `A4/B0/C0`) 并对齐 `SOP 加密v7` 主图显示模板——全面改用 `%` 百分比显示、`small` 默认字号切换、`🏆/🎯/🛑` 图标与开仓→平仓虚线连线，已同步保存至 `测试版4` 并重建 `[v4美股]` 预警；**2026-12-23 `A1_US_150` 升级**：新增 `dc_trail_atr_cap_mult=1.5` 与 `pos_entry_atr` 引擎 A 吊灯封顶状态机，云端已同步编译至版本 `7`（0 报错）并重建 `[v4美股]` 观察列表预警）
  - **`SOP_US_v3B_币安24H实盘版.pine`**：2026-12-04 基于 `SOP_US_v3` 另存的币安 24H 合约实盘友好版（简称 `SOP 美股v3B`，在 **`测试版4`** 上**隐藏保留**作为备份，原 `SOP 美股v3` 亦隐藏保留）：零改动核心策略逻辑，默认采用 10 年 24H 实证最优高弹性门槛 **`ATR14/收盘价 ≥ 2.5%`**（`+525.41%` 含 30% 滑点 / `PF 1.96` / `DD 18.07%` / `9/10` 年正收益），新增「币安 24H 连续撮合挂单结算 (`use_24h_fill=true`)」、「同票默认防币安合仓 (`split_c_slot=false`)」、出场标签直出 `入场价 → 落点价 (R)`，并补齐「引擎 A 追踪止损上移改单」与「引擎 C 站上 SMA5/满 10 天平仓」手机预警推送
  - **`SOP_US_v3_美股动态全天候版.pine`**：2026-12-04 美股日线 `1D` 动态全天候升级版（简称 `SOP 美股v3`）：在 `US v2` 基础上落地两项 Walk-Forward 盲测通过的零硬编码升级——全池统一「动态波动率护城河 (`ATR14/收盘价 ≥ 2.0%`)」与「主/短双槽隔离（引擎 C 独立短槽不占主仓）+ 预警/看板内置 `RS63` 强弱排槽」；37 标的 10 年 1:1 验算（8% 合约费率）组合收益由 `V2` 的 `+145.74%` 跃升至 `+354.71% ~ +472.86%`、回撤由 `40.89%` 降至 `18.32% ~ 21.43%`
  - **`SOP_US_v2_美股全天候核心版.pine`**：2026-12-03~04 美股日线 `1D` 全天候三引擎版本（334 行，简称 `SOP 美股v2`）：集成品类自动分流（正股突破 `A` / 正向基金回踩 `B` / 强牛高胜率超卖反抽 `C`，严格屏蔽反向衰减基金 `SQQQ/SOXS`）、四态大盘宏观护盾（`QQQ + VIX ≥ 28`）与基金/黄金动态趋势底仓看板；已完成 37 只标的 10 年 1:1 源码零未来函数独立验算
  - **`SOP_US_v1_美股趋势核心版.pine`**：2026-12-03 美股日线 `1D` 趋势核心首版（引擎 `A` 唐奇安 40 日突破 + `RS63 > SPY` + 3.5×ATR 长尾追踪 / 引擎 `B` 基金顺势回踩 `2.5R`）
  - **`SOP_v6_状态自适应版.pine`**：2026-12-03 基于 68 标的 Walk-Forward 与四重反过拟合门禁验证通过的升级版（661 行，简称 `SOP v6 自适应`，在 **`测试版4`** 上隐藏保留作为历史参考；原 6 条 `[v6加密]` 4H 预警已于 2026-12-08 升级切换至 `SOP 加密v7`）：放弃单票过拟合硬编码，收敛回**美股稳健 (`BB42+2D`) / 加密敏捷 (`BB20+单一1.15`) 两套品类底座 + 双核实时状态盾**（`A1` 通道展开 `1.8×BB标准差 ≥ 1.6×有效ATR` + 加密 `4H EMA200` 顺势保护），支持未收盘实时止盈/止损显示与 `TP1` 预警；看板第 5 行显示「**实时状态盾**」，不适配预警名单按 5.9 年长周期实证更新（移除 `SUI`，新增 `AVAX`、`DOGE`、`SQQQ`）
  - **`SOP_v5_币安智选版.pine`**：2026-12-03 币安合约统一 `4H` 单标的智选路由版本（532 行，简称 `SOP v5 智选`，在 **`测试版4`** 上**隐藏保留**；原 21 条 `[v5*]` 预警已退役清理）：基于 68 标的实证结论，实现「**智能单标的路由 + 跟随 v5 单标的止盈自动匹配**」——`NVDA/AAPL/ARM/META/QQQ/SQQQ` 自动走 `严格趋势版(BB42+EMA200)+2D`、`DELL` 走 `稳健版+2E移动止损`、`MSFT/MRVL/TSM/AVGO/PLTR/SOXL/TQQQ/SOXS` 走 `稳健版+2D`、`SOL/AVAX` 走 `敏捷版(BB20)+2E移动止损`、`ETH` 走 `严格趋势版+单一1.15`、`BTC/BNB/LINK` 走 `敏捷版+单一1.15`，并对实测不适配标的在看板第 2 行标红提醒
  - **`SOP_v4_币安极简版.pine`**：2026-12-02 币安合约统一 `4H` 基线版本（497 行，简称 `SOP v4 极简`，在 **`测试版4`** 上保持隐藏保留）：自动识别币安美股永续 (`通用稳健版 BB42 + 周末与低波过滤`) 与加密永续 (`加密敏捷版 BB20`)；内置已收盘 UTC 日线总开关与「日线+4H 震荡/单边双周期检测」；支持 3 档止盈管理模式、二次 `TP1` 平半仓移保本预警与淡色「⚡ 突破参考」开关
  - `SOP_v3C_温和过滤.pine`：加密 `4H` 实盘与预警主力版本（555 行，简称 `SOP v3C 温和`）
  - **`SOP_v3C_极简版.pine`**：独立极简执行对比版 **v2.1 / TV `v28`**（621 行，简称 `SOP v3C 极简`，默认屏蔽全部橙色 `[T3]`、保留多空双止盈、默认 **`严格同向 (仅大小周期共振)`**、新增 **`均线顺排过滤 (EMA50/200)`**、`美股永续 24x7 (4H/1D)` 预设与 **`屏蔽周末新开仓信号`** 开关，及细分大白话行动指令看板）
  - `SRMTF_极速版.pine`：零拖图重算支撑阻力箱体优化版（285 行，简称 `SRMTF 极速`，移除触发全量重算的 `chart.left/right_visible_bar_time` 与 `array.unshift`，采用 Bar 级缓存 + 复用 Box 对象池 + 本周期免 `request.security` + 短历史防 `runtime.error` 报错）
  - `SOP_A股版本1.pine`：A股科创/创业板纯多头基准版（637 行，简称 `SOP A股v1`，含 `[T3]` 三重防线、板块指数联动、20cm 超宽止损保护）
  - `SOP_A股版本1B_死叉过滤.pine`：A股对比优化版（653 行，简称 `SOP A股v1B`，2026-11-30 **方案 B** 去垃圾桶化重构版；标签纵坐标错开至 `low - atr14 * 2.1`，仪表盘默认 `Bottom Right`）
  - `SOP_Resonance_Engine_v2.pine`：`v2.1` 基准引擎（512 行，已修复 4 项问题）
  - `SOP_v3_TestA_动量双门槛.pine`：严格动量双门槛测试版 A
  - `SOP_v3_TestB_纯结构过滤.pine`：严格结构测试版 B
  - `SOP_Resonance_Engine_v1.pine`：`v1` 历史归档
- `docs/` — 分析报告与实盘验收记录
  - **2026-12-27~28 互补研究墓地归档（`origin/feat/vwap-complement-study @ d27e7a6`，未合入 `main`）与 P1（R1 美股永续资金费 Carry）斩首快检结案**：五轮纯日线/4H OHLCV 互补与结构研究全部 **`No-Go`**——① 斐波那契+缠论一期 `fib_chan_phase1_cert_20261227.md`（`0/10` 过线）；② 纯缠论二期 `pure_chan_phase2_cert_20261227.md`（`0/16` 过线）；③ 缠论三期互补与 `Complement-Go` 六门禁 `chan_complement_phase3_cert_20261227.md`（`0/5` 签发）；④ 加密低趋势插针假突破 `rt19_sfp_complement_cert_20261227.md`（`0/1` 过 `0/6`、邻点 `0/17`）；⑤ 双锚点 VWAP 回归互补+四合一 OHLCV 归因 `vwap_complement_cert_20261228.md`（老法师 R2 放行 `P0=0, P1=0`、`511/511` 单测 + `--verify` 通过，正式中心 `0/8` 全部 `No-Go`、邻点 `1/232`、四合一归因原生/互补家族最小 BH-FDR `q_bh = 0.8763 / 0.7127` 全未过 5%）。**2026-12-28 R1 币安美股永续资金费中性 Carry 斩首快检（`/fapi/v1/fundingRate` 实测）严格 `No-Go`**：已拉取 15 只非杠杆美股/ETF 永续 `48.5%–80.8%` 结算周期资金费为 `0`；`QQQUSDT`（`N=826`，2026-04-03~12-28）毛年化 `+1.93%` / 1× 扣费 `-0.50%` / 1.5× 资金占用 `-0.34%`，`SPYUSDT` 毛年化 `-2.62%`，已拉取前 5 高流动性（`NVDA/MSTR/MU/QQQ/SPY`）中位数毛年化 `+3.73%` / 1× `+1.30%` / 1.5× `+0.87%`，远低于同期 `BOXX` 代理基准（2026-04~12 `^IRX 3.806% - 0.19% = 3.616%`）；2026 宏观谨慎/深熊日 `QQQUSDT` 扣费折 1.5× 仅 `+3.21%`（未达比国债高 `+3pp` 门槛），`MSTR/TSLA` 深熊期翻负（`-2.08%/-0.32%`），高费个股 `MU` (`+16.43%`) / `NVDA` (`+25.58%`) / `INTC` (`+21.06%`) 均突破 4H `15%` 跳空红线。**综合裁决**：停止在纯日线/4H OHLCV 挖新策略/滤网，维持现网 `BASE_A1`，未来 3–6 个月聚焦实盘 `/slippage`、`/yield` 与资金费真实对账。
  - **`crypto_algo_cancel_watchdog_fix_20261226.md`**：**2026-12-26 `SOP_Crypto_v7` 条件单撤单异步延迟与看门狗防抖误暂停修补报告**（`main` `5f0eb2b`，本地全量单测 `644/644`、专项 `12/12` 通过；东京 VPS 加密双容器已热升级至 `5f0eb2b`，四容器全 `healthy`，美股双容器零扰动）
  - **`c2_crypto_xs3d_phase2_stress_cert_20261222.md`**：**2026-12-23 3A `C2_CRYPTO_V7_XS3D` Phase 2A 离线深度压力测试终审报告**（合入 `main` `ecf0409`，双审工程放行 `P0=0, P1=0`、`47/47` 单测通过、`--verify` 逐字节一致；九档全部未过 `G3`——中心档 `XS_K15_N3_W30` 过 `G1/G2/G4/G5` 但 `Q4_59` 历史回撤增幅 `+0.2505pp > +0.20pp`，邻域 `K=10/20` 缺乏高原且共享账户极端空头 `+200%` 均负权益；终审裁决 **`No-Go`**，不启 Phase 2B，签发归档 `docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/04_SIGNOFF.md`）
  - **`dir_c_crypto_pit_expansion_cert_20261222.md`**：**2026-12-22 方向 C 加密扩容阶段一认证报告**（合入 `main` `e7c0939`，`47/47` 单测通过，三中心 `C1A/C1B/C2` 均 **`No-Go`**）
  - **`dir_b_us_alpha_expansion_cert_20261222.md`**：**2026-12-22 方向 B 美股扩容与动态选池认证报告**（合入 `main` `cd4a016`，`107/107` 单测通过，四中心 `B1A/B1B/B2/B3` 均 **`No-Go`**）
  - **`live_write_api_selfcheck_plan_20261217.md`**：**2026-12-17 加密实盘 `-4067` 故障复盘与双线写接口（`POST`/`DELETE`）靶向排雷方案**（对应双模型闭环整改签发见 `docs/dev_loop/20261217_write_api_hardening/04_SIGNOFF.md`）
  - **`crypto_1m_maker_microstructure_20261217.md`**：**2026-12-17 方向 1B 加密 `SOP_Crypto_v7` `1m` 微结构挂单执行认证报告**（`CORE6` 2,221 信号入场窗 `100%` 命中、`32/32` 单测通过、两截点 `12/12` 物理截断误差 `0.0`；严格穿透口径下首选 `POST_ONLY_IOC_FB (T=10m, off=0bp)`：`5bp` 入场冲击下年化净增 `+7.03/+8.43 pp`、回撤降 `-0.91/-0.75 pp`、邻点 `5/5` 全正、同信号配对净优势 `+7.90/+7.95 bps/笔`、65/35 联合 5,000 次抽样全面改善，但 `0bp` 冲击下年化仅 `+0.57/+1.22 pp` 且正邻点仅 `1/5` / `2/5`；终审裁决 **`Conditional-Go`**，当前维持现网 IOC 不变，待实盘 `/slippage` 累计样本证实平均入场滑点 `>= 5 bps` 后再立项启用）
  - **`us_qqq_vol_cap_cert_20261217.md`**：**2026-12-17 方向 1A 美股 `QQQ` 波动率控仓离线高原认证报告**（45 组网格 + 4 池 + 4 危机逐日复盘 + 65/35 5,000 次耦合抽样，`16/16` 单测通过、两截点 `106` 份 CSV 物理截断误差 `0.0`；危机增量限仓仅 2000 年生效、2008/2020/2022 为 `0` 天，动态池水下期仅缩 `1.41%` 且联合尾部微幅劣化；终审裁决 **`No-Go`**，维持美股现网配置不变）
  - **`strategy_panorama_and_2027_outlook_20261214.md`**：**2026-12-14 策略全景剖析、交易员实战行动与心态指南及结合全球实时信息的 2027 年 1–4 季度美股/加密展望报告（大白话版）**
  - **`deployed_a96ebae_master_report_20261213.md`**：**2026-12-13 现网最新基线（`a96ebae`）全周期、去幸存者偏差权威基准报告**（已修复 6 份回测脚本 `"legacy"→"legacy2000"`、`"crashed"→"crashed19"` 漏筛漏洞；5.9Y `Q4_NEW34` 联合纯交易 `32.89% / 17.76% DD / 卡尔玛 1.85 / 夏普 1.59`，含 `t-1` 保守生息 `35.69% / 17.27% DD / 卡尔玛 2.07`；去幸存者 `PIT_TOP30` 5.9Y/8.9Y 联合 `34.09% / 17.60% DD` 与 `41.85% / 17.06% DD`；2,000 次真正耦合 `H1+H5b` 5 年块抽样 `P95/P99 DD 23.76%/27.10%`、任一子账号触熔断概率 `2.40%` (`PIT 1.20%`)）
  - **`crypto_anti_slippage_research_20261213.md`**：**2026-12-13 加密 `SOP_Crypto_v7` 降换手与抗滑点四路 35 组只读深度研究报告**（16 组物理删未来 CSV 误差严格 `0.0`；证伪拉长周期 `8H/12H/1D` 及混编、证伪关 `V6` / 放宽止损与纯回踩 Maker；确认 `R3_C2_WICK_000/005` 为有条件备选与 `R4_MAKER_010_FB` 为执行层储备，并量化揭示 `+10bp` 开仓冲击可令年化由 `42.2% → 32.0%`，验证维持 `a96ebae` 内核不变并优先落地 Phase 3 真实滑点观测）
  - **`audit_original_live_baseline_cleanroom_20261212.md`** & **`audit_2adb957_independent_cleanroom_20261211.md`**：**2026-12-11~12 现网原版基线与 `2adb957` 候选升级包零信任独立洁净室终审报告**（8 截点物理切盘 `0.0000000000` 零前瞻、99 股 `PIT_TOP30` 去幸存者偏差与 `H1_US` 2000 科网救命实证、5,000 次耦合块抽样、否决激进 `U4_STRONG 2.0%` 与 `C2` 盘中移保本 `-2021` 风险，完成第六轮 5 项实盘工程加固补丁及**方案 2 纯仓位乘数 `C1+C3` + `U1+U4_MILD`** 实盘落地）
  - **`daily_ops_playbook_zh.md`**：**SOP 双线全自动系统日常极简操作手册（大白话版，2026-12-10）**：覆盖 30 秒极简速查表、模拟盘 → 小资金封顶全自动 → 全额复利切换清单（跳过半自动 + 清模拟盘旧库红线）、每天/每周/每月手机节奏、TradingView 7 预警双核对法、出入金与 `/rebalance` 跨赛道调仓、美股 `Simple Earn` 活期赚币 & 加密联合保证金 `BFUSD/LDUSDT` 生息主流程、7 类突发应急卡片与电脑端兜底 SSH 命令卡
  - **`universe_governance_sop_zh.md`**：**SOP 观察池月度/季度/年度治理与态势感知操作手册（2026-12-10，2026-12-11 落地首次 Q4 换血）**：配合只读筛选程序 `bot/tools/universe_screener.py` 与配置模板 `bot/config/universe_awareness.example.yaml`，实现量化硬筛（`ATR%`/`RS63`/`RS126`/`EMA200`/行业 `≤35%` + **15 分趋势平滑度 `ER63+R²`** + `binance_all` 币安全量与主流高流动性交集 + 24H 负缓存 + 共享加锁 TwelveData）+ 财报/时政/热点态势感知软参考（`±10` 分封顶）+ 持仓只读保护锁 + **Telegram `/screen [fast|all]` 异步只读体检**（`112/112` 单测通过，东京 VPS `150b84d` 线上 `108 passed / 4 skipped / 0 failed` 且 `519` 只秒级 `1.75s` 出报告）；经 27 年零未来函数反慢爬选池因子实证（`backtest/run_us_v4_anti_whipsaw_selection_cert.py`，实锤 `atr_med126` `IC=+0.173` 为唯一强跨年因子、证伪历史突破胜率与强追平滑度硬过滤），已完成 **2026-Q4 首次 5 出 5 进换血**（`ORCL/BABA/COST/BRK-B/INTC → CRWD/PDD/CCL/RKT/MRNA`，半导体占比由 `35.7%` 降至 `32.1% ≤ 35%`），并于 **2026-12-14 实盘前基于东京 VPS 514 只币安在架美股纯客观新版 `S7` 实测完成终版 5 出 5 进换血**（`NFLX/JPM/GS/XOM/QCOM → PANW/SHOP/ACN/SPOT/REGN`，半导体占比进一步压降至 `28.6% ≤ 35%`，双线模拟盘及真实账户均为 0 野仓无持仓锁，归档见 `docs/reports/universe_review_s7_live_20261214.md`），并同步更新 TradingView `SOP 美股v4` 观察池与 `[v4美股]` 预警及修复 `/help` `<金额>` HTML 转义）
  - **`audit_round4_cleanroom_and_h1_upgrade_20261210.md`**：**2026-12-10 第四轮独立洁净室深度审计、全量 18 项 `P0–P3` 工程整改（`P0-1` 尘埃/重入金 `NAV` 休眠新纪元、`P0-2` `Simple Earn` 活期净值计入、`P1-1` `16:05 ET` 锁拆分解阻 15s 止损、`P1-2` 双线 `peak_fav` 持久化、`P1-3` 前置实证成交 0 延迟核销、`P1-4` 候选顺延、`P1-6` 夜盘宽点差虚价过滤、`P1-7` 熔断卫星收紧与 `/resume` `50%` 试运行期、`P2/P3` 全收口）及 `H1` 渐进式动态回撤降档 + `H5b` 跨赛道 `65/35` `±8%` 再平衡 `/rebalance` 升级闭环记录（全套 `99/99` 单测 100% 通过，东京 VPS `2e84ba7` 四容器线上 `healthy` 验收通过）**
  - **`audit_round3_us_v4_crypto_v7_20261209.md`**：**2026-12-09 第三轮全量回溯与新审计报告（含二轮 41 项 `eb96b8c` 逐项验证 + 新发现 6 项 P1 / 12 项 P2 / 8 项 P3 及其全面整改闭环记录）**
  - **`audit_round2_remediation_plan_20261209.md`**：**2026-12-09 二轮审计逐项源码核对、5 大实质根因复盘与 3 批次系统性整改方案**（对应原始审查报告 `audit_round2_us_v4_crypto_v7_20261209.md`，批次 1–3 与三轮审计收口已全部落地并通过全套单测，原 `P0-1` 上线红线已解除）
  - **`audit_round2_us_v4_crypto_v7_20261209.md`**：2026-12-09 第二轮全面独立审查原始报告（覆盖 `b8c51fe..5803348`，含 P0-1、17 项 P1、P2/P3 与已验证正确项）
  - **`v4_v7_audit_remediation_and_pit_cert_20261209.md`**：**2026-12-09 全面独立审计整改、27 年逐日盯市可复现基准、美股熔断 × `QQQ` 多轮联动消融、美股/加密按时点动态选池（Point-in-Time）去幸存者偏差认证与加密 `1.43%` 档专项认证报告**（实证拍板 `35%` 熔断 + 同步清零 `QQQ (0.0)` 为最优；美股 95 股宽池 PIT 年选 Top30 27 年年化 `14.0%–16.3%` 跑赢 `QQQ` `7.33%`；加密 PIT 季度 Top6 近 5.3 年 `+351.6%` / 2018–21 `+725.0%`；同时显式披露静态池事后选池溢价与独立蓝筹池跑输 `QQQ` 风险，全中文）
  - **`full_audit_us_v4_crypto_v7_tg_20261209.md`**：2026-12-09 独立全面审计原始报告（P0–P3 整改依据）
  - **`v4_boxx_cash_parking_cert_20261209.md`**：**`SOP_US_v4 B 1.5%` 深熊/闲置现金停泊 `BOXX/SGOV/SHV/BIL` 10 年认证报告**（实证 `No-Go` 自动交易 `SGOV/SHV/BIL` 等月派息短债 ETF：受 `30%` 预扣税与 `0.11%` 双边摩擦挤压净增益微乎其微；`BOXX` 仅深熊连续 `≥5` 日为唯一正贡献短债标的但 10 年仅增厚 `+0.3%` 年化且有 `T+1` 换股踏空风险；**最推荐实盘路径**：深熊撤回 `USDC` 现金直接走币安活期赚币 `Simple Earn` 吃 `0` 摩擦利息，`BOXX` 仅作超大资金低优先级可选，全中文）
  - **`scheme_b_aggressive_master_report_20261208.md`**：**方案 B 进取档（总资金 `65%` 美股 `SOP_US_v4 B 1.5%` + `35%` 加密 `SOP_Crypto_v7 @ 1.43%` + 实盘 `BFUSD/LDUSDT` 生息）终极综合收益与 `2W–50W USDT` 多资金规模实战报告**（8.9 年拼接 `+5,030.8% / 51.3 倍`、近 5.3 年实盘主段 `+534.2% / 年化 41.4% / 回撤 18.56% / 夏普 1.72`，半年再平衡 `+596.6% / 年化 43.9% / 夏普 1.81` 且 10/10 分段全正，含 10,000 次块抽样与股币双杀休克矩阵，全中文）
  - **`cross_asset_r1_r2_backtest_20261208.md`**：跨赛道「路线 1（闲置生息）+ 路线 2（跨赛道资金分层至美股/黄金）」8.9 年联合回溯验证报告（美股与加密日收益相关系数 `+0.01`、312 危机 `-0.34`、2022 熊市 `-0.19`，3 截点物理删未来误差 `0.0`，全中文）
  - **`us_v4_cloud_independent_audit_20261207.md`**：美股云端落地策略（东京 VPS `SOP_US_v4 B 1.5%` + TV `测试版4`）独立洁净室审计报告（综合 `8.5/10`；3 截点物理删未来 `0` 误差、10,000 次块抽样复核 `35%` 熔断合理；已按审计修复 `market_data.py` `FRED VIXCLS` T+1 滞后回退并同步升级 Pine `B 1.5%` 核卫开关，全中文）
  - **`crypto_abc_champions_independent_audit_20261207.md`**：加密 A / B / C 决赛方案独立洁净室审计报告（已据此完成 `crypto_abc_grand_pk_20261207.md` v2 纠偏闭环，全中文）
  - **`crypto_abc_grand_pk_20261207.md`**：`SOP_Crypto_v7` 升级路线 A / B / C 综合大 PK 完整深度分析与实盘建议报告（v2 独立审计纠偏终版：5 截点物理删未来 `0.0000` 误差 + 严格因果 `GLD` + 双钱包隔离与 `0.10%+0.05%` 现货摩擦 + 逐日 30 天移动块抽样 + 单一标准双轨黑天鹅休克测试；彻底淘汰装甲 BTC 及账户内黄金核卫，唯一实盘定版为纯 `SOP_Crypto_v7` + 保守闲置 USDT 生息 `A2/A4`，`0.75%` 档熔断 `30%` / `1.00%` 档熔断 `35%`，全中文）
  - **`crypto_v8_core_sweep_cert_20261207.md`**：`SOP_Crypto_v8` 核卫架构认证报告（6 大方向 22 项消融 + 2018–2021 盲测 + 真实 8H 资金费 + 10,000 次块抽样，全中文）
  - **`crypto_v7_independent_audit_20261207.md`**：`SOP_Crypto_v7`（`V7_VOL12_NOWKND` `4H` 双引擎）六维独立深度审计报告（2018–2021 真样本外 `+698.4%`、真实币安 8H 历史资金费率与 `0.20%` 止损滑点 `+405.7%`、暴雷山寨池红线与核心 6 币无幸存者依赖、CSCV-PBO `43.7%` 与 10,000 次块抽样风控校准，全中文）
  - **`v4_independent_audit_and_b15_upgrade_20261207.md`**：`SOP_US_v4` 27 年独立四维审计（2000–2016 真样本外、抗暴雷 54 池与独立 34 蓝筹池、CSCV-PBO 与 10,000 次 Bootstrap）及核卫架构 `B 1.5%` 档位最终拍板升级认证报告（全中文）
  - **`v4_earnings_guardrail_cert_20261206.md`**：`SOP_US_v4` 美股财报日避雷护栏 10 年零未来函数严格认证报告（SEC EDGAR 28 只正股 `1,092` 条官方财报日历，14 组护栏全部未通过五重门禁，实证裁决 `No-Go` 保持纯洁版）
  - **`us_v3b_optimization_certification_20261206.md`**：`SOP_US_v3B → SOP_US_v4` 6 大方向 37 项单变量消融、参数高原、3×3 费率滑点矩阵、5 段 2 年切块、跨 `ATR≥2.0%` 泛化及深熊黄金/收息空头对冲 10 年补测全中文认证报告
  - **`cloud_vps_deployment_guide_20261206.md`**：阿里云/腾讯云东京或新加坡轻量应用服务器选购、币安独立子账号 IP 白名单配置、`inspect_binance` 摸底与 `paper → semi_auto → live` 灰度上线保姆级手册
  - **`us_v3b_24h_verification_20261204.md`**：`SOP_US_v3B` 币安 24H 连续撮合挂单结算与 30% 隔夜缺口滑点压测 37 标的 10 年全量验算报告（全中文）
  - **`us_v3_pine_full_verification_20261204.md`**：`SOP_US_v3_美股动态全天候版.pine` 37 只标的 10 年 1:1 源码独立验算、三档费率压测与 `V3` vs `V2` 全中文对比报告
  - **`wf_per_symbol_vs_unified_report_20261204.md`**：美股 34 标的 10 年 + 加密 10 币 5.9 年严格 Walk-Forward 盲测报告（证伪长数据版 V5 单票择优，验证观察池分槽 + 动态波动率护城河 + `RS63` 排槽）
  - **`us_v2_pine_full_verification_20261204.md`**：`SOP_US_v2_美股全天候核心版.pine` 37 只标的（20 科技正股 + 8 非科技龙头 + 8 基金 + 1 黄金）10 年 1:1 源码独立验算全中文报告（含 `A/B+C` vs 纯 `A/B`、`8%` 合约费率 vs `0%` 现货、看板底仓双口径验算）
  - **`us_core_v2_evolution_report_20261203.md`**：`SOP_US_v2` 跨行业 37 标的扩池、四态宏观、引擎消融与美股熊市做空证伪报告
  - **`us_core_final_integration_report_20261203.md`**：美股 `A+B+C` 八大组合架构 (`S1–S8`) 10 年实证整合建议报告
  - **`us_highwr_engine_c_report_20261203.md`**：高胜率引擎 `C`（强牛 `RSI(2) ≤ 5` 快反抽，`63.3%` 胜率）10 年研究报告
  - **`us_core_v1_evolution_report_20261203.md`**：`SOP_US_v1` 美股日线趋势核心版 10 年演化与双引擎实证报告
  - **`v5_vs_v6_longterm_comparison_20261203.md`**：`SOP v5` vs `SOP v6` 21 只观察池全历史对比报告
  - **`v7_evolution_research_20261203.md`**：`SOP v7` 双赛道自我进化与 6 年长周期研究报告（加密 5.9 年 4H 震荡止血 + Donchian 互补，及美股/ETF 6 年日线 & 2.9 年 4H 四大非均值回归趋势/波段架构实证对比）
  - **`v6_longterm_stress_report_20261203.md`**：`SOP v6` 长周期跨牛熊终极压测报告（加密 10 币 5.9 年 `4H` + 美股 20 & ETF 8 `2.9 年 4H` + `6 年 1D` 全量盲测与观察池剔除/入选实证）
  - **`v5_evolution_report_20261203.md`**：`SOP v5 → v6` 自我进化全量消融、Walk-Forward 盲测 PK、多币组合并发实证及 `MRVLUSDT.P` 两图逐笔复盘全中文报告
  - **`v4_scale_backtest_report_20261202.md`**：68 只币安合约（美股正股市值前 50 + 热门 ETF 8 只 + 加密主流前 10）`4H` 大规模横评、多币共享组合并发模拟与美股 Top 10 / 加密 Top 5 可行性全中文评估报告
  - **`sop_v4_binance_playbook_20261202.md`**：`SOP v4` 核心架构、币安合约 4 步实盘操作（平半仓+移保本 `0.12%` 缓冲、移动止损图解）与今日实证总览
  - **`v4_binance_4h_backtest_report.md`**：19 只币安合约（美股永续 12 只 + 加密永续 7 只）统一 `4H` 基线全中文回测实证报告（含分标的明细与最近 10 笔逐笔可核对流水）
  - **`v4_upgrades_backtest_report.md`**：`SOP v4` 三大优化方向与「日线+4H 震荡/单边自适应分批止盈」对比实证报告（全中文表格）
  - `v4_pullback_backtest_report.md`：Phase B-1 `SOP v4` 顺势回踩原型在美股 `2H/4H/1D` 与加密 `4H` 的 IS/OOS 盲测报告（严格 Go/No-Go 未通过暂缓记录）
  - `v3_1year_backtest_report.md`：近 1 年（加密 7 币 + 美股 10 标的）全量回测对比报告（含第五章 `v3C` 迭代与第六章 **2026-12-01 回测 1 根错位勘误及零未来函数基准**）
  - `sop_live_trading_playbook_20261130.md`：SOP 系统 10 秒看盘三步法、多空止盈用法、`1.5R` 空间法则、双图同步回放指南及 `NVDA/TSM/SKHYNIX/TQQQ` 实盘复盘手册
  - `ashare_star_chinext_backtest_report.md`：A股科创板/创业板（12 标的 `1D` T+1）`v2`/`v3A`/`v3B`/`v3C` 与 `SOP A股v1` 回测报告
  - `forensics_002046_t3_analysis.md`：`002046` 国机精工 7–8 月连环 `[T3]` 接飞刀尸检与 `[T3]` 三重防线验证报告
  - `tradingview_test1_analysis.md`：指标体系拆解、信号颜色与周期权重说明
  - `walkthrough.md`：`v3` A/B 测试实盘对比与 2026-12-01~02 统一收尾记录
  - `images/`：`test3_v3c_templates_overview.png`、`test3_v3c_alerts_verified.png`、`test3_v3c_clean_overview.png`、`test3_v3c_clean_polished.png`、`test3_20261201_alerts_verified.png`、`test3_20261201_v21_alerts_verified.png`、**`test3_20261202_unified_verified.png`**、**`test4_v4_btcusdt_verified_20261202.png`**、**`test4_v5_alerts_verified_20261203.png`**、**`test4_v6_verified_20261203.png`**、**`test4_v6_alerts_verified_20261203.png`**、**`test4_us_v4_b15_verified_20261208.png`**、**`test4_crypto_v7_alerts_verified_20261208.png`**、**`test4_v4_us_and_v7_crypto_alerts_verified_20261208.png`**
- `backtest/` — 本地零第三方依赖回测引擎
  - **2026-12-22~23 方向 B / 方向 C / 3A `C2` Phase 2A 离线认证套件**：`run_dir_b_us_alpha_expansion.py` / `test_dir_b_us_alpha_expansion.py`（方向 B，`107/107` 通过，`No-Go`）、`run_dir_c_crypto_pit_expansion.py` / `test_dir_c_crypto_pit_expansion.py`（方向 C 阶段一，`47/47` 通过，`No-Go`）、`run_c2_crypto_xs3d_phase2.py` / `test_c2_crypto_xs3d_phase2.py`（3A Phase 2A，`47/47` 通过，`No-Go`）
  - **2026-12-17 方向 1A / 1B 离线认证套件（`16/16` + `32/32` 单测全绿，物理截断误差 `0.0`）**：`run_us_qqq_vol_cap_cert.py` / `test_us_qqq_vol_cap_cert.py`（方向 1A `QQQ` 波动率控仓高原认证，`No-Go`）、`fetch_crypto_1m_entry_windows.py` / `run_crypto_1m_maker_microstructure.py` / `test_crypto_1m_maker_microstructure.py`（方向 1B 加密 `1m` 微结构挂单认证，`Conditional-Go`）
  - **2026-12-13 现网 `a96ebae` 权威基准与加密降换手/抗滑点四路只读研究套件（Python 洁净室零前瞻 + 16 组物理切盘 `0.0` 误差）**：`run_deployed_a96ebae_master_backtest.py`（`results_deployed_a96ebae_master.json`，含修复 `legacy2000/crashed19`、真实耦合 `H1+H5b` 2,000 次块抽样与 `t-1` 生息）与 `run_crypto_anti_slippage_research.py`（`results_crypto_anti_slippage_research.json`，35 组四路抗滑点认证）
  - **2026-12-09 审计可复现认证与按时点动态选池套件（Windows PowerShell 5.1 + 内联 C#，零未来函数违规 `0`）**：`fetch_us_27y_audit_data.ps1`（`data/us_27y_audit/` `102` 只美股 `1999–2026`）、`run_us_v4_27y_and_breaker_cert.ps1`（`results_us_v4_27y_and_breaker_cert.json`：27 年逐日盯市 `B 1.5%` `+11,035.6%` / 回撤 `34.40%`、近十年 `+1,680.2%` / 回撤 `29.40%`、三轮熔断×QQQ联动与精确 `CSCV-PBO/DSR`）、`run_us_v4_pit_universe.ps1`（`results_us_v4_pit_universe.json`：95 股宽池 PIT 去幸存者偏差回测）、`run_crypto_v7_pit_and_143_cert.ps1`（`results_crypto_v7_pit_and_143_cert.json`：现网 `1.43% + 0.714/3.0 + 40%` 专项认证 `+893.03%` / 回撤 `31.78%` / `P(DD≥40%)=42.2%` + 加密 PIT 季度 Top6 + `CSCV-PBO/DSR`）
  - **美股 `SOP_US_v4 B 1.5%` 闲置现金停泊 `BOXX/SGOV/SHV/BIL` 10 年认证（2026-12-09，Windows PowerShell 5.1 + 内联 C#）**：`fetch_tbill_etf_data.ps1`、`run_v4_boxx_cash_cert.ps1`、`results_v4_boxx_cash_cert.json`、`data/tbill_etf/`（`BOXX` / `SGOV` / `SHV` / `BIL` / `^IRX` 日线 OHLCV 与分红）
  - **加密永续 `SOP_Crypto_v7 → V8` 消融与 A / B / C 综合大 PK（2026-12-07，Windows PowerShell 5.1 + 内联 C#）**：`fetch_crypto_v8_audit_data.ps1`、`fetch_paxg_4h.ps1`、`run_backtest_crypto_v8_ablation.ps1`、`run_backtest_crypto_v8_cert.ps1`、`run_backtest_crypto_abc_pk.ps1`、`results_crypto_v8_*.json`、`results_crypto_abc_pk.json`、`data/crypto_v8_audit/`（核心 6 币真实 8H 历史资金费率 + 10 老币 2017–2021 4H 盲测集 + 币安 `PAXGUSDT` 4H 现货）
  - **加密永续 `SOP_Crypto_v7`（`4H` 双引擎）5.9 年 `1D` vs `4H` PK 与五重反过拟合门禁认证（2026-12-07，Windows PowerShell 5.1 + 内联 C#）**：`run_backtest_crypto_1d_vs_4h.ps1`、`results_crypto_1d_vs_4h.json`（证伪加密 `1D` `p>0.07`）、`run_backtest_crypto_v7_short_upgrade.ps1`、`results_crypto_v7_short_upgrade.json`（多空均衡解剖与周末新开仓 `-10R` 排雷）、`run_backtest_crypto_v7_cert.ps1`、`results_crypto_v7_cert.json`（正式冠军 **`V7_VOL12_NOWKND`**：`V6+ADX25` + `DC40 放量≥1.2×` + 屏蔽周末新开仓，核心 6 币 `+623.0%` / 年化 `44.9%` / 回撤 `20.71%` / 因子 `1.61` / 夏普 `1.44` / 严苛费率 `+493.7%` / 全 10 币泛化 `+970.1%` / `5/6` 年正收益（2021 年 `-1.8%`） / `p=0.0002`）
  - **美股 `SOP_US_v4` 10 年风险缩放与现货 vs 合约对比（2026-12-06，Windows PowerShell 5.1 + 内联 C#）**：`run_v4_risk_scaling.ps1`、`results_v4_risk_scaling.json`（零未来函数校验通过；普通美股现货 `SPOT_150` `1.5%` 风险/`1.0×` 零杠杆：`+1,412.8%` / 年化 `31.5%` / 回撤 `15.92%` / 卡尔玛 `1.98` / 夏普 `1.48`；永续合约 `FUT_200` `2.0%` 风险/峰值 `2.13×`：`+2,754.0%` / 回撤 `23.91%`，`15%` 高费率压测 `+1,798.7%` / 回撤 `25.49%`）
  - **美股全天候 `SOP_US_v1/v2` 10 年 37 标的研发与 1:1 验算（Windows PowerShell 5.1 + 内联 C#）**：`fetch_us_core_10y.ps1`、`fetch_us_v2_expand.ps1`、`run_backtest_us_core.ps1`、`run_backtest_us_highwr.ps1`、`run_backtest_us_integration.ps1`、`run_backtest_us_v2.ps1`、`run_verify_us_v2_pine.ps1`、`results_us_*.json`、`results_verify_us_v2_pine.json`、`data/us_core_10y/`、`data/us_v2_expand/`
  - **`SOP v5` vs `SOP v6` 21 观察池全历史对比（Windows PowerShell 5.1 + 内联 C#）**：`fetch_v5_vs_v6_full.ps1`、`run_backtest_v5_vs_v6.ps1`、`results_v5_vs_v6_full.json`、`data/v5_vs_v6_full/`
  - **6 年长周期双赛道 `SOP v7` 研究与 `SOP v6` 压测（Windows PowerShell 5.1 + 内联 C#）**：`fetch_v6_longterm_data.ps1`、`run_backtest_v6_longterm.ps1`、`results_v6_longterm.json`、`run_backtest_v7_research.ps1`、`results_v7_research.json`、`data/v6_longterm/`（加密 10 币 `4H` 5.9 年 + 美股 20 & ETF 8 `4H` 2.9 年 & `1D` 6 年）
  - **68 标的 `SOP v6` 进化消融与 Walk-Forward 验证（Windows PowerShell 5.1 + 内联 C#）**：`run_backtest_v5_evolution.ps1`、`results_v5_evolution.json`
  - **68 标的 `SOP v4/v5` 大规模回测（Node.js ESM + PS 抓包）**：`fetch_binance_v4_scale.ps1`、`run_backtest_v4_scale.mjs`、`results_v4_scale.json`、`data/v4_scale/`（68 份 CSV + `universe_meta.json`）
  - **币安合约 `4H` (`SOP v4`, Windows PowerShell 5.1 + 内联 C#，免 Node/Python)**：`fetch_binance_tradifi_4h.ps1`、`run_backtest_v4_binance.ps1`、`run_backtest_v4_report.ps1`、`run_backtest_v4_upgrades.ps1`
  - **Node.js ESM 脚本（加密/美股，已修复 `events[0]` 1 根对齐且带严格零未来函数断言）**：`run_backtest_v3c.mjs`（基准 `v2` vs `v3C` vs `极简版`）、`run_backtest.mjs`（`v2` vs `v3A`/`v3B`）、`run_backtest_pullback.mjs`（回踩原型盲测）、`fetch_data.mjs`、`fetch_ashare_data.mjs`、`forensics_extra.mjs`、`inspect_results.mjs`、`results.json`、`results_v3c.json`、`results_pullback.json`
  - **Windows PowerShell + 内联 C# 脚本（A股，免 Node/Python）**：`run_backtest_ashare.ps1`、`forensics_002046_t3.ps1`、`forensics_002466_t1.ps1`、`fetch_ashare_data.ps1`、`fetch_002046_data.ps1`、`results_ashare.json`
  - `data/`：**68 份历史 OHLCV CSV**（币安真实 `4H` 19 份：`bn_us_*_4h.csv` 美股永续 12 份 + `bn_crypto_*_4h.csv` 加密永续 7 份；Yahoo/Binance 旧库 49 份：加密 7 币 `4h/1d` 14 份 + 美股 10 正股 `2h/1d` 20 份 + A股 15 份）

---

## 2. TradingView 云端布局与严格红线

| 布局名称 | URL | 角色与操作红线 |
| :--- | :--- | :--- |
| **`测试版4`** | `https://www.tradingview.com/chart/ckt1ey0k/` | **2026-12-08 同步升级为 `SOP 美股v4` (`SOP_US_v4 核卫B1.5%`, `b15_core_mode=true`) 前台看盘工作台**，与东京 VPS `B 1.5%` 完全对齐（保存于 `NASDAQ:NVDA` `1D`，`Autosave = OFF`，0 报错；**隐藏挂载** **`SOP 加密v7`** 供切 4H 看币一键点眼睛开启，另隐藏保留 `SOP 美股v3B`、`SOP 美股v3`、`SOP v6 自适应`、`SOP v5 智选`、`SOP v4 极简`；全账号自定义观察池已精简为 **2 个主池**：34 只美股 **`SOP 美股v4`** + 6 只加密 **`SOP 加密v7`**；现网全账号服务器预警统一为 **7 条 `Active` 预警**：`1` 条美股 `1D` 观察池预警 **`[v4美股] SOP 美股v4 [1D] - SOP 美股v4`** + `6` 条加密 `4H` 单标的预警 **`[v7加密] ...`**）。 |
| **`测试版3`** | `https://www.tradingview.com/chart/DCIeXyPA/` | **加密/美股 `v3C` 看盘与预警工作台**（双屏：左 `4H` / 右 `1D`，2026-12-02 凌晨已完成 `SOP v3C 极简 v28` 前后台统一保存：`SRMTF 极速`, `EMA/MA`, `TLPv27.0`, **`SOP v3C 极简` (`v28`)** 与隐藏保留的 `SOP v3C 温和` + 3 副图）。 |
| **`A股版本1`** | `https://cn.tradingview.com/chart/M6w6lgSp/` | **A股策略迭代与双版本对比工作台**（双屏：左 `2H` 执行 + 右 `1D` 宏观，当前保存于 `SZSE:002466`，两侧并列挂载 `SOP A股v1` + `SOP A股v1B` + `SRMTF`, `EMA/MA`, `TLPv27.0` + 3 副图，0 报错）。 |
| **`测试版2`** | `https://www.tradingview.com/chart/BqVPeGYG/` | 生产稳定版 (`v2.1`)，**未经用户明确指令禁止打开或修改**。 |
| **`测试版1`** | `https://www.tradingview.com/chart/CBlCWqMP/` | 只读基线参考，**严禁修改**。 |
| **`A股专用1`** | `https://www.tradingview.com/chart/iLiJKsSb/` | A股旧版独立布局，**严禁修改**。 |

**核心操作禁忌**：
1. 仅新建或修改服务器**预警**而不改布局时：在 `测试版3` / `测试版4` 上必须先确认 **`Autosave = OFF` 且绝不点击 Save**，借用其切换品种/周期/参数创建预警后直接刷新页面复原。
2. 账号观察列表预警总上限为 **5 条（含 `Stopped manually` 暂停记录）**：新建观察列表预警前需先盘点名额，绝不点击任何付费升级弹窗。
3. 禁止覆盖或删除 `SOP_Resonance_Engine_v2` 源码、`SOP_A股版本1`（本地与云端对比基线）及 `测试版2` 上保留的 `Stopped manually` `SOP v2.1` 备份预警。

---

## 3. 当前实盘生效配置快照（2026-12-08 核验更新）

### 东京 VPS `SOP_US_v4` 美股核卫自动化机器人（`B 1.5%` 档，2026-12-08 核验）
- **部署形态**：东京轻量服务器 Docker 双容器（`sop-us-v4-bot` + 物理隔离只读 `sop-us-v4-web`，已于 `2026-12-09 22:44` 同步至 `679d887` 完成一/二/三轮审计整改无错重编上线，4 容器均 `healthy`，本地 `90/90` 与容器内 `6/6` 三轮回归单测全过）；`美股SOP` 子账号只读 API 实盘探测 `inspect_equity` 全绿灯（币安普通美股现货 `34/34` 在线且全支持夜盘与碎股、`open-orders`/`quote`/`funding`/`spot`/`unsettled-balance` 全通；`bStocks` 因 17+ 标的流动性枯竭已实证淘汰）。
- **当前运行参数**：`venue: "equity_spot"`、`equity_tokenize: false`、`mode: "paper"`、`proxy_url: ""`；资金与风控：`capital_cap_usdt=0.0`（全额自动复利）、`risk_per_trade=0.015`、`max_single_notional_pct=0.50`、`max_total_leverage=1.0`、`max_dd_breaker_pct=0.35`（按 `NAV` 真实回撤判定）、`15s` 客户端实时止损守护、`market_data.py` 已加装 `FRED VIXCLS` 日期新鲜度校验自动回退实时源与 Telegram 滞后告警；卫星关闭引擎 B（`enable_b=false`、`cap_a=4`、`cap_b=0`、`cap_c=2`）；核卫底仓开启 `core_sweep.enabled=true`（`QQQUSDT` 闲钱无上限动态扫入、`max_qqq_pct=1.0`、`rebalance_deadband_pct=0.05`、宏观三态系数 `1.0 / 0.5 / 0.0`、卫星优先腾挪现金）；空仓时改 `settings.yaml` 即可 1 分钟热切换回 `futures` 永续合约。

### 东京 VPS `SOP_Crypto_v7` 加密多空自动化机器人（方案 B 进取档，2026-12-08 上线核验）
- **部署形态**：东京轻量服务器物理隔离独立双容器（`sop-crypto-v7-bot` + `8081` 端口只读看板 `sop-crypto-v7-web`，独立加密 Telegram Bot、独立 SQLite `bot/data_crypto/sop_crypto.db`、独立 `bot/.env.crypto` & `bot/.env.crypto.web`，与美股双容器零耦合）；`inspect_crypto` 6 核永续实盘探测全 `TRADING`、`scan_4h --dry-run` 正常、`pytest bot/tests/test_crypto_v7_parity.py` 容器内全过、独立 Telegram `/status` 与 `:8081` 看板均已验收通过。
- **当前运行参数**：`mode: "paper"`、`paper_initial_equity=7000.0`、`capital_cap_usdt=0.0`（任意资金无上限全额自动复利）、`risk_per_trade=0.0143`、`max_single_notional_pct=0.714`、`max_total_leverage=3.0`、`dd_warn_pct=0.35`、`max_dd_breaker_pct=0.40`、连续 30 笔止损均滑点 `>0.30%` 告警；UTC `4H` 收盘后自动扫描 + `15m` 对账巡检 + 每日 `00:00 UTC` 报平安。

### `测试版4`（`ckt1ey0k`）与全账号现网 7 条统一预警（2026-12-08 核验）
- **布局与指标**：单屏前台已同步为 **`SOP 美股v4` (`SOP_US_v4 核卫B1.5%`, `b15_core_mode=true`)**，与东京 VPS `B 1.5%` 实盘口径完全一致（消除双云端代差，保存于 `NASDAQ:NVDA` `1D`，`Autosave = OFF`，0 报错，配套 34 只官方观察池 **`SOP 美股v4`**）；**隐藏挂载** **`SOP 加密v7`**（切 4H 看加密时一键点小眼睛即可显示），另隐藏保留 `SOP 美股v3B`、`SOP 美股v3`、`SOP v6 自适应`、`SOP v5 智选`、`SOP v4 极简`。云端 Personal Scripts 已新增 **`SOP 加密v7 (4H双引擎多空)`**（0 报错）。
- **全账号现网服务器预警（共 `7` 条 `Active` / `0` 条暂停，均 `Notify in app=ON`, `Webhook=OFF`，观察列表预警配额 `1 / 5`）**：
  - **美股主力 1 条 `Active` `1D` 观察列表预警（2026-12-08 新建，驱动脚本 `SOP 美股v4`，`Any alert() function call`）**：**`[v4美股] SOP 美股v4 [1D] - SOP 美股v4`**（覆盖 34 只官方美股/正向 ETF 观察池 **`SOP 美股v4`**，与东京 VPS `sop-us-v4-bot` `B 1.5%` 100% 同频）。
  - **加密主力 6 条 `Active` 独立 `4H` 单标的预警（2026-12-08 已由 `[v6加密]` 升级为 `[v7加密]`，驱动脚本 `SOP 加密v7 (4H双引擎多空)`，`Any alert() function call`）**：`[v7加密] BTCUSDT.P 4H - SOP 加密v7`、`[v7加密] ETHUSDT.P 4H - SOP 加密v7`、`[v7加密] SOLUSDT.P 4H - SOP 加密v7`、`[v7加密] BNBUSDT.P 4H - SOP 加密v7`、`[v7加密] LINKUSDT.P 4H - SOP 加密v7`、`[v7加密] SUIUSDT.P 4H - SOP 加密v7`（与东京 VPS `sop-crypto-v7-bot` 100% 同频）。
  - **观察池与旧预警清理说明**：按用户 2026-12-08 指令，原 6 条 `v3C` 预警与 7 条 `Stopped manually` `v2.1/v2` 历史预警已全部清空；自定义观察池亦已精简为 **仅保留 2 个主力池**——**`SOP 美股v4`**（34 只美股/正向 ETF）与 **`SOP 加密v7`**（由 `SOP v6-加密主力` 重命名，含 6 核心加密永续），其余 10 个旧 SOP / 个人自定义观察池（`SOP v5-美股主力`、`SOP v5-美股基金`、`出海游-美股USDT`、`出海游-加密USDT`、`😅`、`出海游`、`待观察`、`关注`、`关注一下`、`预备`）均已删除；`测试版3` 布局、3 个星标 `v3C` 模板、`测试版2` 布局与全部 Pine 脚本均原样保留。

### 加密 / 美股 `v3C` 已归档模板（`测试版3` 保留，旧预警已按指令清空）
- **已保存并收藏星标的 3 个指标模板**（均含 `SRMTF 极速` `Chart`、关闭 `Remember Symbol` 与 `Remember Interval`）：
  - **`SOP v3C 加密实盘`**（对应加密 `4H`）：`SOP v3C 温和` (`加密 (4H/1D)`, `极简防雷`, `降级为 [T3]`, `允许空头=ON`)。
  - **`SOP v3C 加密1D极简`**（对应加密 `1D`）：`SOP v3C 极简` **`v28`** (`加密 (4H/1D)`, `极简执行=ON`, `严格同向`, `均线顺排=ON`, `屏蔽周末=OFF`, `极简防雷`, `允许空头=ON`)。
  - **`SOP v3C 美股实盘`**（对应美股 `4H/1D` 与 `测试版3` 前台左右双屏）：`SOP v3C 极简` **`v28`** (`美股永续 24x7 (4H/1D)`, `极简执行=ON`, `严格同向`, `均线顺排=ON`, `屏蔽周末新开仓信号=ON`, `极简防雷`, `允许空头=ON`)。

### A股对比实验配置（`A股版本1` 双屏，暂未建预警与模板）
- **`SOP A股v1`**（`Top Right` 看板）与 **`SOP A股v1B`**（`Bottom Right` 看板，**方案 B**：`A股精简防雷`、超宽止损 `12%` 与 `MACD-V<-50` 深空死叉直接屏蔽、`R逆底 = OFF`、`C` 需金叉或底背离、标签下移至 `low - atr14 * 2.1`）。

---

## 4. 策略实证结论摘要

### `SOP_US_v4` 核卫架构（`B 1.5%` 档）27 年独立审计（详见 `docs/v4_independent_audit_and_b15_upgrade_20261207.md`）
- **普通美股现货 `0%` 费率 + 零杠杆 + 每日收盘盯市**：27 年（`2000–2026`）累计 **`+13,129.1%`** / 年化 **`19.9%`** / 最大回撤 **`31.76%`** / 卡尔玛 `0.63` / 夏普 **`1.00`**；近 10 年（`2017–2026`）**`+1,876.8%`** / 回撤 `25.20%` / 夏普 `1.46`；`2010–2016` 低波慢牛 **`+181.3%`** 跑赢 `QQQ`（`+159.0%`）；独立 34 蓝筹池 10 年年化由纯卫星 `2.2%` 跃升至 **`10.5%`**；关闭引擎 B、闲钱无上限动态扫入 `QQQ` + 宏观三态护盾（`100%/50%/0%`）+ `5%` 调仓死区，熔断线按 10,000 次块抽样校准至 **`35%`**。

### `SOP_Crypto_v7`（`V7_VOL12_NOWKND` `4H` 双引擎）六维独立审计（详见 `docs/crypto_v7_independent_audit_20261207.md`）
- **综合评级 `7.5 / 10`**：`2018–2021` 真样本外 10 老币 **`+698.4%`**（`2018` 深熊逆势 **`+49.2%`**）；核心 6 币在真实币安 8H 历史资金费率 + `0.20%` 止损滑点实盘基准下 **`+405.7%`** / 年化 **`35.5%`** / 回撤 **`23.72%`** / 盈亏比 `1.47` / 夏普 `1.19`；CSCV-PBO `43.7%`；两条实盘红线：**死锁核心 6 主流币**（`BTC/ETH/SOL/BNB/LINK/SUI`，严禁扩入暴雷山寨）+ **`0.75%–1.00%` 风控档位**（熔断线 `30%–35%`）。

### `SOP v4` 币安合约统一 `4H` 实证（详见 `docs/v4_binance_4h_backtest_report.md` & `docs/v4_upgrades_backtest_report.md`）
- **19 只币安真实合约 `4H` 零未来函数回测**（次根开盘成交、`0.10%` 双边手续费、已收盘 UTC 日线）：
  - **币安加密永续 7 币 (`加密敏捷版 BB20`)**：`327` 笔，胜率 **`59.0%`**，盈亏比因子 **`1.57`**，单币均收益 **`+11.55%`**，最差回撤 `6.2%`，**`7/7` 全盈**，样本外胜率 **`64.6%`** / 因子 **`1.98`**；开启方向 2E（`TP2=3.0 + 2倍ATR移动止损`）后保持 `59.0%` 胜率并升至 `PF 1.58`（`+11.70%`）。
  - **币安美股永续 12 标的 (`通用稳健版 BB42 + 周末过滤 + 活跃K线`)**：`128` 笔，胜率 **`52.3%`**，因子 **`1.18`**，单币均收益 `+0.95%`，`8/12` 盈利（硬套加密 `BB20` 会降至 `WR 45.7% / PF 0.86`）；开启方向 2D（固定 `TP2=2.5` 单边分批）后增至 **`+1.45%`** (`9/12` 盈利, `PF 1.28`)。

### `v3C` 勘误后零未来函数基准（详见 `docs/v3_1year_backtest_report.md` 第六节）
- 2026-12-01 修复 `run_backtest.mjs` / `run_backtest_v3c.mjs` 漏插 `events[0]` 的 1 根 K 线错位 Bug 后：**美股 `1D` 极简纯多（严格同向）** 保持正期望 **`PF 1.50`（`+1.09%`, `WR 44.4%`, `T1 分批 PF 1.85`）**；**加密 `4H`** `v3C6_Clean_Smart` 为 `PF 1.16`、`Strict` 压低回撤至 `10.09%`；**美股 `2H`** 突破确认框架在真实次根开盘口径下为负期望（`PF 0.58~0.71`），这也是实盘放弃美股 `2H`、升级 `4H` 并研发 `SOP v4` 的核心实证依据。

### A股（14 只标的 `1D` T+1）方案 B 重构对比（详见 `docs/ashare_star_chinext_backtest_report.md`）
- **新版 `SOP A股v1B`（方案 B）**：1Y **`+1.99%` (`PF 3.37`, `AvgDD 1.66%`)** | 2Y **`+3.81%` (`PF 3.02`, `AvgDD 2.73%`)** | 2Y 占比 **`T1 49.1% / T2 12.7% / T3 38.2%`**（`T1` 自身 `PF` 1Y `7.65` / 2Y `3.65`），彻底解决老版 `82%–89%` 信号堆入 `[T3]` 的问题。

---

## 5. 本地回测常用命令

### `SOP_US_v4` 自动化机器人（Python 3.12 / 东京 VPS Docker）
```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests -v
bot\.venv\Scripts\python.exe -m bot.runner --job inspect_binance
bot\.venv\Scripts\python.exe -m bot.runner --job inspect_equity
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --job post_close --dry-run
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --daemon
powershell -ExecutionPolicy Bypass -File backtest\run_v4_risk_scaling.ps1
```

### `SOP_Crypto_v7` 加密永续 `4H` 双引擎认证与 A / B / C 大 PK（Windows PowerShell 5.1 + 内联 C#）
```powershell
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_1d_vs_4h.ps1
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v7_short_upgrade.ps1
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v7_cert.ps1
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v8_ablation.ps1
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v8_cert.ps1
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_abc_pk.ps1
```

### 币安合约统一 `4H` (`SOP v4`, Windows PowerShell 5.1 + 内联 C#)
```powershell
powershell -ExecutionPolicy Bypass -File backtest\fetch_binance_tradifi_4h.ps1
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_v4_report.ps1
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_v4_upgrades.ps1
```

### 加密 / 美股 `v3C` 与回踩研发（Node.js v20+）
```bash
node backtest/run_backtest_v3c.mjs
node backtest/run_backtest.mjs
node backtest/run_backtest_pullback.mjs
```

### A股（Windows PowerShell 5.1 + 内联 C#）
```powershell
powershell -ExecutionPolicy Bypass -File backtest\run_backtest_ashare.ps1
powershell -ExecutionPolicy Bypass -File backtest\forensics_002046_t3.ps1
powershell -ExecutionPolicy Bypass -File backtest\forensics_002466_t1.ps1
```
