# SOP 双线全自动系统日常极简操作手册（大白话版）

> **适用系统**：东京 VPS 双线全自动交易机器人（美股 `SOP_US_v4` 核卫 `B 1.5%` 档 + 加密 `SOP_Crypto_v7` 4H 多空方案 B 进取档）  
> **阅读定位**：平时 **95% 的事靠手机（Telegram + 币安 App + TradingView 预警）** 就能搞定，只有切配置、查故障或看网页看板时才需要翻到第 6 章开电脑敲命令。  
> **核心理念**：机器本身自带全自动止损、亏多自动减速（H1）、硬熔断锁存，**平时越少瞎干预，系统跑得越稳**。

---

## 第 0 章：30 秒极简速查表（建议存手机备忘录）

### 一、平时到底要干嘛？

| 频率 | 耗时 | 用什么设备 | 具体干什么 | 没异常时 |
| :--- | :---: | :--- | :--- | :--- |
| **每天** | 10 秒 | 手机 Telegram | 早起扫一眼：加密 **早 8 点** 报平安 + 美股收盘战报 | 没红色感叹号 = **直接关手机** |
| **每周** | 1 分钟 | 手机 Telegram | 周末给两边各发一次 `/status` 和 `/positions`，瞄一眼回撤、减速档位和美股大盘天气 | 正常就不管（加密周末不开新仓是正常保护） |
| **每月** | 3 分钟 | 手机 Telegram + 币安 App | 月初 1 号看月报（分清本金 vs 策略盈亏 + 看滑点）；发 `/rebalance 对面净值` 查 `65/35` 偏离度 | 偏离没到 `±8%` 不动；超过就按提示互转 |
| **信号响时** | 30 秒 | 手机 TradingView + Telegram | TV 预警弹窗响了，顺手看一眼 Telegram 有没有跟单，抽查一下成交价和滑点 | 偶发不开仓多半是槽位满或冷却期（见第 3 章） |
| **出事时** | 2 分钟 | 手机 Telegram / 电脑 SSH | 照着第 5 章应急卡片对号入座，需要查日志才开电脑照抄第 6 章命令 | 别慌，先看现象再动手，别盲目手动乱平仓 |

### 二、Telegram 全部常用指令大白话翻译表

| 指令 | 适用机器人 | 一句话大白话解释 | 什么时候用 |
| :--- | :---: | :--- | :--- |
| `/status` | 美股 + 加密 | 看体检单：总钱数、真实回撤、H1 自动减速档位、美股大盘天气 | 每周必看 / 心里不踏实时 |
| `/positions` | 美股 + 加密 | 看现在手里拿着哪些股票或币、均价和止损价是多少 | 每周核对 / 抽查持仓时 |
| `/pending` | 仅美股 | 看今晚收盘排上队、明天开盘准备买的股票名单 | 收到 TV 美股日线预警后抽查 |
| `/monthly [YYYY-MM]` | 美股 + 加密 | 看月度三拆账单：外部本金、纯策略交易 Alpha、闲置生息与分类滑点 | 每月 1 号复盘 |
| `/slippage [YYYY-MM\|recent\|all]` | 美股 + 加密 | 看五维真实成交滑点体检（开仓/常规止损/跳空止损/止盈/核卫，含均/P50/P90/最差） | 抽查滑点 / 收到滑点告警时 |
| `/yield [金额U] [YYYY-MM-DD] [备注]` | 美股 + 加密 | 查看闲置生息账本，或手动补登一笔 `LDUSDT` / `Simple Earn` 利息（仅分账不改净值；支持指定归属日期） | 月末核对生息或补登 `LDUSDT` 时 |
| `/yield_undo` | 美股 + 加密 | 撤销最近一笔手动 `/yield` 补登记录（不动自动同步的官方派息流水） | `/yield` 手误输错时 |
| `/earn` | 仅美股 | 实时只读扫描 Funding / Simple Earn 余额与大盘天气，输出**精确到分的活期转入/赎回金额卡片** | 随时现查该转多少 USDC 去活期时 |
| `/screen [fast\|all]` | 仅美股 | 后台只读体检 34 只观察池与全盘替补（纯只读，绝不自动改实盘池） | 季度池体检时 |
| `/rebalance [对面净值]` | 美股 + 加密 | 算美股和加密有没有偏离 `65/35` 超过 `±8%`（已自动只读挂载兄弟库，直接发 `/rebalance` 即可，也可手动传参覆写） | 每月 1 号或大涨大跌后 |
| `/flows` | 美股 + 加密 | 看最近 10 笔出入金流水（查机器有没有自动记上账） | 每次充钱/提现/划转后 |
| `/deposit <金额> [备注]` | 美股 + 加密 | 手动补记一笔“转入”（**仅当 `/flows` 没自动记上时才用**） | 极少数自动流水漏同步时 |
| `/withdraw <金额> [备注]` | 美股 + 加密 | 手动补记一笔“转出”（**仅当 `/flows` 没自动记上时才用**） | 极少数自动流水漏同步时 |
| `/pause` | 美股 + 加密 | **刹车键**：暂停开新仓，但手里已有仓位的止损照常保护 | 临时不想加新风险时 |
| `/resume` | 美股 + 加密 | **松刹车**：恢复开新仓（若是熔断后重启，会弹二次确认按钮） | 确认恢复运行时 |
| `/flatten` | 美股 + 加密 | **紧急清仓**。美股进入确认窗即暂停新开仓，确认后执行撤单和平仓，未决项须继续核查。加密按该机器人提示操作。 | 极端黑天鹅或想彻底离场时 |
| `/help` | 美股 + 加密 | 把指令列表发一遍，忘了命令时发它 | 随时 |

### 三、防漏看 Telegram 小贴士

- **置顶 + 单独强铃声**：在手机 Telegram 里把“美股机器人”和“加密机器人”两个对话**置顶**，通知声音改成跟平时微信/聊天不一样的清脆铃声，关闭免打扰折叠。
- **TradingView 当第二双眼睛**：你手机上已经有 7 条 TradingView 预警，平时 TV 弹窗响得更醒目，响了就顺手点进 Telegram 看一眼（见第 3 章）。
- **心里托底**：咱们特意**跳过半自动按钮**走全自动，就是因为哪怕你半天没看手机，机器人照样自己下单、自己挂止损、自己降档减速，**绝对不会因为你漏看消息就失控**。

---

## 第 1 章：模拟盘 → 全自动真盘通关清单（跳过半自动）

> **为什么跳过 `semi_auto`（半自动点按钮）？**  
> 半自动模式下，开仓信号发到 Telegram 后 30 分钟不点确认就会自动作废。Telegram 提醒偏弱、人也经常在开会或睡觉，极易错过好信号。  
> **更适合你的安全路线**：**模拟盘跑稳 → 小资金封顶全自动真盘（`capital_cap_usdt` 锁小上限）→ 放开全额无上限复利**。

### 第 1 步：模拟盘毕业自检（建议观察 3~5 天）

上线真钱前，确认下面 4 件事全打勾：

| 检查项 | 合格标准 | 怎么看 |
| :--- | :--- | :--- |
| 定时报平安正常 | 加密每天早 8 点（UTC 00:00）必推战报；美股每个交易日收盘后必推战报 | 翻 Telegram 聊天记录 |
| 指令响应秒回 | 两边发 `/status`、`/positions` 都能在 5~10 秒内秒回 | 手机 Telegram 实测 |
| 4 个容器全绿灯 | `sop-us-v4-bot`、`sop-us-v4-web`、`sop-crypto-v7-bot`、`sop-crypto-v7-web` 全部 `healthy` | 第 6 章第 1 组命令 |
| 日志无持续红报错 | 最近日志里没有反复出现的 API 报错、密钥报错或权限报错 | 第 6 章第 2 组命令 |

### 第 2 步：币安双子账号真钱准备（按 `65% 美股 / 35% 加密` 配比）

| 赛道 | 资金比例 | 币种与钱包放哪 | 必须确认的设置 |
| :--- | :---: | :--- | :--- |
| **美股子账号** | **65%** | **USDC**，必须放在 **资金钱包（Funding）** | ① **绝对不要留在现货钱包（Spot）**，美股现货下单只认资金钱包；<br>② 配置文件保持 `venue: "equity_spot"`、`equity_tokenize: false`（普通美股现货，0% 隔夜资金费） |
| **加密子账号** | **35%** | **USDT**，放在 **U 本位合约钱包** | ① 若一上来就打算买 `BFUSD / LDUSDT` 吃息，**必须提前在合约设置里开启「联合保证金模式（Multi-Assets Mode）」**；<br>② 留一小部分（约 10%~15%）纯 USDT 应付日常资金费结算 |

### 第 3 步：🔴 硬红线 1——切真盘前必须备份并清空模拟盘旧账本

> **为什么要做这一步？**  
> 模拟盘跑了几天后，数据库里记着虚拟的 `10,000U / 7,000U` 本金和一堆模拟持仓。如果直接把 `mode` 改成 `live` 而不清空旧账本，虚拟钱和真钱会混成一锅粥，轻则持仓对不上、重则一开机就误触发回撤告警！

操作顺序（具体复制命令见第 6 章第 4 组）：
1. 先停掉要切真盘的那个机器人容器；
2. 把旧模拟盘数据库（`bot/data/sop_bot.db` 或 `bot/data_crypto/sop_crypto.db`）**先备份一份再删掉**；
3. 再改配置切 `live` 并重启——机器人会自动读取你币安子账号的真实余额，从 **`NAV = 1.0000`** 干干净净重新建账。

### 第 4 步：两段式全自动上线

| 阶段 | 建议时长 | 怎么改配置文件 | 本阶段目标 |
| :--- | :---: | :--- | :--- |
| **阶段 A：小资金封顶试跑** | 1~2 周 | 把 `mode: "paper"` 改为 `mode: "live"`；<br>把 `capital_cap_usdt` 设为一个小金额（例如美股 `1000.0` 或 `2000.0`，加密 `1000.0`） | 哪怕子账号里放了更多钱，机器人也只按封顶金额算仓位。盯住它完成前几笔**真实买卖、真实止损挂单、真实平仓记账**，确认毫无毛病 |
| **阶段 B：放开全额复利** | 长期运行 | 把 `capital_cap_usdt` 改回 `0.0`，重启对应容器 | 从此自动按子账号全部真实净值无上限复利滚雪球，美股闲钱也会自动扫入 `QQQ` |

### 第 5 步：加密风险档位说明（默认主线 + 一键稳健备用）

- **默认主线（已配好，不用改）**：`bot/config/crypto_settings.yaml` 中 `risk_per_trade: 0.0143`（方案 B 进取档 `1.43%`），配合已开启的 `H1a` 自动降档与方案 2 动态定仓（`C1+C3`），5 年撞 40% 熔断概率保守单腿约 **`2.6%`**（双线耦合块抽样约 **`1.35%–2.4%`**）。
- **想更稳怎么办（一键备用改法）**：如果你跑了一阵觉得加密波动还是太大、想睡得更香，只需把 `bot/config/crypto_settings.yaml` 里的 `risk_per_trade` 从 `0.0143` 改成 **`0.0115`**（稳健档 `1.15%`，5 年撞 40% 熔断概率进一步压至 **`< 1.0%`**），然后重启加密容器即可，其他参数一个都不用动。

---

## 第 2 章：日常极简节奏（每天 / 每周 / 每月）

### 1. 每天（10 秒，只看手机）

- **早起看两条消息**：
  1. **加密机器人**：每天 **北京时间 08:00**（`00:00 UTC`）自动发一条报平安战报；平时每 4 小时（北京时间 00/04/08/12/16/20 点）有新开仓、移动止损或平仓时也会主动推消息。
  2. **美股机器人**：每个美股交易日收盘后自动推扫描战报（**冬令时北京时间次日 05:05 / 夏令时 04:05**，若遇数据延迟会在 20 分钟后补跑）；有新信号会在次日美股开盘后 2 分钟（**冬令时 22:32 / 夏令时 21:32**）自动买进。
- **判断标准**：只要没看到红色告警、没提示失败，**直接关掉手机，今天的工作就结束了**。

### 2. 每周（1 分钟，周末复盘）

周末抽 1 分钟，在美股和加密两个 Telegram 对话里分别发 `/status` 和 `/positions`，只看 4 件事：

| 看哪一项 | 怎么判断正不正常 |
| :--- | :--- |
| **运行状态** | 显示 `🟢 运行中`（不是意外暂停） |
| **真实回撤与 H1 档位** | 没触发降档就是满档；触发了“一档/二档减速”也属于正常保护（见第 5 章） |
| **美股大盘宏观天气** | 看当前是 **牛市满配（100% 闲钱扫 QQQ）**、**谨慎半配（50% 扫 QQQ）** 还是 **深熊避险（0% 清空 QQQ）**——**如果从深熊转回半配/牛市，立刻检查自己有没有把 Simple Earn 里的钱赎回！** |
| **当前持仓** | 粗略核对一下仓位数量没超上限（美股卫星最多 4 只引擎 A + 1 只 QQQ 底仓，引擎 B/C 已关闭；加密最多 3 个币） |

> **小提醒**：加密策略为了避开周末假突破，**每周六、周日（UTC 时间）自动禁止开新仓**，所以周末加密没动静完全正常；但手里已经开好的仓位，24 小时止损/止盈照常守护。

### 3. 每月（3 分钟，月初 1 号）

1. **看月报与滑点体检**：月初 1 号两边会自动发月度战报（也可以随时手动发 `/monthly` 或 `/monthly 2026-12`、`/slippage` 查看）：
   - 核对“外部净转入本金 / 纯策略交易 Alpha / 闲置生息”三拆数据是否符合你的直觉（若加密采用 `LDUSDT` 汇率升值生息，可在月底发一次 `/yield 金额 LDUSDT月结` 补登分账，不影响总净值与熔断）；
   - 发 `/slippage` 扫一眼五维滑点分布（警戒线：加密近 30 笔止损 `> 30 bps` 或开仓 `> 15 bps`；美股近 15 笔非跳空执行 `> 25 bps`，隔夜跳空 `GAP_SL` 单独归类不混入常规告警）。
2. **做一次 `65/35` 跨赛道体检**：
   - 先看两边 `/status` 里的总资产，再在任一边发 `/rebalance 对面子账号净值`（具体用法见第 4 章）；
   - 如果提示在 **`±8%` 舒适带宽内**，什么都不用调；超过 `±8%` 再按机器算出的精确金额做一次币安划转。

---

## 第 3 章：手机 + TradingView 双核对法（防漏看 + 抽查漏单/滑点）

你 TradingView 账号上已经精简保留了 **7 条现网预警**（全部和云端机器人 100% 同频），正好当你的“第二双眼睛”：
- **1 条美股日线观察列表预警**：`[v4美股] SOP 美股v4 [1D] - SOP 美股v4`（覆盖 34 只美股/ETF）。
- **6 条加密 4H 单币预警**：`[v7加密] BTC/ETH/SOL/BNB/LINK/SUIUSDT.P 4H - SOP 加密v7`。

### 收到 TV 手机弹窗后，3 步快速核对

1. **加密 4H 预警响了**：等 **1~2 分钟**，点进加密 Telegram 看有没有出新开仓或移损推送。
2. **美股 1D 预警响了**：美股收盘后看美股 Telegram 的收盘战报或发 `/pending`，看这只股票有没有进明天开盘的排队名单，次日开盘后 2 分钟确认成交。
3. **随手抽查滑点**：对比 TV 预警价和 Telegram 实际成交均价——日常相差零点几个百分点（比如 `0.05%~0.25%`）完全正常；如果反复发现差得离谱（比如动辄超 `0.5%`），先看 `/monthly` 滑点统计，再按第 6 章查日志。

### 为什么有时 TV 响了，机器人却故意没开仓？（常见正常保护）

| 常见原因 | 大白话解释 | 需要干预吗？ |
| :--- | :--- | :---: |
| **槽位已经满了** | 加密最多同时拿 3 个币；美股卫星最多拿 4 只引擎 A（引擎 B/C 已关闭），满员时按强弱排序择优 | ❌ 不需要 |
| **刚平过，在冷却期** | 同一标的刚止损/止盈完会冷静一下（美股冷 3 个交易日，加密冷 4 根 4H 柱）防止反复挨打 | ❌ 不需要 |
| **加密周末禁开新仓** | UTC 周六/周日加密强制不开新仓 | ❌ 不需要 |
| **大盘深熊或处于暂停** | 美股深熊期间或你手动发过 `/pause`、触发硬熔断时，会拦住新开仓 | ❌ 不需要 |
| **盘口点差过大 / 资金精度门槛** | 开盘跳空太离谱、买一卖一差价太大，或子账号余额太小导致最小下单股数超出风险区间（`0.50~1.35R`） | ❌ 不需要（如果长期因余额太小买不了，考虑适度加仓） |

---

## 第 4 章：出入金、跨赛道 `65/35` 调仓与闲钱生息主流程

### 一、平时加钱 / 提现怎么操作？（防净值乱算）

1. **先在币安 App 划转**：把钱转入或转出对应子账号（美股进 **Funding 资金钱包 USDC**，加密进 **U 本位合约 USDT**）。
2. **等下一轮同步，发 `/flows` 核对**：机器人会自动拉取币安官方划转记录并更新净值（只加减你的本金，**不会**把充钱当赚钱、也不会把提现当亏钱）。
3. **只有漏同步才手动补登**：如果你等了一轮巡检（15 分钟以上）发 `/flows` 发现那笔划转没出现在列表里，再用 `/deposit 金额 备注`（转入）或 `/withdraw 金额 备注`（转出）补登一次。**千万不要看到已经自动同步了又手动敲一遍！**
4. **全额提现后以后再充钱**：如果哪天你把某个子账号清空提现到只剩 `$10` 以下且空仓，系统会自动进入休眠保护；以后重新打钱进去，会自动从 **`NAV = 1.0000`** 开启新账，不会拉爆净值也不会误触熔断。

### 二、跨赛道 `65/35` 调仓（`/rebalance` 正确姿势）

美股和加密两个容器虽物理隔离，但已通过 Docker **只读互挂对方 SQLite 数据库**，因此日常直接发无参 `/rebalance` 即可自动读取对面最新净值（也可手动带参数 `/rebalance 对面净值` 覆写）：

1. 在任一边直接发送 `/rebalance`（如提示兄弟库读取异常，先去对面发 `/status` 记下总资产，再发 `/rebalance 7000`）；
2. 机器人会立刻发回一张中文卡片：
   - 提示 **“权重处于 ±8% 舒适带宽内，无需调拨”** → 直接收工；
   - 提示 **“加密超配 / 美股超配，请划转 XXX U”** → 去币安 App 通过主账号做一次内部划转，把对应金额转到另一边（记得美股要落到 **Funding 资金钱包 USDC**，加密落到 **U 本位合约 USDT**）；
   - 转完等 15 分钟，两边各发一次 `/flows` 确认都入账即可。

### 三、闲钱生息主流程（重点避坑！）

#### 1. 美股线：闲置 USDC 活期生息（方案 1：关闭自动扫钱 + 按明确数字手动申赎）

- **2026-12-15 真机实测拍板（方案 1）**：东京 VPS `$2` 微额闭环实测实锤，币安美股子账号 `/sapi/v1/simple-earn/flexible/subscribe` 仅接受 `sourceAccount="SPOT"`，直接拒收 `FUND`（`BinanceAPIError(-6040)`），且实时 `USDC001` 年化仅 **`1.23%`**。因此**长期保持 `simple_earn_auto_sweep.enabled: false`，不开启 API「万向划转」权限**；机器人内置的只读 `get_account_snapshot()` 已自动汇总 **`Funding + Spot + Simple Earn`** 总净值并自动同步 28 天官方派息入生息账本，手动搬钱绝不会拉爆净值或误触熔断。
- **三态天气 Funding 留存与转出精确标准**（设有效运行本金 **`E`** = 灰度封顶期取 `capital_cap_usdt`，全额复利期取账户总净值；**灰度封顶线外资金 `100%` 可随时放进 Simple Earn 吃息**）：

| 美股大盘天气（看 Telegram 战报） | 机器人最大买单需求 | Funding 必须留存的明确金额 | 可手动转入 `Spot → Simple Earn` 的精确金额 | `E = 10,000 USDC` 示例 | `E = 2,000 USDC` 示例 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **深熊确认·空仓避险（`0%`）** | `0 USDC`（`QQQ=0%` 且引擎 A 禁开新仓） | **`20 USDC`**（对齐默认缓冲；留 `0` 也不触发休眠，留 `20 USDC` 便于日常核对） | `Funding可用 - 20 USDC` | Funding 留 **`20 USDC`**；转 **`9,980 USDC`** | Funding 留 **`20 USDC`**；转 **`1,980 USDC`** |
| **顶部早警·谨慎半配（`50%`）** | `QQQ` 占剩余闲钱 `50%`，同时引擎 A 允许新开仓 | 买完 `50% QQQ` 后，Funding 至少保留 **`E × 25%`** | 仅当 `Funding可用 - E × 25% >= 1,000 USDC` 时转出超出部分；否则留着不动 | Funding 留 **`2,500 USDC`**（已有 5,000 QQQ 时可转 **`2,500 USDC`**） | Funding 留 **`500 USDC`**（可转额仅 `500 < 1,000`，建议不转） |
| **强牛顺风·全引擎解锁（`100%`）** | 卫星 + `QQQ` 自动扫满 `100%` | **`100%` 全留 Funding** | **`0 USDC`**（若 Simple Earn 仍有余额，须 **`100%` 赎回 → Spot → Funding**） | Simple Earn **`0 USDC`**，全额归位 Funding | Simple Earn **`0 USDC`**，全额归位 Funding |

- **实操动手门槛与自动卡片提醒**：按 `1.23%` 年化计算，每 `1,000 USDC` 躺满 1 个月利息约 **`1.03 USDC`**。**单次可转金额 `< 1,000 USDC` 时直接不折腾**，仅在深熊避险或大额闲置 `>= 1,000 USDC` 时手动操作 `Funding → Spot → Simple Earn`；一旦收盘战报提示天气转暖，立即 `赎回 → Spot → Funding`。**机器人已内置自动资金扫描提示**：每次美股切换模式（转暖提前一晚提醒精确赎回额；转弱持有 QQQ 时先预告、次日开盘卖完 QQQ 或硬熔断清零 QQQ 后立刻扫描最新余额并推送 `💰 [美股活期资金调拨建议]` 精确数字卡片），平时也可随时发 `/earn` 现查。
- **自动扫钱模块技术边界与中断核查备查（默认关闭）**：`settings.example.yaml` 保持 `simple_earn_auto_sweep.enabled: false`，仅 `equity_spot + live`、计价与申赎资产均为 `USDC`、未暂停、未熔断、权限通过且通过独立上线审批/微额闭环后才可启用。其预赎回（`09:20 ET` / 开盘前 Phase 1）与开盘后/盘后申购严格遵循 `_op_lock` 复核 `simple_earn_op_epoch` 与当日额度、锁外网络轮询、禁用 `redeemAll`、最低额（配置默认 `50 USDC` 且不低于产品下限）及五态账本双向收敛冻结。`/pause` 仅拦截未发送的新请求，无法撤回已发请求；若曾运行自动申赎或微额脚本遇到 `SENT_UNKNOWN`、`HIST_DONE_WAIT_BALANCE` 或中断（含未返回业务号），先记录阶段、产品、金额与业务号，查询官方 `subscriptionRecord` / `redemptionRecord` 并核对 Funding/Earn/Spot 余额，**严禁盲目重试或补发**。

#### 2. 加密线：U 本位合约买 `BFUSD / LDUSDT` 边当保证金边吃息

- **前置必做（⚠️ 绝对红线）**：在币安 App 切到加密子账号 → 进入 U 本位合约右上角设置 → 资产模式切换为 **「联合保证金模式（Multi-Assets Mode）」**。
  - 如果没开联合保证金模式，你买的 `BFUSD / LDUSDT` **不算合约保证金**，机器人日志也会发出警告！
- **资金分配建议与生息分账**：在加密 U 本位合约钱包里，保留约 **10%~15% 的纯 USDT** 用来应付日常 8 小时资金费率和平仓结算，剩下的 **85%~90% 闲置资金** 换成 `BFUSD` 或 `LDUSDT` 当生息保证金。若持有 `BFUSD`，机器人会自动拉取 `BFUSD_REWARD` 每日派息入生息账本；若持有 `LDUSDT`（汇率升值无每日派息流水），月底可顺手发一条 `/yield 金额 LDUSDT月结` 拆出纯交易 Alpha，完全不改动总净值与 40% 熔断线。

---

## 第 5 章：出事不慌——应急处置速查卡片

遇到异常时别手忙脚乱，先对照下表判断严不严重、再按步骤处理：

| 你看到的现象 | 严不严重？ | 大白话原因 | 立即怎么做（3 步以内） |
| :--- | :---: | :--- | :--- |
| **提示触发 H1 自动降档减速**（美股亏 15%/22%，加密亏 18%/28%） | 🟡 不严重（正常护航） | 系统发现最近连续回撤，自动把单笔开仓风险缩成 `0.65×` 或 `0.35×`（美股同时把 QQQ 上限缩到 `75%/50%`），防硬扛爆损 | **什么都不用做**，等行情转好、净值涨回去会自动恢复满档 |
| **提示触发硬熔断锁存**（美股回撤 35% / 加密回撤 40%） | 🔴 高优先级 | 撞到终极保命底线：机器已自动锁死禁止开新仓（美股同步清零 QQQ 并收紧存量卫星止损） | ① 先发 `/status` 和 `/positions` 冷静复盘，确认是真行情暴跌还是划转误判；<br>② 如想全平老仓，发 `/flatten` 点确认；<br>③ 等想好重启时发 `/resume` 并点 5 分钟内有效的二次确认按钮——**重启后会自动进入 `50%` 风险试运行期，直到净值从重启点涨回 `+10%` 才自动恢复满档** |
| **突然想全部清仓落袋或紧急离场** | 🟠 主动风控 | 你主观决定暂时退出市场 | 美股发送 `/flatten` 后，机器人检查持仓、活动挂单和未决买单。进入 5 分钟确认窗即暂停新开仓和自动申赎。仅有效取消可恢复原暂停态，期间另发 `/pause` 或超时都保持暂停。确认后撤单并平仓。查单异常或撤单终态未确认时，按回执逐笔核查待处理项，追踪晚到成交及反手平仓，核对最终仓位后才能认定空仓。加密按对应机器人提示处理。 |
| **临时不想开新仓，但想让手里老仓按原止损继续跑** | 🟢 常规操作 | 休假、观察或准备提现前 | 发 `/pause`（不影响已有持仓止损）；想恢复时发 `/resume` |
| **发 `/status` 半天没回，或早 8 点没收到报平安** | 🔴 需排查 | 可能是容器挂了、VPS 断网、或 Telegram 网络波动 | ① 等 2 分钟再试一次 `/status`；<br>② 还是没回，开电脑连东京 VPS 执行第 6 章第 1、2 组命令看容器绿不绿和最新日志 |
| **收到滑点红线告警（加密止损 `>30bp` / 加密开仓 `>15bp` / 美股非跳空 `>25bp`）或“现货闲置稳定币 / 联合保证金告警”** | 🟠 需核查 | ① 滑点告警：近期盘口深度变差、冲击成本抬升或插针频繁（多空方向已校正，美股隔夜跳空 `GAP_SL` 已单独剔除防误报）；<br>② 现货闲置：钱放错到 Spot 钱包了；<br>③ 联合保证金告警：买了 BFUSD/LDUSDT 却没开多资产模式 | ① 滑点告警：发 `/slippage` 查五维分布（均/P50/P90），确认是否持续超标再评估执行优化储备方案；<br>② 放错钱包：在币安 App 把 USDC 转到 **Funding 资金钱包**；<br>③ 联合保证金：去币安加密子账号合约设置打开 **Multi-Assets Mode** |
| **半夜看到美股夜盘剧烈插针，担心假扫止损** | 🟢 已有保护 | 美股现货 `23/5` 客户端止损守护已内置非正盘保护（点差超 `0.8%` 虚价过滤 + 连续 3 次确认才触发） | **不要手动关守护**，等次日看 Telegram 战报核对即可 |

---

## 第 6 章：电脑端兜底命令速查卡（复制即用）

> **说明**：平时不用开电脑；只有切配置、切真盘、查故障或看网页看板时才用下面 6 组命令。  
> 东京 VPS 现网采用双独立项目隔离：美股 `sop-us-v4`（端口 `8080`）、加密 `sop-crypto-v7`（端口 `8081`），宿主机数据目录权限统一为非 root `10001:10001`。

### 1. 一眼看 4 个容器是不是全绿灯（VPS 上执行）

```bash
sudo docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
curl -fsS http://127.0.0.1:8080/health && echo ""
curl -fsS http://127.0.0.1:8081/health && echo ""
```

> 正常标准：4 个容器全部显示 `(healthy)`，两个 `/health` 都返回 `{"ok":true,"readonly":true,"db":"ok"}`。

### 2. 看最近 80 行运行日志（排查报错用，VPS 上执行）

```bash
# 看美股机器人最近日志
sudo docker logs --tail 80 sop-us-v4-bot

# 看加密机器人最近日志
sudo docker logs --tail 80 sop-crypto-v7-bot
```

### 3. 修改配置并只重启单线容器（切 `paper ↔ live`、调封顶、改加密档位）

```bash
cd ~/SOP_Trading_Workspace

# 编辑美股配置（改 mode / capital_cap_usdt 等）
nano bot/config/settings.yaml
# 改完只重启美股机器人：
cd ~/SOP_Trading_Workspace/bot/deploy && sudo docker compose -f docker-compose.yml restart sop-us-v4-bot

# 编辑加密配置（改 mode / capital_cap_usdt / risk_per_trade: 0.0143 或 0.0115）
cd ~/SOP_Trading_Workspace && nano bot/config/crypto_settings.yaml
# 改完只重启加密机器人：
cd ~/SOP_Trading_Workspace/bot/deploy && sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml restart sop-crypto-v7-bot
```

### 4. 切真盘前“备份 + 清空模拟盘旧数据库”（🔴 切 `live` 前必做一次）

**美股线清模拟盘旧库（切真盘前）：**

```bash
cd ~/SOP_Trading_Workspace/bot/deploy
sudo docker compose -f docker-compose.yml stop sop-us-v4-bot
TS=$(date +%Y%m%d_%H%M%S)
sudo mkdir -p ../data/backups
sudo mv ../data/sop_bot.db "../data/backups/sop_bot_paper_archive_${TS}.db"
sudo rm -f ../data/sop_bot.db-wal ../data/sop_bot.db-shm
sudo chown -R 10001:10001 ../data ../logs
# 此时再确认 bot/config/settings.yaml 里的 mode 已改为 "live"（以及是否设置小资金封顶 capital_cap_usdt）
sudo docker compose -f docker-compose.yml start sop-us-v4-bot
```

**加密线清模拟盘旧库（切真盘前）：**

```bash
cd ~/SOP_Trading_Workspace/bot/deploy
sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml stop sop-crypto-v7-bot
TS=$(date +%Y%m%d_%H%M%S)
sudo mkdir -p ../data_crypto/backups
sudo mv ../data_crypto/sop_crypto.db "../data_crypto/backups/sop_crypto_paper_archive_${TS}.db"
sudo rm -f ../data_crypto/sop_crypto.db-wal ../data_crypto/sop_crypto.db-shm
sudo chown -R 10001:10001 ../data_crypto ../logs_crypto
# 此时再确认 bot/config/crypto_settings.yaml 里的 mode 已改为 "live"（以及是否设置小资金封顶 capital_cap_usdt）
sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml start sop-crypto-v7-bot
```

### 5. 在你本地 Windows 电脑打开只读网页看板（安全 SSH 隧道）

为了安全，东京 VPS 的 8080 / 8081 端口只对本机开放、不裸奔公网。想看网页看板时，在 **本地 Windows 的 PowerShell** 里敲下面这行（把 `<你的用户>` 和 `<东京VPS_IP>` 换成你的真实信息，窗口保持开着别关）：

```powershell
ssh -N -L 8080:127.0.0.1:8080 -L 8081:127.0.0.1:8081 <你的用户>@<东京VPS_IP>
```

然后在本地浏览器直接打开：
- 美股只读看板：`http://127.0.0.1:8080`
- 加密只读看板：`http://127.0.0.1:8081`

### 6. 拉取 GitHub 新代码零停机热升级与紧急回滚标准卡

**A. 零停机热升级（严禁先 `docker rm -f` 杀容器造成 15s 止损守护真空；自带 `trap` 权限兜底）：**

```bash
(
  set -euo pipefail
  cd ~/SOP_Trading_Workspace

  # 1) 升级前双线 SQLite 在线热备（绝不丢历史净值与持仓）
  TS=$(date +%Y%m%d_%H%M%S)
  sudo mkdir -p bot/data/backups bot/data_crypto/backups
  if [ -f bot/data/sop_bot.db ]; then
    sudo sqlite3 bot/data/sop_bot.db ".backup 'bot/data/backups/sop_bot_pre_upg_${TS}.db'"
  fi
  if [ -f bot/data_crypto/sop_crypto.db ]; then
    sudo sqlite3 bot/data_crypto/sop_crypto.db ".backup 'bot/data_crypto/backups/sop_crypto_pre_upg_${TS}.db'"
  fi

  # 2) 注册退出兜底 trap：无论 git pull 成功还是中途失败，一律强制恢复 10001:10001，杜绝容器失去写权限崩溃
  trap 'sudo chown -R 10001:10001 ~/SOP_Trading_Workspace/bot/data ~/SOP_Trading_Workspace/bot/logs ~/SOP_Trading_Workspace/bot/data_crypto ~/SOP_Trading_Workspace/bot/logs_crypto 2>/dev/null || true' EXIT
  sudo chown "$(id -u):$(id -g)" bot/data bot/data/*.py
  git pull --ff-only origin main
  sudo chown -R 10001:10001 bot/data bot/logs bot/data_crypto bot/logs_crypto

  # 3) 零真空热重建：不执行 docker rm -f，镜像构建期间旧容器继续守护 15s 止损，构完后秒级替换
  cd bot/deploy
  sudo docker compose -f docker-compose.yml up -d --build
  sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml up -d --build

  # 4) 线上验收：4 容器 healthy、双看板 /health 与容器内专项单测
  sleep 35
  sudo docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
  curl -fsS http://127.0.0.1:8080/health && echo ""
  curl -fsS http://127.0.0.1:8081/health && echo ""
  sudo docker exec sop-us-v4-bot python -m pytest -o cache_dir=/tmp/pytest_cache -p no:cacheprovider bot/tests/test_slippage_and_yield_attribution.py -v
)
```

**B. 紧急回滚卡（仅当新版本出现严重异常需退回旧提交时使用，先停写库并清 WAL 防库损坏）：**

```bash
(
  set -euo pipefail
  cd ~/SOP_Trading_Workspace/bot/deploy
  # 1) 先停双线写入容器（避免覆盖 SQLite 时发生 WAL 损坏）
  sudo docker compose -f docker-compose.yml stop sop-us-v4-bot
  sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml stop sop-crypto-v7-bot

  # 2) 若需同步回退数据库备份，把 <备份时间戳> 替换为步骤 1 的实际文件名（务必同时删除 -wal 与 -shm！）
  # sudo rm -f ../data/sop_bot.db-wal ../data/sop_bot.db-shm
  # sudo cp ../data/backups/sop_bot_pre_upg_<备份时间戳>.db ../data/sop_bot.db
  # sudo rm -f ../data_crypto/sop_crypto.db-wal ../data_crypto/sop_crypto.db-shm
  # sudo cp ../data_crypto/backups/sop_crypto_pre_upg_<备份时间戳>.db ../data_crypto/sop_crypto.db

  # 3) 回退代码到稳定基线并恢复权限重建
  cd ~/SOP_Trading_Workspace
  trap 'sudo chown -R 10001:10001 ~/SOP_Trading_Workspace/bot/data ~/SOP_Trading_Workspace/bot/logs ~/SOP_Trading_Workspace/bot/data_crypto ~/SOP_Trading_Workspace/bot/logs_crypto 2>/dev/null || true' EXIT
  sudo chown "$(id -u):$(id -g)" bot/data bot/data/*.py
  git checkout a96ebae
  sudo chown -R 10001:10001 bot/data bot/logs bot/data_crypto bot/logs_crypto
  cd bot/deploy
  sudo docker compose -f docker-compose.yml up -d --build
  sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml up -d --build
)
```
