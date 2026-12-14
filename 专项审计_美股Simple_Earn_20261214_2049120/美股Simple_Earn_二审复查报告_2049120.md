# 美股 Simple Earn 自动扫钱与换股引擎独立二审报告

**2026 年 12 月 14 日　·　`2049120`　·　No-Go，暂缓真实资金全自动上线**

[一、上线裁决](#decision)　[二、缺陷与复现](#findings)　[三、首审逐项复核与安全项](#verified)　[四、微额验证与复审门槛](#micro)

<a id="decision"></a>

## 一、最终上线裁决

**最危险的两个结果方向相反。** 在途保护生效时，模拟账户出现 50% 回撤，开盘流程仍买入 500 美元 QQQ。保护解除过早时，实际资产没有损失，系统却锁存了 49.90% 的虚假回撤。两条路径都由当前代码在离线输入下产生。

| 审查对象 | 裁决 | 决策依据 |
|---|---|---|
| 美股现货全自动 `live` | **No-Go** | 在途、降级与试运行三种状态使用净值的方式不一致。模拟试运行还出现过普通熔断返回假、实际锁存并卖掉两股 QQQ 的情况。 |
| 只关闭自动申赎再上线 | **仍不放行** | 关闭开关可阻止自动申赎。未结算余额降级仍可放行买单，开盘持锁和限价重试超额也独立存在。 |
| 灰度 1,000 USDC | **不能作为最终安全保障** | 正常情形已减少灰度外资金的使用，但重试成交成本、存量活期读失败、未决状态下的风险准入均有反例。 |
| `$2` 实盘验证 | **暂缓按现脚本验收** | 已阻止隐式全赎和跨币种测试，仍可在回执金额、钱包和冻结额错误时报告全部通过。 |
| 换股和帮助文本 | **代码改动可保留** | 34 个代码唯一，行业兜底已补，文本转义仍在。新增五只不在本地长历史样本内，不据此评价策略收益或实时交易资格。 |
| 复查统计 | 首审 32 项中 **10 项按原触发条件关闭，22 项部分修复** | 本轮按不同故障路径列出 **27 项**，其中 **P0 9 项、P1 13 项、P2 5 项**。包含原有问题、修复引入的边界和验证缺口。两套编号为多对多关系，不能相加。 |

### 1.1 审查对象与证据强度

| 项目 | 记录 |
|---|---|
| 仓库与版本 | `D:\WORKING\SOP_Trading_Workspace`。本地 `HEAD` 为 `20491201a212343f06bf315fc8b550bfdad055a2`，直接父提交 `aed6fb6ff19e9999a668cd06a9ac1cc6f232456a`。本轮差异为 15 个文件，增加 1,528 行、删除 534 行。`git diff --check aed6fb6..2049120` 通过。 |
| 对照基准 | [首审原件](../专项审计_美股Simple_Earn_20261214_aed6fb6/美股Simple_Earn自动扫钱与换股_实盘前独立审计报告.md)，回溯 `3fe3b8c` 的换股、行业映射与提示语。下文行号均按 `2049120`，链接相对专项文件夹。后续版本应按本次提交及所列路径定位。 |
| 只读边界 | 原件保留，仅为交付新增本报告及所在目录。未修改代码、配置、数据库或暂存区。未接入东京 VPS、交易账户、真实 API 或 Telegram，未发出真实订单、申购、赎回或划转。仅查阅公开文档。 |
| 测试范围 | 16 项不依赖数据库的 pytest 用例通过。Python 使用 `-B`，关闭缓存和插件自动加载，审计钩子拦截文件写入、SQLite 连接和网络连接。另用内存状态对象、假券商和模拟 HTTP 回包执行故障注入。未重跑提交说明中的 154 项全套测试。 |
| 如何理解复现 | “复现”指生产函数在明确的模拟输入下产生所述返回值或调用。模拟成交不代表币安实际成交。历史先于余额可见、字段畸形及并发次序属于压力条件，不代表已在该账号发生。金额按稳定币等值，未加入手续费。 |
| 分级依据 | P0 可误触或绕过强制风控、引起未经控制的资金操作或破坏硬限制。P1 涉及授权、账本、执行和验收可靠性。P2 涉及边界精度、运维及回归保障。 |

### 1.2 影响上线的最小整改顺序

| 优先顺序 | 必须达到的结果 | 对应项目 |
|---|---|---|
| 1 | 任何不可信状态都禁止新增风险。止损和明确降风险动作可继续，净值型锁存、解除试运行、手工份额调整只用可信快照。 | B01、B02、B07、B14、B15 |
| 2 | 区分未发送、发送结果未知、已受理、账务待收敛和完成。申赎回执与双边余额同时核实，旧任务不能清掉新操作。 | B03–B06、B10–B13、B23–B25 |
| 3 | 止损不等待常规交易网络循环。每档委托按真实计价资产、剩余额度和本档限价重算最大数量。 | B08、B09、B16 |
| 4 | 校验权限、产品、余额及三拆账本，关闭微额假通过和不安全重试提示，补齐回归证据。 | B17–B22、B26、B27 |

<a id="findings"></a>

## 二、分级别缺陷清单

### 2.1 P0　上线阻断

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| B01 | P0 | [bot/core/capital_ledger.py 141–146](../bot/core/capital_ledger.py#L141-L146)、[bot/core/capital_ledger.py 491–498](../bot/core/capital_ledger.py#L491-L498)、[bot/core/capital_ledger.py 515–518](../bot/core/capital_ledger.py#L515-L518) `sync_capital_and_nav`，[bot/runner.py 1833–1838](../bot/runner.py#L1833-L1838) `run_market_open`，[bot/runner.py 1903–1934](../bot/runner.py#L1903-L1934)、[bot/runner.py 2250–2254](../bot/runner.py#L2250-L2254) `_run_market_open_locked` | **不可信快照仍准许加仓。** 在途或余额降级时强制 `tripped=False`。开盘忽略预赎回返回值，只检查暂停和熔断。复现 5,000 份、峰值 1、权益 2,500、在途标记未清。回撤 50%，H1 降为二档，仍买 1 股 QQQ 共 500。相同余额和份额在可信且无未决标记的对照组得到 `tripped=True`。关闭自动申赎，单独置 `unsettled_degraded=True` 也买 500。若实际损失已越线，普通熔断失效。 | 引入独立的“允许加仓”条件，要求净值、流水可信且没有未决操作。拒绝卫星与核心买单，保留止损和减仓。数据恢复后先重算回撤再放行。 |
| B02 | P0 | [bot/runner.py 222–243](../bot/runner.py#L222-L243) `_resolve_risk_throttle`，[bot/runner.py 272–297](../bot/runner.py#L272-L297) `_check_probation_relatch`，[bot/runner.py 1589–1597](../bot/runner.py#L1589-L1597) `run_watchdog`，[bot/runner.py 2595–2599](../bot/runner.py#L2595-L2599) `_handle_telegram_update_locked`，[bot/runner.py 1069–1090](../bot/runner.py#L1069-L1090) `_apply_breaker_core_action` | **试运行绕过冻结。** 锚点 1，在途时只读到 20 现金和 1,000 QQQ，NAV 0.204。复现看门狗返回 `tripped=False`，实际已暂停、锁存、峰值改写为 0.204 并模拟卖完两股。反向双计至 1.996 时，仅调用 `/status` 就把试运行标志从 1 改成 0。 | 所有净值驱动的状态迁移共用可信判断。查询命令只展示，禁止修改试运行。单独报告普通熔断与试运行锁存结果。 |
| B03 | P0 | [bot/exchange/binance_equity_spot.py 921–951](../bot/exchange/binance_equity_spot.py#L921-L951) `redeem_simple_earn_flexible`，[bot/runner.py 664–676](../bot/runner.py#L664-L676) `run_pre_open_earn_redeem`，[bot/runner.py 752–780](../bot/runner.py#L752-L780) `_sweep_idle_cash_to_simple_earn`，[bot/runner.py 1841–1848](../bot/runner.py#L1841-L1848) `run_market_open`，[bot/runner.py 3248–3250](../bot/runner.py#L3248-L3250) `main` | **历史终态提前解除在途保护。** 读取 `PAID` 就标记到账，未对比 Funding 增量，申购看到 `SUCCESS` 也直接清标记。模拟两个入口均读 Funding 20、Earn 4,980，各提交 988.92，合计 1,977.84。反向模拟申购后先读 5,000 加 4,980，峰值变 1.996。余额恢复 5,000 后普通熔断锁存 49.90%。 | 保留“终态已见、余额待核对”。核验同笔金额、资产、钱包和双侧资金守恒，排除其他交易后才解冻。未收敛禁止按旧缺口再赎。 |
| B04 | P0 | [bot/exchange/binance_equity_spot.py 343–358](../bot/exchange/binance_equity_spot.py#L343-L358) `_signed_request`，[bot/exchange/binance_equity_spot.py 823–828](../bot/exchange/binance_equity_spot.py#L823-L828) `subscribe_simple_earn_flexible`，[bot/exchange/binance_equity_spot.py 896–901](../bot/exchange/binance_equity_spot.py#L896-L901) `redeem_simple_earn_flexible`，[bot/runner.py 671–676](../bot/runner.py#L671-L676)、[bot/runner.py 778–782](../bot/runner.py#L778-L782) `run_pre_open_earn_redeem`、`_sweep_idle_cash_to_simple_earn` | **结果未知被当成拒绝。** 模拟 HTTP 504 且响应码 `-1007`。HTTP 状态被业务码替换，两条写路径均返回 `unknown_outcome=False`，调用方清除在途标记。`-1006` 同理。平台可能已执行，稍后又能发送同一资金请求。[币安通用规范](https://developers.binance.com/en/docs/products/simple-earn/general-info)和[错误码](https://developers.binance.com/en/docs/products/simple-earn/error-code)均要求按结果未知处理。 | 同时保留 HTTP 状态与业务码。任何 5xx、`-1006`、`-1007` 或不确定回执进入待核对。仅确认未执行的拒绝可释放。 |
| B05 | P0 | [bot/runner.py 472–513](../bot/runner.py#L472-L513) `_reconcile_pending_earn_op`，[bot/exchange/binance_equity_spot.py 749–788](../bot/exchange/binance_equity_spot.py#L749-L788) `get_simple_earn_op_status`，[bot/runner.py 629–670](../bot/runner.py#L629-L670) `run_pre_open_earn_redeem`，[bot/runner.py 733–777](../bot/runner.py#L733-L777) `_sweep_idle_cash_to_simple_earn` | **旧单可清除新单。** 无业务 ID 时查询提前 60 秒，取第一条记录。复现一条早 30 秒、金额 2 的同产品已付赎回，清除了金额 900 的无号意图。另一次在旧请求返回前插入新意图 R1，旧 R0 的终态仍清掉 R1。锁只覆盖读和写两个片段。 | 每笔生成不可复用的本地操作号，按操作号与版本原子更新。已知业务 ID 时精准查询。未知时匹配操作、产品、钱包、精确金额及时间，歧义保留并告警。发送中禁止无号对账抢先结案。 |
| B06 | P0 | [bot/runner.py 642–658](../bot/runner.py#L642-L658)、[bot/runner.py 696–698](../bot/runner.py#L696-L698) `run_pre_open_earn_redeem`，[bot/runner.py 745–750](../bot/runner.py#L745-L750)、[bot/runner.py 804–810](../bot/runner.py#L804-L810) `_sweep_idle_cash_to_simple_earn`，[bot/exchange/binance_equity_spot.py 803–813](../bot/exchange/binance_equity_spot.py#L803-L813) `subscribe_simple_earn_flexible`，[bot/exchange/binance_equity_spot.py 863–895](../bot/exchange/binance_equity_spot.py#L863-L895) `redeem_simple_earn_flexible`，[bot/core/capital_ledger.py 91](../bot/core/capital_ledger.py#L91)、[bot/core/capital_ledger.py 493–497](../bot/core/capital_ledger.py#L493-L497) `sync_capital_and_nav` | **从未发送也可能长期冻结 35% 检查。** 先记录意图，再读产品、持仓或钱包。模拟产品读取超时，申购请求数为 0，状态仍为 `IN_FLIGHT`，历史无记录，下一次同步仍不可信。无故障升级或超时处置就可能跨日持续，与 B01 组合时仍可买入。 | 将只读预检前移，区分确定未发送与发送后未知。业务 ID 在返回时优先持久化，审计日志失败不能抹掉回执。超时进入仅减仓并告警，禁止靠过期自动放行。 |
| B07 | P0 | [bot/exchange/binance_equity_spot.py 430–458](../bot/exchange/binance_equity_spot.py#L430-L458) `_fetch_wallet_rows`，[bot/exchange/binance_equity_spot.py 515–564](../bot/exchange/binance_equity_spot.py#L515-L564) `_fetch_simple_earn_flexible_cash`，[bot/exchange/binance_equity_spot.py 992–1017](../bot/exchange/binance_equity_spot.py#L992-L1017) `get_account_snapshot`，[bot/core/capital_ledger.py 141–146](../bot/core/capital_ledger.py#L141-L146) `sync_capital_and_nav` | **残缺响应仍能被当成可信。** 实测模拟持仓从 4,980 变为意外空列表，Funding 20，缓存被归零，`snapshot_untrusted=False` 且熔断触发。另注入 Funding 与未结算返回 `{}`、Earn 20，仍判可信并熔断。未结算成功分支直接叠加，若钱包已含同笔款则重复计值，此点待账户核对。另用线程事件在函数返回和取标志之间切换，A 超时后 B 成功，共享的 `last_earn_query_degraded` 被覆盖。A 的 20 和 B 的 5,000 同被标成未降级。 | 严格校验结构、必填和有限数，数据与可信标记一并返回。大额余额突变结合在途、外部流水和再次读取核验，正常清空也应有放行路径。逐项验证未交割款是否已包含。 |
| B08 | P0 | [bot/runner.py 1200–1219](../bot/runner.py#L1200-L1219) `run_client_sl_guard`，[bot/runner.py 1837–1838](../bot/runner.py#L1837-L1838) `run_market_open`，[bot/runner.py 1857–1858](../bot/runner.py#L1857-L1858)、[bot/runner.py 2112–2137](../bot/runner.py#L2112-L2137)、[bot/runner.py 2157–2167](../bot/runner.py#L2157-L2167) `_run_market_open_locked`，[bot/exchange/binance_equity_spot.py 338–365](../bot/exchange/binance_equity_spot.py#L338-L365) `_signed_request`，[bot/exchange/binance_equity_spot.py 1625–1660](../bot/exchange/binance_equity_spot.py#L1625-L1660) `open_position_with_protection` | **15 秒守护仍可能排队。** 确认申赎等待已移出操作锁，但持锁区仍有看门狗、逐候选快照、交易及查单。模拟阻塞开盘快照时另一线程 150 毫秒内取锁失败。单笔两档查单与撤后复核的名义预算为 24 秒。守护无法在此期间进入，连续候选进一步放大。 | 将慢读取与订单等待移出全局锁，使用按标的互斥、仓位版本和提交前复核，防止与止损双卖。对锁等待、行情年龄和守护心跳设硬告警。 |
| B09 | P0 | [bot/runner.py 1048–1057](../bot/runner.py#L1048-L1057) `_rebalance_core_sweep`，[bot/runner.py 908–929](../bot/runner.py#L908-L929) `_buy_core_position`，[bot/runner.py 2135–2164](../bot/runner.py#L2135-L2164) `_run_market_open_locked`，[bot/exchange/binance_equity_spot.py 1640–1657](../bot/exchange/binance_equity_spot.py#L1640-L1657) `open_position_with_protection` | **最终委托未受名义额硬限制。** 现金 5,000、封顶 1,000、卖一 500。用 1.001 缓冲算出 1.998 股，首档限价 500.75 已可花 1,000.4985。模拟首档撤单、第二档 501.25 成交，花 1,001.4975。卫星上限也按旧卖一换算，适配器重取报价后不再复核总预算。 | 传下剩余名义额及可支付金额，每档下单前扣已成交与待成交占用，以本档限价和手续费重新向下取数量。剩余额度不足时停止。 |

### 2.2 P1　授权、执行与账本

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| B10 | P1 | [bot/runner.py 523–538](../bot/runner.py#L523-L538) `_authorized_earn_subscribe_room`，[bot/runner.py 725–750](../bot/runner.py#L725-L750) `_sweep_idle_cash_to_simple_earn`，[bot/runner.py 615–625](../bot/runner.py#L615-L625) `run_pre_open_earn_redeem`，[bot/config/settings.example.yaml 105–108](../bot/config/settings.example.yaml#L105-L108) | **存量读失败反而释放额度。** 设实际活期 900、Funding 4,100、封顶 1,000。模拟快照降级且补查抛错，系统按已有 0 申购 1,000，潜在总额 1,900。显式 `max_manage_usdt` 优先于默认封顶，赎回不检查此项，设 100 仍可申请约 989。后两项取决于“独立授权”的业务定义。 | 余额降级时不申赎。分别定义交易上限、活期持有上限和可由机器人赎回的本金，明确显式覆盖的条件。无额外授权时取更严边界。 |
| B11 | P1 | [bot/runner.py 550–566](../bot/runner.py#L550-L566)、[bot/runner.py 575–581](../bot/runner.py#L575-L581)、[bot/runner.py 622–654](../bot/runner.py#L622-L654) `run_pre_open_earn_redeem`，[bot/runner.py 2555–2564](../bot/runner.py#L2555-L2564) `_handle_telegram_update_locked`，[bot/runner.py 2327–2339](../bot/runner.py#L2327-L2339) `flatten_all_positions` | **暂停后仍可发起新赎回。** 初查允许，锁外读取时模拟 `/pause` 并收到成功回执。恢复执行后只检查是否已有意图，仍调用模拟赎回约 989。锁存或全平在同一窗口发生也会使先前决策过时。 | 预检完成后，在同一短临界区复核暂停、锁存、权限、交易日、执行批次和仓位版本，原子取得发送权。暂停回执列出已发送的未决操作。 |
| B12 | P1 | [bot/runner.py 555–563](../bot/runner.py#L555-L563)、[bot/runner.py 592–625](../bot/runner.py#L592-L625) `run_pre_open_earn_redeem`，[bot/runner.py 828–841](../bot/runner.py#L828-L841) `_get_core_shield_frac`，[bot/runner.py 983–989](../bot/runner.py#L983-L989) `_rebalance_core_sweep`，[bot/runner.py 1933–1935](../bot/runner.py#L1933-L1935)、[bot/runner.py 2004–2025](../bot/runner.py#L2004-L2025) `_run_market_open_locked` | **预赎回与真正允许交易的计划不一致。** 删除宏观记录后，预估默认牛市并模拟申请约 989，实际 QQQ 分支却返回 `SKIP_MACRO_UNINITIALIZED`。预估还按所有待选及固定风险计算，未同步 H1、动态风险及替补槽位。资金可能从活期转出后整天不用。 | 两条路径共用只读交易计划。缺宏观时不预赎 QQQ 资金，按有效槽位、风险档位和已有成交重新计算净需要。 |
| B13 | P1 | [bot/runner.py 1626–1643](../bot/runner.py#L1626-L1643) `run_post_close`，[bot/runner.py 1668–1678](../bot/runner.py#L1668-L1678)、[bot/runner.py 1772–1782](../bot/runner.py#L1772-L1782)、[bot/runner.py 1822–1831](../bot/runner.py#L1822-L1831) `_run_post_close_locked` | **重复收盘流程误判为无候选。** 首次已保存候选。再次执行因同日防重只返回 `skipped_duplicate=True`，外层把缺失的 `candidates_ranked` 当空列表。复现已有待开信号仍申购 1,000。没有“每天必然重复”的假设，需有重入或旧行情重跑。 | 只接受本次有效收盘结果。排除重复和缺字段，申购前复核下一交易日待开仓队列。 |
| B14 | P1 | [bot/runner.py 2813–2829](../bot/runner.py#L2813-L2829) `_handle_telegram_update_locked`，[bot/core/capital_ledger.py 625–630](../bot/core/capital_ledger.py#L625-L630)、[bot/core/capital_ledger.py 692–712](../bot/core/capital_ledger.py#L692-L712)、[bot/core/capital_ledger.py 729–740](../bot/core/capital_ledger.py#L729-L740) `apply_manual_capital_flow`，[bot/core/capital_ledger.py 239–242](../bot/core/capital_ledger.py#L239-L242)、[bot/core/capital_ledger.py 287–310](../bot/core/capital_ledger.py#L287-L310) `sync_capital_and_nav` | **手工份额及休眠唤醒绕过冻结。** 5,000 份中有 4,980 在途暂不可见，另有真实入金 100，只读到 120。此时手工补登 100 按 0.004 增发 25,000 份。复现余额恢复 5,100 后 NAV 仅 0.17 并触发熔断。休眠账户在降级时读到 100 也可重置份额、本金和峰值。 | 手工登记先挂起，可信后按同一基线核销。休眠唤醒、归档和建账都要检查快照与流水可信度。 |
| B15 | P1 | [bot/runner.py 1569–1590](../bot/runner.py#L1569-L1590) `run_watchdog`，[bot/runner.py 2299–2323](../bot/runner.py#L2299-L2323) `_record_equity_snapshot`，[bot/core/capital_ledger.py 518–534](../bot/core/capital_ledger.py#L518-L534)、[bot/core/capital_ledger.py 577–597](../bot/core/capital_ledger.py#L577-L597) `sync_capital_and_nav` | **历史快照混用两次读取。** 看门狗已有 `nav_st.snapshot` 又重读账户，传入非空 `acc` 绕开复用。复现第一次权益 5,000、第二次 4,500，记录成权益 4,500、NAV 1、回撤 0%。在途时仍可写入 `last_equity=20` 和 `nav_last_unit=0.004`，并把降级监控位设为 0。 | 一次同步只消费同一份快照。临时读数单独带可信标记，不能覆盖最后可信基线、正式净值曲线和健康状态。 |
| B16 | P1 | [bot/runner.py 515–521](../bot/runner.py#L515-L521) `_quote_cash_available`，[bot/runner.py 1048–1052](../bot/runner.py#L1048-L1052) `_rebalance_core_sweep`，[bot/runner.py 2107–2114](../bot/runner.py#L2107-L2114)、[bot/runner.py 2135–2143](../bot/runner.py#L2135-L2143) `_run_market_open_locked`，[bot/exchange/binance_equity_spot.py 1398–1412](../bot/exchange/binance_equity_spot.py#L1398-L1412) `_place_equity_order` | **股票计价币被生息配置改变。** 关闭生息但将其资产设为 USDT，Funding 有 20 USDC 和 4,980 USDT，复现发出模拟 999 的 QQQ 买入。委托未传 `quoteAsset`，按[股票交易规范](https://developers.binance.com/en/docs/catalog/advanced-trading-stocks-trading/api/rest-api/trade)默认 USDC，资金检查与下单币种脱节，可能拒单。 | 股票计价币与生息币分开，现阶段固定 USDC 或验证二者及订单配置一致。实盘缺币种明细禁止退回总额。 |
| B17 | P1 | [bot/exchange/binance_equity_spot.py 460–474](../bot/exchange/binance_equity_spot.py#L460-L474) `check_api_restrictions`，[bot/runner.py 171–173](../bot/runner.py#L171-L173) `SopBotEngine.__init__`、[bot/runner.py 3119–3132](../bot/runner.py#L3119-L3132) `build_engine`，[bot/verify_simple_earn_micro.py 124–132](../bot/verify_simple_earn_micro.py#L124-L132) `run_micro_verification` | **权限值被提前转成真或假。** 模拟 `enableWithdrawals=null`、`enableSpotAndMarginTrading="false"`，适配器输出已检查、提现关、交易开，后续严格布尔判断也会通过。直接构造引擎还默认权限已核验。实际交易所仍可能拒绝。 | 对原始响应执行严格类型和值判断，缺失或异常均拒绝生息写入。构造器权限默认假，仅由已核验启动路径注入。 |
| B18 | P1 | [bot/exchange/binance_equity_spot.py 612–629](../bot/exchange/binance_equity_spot.py#L612-L629) `get_simple_earn_product_info`，[bot/exchange/binance_equity_spot.py 803–811](../bot/exchange/binance_equity_spot.py#L803-L811) `subscribe_simple_earn_flexible`，[bot/exchange/binance_equity_spot.py 863–873](../bot/exchange/binance_equity_spot.py#L863-L873) `redeem_simple_earn_flexible`，[bot/verify_simple_earn_micro.py 135–145](../bot/verify_simple_earn_micro.py#L135-L145) `run_micro_verification` | **产品和额度预检未闭合。** 已检查售罄、最低额，仍未查 `personalLeftQuota`。`canRedeem` 缺失时微额验证放行，自动申购不强制可赎。60 秒缓存内资格可能变化。个人额度不足会拒单，赎回延迟可造成开盘现金不足。 | 写入前刷新产品，要求资格字段明确，读取个人申购余量。赎回按实际限制处理，遇拒绝或延迟保留现金策略与明确告警，禁止假定一定转为次日到账。 |
| B19 | P1 | [bot/verify_simple_earn_micro.py 68–89](../bot/verify_simple_earn_micro.py#L68-L89) `_snapshot_wallet_usdc`、`_fetch_flow_ids_strict`，[bot/verify_simple_earn_micro.py 167–188](../bot/verify_simple_earn_micro.py#L167-L188)、[bot/verify_simple_earn_micro.py 199–234](../bot/verify_simple_earn_micro.py#L199-L234) `run_micro_verification`，[bot/exchange/binance_equity_spot.py 1094–1105](../bot/exchange/binance_equity_spot.py#L1094-L1105)、[bot/exchange/binance_equity_spot.py 1133–1142](../bot/exchange/binance_equity_spot.py#L1133-L1142)、[bot/exchange/binance_equity_spot.py 1179–1188](../bot/exchange/binance_equity_spot.py#L1179-L1188) `get_capital_flows` | **微额校验可假通过。** 模拟 2 USDC 往返，两个历史 ID 正确但金额均为 0.25、钱包均为 SPOT，Funding 冻结类字段 `locked` 从 0 变 15，三路流水均回 `{}`。只要活期中间增量和最终可用余额吻合，仍输出 6/6。三路非列表被忽略，错误位保持假。 | 逐笔比对请求、历史金额、钱包、资产和产品，核验中间 Funding 扣款与最终锁定、冻结、未交割款。流水结构不符即失败，做延迟复查并验证份额、本金和收益。 |
| B20 | P1 | [bot/verify_simple_earn_micro.py 160–181](../bot/verify_simple_earn_micro.py#L160-L181)、[bot/verify_simple_earn_micro.py 190–210](../bot/verify_simple_earn_micro.py#L190-L210)、[bot/verify_simple_earn_micro.py 255–264](../bot/verify_simple_earn_micro.py#L255-L264) `run_micro_verification`、`main`，[bot/exchange/binance_equity_spot.py 905–953](../bot/exchange/binance_equity_spot.py#L905-L953) `redeem_simple_earn_flexible` | **中断恢复仍有盲区。** 申购成功后历史或持仓查询直接抛异常，外层只报通用失败，可能留下 2。赎回受理后才在适配器内部开始轮询，ID 尚未输出。未知赎回也会进入建议人工定额赎回的分支，若已有其他存量可能重复赎出。 | 请求受理立即记录脱敏业务号和阶段，统一报告未完成金额、最后可信余额和核查步骤。未知结果明确禁止补发。先查两类历史和钱包，再处置。 |
| B21 | P1 | [bot/runner.py 385–399](../bot/runner.py#L385-L399) `_prefetch_passive_yield_outside_lock`、[bot/runner.py 1394–1402](../bot/runner.py#L1394-L1402) `run_watchdog`，[bot/core/capital_ledger.py 95–98](../bot/core/capital_ledger.py#L95-L98)、[bot/core/capital_ledger.py 117–132](../bot/core/capital_ledger.py#L117-L132)、[bot/core/capital_ledger.py 427–428](../bot/core/capital_ledger.py#L427-L428) `sync_capital_and_nav` | **独立奖励游标在看门狗路径被绕过。** 模拟上次派息同步在 4 天前，主账刚同步。预取只查最近 2 天，空结果仍将奖励游标推进至当前，故障前段的奖励不再自动补回。未写过独立游标时回退主游标也有相同问题。 | 统一计算奖励起点，随预取结果携带真实覆盖区间。仅在连续完整写入后提交该区间终点。首次故障保存未完成起点。 |
| B22 | P1 | [bot/storage/state_db.py 897–917](../bot/storage/state_db.py#L897-L917) `record_passive_yield`、[bot/storage/state_db.py 965–1001](../bot/storage/state_db.py#L965-L1001) `reconcile_manual_passive_yield`，[bot/core/capital_ledger.py 396–426](../bot/core/capital_ledger.py#L396-L426) `sync_capital_and_nav`，[bot/runner.py 2781–2803](../bot/runner.py#L2781-L2803) `_handle_telegram_update_locked` | **可能冲销无关利息，也可能继续双记。** 同资产、相邻一天、容差至少 0.02，按最早 ID 置零。模拟前日 0.01 和当日 0.02 两条手工记录，官方 0.02 到达后选中前日 0.01。若自动插入成功而核销中断，重拉时插入去重又跳过核销。影响收益及交易盈亏归因。 | 保留原记录，增加与官方记录的一对一绑定。优先精确日期和金额，歧义交人工确认，插入与核销同事务并支持重新核销。 |

### 2.3 P2　精度、运维与覆盖

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| B23 | P2 | [bot/runner.py 171–173](../bot/runner.py#L171-L173) `SopBotEngine.__init__`，[bot/runner.py 655–657](../bot/runner.py#L655-L657) `run_pre_open_earn_redeem`，[bot/runner.py 507–513](../bot/runner.py#L507-L513) `_reconcile_pending_earn_op`，[bot/runner.py 718–722](../bot/runner.py#L718-L722) `_sweep_idle_cash_to_simple_earn` | 冷却只记录内存中的单调时间，按适配器返回时刻开始，迟到的终态不刷新。模拟 20 现金和 980 活期，赎回后同一实例不申购，保留账本重新构造引擎后立即反向申购 980。 | 按最终核实的到账时间持久化冷却截止时刻。在同进程内用单调时钟辅助判断，重启后恢复。 |
| B24 | P2 | [bot/runner.py 621–635](../bot/runner.py#L621-L635) `run_pre_open_earn_redeem`，[bot/runner.py 725–738](../bot/runner.py#L725-L738) `_sweep_idle_cash_to_simple_earn`，[bot/exchange/binance_equity_spot.py 596–604](../bot/exchange/binance_equity_spot.py#L596-L604) `_quantize_money`，[bot/exchange/binance_equity_spot.py 879–893](../bot/exchange/binance_equity_spot.py#L879-L893) `redeem_simple_earn_flexible` | 上游先用浮点运算和 `round` 存意图，适配器再向上或向下取整。模拟意图金额 988.91、实际发送 988.92。`70.02 − 20` 的浮点数经向下取整仅 50.01。将来按金额对账也会误配。 | 从原始字符串转换十进制或整数分，资金计划一次量化。意图、回执核对、日志与请求共用同一金额。 |
| B25 | P2 | [bot/exchange/binance_equity_spot.py 524–555](../bot/exchange/binance_equity_spot.py#L524-L555) `_fetch_simple_earn_flexible_cash`，[bot/exchange/binance_equity_spot.py 687–725](../bot/exchange/binance_equity_spot.py#L687-L725) `get_simple_earn_flexible_balance`，[bot/exchange/binance_equity_spot.py 749–788](../bot/exchange/binance_equity_spot.py#L749-L788) `get_simple_earn_op_status`，[bot/exchange/binance_equity_spot.py 1294–1346](../bot/exchange/binance_equity_spot.py#L1294-L1346) `get_passive_yield_records` | 活期和奖励最多 20 页，缺 `total` 且末页仍满可截断。奖励 `{}` 被当空页，重复页可用条数凑齐。历史查询即便有 ID 也只扫描首 100 条，目标在下一页就保持未决。 | 传入官方支持的业务 ID 筛选，必要时分页。校验行结构、唯一性与尾页，达到上限却未证明完整则标记降级且不推进游标。 |
| B26 | P2 | [docs/daily_ops_playbook_zh.md 178–182](../docs/daily_ops_playbook_zh.md#L178-L182) “美股线”操作说明，[bot/runner.py 546–556](../bot/runner.py#L546-L556) `run_pre_open_earn_redeem`，[bot/runner.py 1833–1844](../bot/runner.py#L1833-L1844) `run_market_open` | 操作手册承诺唯一一笔、绝不阻塞及绝不重复，接口降级又提示手动赎回。B03、B04、B08 下，值班人员可能在结果未知时再次操作。 | 区分无请求、确定拒绝、结果未知和终态待到账。未知时先查历史与钱包，不做人工补发。写明 15 秒为调度目标。 |
| B27 | P2 | [bot/tests/test_universe_screener.py 116–130](../bot/tests/test_universe_screener.py#L116-L130) `test_readonly_open_position_lock_and_real_offline_run`，[bot/tools/universe_screener.py 1975–2006](../bot/tools/universe_screener.py#L1975-L2006) `run_screening` | 有元数据时断言已收紧。缺 `meta_27y.json` 时函数直接返回，测试仍可能统计为通过。新增五只均不在离线 25 只内，测试不能验证它们的行情资格。 | 用显式跳过和单独的含数据验收任务，报告覆盖集合。为五只新标的补固定行情样本与交易资格检查。 |

### 2.4 关键故障时序与边界

| 离线复现 | 初值与注入 | 生产调用与可观测结果 | 判读 |
|---|---|---|---|
| 在途缺账 | 5,000 份、峰值 1，持久化未决操作。无仓时仅 20 可见 | `_sync_nav_status` 返回 NAV 0.004、回撤 99.6%、普通熔断假。`run_watchdog` 在试运行条件下仍改峰值、锁存 | 对普通熔断的保护有生效范围。H1 和试运行不受同一保护。 |
| 试运行带实仓模型 | 20 可用加 2 股 QQQ，每股 500，另有 3,980 在途不可见，试运行锚点 1 | `run_watchdog(skip_yield_sync=True)` 返回回撤 79.6%、普通熔断假。假券商记录卖出 1,000，锁存位为 1 | 真实持仓存在时可触及交易执行分支。 |
| 申购终态与读数错位 | 不封顶、初始 5,000，模拟申购 4,980 成功。Funding 依次 5,000、5,000、20，Earn 依次 0、4,980、4,980 | `_sweep_idle_cash_to_simple_earn` → `_record_equity_snapshot` → `run_watchdog`。先写峰值 1.996，后得 `(1.996−1)/1.996=49.8998%` | 数据恢复仍会误熔断。模拟改变的是各接口可见时序。 |
| 两次按同一缺口赎回 | 灰度 1,000、无仓、宏观 2，连续两次调用同一执行日的预赎回入口。读数均为 Funding 20、Earn 4,980。每次返回不同 ID 及匹配金额的 `PAID` | 真实适配器的 HTTP 边界记录两次 `amount="988.92"`、`destAccount="FUND"`，均返回到账真、`funding_free_after=20` | 按调度顺序模拟两次调用，未真实等待 12 分钟。风险条件是后一次仍见旧余额或其他操作造成相同缺口。 |
| 暂停与重入 | 在慢读回调中执行 `/pause`，或同日已有候选时重跑收盘 | 第一种暂停已确认仍调用赎回，第二种返回 `skipped_duplicate=True` 同时带申购结果 | 两处都需要在资金发送前复核本次任务是否仍有效。 |
| 灰度成交边界 | 1,000 上限，目标 1.998 股，模拟首档零成交、撤后复核零、次档成交 1.998 股 | `open_position_with_protection` 产生限价 500.75 和 501.25，次档成本 1,001.4975。只替换委托、查询和钱包外部边界 | 超额发生在计划中的委托成本，不依赖成交后股价上涨。 |

### 2.5 15 秒守护到底会等待多久

| 环节 | 锁与等待结论 | 证据 |
|---|---|---|
| 自动申购和预赎回 | 两个入口的交易所调用均在 `_op_lock` 外。用线程事件挂起模拟赎回，另一个线程可进入守护并从无仓分支返回。此实验证明入口未被这次等待阻塞，未证明持仓止损一定按时完成。 | [bot/runner.py 642–657](../bot/runner.py#L642-L657)、[bot/runner.py 745–765](../bot/runner.py#L745-L765)、[bot/runner.py 1200–1209](../bot/runner.py#L1200-L1209) |
| 候选及订单 | 去掉原来每只候选各等一次赎回。单笔若两档均进入完整查单及撤后复查，名义轮询预算为 `2 × (10 + 2) = 24` 秒。四只对应 96 秒，再有一次 QQQ 买入可达 120 秒的轮询预算，尚未计入卖仓、行情和网络等待。 | [bot/exchange/binance_equity_spot.py 1451–1473](../bot/exchange/binance_equity_spot.py#L1451-L1473) `_poll_order_detail`，[bot/exchange/binance_equity_spot.py 1625–1660](../bot/exchange/binance_equity_spot.py#L1625-L1660) `open_position_with_protection` |
| 真实最坏时间 | 示例网络超时 20 秒，普通 GET 默认最多 3 次网络尝试，还可能校时。轮询只在请求之间检查时间，锁内有多次读写。**无法从代码证明全局等待上界**。未发现本次申赎等待导致的必然死锁。 | [bot/config/settings.example.yaml 143](../bot/config/settings.example.yaml#L143)，[bot/exchange/binance_equity_spot.py 333–366](../bot/exchange/binance_equity_spot.py#L333-L366) `_signed_request`，[bot/runner.py 193](../bot/runner.py#L193)、[bot/runner.py 2443–2446](../bot/runner.py#L2443-L2446)、[bot/runner.py 3250–3255](../bot/runner.py#L3250-L3255) |
| 赎回自身计时 | 生产示例 10 秒，微额脚本 15 秒，适配器轮询上限 30 秒。倒计时始于受理后，产品、余额、提交及末次网络延时可使端到端耗时更长。 | [bot/config/settings.example.yaml 111–114](../bot/config/settings.example.yaml#L111-L114)，[bot/verify_simple_earn_micro.py 247–254](../bot/verify_simple_earn_micro.py#L247-L254)，[bot/exchange/binance_equity_spot.py 856–858](../bot/exchange/binance_equity_spot.py#L856-L858)、[bot/exchange/binance_equity_spot.py 887–938](../bot/exchange/binance_equity_spot.py#L887-L938) |

<a id="verified"></a>

## 三、已核验安全项与首审逐项复查

“已关闭”只针对首审中所列的具体触发条件。“部分修复”表示存在直接反例、同一保护目标仍有缺口，或尚缺账户证据。独立的二审编号见第二节。

### 3.1 首审 32 项逐项结论

| 首审编号 | 原风险 | 复查结论 | 已确认的修复与残余边界 | 关键证据 |
|---|---|---|---|---|
| 01 | 在途漏计、双计 | 部分修复 | 标记有效时普通熔断和峰值受保护。提前结案、试运行和买入仍有反例，见 B01–B03。 | [bot/core/capital_ledger.py 491–498](../bot/core/capital_ledger.py#L491-L498)、[bot/runner.py 1589–1597](../bot/runner.py#L1589-L1597) |
| 02 | 脏峰值与两次快照 | 部分修复 | 默认记录可复用同一快照，看门狗仍显式传入第二份。见 B03、B15。 | [bot/runner.py 1570–1589](../bot/runner.py#L1570-L1589)、[bot/runner.py 2307–2323](../bot/runner.py#L2307-L2323) |
| 03 | 止损守护阻塞 | 部分修复 | 预赎回、申购、收盘行情和常规奖励预取已移出交易锁。盘中网络链仍占锁，见 B08。 | [bot/runner.py 1394–1402](../bot/runner.py#L1394-L1402)、[bot/runner.py 1626–1643](../bot/runner.py#L1626-L1643)、[bot/runner.py 1833–1848](../bot/runner.py#L1833-L1848) |
| 04 | 多候选重复赎回 | 部分修复 | 四候选加 QQQ、一直 `CREATED` 时仅一次请求。提前 `PAID` 或无号误配时仍可再次发送，见 B03–B05。 | [bot/runner.py 546–556](../bot/runner.py#L546-L556)、[bot/runner.py 615–676](../bot/runner.py#L615-L676) |
| 05 | 余额缓存漂移 | 部分修复 | 写路径已不乐观修改缓存，异常可标记降级或抛错。空列表和共享标志仍有反例，见 B07。 | [bot/exchange/binance_equity_spot.py 515–564](../bot/exchange/binance_equity_spot.py#L515-L564)、[bot/exchange/binance_equity_spot.py 992–995](../bot/exchange/binance_equity_spot.py#L992-L995) |
| 06 | 总敞口越过死区 | 部分修复 | 静态报价下先卖 37.60 的 QQQ，再买 37.50 的卫星，合计 999.90。限价成交越界见 B09。 | [bot/runner.py 2115–2152](../bot/runner.py#L2115-L2152)、[bot/exchange/binance_equity_spot.py 1640–1655](../bot/exchange/binance_equity_spot.py#L1640-L1655) |
| 07 | 微额隐式全赎 | **已关闭** | 引擎和脚本均禁止全赎，适配器不再因余额接近而自动切换。仍需核对实际定额。 | [bot/verify_simple_earn_micro.py 190–198](../bot/verify_simple_earn_micro.py#L190-L198)、[bot/runner.py 647–654](../bot/runner.py#L647-L654)、[bot/exchange/binance_equity_spot.py 859–860](../bot/exchange/binance_equity_spot.py#L859-L860)、[bot/exchange/binance_equity_spot.py 875–893](../bot/exchange/binance_equity_spot.py#L875-L893) |
| 08 | 币种与产品错配 | **已关闭** | 微额只准 USDC，显式产品须匹配列表资产，错误或不存在时拒绝。 | [bot/verify_simple_earn_micro.py 54–58](../bot/verify_simple_earn_micro.py#L54-L58)、[bot/exchange/binance_equity_spot.py 631–642](../bot/exchange/binance_equity_spot.py#L631-L642) |
| 09 | 暂停或全平仍扫钱 | 部分修复 | 暂停、锁存、全平后的常规新入口被拦。预赎回中途暂停见 B11，重复收盘见 B13。 | [bot/runner.py 442–454](../bot/runner.py#L442-L454)、[bot/runner.py 745–748](../bot/runner.py#L745-L748)、[bot/runner.py 2327–2339](../bot/runner.py#L2327-L2339) |
| 10 | 生息管理越过灰度 | 部分修复 | 现金 5,000、无仓、无活期、封顶 1,000 时只申购 1,000，留 4,000。存量读失败见 B10。 | [bot/runner.py 523–538](../bot/runner.py#L523-L538)、[bot/runner.py 725–730](../bot/runner.py#L725-L730) |
| 11 | 畸形成功响应 | **已关闭** | 申赎都要求 `success is True` 和非空业务号。空字典、字符串假不能判成功。终态语义见 B03、B19。 | [bot/exchange/binance_equity_spot.py 830–842](../bot/exchange/binance_equity_spot.py#L830-L842)、[bot/exchange/binance_equity_spot.py 903–907](../bot/exchange/binance_equity_spot.py#L903-L907) |
| 12 | 交易所成功而本地超时 | 部分修复 | 普通网络异常进入待核验。特定错误码误判、无号误配及预检异常仍存在，见 B04–B06。 | [bot/exchange/binance_equity_spot.py 823–828](../bot/exchange/binance_equity_spot.py#L823-L828)、[bot/exchange/binance_equity_spot.py 896–901](../bot/exchange/binance_equity_spot.py#L896-L901)、[bot/runner.py 483–497](../bot/runner.py#L483-L497) |
| 13 | Funding 增加 95% 误判 | 部分修复 | 已取消 95% 判据，改查官方历史，但没有验证实际到账，见 B03。 | [bot/exchange/binance_equity_spot.py 921–951](../bot/exchange/binance_equity_spot.py#L921-L951) |
| 14 | 关闭核卫缺少购买力检查 | **已关闭** | 卫星仍执行现金核验和缩量。复现关闭核卫后也会针对待开卫星合并预赎。限价预算另见 B09。 | [bot/runner.py 592–608](../bot/runner.py#L592-L608)、[bot/runner.py 2135–2152](../bot/runner.py#L2135-L2152) |
| 15 | 售罄、限额、抵押 | 部分修复 | 明确售罄或低于最低申购额会跳过。按产品筛选可赎余额并扣抵押。额度和资格仍见 B18。 | [bot/exchange/binance_equity_spot.py 705–718](../bot/exchange/binance_equity_spot.py#L705-L718)、[bot/exchange/binance_equity_spot.py 803–810](../bot/exchange/binance_equity_spot.py#L803-L810) |
| 16 | 多稳定币混算 | 部分修复 | 正常 USDC 配置按 Funding 单币扣缓冲。股票计价仍受生息币影响，见 B16。 | [bot/exchange/binance_equity_spot.py 968–979](../bot/exchange/binance_equity_spot.py#L968-L979)、[bot/runner.py 515–521](../bot/runner.py#L515-L521) |
| 17 | 未交割现金 | 部分修复 | 接口抛异常时标记降级。错误结构、与钱包是否互斥和降级期加仓仍见 B01、B07。 | [bot/exchange/binance_equity_spot.py 1003–1017](../bot/exchange/binance_equity_spot.py#L1003-L1017) |
| 18 | 微额中断残留 | 部分修复 | 申购受理打印 ID，部分失败给出残留提示。轮询抛错、赎回业务号延迟和未知结果见 B20。 | [bot/verify_simple_earn_micro.py 160–210](../bot/verify_simple_earn_micro.py#L160-L210) |
| 19 | 微额流水假通过 | 部分修复 | 已比较前后 ID 集合、检查错误位和最终余额。错误结构、迟到流水与伪回执见 B19。 | [bot/verify_simple_earn_micro.py 84–89](../bot/verify_simple_earn_micro.py#L84-L89)、[bot/verify_simple_earn_micro.py 212–234](../bot/verify_simple_earn_micro.py#L212-L234) |
| 20 | 人工解锁先于净值核验 | **已关闭** | 确认回调先核验可信度，再原子更新锁存、峰值和试运行。模拟降级返回 `RESUME_FAILED_UNTRUSTED_NAV`，暂停和锁存均保留。 | [bot/runner.py 2491–2519](../bot/runner.py#L2491-L2519)、[bot/storage/state_db.py 595–618](../bot/storage/state_db.py#L595-L618) |
| 21 | 缺配置和字符串假误开 | **已关闭** | 缺键、示例默认、字符串 `"false"`、非实盘和演练均不启用。回退示例再强制实盘会被拒绝。 | [.gitignore 15](../.gitignore#L15)、[bot/config/settings.example.yaml 99–104](../bot/config/settings.example.yaml#L99-L104)、[bot/runner.py 170–172](../bot/runner.py#L170-L172)、[bot/runner.py 442–454](../bot/runner.py#L442-L454)、[bot/runner.py 3075–3079](../bot/runner.py#L3075-L3079) |
| 22 | 无限等待、墙钟变更 | **已关闭** | 单调计时，适配器拒绝非有限值，配置正无穷回退 10 秒，轮询最多配置 30 秒。端到端耗时仍见 2.5。 | [bot/runner.py 565–566](../bot/runner.py#L565-L566)、[bot/exchange/binance_equity_spot.py 856–858](../bot/exchange/binance_equity_spot.py#L856-L858)、[bot/exchange/binance_equity_spot.py 913–938](../bot/exchange/binance_equity_spot.py#L913-L938) |
| 23 | 权限查询失败仍写入 | 部分修复 | 启动查询抛错会关闭生息写入，明确开通提现会阻止启动。畸形值转换仍见 B17。 | [bot/runner.py 3119–3132](../bot/runner.py#L3119-L3132)、[bot/exchange/binance_equity_spot.py 460–474](../bot/exchange/binance_equity_spot.py#L460-L474) |
| 24 | 先赎后申抖动 | 部分修复 | 默认同进程 1,800 秒冷却有效，重启和迟到对账见 B23。 | [bot/config/settings.example.yaml 113–114](../bot/config/settings.example.yaml#L113-L114)、[bot/runner.py 718–722](../bot/runner.py#L718-L722) |
| 25 | 浮点取整偏差 | 部分修复 | 直接输入 0.29 和 1.12 通过，预估及扣缓冲后的值仍可能偏一分，见 B24。 | [bot/exchange/binance_equity_spot.py 595–604](../bot/exchange/binance_equity_spot.py#L595-L604)、[bot/tests/test_simple_earn_auto_sweep.py 375–397](../bot/tests/test_simple_earn_auto_sweep.py#L375-L397) |
| 26 | 微额非有限数 | **已关闭** | 拒绝非有限金额和等待值。按向下量化后金额检查 0.10 至 5.00，不能据此声称拒绝每个量化前稍高于 5 的输入。 | [bot/verify_simple_earn_micro.py 35–51](../bot/verify_simple_earn_micro.py#L35-L51)、[bot/verify_simple_earn_micro.py 61–65](../bot/verify_simple_earn_micro.py#L61-L65) |
| 27 | 分页不完整 | 部分修复 | 升至 20 页，有总数时不足会报错。缺总数、重复页和历史单页见 B25。 | [bot/exchange/binance_equity_spot.py 549–554](../bot/exchange/binance_equity_spot.py#L549-L554)、[bot/exchange/binance_equity_spot.py 719–724](../bot/exchange/binance_equity_spot.py#L719-L724)、[bot/exchange/binance_equity_spot.py 1341–1346](../bot/exchange/binance_equity_spot.py#L1341-L1346) |
| 28 | 手工与官方奖励重复 | 部分修复 | 新增自动核销，但可能误销或在中断时漏销，见 B22。 | [bot/core/capital_ledger.py 410–426](../bot/core/capital_ledger.py#L410-L426)、[bot/storage/state_db.py 965–1001](../bot/storage/state_db.py#L965-L1001) |
| 29 | 奖励游标被主账推进 | 部分修复 | 直接同步已有独立起点，预取分支仍从主账取起点，见 B21。 | [bot/runner.py 385–399](../bot/runner.py#L385-L399)、[bot/core/capital_ledger.py 95–98](../bot/core/capital_ledger.py#L95-L98) |
| 30 | 换股分类和行业兜底 | **已关闭** | SHOP、ACN 移入科技分组，筛选和持仓兜底均识别 ACN、REGN。 | [bot/config/universe_34.yaml 36–37](../bot/config/universe_34.yaml#L36-L37)、[bot/config/universe_34.yaml 53](../bot/config/universe_34.yaml#L53)、[bot/core/portfolio.py 278](../bot/core/portfolio.py#L278)、[bot/core/portfolio.py 311](../bot/core/portfolio.py#L311)、[bot/tools/universe_screener.py 73](../bot/tools/universe_screener.py#L73)、[bot/tools/universe_screener.py 106](../bot/tools/universe_screener.py#L106) |
| 31 | 离线覆盖断言退化 | 部分修复 | 当前库中 25 只有数据、9 只缺失，断言与实测一致。无库直接返回见 B27。 | [bot/tests/test_universe_screener.py 116–130](../bot/tests/test_universe_screener.py#L116-L130) |
| 32 | 暂停文案错误 | **已关闭** | 美股回执改为本机客户端守护并显示心跳。文案中的 15 秒为默认调度值，不能作为实时保证。 | [bot/runner.py 2555–2564](../bot/runner.py#L2555-L2564)、[bot/runner.py 3253–3256](../bot/runner.py#L3253-L3256) |

### 3.2 签名、产品与三拆账本核验

| 机制 | 已核验的部分 | 仍须区别的边界 |
|---|---|---|
| 抽象接口 | [bot/exchange/base.py 137–184](../bot/exchange/base.py#L137-L184) `BrokerAdapter` 的默认资金写方法返回跳过，状态查询返回未知。[bot/runner.py 442–454](../bot/runner.py#L442-L454) 常规引擎还要求实盘、非原生止损适配器、显式布尔真及权限。 | 生产 `build_engine` 会注入权限结果。直接实例化的默认权限和非布尔响应见 B17。 |
| 签名与编码 | [bot/exchange/binance_equity_spot.py 120–121](../bot/exchange/binance_equity_spot.py#L120-L121)、[bot/exchange/binance_equity_spot.py 315–343](../bot/exchange/binance_equity_spot.py#L315-L343)。在模拟传输边界截获两条请求，用假密钥对实际查询串重新计算 HMAC-SHA256，均与附带签名一致，头部含 `X-MBX-APIKEY`，含 `timestamp` 和 `recvWindow`。[官方签名规则](https://developers.binance.com/en/docs/products/simple-earn/general-info)允许 POST 参数放查询串。 | 普通网络异常不会直接重放 POST。明确 `-1021` 存在校时重试。签名离线相符不能证明账户获准使用该产品。 |
| 定额申购 | [bot/exchange/binance_equity_spot.py 790–842](../bot/exchange/binance_equity_spot.py#L790-L842)。截获 `POST /sapi/v1/simple-earn/flexible/subscribe`，`productId=USDC001`、`amount=2.00`、`sourceAccount=FUND`、`autoSubscribe=false`。模拟售罄后无新增发送。[官方活期接口](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)支持这些字段。 | 两位小数为代码策略。没有据此证明所有产品精度、最低额或当前可用额度。 |
| 定额赎回 | [bot/exchange/binance_equity_spot.py 875–895](../bot/exchange/binance_equity_spot.py#L875-L895)。截获 `POST /sapi/v1/simple-earn/flexible/redeem`，`productId=USDC001`、`amount=2.00`、`destAccount=FUND`，未发送 `redeemAll`，与[官方默认假值](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)一致。 | 允许调用方显式授权全赎的通用能力仍存在，自动入口和微额脚本没有授予该权限。每日额度与延迟可能变化，[平台说明](https://www.binance.com/en-GB/earn-faq/dark/simple-earn/abc)未给出超限固定转为 T+1 的保证。 |
| 单币余额 | [bot/exchange/binance_equity_spot.py 566–593](../bot/exchange/binance_equity_spot.py#L566-L593) `_fetch_funding_only_rows`、`get_funding_asset_free`、`_get_funding_asset_free` 仅读 Funding。[bot/exchange/binance_equity_spot.py 956–1001](../bot/exchange/binance_equity_spot.py#L956-L1001) `get_account_snapshot` 按币保存可用现金。实测模拟 80 USDC 加 20 USDT 时申购 60 USDC，留下 20 USDC。 | Spot 和 Earn 纳入总权益，不直接作为 Funding 购买力。未交割款在 [bot/exchange/binance_equity_spot.py 1003–1017](../bot/exchange/binance_equity_spot.py#L1003-L1017) 单独累加，[bot/tests/test_equity_spot_adapter.py 65–66](../bot/tests/test_equity_spot_adapter.py#L65-L66) 是模拟返回，无法证明实际账户互斥。 |
| 主账与自动派息 | [bot/exchange/binance_equity_spot.py 1076–1235](../bot/exchange/binance_equity_spot.py#L1076-L1235) `get_capital_flows` 仅取主子划转、充提及回冲。[bot/exchange/binance_equity_spot.py 1294–1346](../bot/exchange/binance_equity_spot.py#L1294-L1346) `get_passive_yield_records` 仅读取奖励。[bot/core/capital_ledger.py 396–428](../bot/core/capital_ledger.py#L396-L428) 奖励写独立表，不直接增发份额。 | 未见代码直接把申赎本金插作入金或收益。不能由此排除平台派生流水、重复核销、遗漏奖励或错误基线，见 B14、B15、B19、B21、B22。 |
| 复利和 Spot 警告 | [币安活期产品说明](https://www.binance.com/en-GB/earn-faq/dark/simple-earn/abc)区分实时收益与阶梯奖励。前者累积至 Earn，后者在适用时发至 Spot。[bot/exchange/binance_equity_spot.py 986–990](../bot/exchange/binance_equity_spot.py#L986-L990) 以 Spot 稳定币合计超过 5 记录告警。 | 有阶梯奖励时可能长期留在 Spot 并反复告警，本流程不会将其自动转回 Funding。不能假定本账户的 USDC 产品一定有该奖励。 |
| 交易日及本机守护 | [bot/runner.py 3237–3256](../bot/runner.py#L3237-L3256) 预赎回 09:20、开盘 09:32、盘后 16:05 均为美东时间。看门狗每 15 分钟，客户端止损默认每 15 秒。 | 本版本的客户端入口是 `run_client_sl_guard`。它不直接执行普通 35% 净值判定。`/status` 会同步净值并运行试运行逻辑。 |
| 换股及提示 | [bot/config/universe_34.yaml 1–55](../bot/config/universe_34.yaml#L1-L55) 实际移出 QCOM、JPM、GS、XOM、NFLX，移入 PANW、SHOP、ACN、REGN、SPOT。20 只科技类、8 只非科技类、6 只 ETF。[bot/core/portfolio.py 338–352](../bot/core/portfolio.py#L338-L352) `resolve_symbol_sector` 与 [bot/tools/universe_screener.py 238–243](../bot/tools/universe_screener.py#L238-L243) `infer_sector` 的相关映射齐全。[bot/runner.py 2887](../bot/runner.py#L2887)、[bot/crypto_runner.py 1728](../bot/crypto_runner.py#L1728) 两端帮助文本保留 HTML 转义。 | 本地 `run_screening(source="offline", scope="us_broad", us_db_path=None)` 得 25 只。缺 ACN、CCL、CRWD、PANW、PDD、REGN、RKT、SHOP、SPOT。新增五只全在缺失名单。 |

### 3.3 只读测试清单与盲区

| 测试文件 | 通过数 | 本次原样运行的用例行号与范围 |
|---|---:|---|
| `bot/tests/test_simple_earn_auto_sweep.py` | 2 | [bot/tests/test_simple_earn_auto_sweep.py 339–401](../bot/tests/test_simple_earn_auto_sweep.py#L339-L401)、[bot/tests/test_simple_earn_auto_sweep.py 565–599](../bot/tests/test_simple_earn_auto_sweep.py#L565-L599) 产品绑定、金额、禁全赎、响应和流水错误位 |
| `bot/tests/test_equity_spot_adapter.py` | 5 | [bot/tests/test_equity_spot_adapter.py 34](../bot/tests/test_equity_spot_adapter.py#L34)、[bot/tests/test_equity_spot_adapter.py 90](../bot/tests/test_equity_spot_adapter.py#L90)、[bot/tests/test_equity_spot_adapter.py 128](../bot/tests/test_equity_spot_adapter.py#L128)、[bot/tests/test_equity_spot_adapter.py 256](../bot/tests/test_equity_spot_adapter.py#L256)、[bot/tests/test_equity_spot_adapter.py 316](../bot/tests/test_equity_spot_adapter.py#L316) 快照、模拟下单、止损、查单和碎股 |
| `bot/tests/test_universe_screener.py` | 5 | [bot/tests/test_universe_screener.py 31](../bot/tests/test_universe_screener.py#L31)、[bot/tests/test_universe_screener.py 49](../bot/tests/test_universe_screener.py#L49)、[bot/tests/test_universe_screener.py 192](../bot/tests/test_universe_screener.py#L192)、[bot/tests/test_universe_screener.py 456](../bot/tests/test_universe_screener.py#L456)、[bot/tests/test_universe_screener.py 486](../bot/tests/test_universe_screener.py#L486) 淘汰、行业上限、趋势、排序和缓冲 |
| `bot/tests/test_audit_round4_cleanroom_and_h1.py` | 2 | [bot/tests/test_audit_round4_cleanroom_and_h1.py 111](../bot/tests/test_audit_round4_cleanroom_and_h1.py#L111)、[bot/tests/test_audit_round4_cleanroom_and_h1.py 204](../bot/tests/test_audit_round4_cleanroom_and_h1.py#L204) 活期计值、时间切片和持仓极值 |
| `bot/tests/test_slippage_and_yield_attribution.py` | 2 | [bot/tests/test_slippage_and_yield_attribution.py 134](../bot/tests/test_slippage_and_yield_attribution.py#L134)、[bot/tests/test_slippage_and_yield_attribution.py 368](../bot/tests/test_slippage_and_yield_attribution.py#L368) 滑点符号和 28 天派息切片、缓存 |
| **合计** | **16** | 最终一次独立选跑 16 项全部通过。专项文件共有 9 个测试函数，其中 7 个调用 [bot/tests/test_simple_earn_auto_sweep.py 271–282](../bot/tests/test_simple_earn_auto_sweep.py#L271-L282) `_make_engine` 创建临时目录和 SQLite。遵守只读边界，未执行这 7 项原始用例，相关路径另以纯内存模型演练。 |

| 测试假设 | 未拦住的生产故障 | 下轮应加入的断言 |
|---|---|---|
| [bot/tests/test_simple_earn_auto_sweep.py 404–437](../bot/tests/test_simple_earn_auto_sweep.py#L404-L437) 由测试先把两边余额调回守恒，再手工清除在途状态 | 真实代码只见历史终态就可结案 | 驱动真实对账函数，历史成功与余额变化分开到达。峰值、试运行、份额和加仓权限全部核验。 |
| [bot/tests/test_simple_earn_auto_sweep.py 449–464](../bot/tests/test_simple_earn_auto_sweep.py#L449-L464) 挂起赎回后只看无仓守护的返回时间 | 无法观察开盘锁内慢快照、持仓行情和卖单 | 挂起真实持锁路径，放入持有卫星，测触发到卖出请求、最大心跳间隔与重复卖出。 |
| [bot/tests/test_simple_earn_auto_sweep.py 206–224](../bot/tests/test_simple_earn_auto_sweep.py#L206-L224)、[bot/tests/test_simple_earn_auto_sweep.py 467–481](../bot/tests/test_simple_earn_auto_sweep.py#L467-L481) 模拟器要么永不结案，要么立即双边入账 | 漏掉 `PAID` 与余额不同步、HTTP 504、无号误配及重启 | 连续运行两个调度入口和并发看门狗，对同一未决请求计数。旧回包不得覆盖新意图。 |
| [bot/tests/test_simple_earn_auto_sweep.py 226–244](../bot/tests/test_simple_earn_auto_sweep.py#L226-L244)、[bot/tests/test_simple_earn_auto_sweep.py 484–505](../bot/tests/test_simple_earn_auto_sweep.py#L484-L505) 固定成交价，断言容忍到 1,000.5 | 掩盖首档超额 0.4985，未经过真实适配器的第二档重报价 | 记录各档限价乘数量、挂单预留、已成交占用及现金，按定义的硬上限逐笔比较。 |
| [bot/tests/test_simple_earn_auto_sweep.py 508–542](../bot/tests/test_simple_earn_auto_sweep.py#L508-L542) 直接调用申购助手、事先暂停 | 缺盘后重复、锁外暂停和全平切换 | 覆盖完整收盘调用和意图登记前的状态变更，断言跨入口发送次数为零。 |
| [bot/tests/test_simple_earn_auto_sweep.py 583–599](../bot/tests/test_simple_earn_auto_sweep.py#L583-L599) 只测流水错误标记 | 错误钱包、金额、字段结构及锁定金额遗漏 | 用真实适配器解析注入数据，任一不一致都不能打印通过。 |

<a id="micro"></a>

## 四、`verify_simple_earn_micro.py` 的 2 USDC 补充观察项

**本轮只运行注入假响应的函数，未进行实盘微额验证。** 下表用于后续另行授权的验证。单次往返可以核对当时的账户路由与到账读数，无法证明所有市场时段、额度、错误响应和并发场景都安全。

### 4.1 必须留存的脱敏证据

[币安活期产品及历史接口](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)区分写入枚举 `FUND` 和历史钱包字段 `FUNDING`。以下按无其他交易、无人工划转的隔离时间段计算。避免记录密钥、签名或完整鉴权请求。

| 阶段 | 观察字段 | 合格条件与不通过处置 |
|---|---|---|
| 账户与产品 | `enableWithdrawals`、`enableSpotAndMarginTrading`、`asset`、`productId`、`status`、`canPurchase`、`canRedeem`、`isSoldOut`、`minPurchaseAmount`、`leftPersonalQuota` | 原始权限分别为布尔假和真。USDC 与指定产品匹配，状态 `PURCHASING`、可申可赎、未售罄，最低额和剩余申购额度允许 2。另核赎回限额，不能用申购额度代替。 |
| 操作前 | Funding 和 Spot 的可用、锁定、冻结余额，Earn 的 `totalAmount`、`collateralAmount`、`autoSubscribe`，未交割款、股票市值、份额、本金、峰值及未决标记 | 建立同一时点基线，记录真实产品 ID。任一读取缺失或存在无法解释的未决操作时停止验收。 |
| 申购受理 | `success`、`purchaseId`、金额、`sourceAccount`、`autoSubscribe` | 请求 2.00，资金来源 `FUND`，关闭自动续申，响应为严格真且 ID 有效。立即保留受理时间与 ID。 |
| 申购历史 | `purchaseId`、`productId`、`asset`、`amount`、`time`、`type`、`status`、`sourceAccount` | ID、产品、币种和金额相符，状态 `SUCCESS` 且来源 `FUNDING`。混合来源若返回 `amtFromSpot` 或 `amtFromFunding` 需检查是否意外动用现货。 |
| 申购后双侧 | Funding 可用变动、Earn 总额和可赎额变动、Spot 及冻结额 | Funding 减少 2、指定活期增加 2，其他字段无不明变化。历史先到时继续核对，不能直接据此认定可用。 |
| 赎回受理 | `success`、`redeemId`、`amount`、`destAccount`、`redeemAll` | 只允许金额 2.00、目标 `FUND`、不发全赎真值。立即留存 ID。若实际可赎余额不足，不能用较小金额冒充完整往返。 |
| 赎回历史及到账 | `redeemId`、`projectId`、`asset`、`amount`、`time`、`status`、`destAccount`、`funding_free_after` | ID 对应，产品一致，2 USDC，`PAID` 且目标 `FUNDING`。Funding 实增 2，Earn 实减 2。`CREATED`、超时、无号或余额未收敛均保持待查。 |
| 余额与账本回归 | Funding、Spot、Earn、冻结及未交割款，主子划转、充值、提现的业务号和状态，`last_flow_fetch_had_error`，奖励 `projectId/type/rewards/time` | 所有查询结构完整无降级。立即和延迟各核对一次。无其他活动时申赎本金不增加外部流水、份额、本金或奖励。真实奖励单独解释。脚本 0.005 容差不能证明零费用。 |
| 风控与时延 | 受理、历史可见、两侧首次可见、清除未决的时间，`snapshot_untrusted`、`peak_nav`、`dd_pct`、试运行和锁存状态、止损心跳 | 标记覆盖全部不一致时段。净值回归不带虚高峰值，试运行与锁存无错误迁移。脚本直接调用适配器，以上引擎行为须另以隔离回放验证。 |
| 中断与恢复 | 最后一次确定成功的步骤、两个业务 ID、未确认金额、时间范围、两侧余额和历史记录 | 未确定是否成功时禁止重复发送。没有业务号时按产品、时间、方向、金额和钱包交叉核对。仍有歧义则保留记录并人工核实。 |

### 4.2 资金守恒对照

| 示例阶段 | Funding 可用 | 指定活期 | Spot、冻结及其他变动 | 合计权益 | 份额变化 |
|---|---:|---:|---:|---:|---:|
| 初始 | 100.00 | 0.00 | 0.00 | 100.00 | 0 |
| 申购后双方收敛 | 98.00 | 2.00 | 0.00 | 100.00 | 0 |
| 定额赎回双方收敛 | 100.00 | 0.00 | 0.00 | 100.00 | 0 |
| 延迟复查 | 100.00 | 仅可解释的奖励 | 仅可解释的奖励 | 100.00 加已核实奖励 | 0 |

### 4.3 下一轮放行标准

| 必验事项 | 放行证据 |
|---|---|
| 硬风控 | 重跑 B01–B07、B14、B15。真实回撤超过 35% 的可信恢复样本必须锁存。不可信时期只允许明确的降风险动作，不写入错误峰值或份额。 |
| 资金一致性 | 无号超时、带负业务码的 5xx、迟到终态、旧对账覆盖、跨日及重启均不会产生重复发送。确定未发送的故障能恢复，待核验状态有明确告警和处置。 |
| 执行与权限 | 真实适配器边界下验证四候选、两档限价、部分成交、混币、冷却、全平和中途暂停。任何新增委托均符合授权。持仓止损在慢任务期间有时间戳证据。 |
| 回归与实测 | 完成允许写临时库的隔离回归、三拆账本跨日校验和微额脚本反例测试。随后另行授权实盘微额验证，保留上述脱敏回执及未交割款与钱包互斥证据。 |

**二审结论仍为 No-Go。** 当前最先要修的是不可信净值下的交易准入、试运行状态迁移，以及申赎从受理到资金守恒的完整核对。未实施代码修复或任何实盘变更。
