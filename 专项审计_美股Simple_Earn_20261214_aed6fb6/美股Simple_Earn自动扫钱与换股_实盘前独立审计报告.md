# 美股 Simple Earn 自动扫钱与换股实盘前独立审计报告

**裁决　No-Go　｜　2026 年 12 月 14 日　｜　审计版本 `aed6fb6`**

> 暂缓开启真实资金全自动运行，暂缓执行现有 `$2` 往返脚本。最紧急的风险是错记净值峰值后自动卖出 QQQ，以及调仓占用操作锁期间客户端止损无法执行。五出五进换股和 Telegram 帮助文本转义可单独保留。

| 审计信息 | 记录 |
|---|---|
| 工作区 | `D:\WORKING\SOP_Trading_Workspace` |
| 换股提交 | `3fe3b8c211baa2038f77a9f444801db921fc98f6` |
| 生息提交 | `aed6fb6ff19e9999a668cd06a9ac1cc6f232456a` |
| 比较范围 | 单独检查 `3fe3b8c`，再检查 `3fe3b8c..aed6fb6`。两次改动的共同起点为 `aa3c80a`。仅使用后一范围会漏掉换股本身。 |
| 证据定位 | 文件路径相对于仓库根目录，行号统一取自 `aed6fb6`。表内链接指向本报告上级工作区的源文件。移动报告后仍可按路径、函数名和行号定位。 |
| 审计方式 | 代码与调用链复核、币安公开文档核对、5 项只读测试、纯内存模拟异常。金额示例以 USDC 为主，计算中假设稳定币等值。 |
| 只读边界 | 审计期间工作区前后均干净。未连接账户或真实数据库，未下单、申赎、划转或运行实盘脚本。按后续归档要求仅新增本目录和本报告。 |
| 适用范围 | 本地代码及配置行为。未登录东京 VPS，未确认远端配置、账户权限、产品可用性、实际限额、到账耗时或交易费用。 |
| 统计口径 | 共 32 项审计发现，P0 共 8 项，P1 共 15 项，P2 共 9 项。包括新增缺陷、上下游原有缺陷及待验证的接口假设。部分发现共同构成一条事故链。 |

**阅读导航**　[一、最终上线裁决](#decision) · [二、分级缺陷与复现](#findings) · [三、已核验安全项](#verified) · [四、微额验证与放行条件](#micro)

<a id="decision"></a>

## 一、最终上线裁决

### 1.1 上线决策

| 审查对象 | 裁决 | 主要依据 |
|---|---|---|
| 全自动 `live` | **暂缓上线** | 账户净值、止损时效及总敞口边界均出现可复现的失效路径。 |
| 自动申购 | **禁用** | 划转后直接写净值，盘后暂停状态仍可申购，生息范围未受灰度资金约束。 |
| 自动赎回 | **禁用** | 受理与到账未分开处理，下一候选可重复赎回，且到账轮询占用止损锁。 |
| `capital_cap_usdt` 灰度 | **不得作为绝对上限使用** | 已复现 1,000 封顶下最终持仓 1,037.50。回撤按全账户而非独立灰度本金计算。 |
| 现有 `$2` 脚本 | **修复前暂停执行** | 可转为全额赎回，币种与产品可错配，流水查询失败仍可能判通过。 |
| 接口构造 | 请求形式通过，业务完成待验证 | 参数和签名符合所查公开规范，缺少终态对账及异常响应拒绝机制。 |
| 已存在的旧配置 | 缺键时自动生息关闭 | 本地正式配置未设置该键，当前为 `paper`。远程仅能给出相同前提下的代码结论。 |
| 换股及帮助文本 | 可保留 | 当前标的、行业与转义一致。静态历史覆盖、池外行业兜底仍需完善。 |

**运维纠偏。** [docs/daily_ops_playbook_zh.md 176–182](../docs/daily_ops_playbook_zh.md#L176-L182) 将正常路径描述为到账确认后下单，并承诺止损不会阻塞、净值和熔断不受影响。下列复现结果表明这些承诺不能作为当日放行依据。仅关闭生息开关也无法排除原有的全局锁、组合封顶和估值风险。

### 1.2 对抗式模拟结果

模拟运行项目中的业务函数，使用内存账户、内存状态对象、替代网络回执及可控时钟。测试进程拦截了网络连接、文件写入及 SQLite 连接。表中“复现”只证明代码在给定输入下会做出该反应，未测量币安实际发生概率。

| 场景 | 模拟输入 | 实际观察 | 对应编号 |
|---|---|---|---|
| 资金暂时缺失 | 5,000 份，峰值 1，Funding 为 20，Earn 暂为空 | 看门狗得到 NAV 0.004，回撤 99.60%，写入锁存。若仅任务末尾读低、巡检前已恢复，该次模拟未锁存。 | 01、02 |
| 资金暂时重复计入 | Funding 旧值 5,000，Earn 新值 4,980 | 峰值升至 1.996。恢复到 5,000 后看门狗计算回撤 49.90%，锁存熔断。 | 01、02 |
| 两次快照时点错位 | 第一次总权益 20，第二次总权益 5,000 | 同条历史记录出现权益 5,000、NAV 0.004、回撤 99.60%。 | 02 |
| 四只卫星延迟到账 | Funding 20，Earn 4,980，封顶 1,000，四只候选均未实际开仓 | 四笔各 133.08，随后 QQQ 再申请 992.82，合计 1,525.14。 | 04 |
| 操作锁竞争 | 在上述五次赎回调用中各启动独立探测线程 | 五次均无法即时获得 `_op_lock`。 | 03 |
| 最后一次查询超时 | 等待预算 6 秒，在第 6 秒发起耗时 39.8 秒的钱包查询 | 模拟轮询总耗时 45.8 秒，仍未到账。 | 03、22 |
| 冷启动时 Earn 读取失败 | Funding 为 20，缓存依次为 0、1、1.01、4,980 | 前两者返回 20 的权益，后两者中止快照。 | 05 |
| 灰度封顶及死区 | 真实权益 5,000，封顶 1,000，QQQ 已有 1,000 | 卫星买入 37.50，QQQ 目标 962.50，返回 `HOLD_DEADBAND`，结束名义额 1,037.50。 | 06 |
| 全额赎回越界 | 预期测试 2，实际赎回前 Earn 已变为 1,002，脚本此前决定全赎 | 适配器构造 `redeemAll=true`，预期赎回 1,002，无金额字段限制。 | 07 |
| 暂停且锁存 | 空仓、无候选、Funding 5,000、封顶 1,000 | 盘后仍申购 4,980。 | 09、10 |
| 异常成功响应 | HTTP 正文解析为 `{}` | 返回 `success=True` 和 `purchase_id=None`。 | 11 |
| 到账不足 | 赎回 100，Funding 从 20 增至 115 | 仅增加 95 即返回 `arrived_in_funding=True`。 | 13 |
| 关闭核卫 | 可用 20，两只候选赎回均未到账 | 模拟经纪商收到两笔原量买入请求。模拟器未拒绝透支，实盘可能拒单，不能据此认定真实账户可透支。 | 14 |
| 同日反向操作 | 无封顶，权益 12,000，Funding 20，QQQ 目标 6,000 | 先赎回 6,053.93，买入 6,000，再申购 53.93。 | 24 |
| 金额边界 | 输入 0.29、1.12 和非数值 `NaN` | 分别观察到申购 0.28、赎回 1.13，以及验证函数接受 `NaN`。 | 25、26 |

<a id="findings"></a>

## 二、分级别缺陷清单与复现依据

| 严重级 | 处置原则 |
|---|---|
| P0 | 可导致错误资金操作、错误交易或关键保护失效。阻断相关功能上线。 |
| P1 | 存在显著资金、执行、对账、权限或异常恢复风险。正式放行前应修复并复测。 |
| P2 | 精度、收益归因、测试完整性或运维一致性问题。应纳入回归和后续整改。 |

### 2.1 P0 级缺陷

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| 01 | P0 | [bot/exchange/binance_equity_spot.py 712–768](../bot/exchange/binance_equity_spot.py#L712-L768) `get_account_snapshot()`，[bot/exchange/binance_equity_spot.py 509–540](../bot/exchange/binance_equity_spot.py#L509-L540) `_fetch_simple_earn_flexible_cash()` | Funding、Spot、Earn、未结算款分时读取。若一侧扣款先可见，另一侧还未入账，资金消失。若旧余额与新余额同时可见，资金重复计入。程序没有识别两种不一致。 | 记录申赎前的可信余额和未决操作。核验两侧金额守恒与交易终态前，暂停新增风险，不让可疑快照改变高点、份额、H1 或硬熔断。保留独立止损。 |
| 02 | P0 | [bot/runner.py 1524–1529](../bot/runner.py#L1524-L1529) `_run_post_close_locked()`，[bot/runner.py 1988–1996](../bot/runner.py#L1988-L1996) `_run_market_open_locked()`，[bot/runner.py 2037–2063](../bot/runner.py#L2037-L2063) `_record_equity_snapshot()`，[bot/core/capital_ledger.py 468–506](../bot/core/capital_ledger.py#L468-L506) `sync_capital_and_nav()` | 申购后立即写 NAV。第一次读数可将虚高峰值持久化，第二次独立读数可把另一时点的权益与前一 NAV 拼在同一记录中。正常恢复后依然可触发 49.90% 假回撤。 | 同一轮持久化只使用一份已核验快照。可疑余额隔离、复核后再提交峰值和历史记录。 |
| 03 | P0 | [bot/runner.py 1580–1583](../bot/runner.py#L1580-L1583) `run_market_open()`，[bot/runner.py 443–506](../bot/runner.py#L443-L506) `_ensure_funding_cash_from_earn()`，[bot/runner.py 956–1009](../bot/runner.py#L956-L1009) `run_client_sl_guard()`，[bot/exchange/binance_equity_spot.py 673–698](../bot/exchange/binance_equity_spot.py#L673-L698) `redeem_simple_earn_flexible()` | 赎回前后钱包查询、到账轮询、交易和查单全程占用同一把操作锁。其他线程无法读取盘口及执行止损。盘后申购也在锁内。 | 把非必要网络读取、等待移出全局锁。短锁登记资金预留及版本，下单前重新核验持仓和账户状态。止损应能优先执行，并防并发重复卖出。 |
| 04 | P0 | [bot/runner.py 455–506](../bot/runner.py#L455-L506) `_ensure_funding_cash_from_earn()`，[bot/runner.py 1841–1889](../bot/runner.py#L1841-L1889)、[bot/runner.py 1982–1992](../bot/runner.py#L1982-L1992) `_run_market_open_locked()`，[bot/runner.py 797–812](../bot/runner.py#L797-L812) `_rebalance_core_sweep()` | `success=True` 即返回，到账标志仅供提示。首笔未到账时后续候选仍按旧缺口赎回，QQQ 再次申请，甚至提前卖 QQQ。接近剩余余额会转为全赎。 | 每账户、每产品串行处理未决资金指令。未确认前停止新赎回、反向申购及因该缺口触发的非必要卖仓。按业务 ID 对账，重启后续查。 |
| 05 | P0 | [bot/exchange/binance_equity_spot.py 97–98](../bot/exchange/binance_equity_spot.py#L97-L98) `__init__()`，[bot/exchange/binance_equity_spot.py 521–540](../bot/exchange/binance_equity_spot.py#L521-L540) `_fetch_simple_earn_flexible_cash()`，[bot/exchange/binance_equity_spot.py 596–608](../bot/exchange/binance_equity_spot.py#L596-L608) `get_simple_earn_flexible_balance()`，[bot/exchange/binance_equity_spot.py 626–638](../bot/exchange/binance_equity_spot.py#L626-L638) `subscribe_simple_earn_flexible()`，[bot/exchange/binance_equity_spot.py 679–682](../bot/exchange/binance_equity_spot.py#L679-L682) `redeem_simple_earn_flexible()` | 缓存初始为 0，前值仅在大于 1 时拦截查询异常。交易所申购成功但本地超时，或全赎受理后缓存提前清零，下一次查询失败可能按零记账。空列表或结构异常也能冲掉历史值。 | 区分可信零余额、未知和查询失败。按币种与产品保存最后可信值及未决状态，禁止推算值覆盖已核实值。冷启动读取失败时停止更新风险账本。 |
| 06 | P0 | [bot/runner.py 1722–1731](../bot/runner.py#L1722-L1731)、[bot/runner.py 1796–1815](../bot/runner.py#L1796-L1815)、[bot/runner.py 1841–1874](../bot/runner.py#L1841-L1874) `_run_market_open_locked()`，[bot/runner.py 767–789](../bot/runner.py#L767-L789) `_rebalance_core_sweep()`，[bot/core/portfolio.py 100–138](../bot/core/portfolio.py#L100-L138) `compute_order_plan()` | 卫星算仓先剔除 QQQ。Earn 赎回成功后 Funding 足够便不卖 QQQ，组合越界可被 5% 调仓死区保留。大额越界还依赖后续卖单确实成交。 | 下单前把 QQQ、卫星、待成交买单、价格保护和费用放入组合预算。超限时先确认实际减仓或缩单。硬上限优先于死区。 |
| 07 | P0 | [bot/verify_simple_earn_micro.py 65–90](../bot/verify_simple_earn_micro.py#L65-L90) `run_micro_verification()`，[bot/exchange/binance_equity_spot.py 660–679](../bot/exchange/binance_equity_spot.py#L660-L679) `redeem_simple_earn_flexible()` | 初始 Earn 小于 0.01 时脚本指定全赎。若随后机器人或人工新增大额申购，测试可赎回全部余额。即使传假，适配器在接近余额时也会自行转全赎。 | 增加严格按额模式，禁止显式和自动全赎。微额脚本验证实际发出金额，隔离并发，发现余额异常立即停止。 |
| 08 | P0 | [bot/verify_simple_earn_micro.py 117–130](../bot/verify_simple_earn_micro.py#L117-L130) `main()`，[bot/verify_simple_earn_micro.py 39–72](../bot/verify_simple_earn_micro.py#L39-L72) `run_micro_verification()`，[bot/exchange/binance_equity_spot.py 559–565](../bot/exchange/binance_equity_spot.py#L559-L565) `_resolve_simple_earn_product_id()`，[bot/exchange/binance_equity_spot.py 619–634](../bot/exchange/binance_equity_spot.py#L619-L634) `subscribe_simple_earn_flexible()` | 参数允许分别指定币种与产品，显式 ID 未核对。若产品对应高价值资产且余额充足，按 USDC 核验的数字会以另一资产单位提交。美元上限不再成立。此项为静态触发分析。 | 微额验证限定 USDC，提交前按产品列表核对资产、产品 ID、精度和额度。生产适配器拒绝任何资产与产品错配。 |

### 2.2 P1 级缺陷

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| 09 | P1 | [bot/runner.py 434–441](../bot/runner.py#L434-L441) `_is_simple_earn_auto_sweep_active()`，[bot/runner.py 1514–1529](../bot/runner.py#L1514-L1529) `_run_post_close_locked()`，[bot/runner.py 2065–2069](../bot/runner.py#L2065-L2069) `flatten_all_positions()` | 开关不检查暂停、熔断或紧急全平。盘后无候选即可申购。已复现同时暂停和锁存仍划走 4,980。现有 `/pause` 文案只承诺暂停新开仓，未明确资金管理边界。 | 将资金操作冻结纳入统一入口。默认暂停普通申赎，必要的紧急赎回单独授权，明确停机语义。 |
| 10 | P1 | [bot/runner.py 514–525](../bot/runner.py#L514-L525) `_sweep_idle_cash_to_simple_earn()`，[bot/config/settings.example.yaml 22–25](../bot/config/settings.example.yaml#L22-L25) `capital`，[bot/config/settings.example.yaml 99–109](../bot/config/settings.example.yaml#L99-L109) `simple_earn_auto_sweep` | 申购额只取 Funding 可用余额减缓冲。封顶 1,000、现金 5,000 时仍能操作 4,980。现有封顶作用于定仓，未约束生息资金范围。 | 将可自动管理的资金上限与股票定仓上限明确区分。默认将超出灰度额度的资金排除，扣除已持有及未决的资金占用。 |
| 11 | P1 | [bot/exchange/binance_equity_spot.py 340–356](../bot/exchange/binance_equity_spot.py#L340-L356) `_signed_request()`，[bot/exchange/binance_equity_spot.py 636–646](../bot/exchange/binance_equity_spot.py#L636-L646) `subscribe_simple_earn_flexible()`，[bot/exchange/binance_equity_spot.py 680–709](../bot/exchange/binance_equity_spot.py#L680-L709) `redeem_simple_earn_flexible()` | 空正文变为 `{}`。缺失 `success` 时默认真，非字典默认真，字符串 `"false"` 也判真。可能虚报成功并更改缓存。 | 强制校验字典、严格布尔真和有效业务 ID。结构不明按结果未知处理，不允许修改可信余额。 |
| 12 | P1 | [bot/runner.py 525–561](../bot/runner.py#L525-L561) `_sweep_idle_cash_to_simple_earn()`，[bot/runner.py 460–506](../bot/runner.py#L460-L506) `_ensure_funding_cash_from_earn()` | 交易所成功、本地超时或事后审计落库失败，均进入宽泛异常分支。申购告警仍称钱留在 Funding，诱发重复操作。币安将 HTTP 5xx 定义为结果未知。[官方说明](https://developers.binance.com/en/docs/products/simple-earn/general-info) | 分开处理明确拒绝、已受理、已结算与未知结果。先记录意图，资金提交和审计写入分开处理，未查明前禁止重发。 |
| 13 | P1 | [bot/exchange/binance_equity_spot.py 684–708](../bot/exchange/binance_equity_spot.py#L684-L708) `redeem_simple_earn_flexible()` | Funding 增量达到期望的 95% 即判到账，不区分其他入金、卖股回款或上一笔延迟赎回。返回的 `redeemed` 为预计值。 | 以 `redeemId` 对应历史终态 `PAID` 和实际金额为依据。对账两侧增减，按资产精度使用绝对容差。 |
| 14 | P1 | [bot/runner.py 1841–1889](../bot/runner.py#L1841-L1889) `_run_market_open_locked()` | 卫星买单的支付能力复核和缩单只在核卫启用时执行。关闭核卫又遇赎回超时，仍可能提交现金不足的原量买单，造成拒单、漏买或执行状态不明。 | 提取所有美股现货买入共用的币种余额、限价、费用及未成交占用检查。资金未到时明确跳过或缩量。 |
| 15 | P1 | [bot/exchange/binance_equity_spot.py 559–582](../bot/exchange/binance_equity_spot.py#L559-L582) `_resolve_simple_earn_product_id()`，[bot/exchange/binance_equity_spot.py 589–608](../bot/exchange/binance_equity_spot.py#L589-L608) `get_simple_earn_flexible_balance()`，[bot/exchange/binance_equity_spot.py 660–679](../bot/exchange/binance_equity_spot.py#L660-L679) `redeem_simple_earn_flexible()` | 显式 ID 和长期缓存绕过产品检查。自动查找仅看申购状态，未过滤售罄、最低额、额度和抵押占用。赎回按资产汇总，不能保证与指定产品相符。停购但可赎产品也可能被跳过。 | 分别验证申购与赎回条件。按产品持仓核实可赎量，失效时刷新缓存。对售罄、限额、限频或拒绝设置退避与清晰告警。 |
| 16 | P1 | [bot/exchange/binance_equity_spot.py 719–733](../bot/exchange/binance_equity_spot.py#L719-L733) `get_account_snapshot()`，[bot/exchange/binance_equity_spot.py 542–551](../bot/exchange/binance_equity_spot.py#L542-L551) `_get_funding_asset_free()`，[bot/exchange/binance_equity_spot.py 1133–1147](../bot/exchange/binance_equity_spot.py#L1133-L1147) `_place_equity_order()`，[bot/runner.py 521–525](../bot/runner.py#L521-L525) `_sweep_idle_cash_to_simple_earn()` | 可用余额汇总多个稳定币，申购按单币执行。Funding 有 USDC 80、USDT 20 时，可能申购 80 USDC，使 USDC 保留额为零。股票委托也未显式指定计价币，默认 USDC。[股票交易参数](https://developers.binance.com/en/docs/catalog/advanced-trading-stocks-trading/api/rest-api/trade) | 分开使用美元等值权益与指定币种实际购买力。申购、赎回缺口和下单检查统一使用确实可支付的目标资产。 |
| 17 | P1 | [bot/exchange/binance_equity_spot.py 756–768](../bot/exchange/binance_equity_spot.py#L756-L768) `get_account_snapshot()`，[bot/tests/test_equity_spot_adapter.py 54–86](../bot/tests/test_equity_spot_adapter.py#L54-L86) `test_equity_spot_specs_quote_positions_and_unsettled_snapshot()` | 未结算接口失败只记录警告；成功时直接累加。若钱包包含同一款项会重复计入，若独立列示但接口故障则漏计。现有测试预设两项可加，实际口径尚未证实。 | 用同一笔卖出在交割前后的只读回执核对余额包含关系。有未决交割且估值不完整时，冻结不可信净值更新。 |
| 18 | P1 | [bot/verify_simple_earn_micro.py 71–98](../bot/verify_simple_earn_micro.py#L71-L98) `run_micro_verification()`，[bot/verify_simple_earn_micro.py 124–133](../bot/verify_simple_earn_micro.py#L124-L133) `main()` | 申购后固定休眠 2 秒。持仓显示较慢、查询异常或进程中断均可能留下资金。通用失败消息没有提供明确的残留金额、申购 ID 及下一步核验指引。 | 提交前保存意图，取得业务 ID 后立即记录并输出。异常时标明所处步骤、已知资金位置和待核验项，确认未赎回后才可定额补偿。 |
| 19 | P1 | [bot/verify_simple_earn_micro.py 91–114](../bot/verify_simple_earn_micro.py#L91-L114) `run_micro_verification()`，[bot/exchange/binance_equity_spot.py 875–877](../bot/exchange/binance_equity_spot.py#L875-L877)、[bot/exchange/binance_equity_spot.py 921–923](../bot/exchange/binance_equity_spot.py#L921-L923)、[bot/exchange/binance_equity_spot.py 978–982](../bot/exchange/binance_equity_spot.py#L978-L982) `get_capital_flows()` | 忽略 `last_flow_fetch_had_error`，三路读取全失败仍可得到空列表。只按起点前 5 秒筛选，可能误报无关资金流水或漏掉迟到记录。未验证完整 NAV、Spot、最终 Earn 差额和派息。 | 错误、缺页或迟到结果均标为待验证。保存操作前后外部流水 ID 集合并延迟复查，同时验证两侧钱包、总权益、份额与奖励。 |
| 20 | P1 | [bot/runner.py 2229–2243](../bot/runner.py#L2229-L2243) `_handle_telegram_update_locked()` | 人工确认恢复时先解除暂停和锁存，再读取净值。Earn 查询抛错时可能已恢复却没有重建峰值和试运行锚点。 | 先取得可信 NAV，再原子提交暂停、锁存、峰值和试运行状态。任何一步失败保持原冻结状态。 |
| 21 | P1 | [bot/runner.py 111–117](../bot/runner.py#L111-L117) `load_configs()`，[bot/runner.py 434–441](../bot/runner.py#L434-L441) `_is_simple_earn_auto_sweep_active()`，[bot/runner.py 2793–2798](../bot/runner.py#L2793-L2798) `build_engine()`，[bot/config/settings.example.yaml 2–9](../bot/config/settings.example.yaml#L2-L9)、[bot/config/settings.example.yaml 99–109](../bot/config/settings.example.yaml#L99-L109) | 正式配置缺失时回退示例。示例默认 `paper`，但生息开关预置为真，命令行覆盖为 `live` 后可意外生效。加引号的字符串 `"false"` 也会被判真。 | 示例默认关闭。实盘要求正式配置存在，严格校验布尔类型和交易载体，错误时拒绝启用资金操作。 |
| 22 | P1 | [bot/runner.py 453–455](../bot/runner.py#L453-L455) `_ensure_funding_cash_from_earn()`，[bot/exchange/binance_equity_spot.py 686–698](../bot/exchange/binance_equity_spot.py#L686-L698) `redeem_simple_earn_flexible()` | 等待参数无有限数检查和最大值。正无穷或过大值可能在始终未到账时无限或长时间持锁。基于墙钟的截止时间还受时钟调整影响。 | 校验有限范围，使用单调时钟、剩余时间和每次请求超时预算，等待不占用操作锁。 |
| 23 | P1 | [bot/runner.py 2835–2842](../bot/runner.py#L2835-L2842) `build_engine()`，[bot/exchange/binance_equity_spot.py 457–468](../bot/exchange/binance_equity_spot.py#L457-L468) `check_api_restrictions()`，[bot/verify_simple_earn_micro.py 59–61](../bot/verify_simple_earn_micro.py#L59-L61) `run_micro_verification()` | 明确发现提现已开启会拒绝，但实盘引擎遇普通权限查询异常仍继续启动。异常格式可能被标为已检查，脚本未核实现货交易权限。 | 资金功能启用前要求权限响应完整、提现关闭并具备必要交易权限。无法核验时禁止资金写操作，保留监控和风险处置。 |

### 2.3 P2 级缺陷

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| 24 | P2 | [bot/runner.py 456–464](../bot/runner.py#L456-L464) `_ensure_funding_cash_from_earn()`，[bot/runner.py 797–807](../bot/runner.py#L797-L807) `_rebalance_core_sweep()`，[bot/runner.py 517–525](../bot/runner.py#L517-L525) `_sweep_idle_cash_to_simple_earn()` | 缺口放大 1% 再加 1，QQQ 另留余量。买入后若余额仍达到 20 缓冲加 50 最小申购额，会立即反向申购。12,000 本金案例已复现。 | 合并本轮需求、费用和缓冲，设置反向操作冷却期或净额阈值。 |
| 25 | P2 | [bot/exchange/binance_equity_spot.py 619–623](../bot/exchange/binance_equity_spot.py#L619-L623) `subscribe_simple_earn_flexible()`，[bot/exchange/binance_equity_spot.py 667–671](../bot/exchange/binance_equity_spot.py#L667-L671) `redeem_simple_earn_flexible()` | 浮点数乘 100 再取整。实测 0.29 向下变 0.28，1.12 向上变 1.13，可能造成资金差额或改变全赎分支。 | 使用 `Decimal(str(amount))` 和明确的十进制精度及取整方向。 |
| 26 | P2 | [bot/verify_simple_earn_micro.py 24–30](../bot/verify_simple_earn_micro.py#L24-L30) `validate_micro_amount()` | `NaN` 通过区间比较。后续金额转换通常失败，仍说明验证函数未严格执行输入约束。 | 先校验 `math.isfinite()`，金额及等待时间均须有限。 |
| 27 | P2 | [bot/exchange/binance_equity_spot.py 515–531](../bot/exchange/binance_equity_spot.py#L515-L531) `_fetch_simple_earn_flexible_cash()`，[bot/exchange/binance_equity_spot.py 590–605](../bot/exchange/binance_equity_spot.py#L590-L605) `get_simple_earn_flexible_balance()`，[bot/exchange/binance_equity_spot.py 1041–1081](../bot/exchange/binance_equity_spot.py#L1041-L1081) `get_passive_yield_records()` | 最多取五页、每页 100 行，未以 `total` 验证完整性。超过 500 行或响应缺页时可能漏掉余额或利息。 | 依据总数翻页，达到保护上限仍不完整时标记降级，拒绝不完整余额。 |
| 28 | P2 | [bot/exchange/binance_equity_spot.py 1063–1069](../bot/exchange/binance_equity_spot.py#L1063-L1069) `get_passive_yield_records()`，[bot/core/capital_ledger.py 765–775](../bot/core/capital_ledger.py#L765-L775) `apply_manual_passive_yield()`，[bot/runner.py 2345–2349](../bot/runner.py#L2345-L2349)、[bot/runner.py 2512–2518](../bot/runner.py#L2512-L2518) `_handle_telegram_update_locked()` | 生息查询故障时提示可手工补登。官方记录之后恢复，两条记录的 ID 不同，可能双记利息、低估纯交易盈亏。 | 手工记录标为待匹配，按资产、金额、时间和项目核销官方记录，歧义项人工确认。 |
| 29 | P2 | [bot/core/capital_ledger.py 89–91](../bot/core/capital_ledger.py#L89-L91)、[bot/core/capital_ledger.py 109–130](../bot/core/capital_ledger.py#L109-L130)、[bot/core/capital_ledger.py 491–500](../bot/core/capital_ledger.py#L491-L500) `sync_capital_and_nav()` | 派息故障不会停止主流水同步时间推进。连续失败超过 48 小时后恢复，早期奖励可能退出回看范围。 | 生息单独维护上次完整成功时间，并使用重叠窗口和唯一 ID 去重。 |
| 30 | P2 | [bot/config/universe_34.yaml 17–35](../bot/config/universe_34.yaml#L17-L35)、[bot/config/universe_34.yaml 45–55](../bot/config/universe_34.yaml#L45-L55) `symbols`，[bot/core/portfolio.py 254–333](../bot/core/portfolio.py#L254-L333) `DEFAULT_US_SECTOR_MAP`，[bot/core/portfolio.py 336–351](../bot/core/portfolio.py#L336-L351) `resolve_symbol_sector()` | SHOP、ACN 标为科技却位于非科技注释区。实盘兜底表缺 ACN、REGN。当前显式行业有效，未来调出后若仍持仓可能变为未知行业，同行业风险缩放失真。 | 修正注释、补齐兜底表，并共用行业映射及池外持仓回归测试。 |
| 31 | P2 | [bot/tests/test_universe_screener.py 116–128](../bot/tests/test_universe_screener.py#L116-L128) `test_readonly_open_position_lock_and_real_offline_run()`，[bot/tools/universe_screener.py 1510–1529](../bot/tools/universe_screener.py#L1510-L1529) `_load_offline_us_bars()`，[bot/tools/universe_screener.py 371–375](../bot/tools/universe_screener.py#L371-L375) `evaluate_us_symbol()` | 离线断言由 28 降至 20。当前静态库可用标的 25 只，新增五只均缺失，数量下限仍容许再少五只。缺少元数据时还会直接返回。 | 固定预期覆盖集合及缺失白名单，给新股补样本，缺数据时显式报告跳过。 |
| 32 | P2 | [bot/runner.py 2279–2282](../bot/runner.py#L2279-L2282) `_handle_telegram_update_locked()`，[bot/exchange/binance_equity_spot.py 122–124](../bot/exchange/binance_equity_spot.py#L122-L124) `supports_native_stop_loss` | 暂停回执宣称已有仓位受币安原生止损保护，普通美股现货实际依赖客户端。持锁或进程异常时容易误导操作人。 | 按交易载体显示真实保护方式、最近守护心跳与是否过期。 |

### 2.4 资金在途与 35% 熔断推演

假设账户已建账，份额 5,000，历史峰值 NAV 为 1，无持仓、无外部资金流，外部流水同步正常且未使用休市替代估值。拟将 Funding 中的 4,980 USDC 申购活期。下表的甲、乙是两种独立假设。

| 读取时序 | Funding | 活期余额 | 读取总权益 | 单位净值 | 风控结果 |
|---|---:|---:|---:|---:|---|
| 操作前 | 5,000 | 0 | 5,000 | 1.0000 | 正常 |
| 甲，已扣款、持仓尚不可见 | 20 | 0 | 20 | 0.0040 | 回撤 99.60%。若看门狗或开盘风控此时采用该数值，可能锁存。 |
| 乙，钱包旧值、持仓新值 | 5,000 | 4,980 | 9,980 | 1.9960 | 错误峰值可被持久化。 |
| 乙，两侧恢复一致 | 20 | 4,980 | 5,000 | 1.0000 | 相对错误峰值回撤约 49.90%。 |
| 乙，下一次巡检 | 20 | 4,980 | 5,000 | 1.0000 | 超过 35% 阈值，写入暂停及熔断锁存。 |

**触发边界。** `_record_equity_snapshot()` 会同步并保存净值，不直接写入硬熔断锁存。短暂低值在巡检前恢复时可以只污染历史记录。虚高峰值一旦写入，即使后续余额全部正确，也可能引发锁存。普通 `/status` 也会同步净值并计算档位，不能当作完全无副作用的展示入口。

| 处理步骤 | 证据 | 风控影响 |
|---|---|---|
| 账户取值与份额化 | [bot/core/capital_ledger.py 132–135](../bot/core/capital_ledger.py#L132-L135)、[bot/core/capital_ledger.py 311–335](../bot/core/capital_ledger.py#L311-L335) `sync_capital_and_nav()` | 外部真实流水若恰逢错误估值，按错误的划转前 NAV 折算份额，可使偏差长期化。 |
| 初次建账 | [bot/storage/state_db.py 512–546](../bot/storage/state_db.py#L512-L546) `ensure_nav_initialized()` | 新账户缺少既有基线时会使用当前权益建立份额和本金。首次读取也必须可信。 |
| 空仓残差 | [bot/core/capital_ledger.py 407–462](../bot/core/capital_ledger.py#L407-L462) `sync_capital_and_nav()` | 满足条件时提醒未知资金变动，不负责阻断随后写入。不能因该提示直接补记内部申赎为外部出入金。 |
| 高点与回撤 | [bot/core/capital_ledger.py 463–506](../bot/core/capital_ledger.py#L463-L506) `sync_capital_and_nav()`，[bot/core/portfolio.py 199–208](../bot/core/portfolio.py#L199-L208) `check_drawdown_breaker()` | 外部流水降级或替代估值时抑制普通熔断和高点更新。Earn 暂时返回空持仓未被纳入这两类保护。 |
| H1 降档 | [bot/runner.py 214–235](../bot/runner.py#L214-L235) `_resolve_risk_throttle()`，[bot/core/portfolio.py 229–251](../bot/core/portfolio.py#L229-L251) `compute_dd_throttle_multipliers()`，[bot/config/settings.example.yaml 32–42](../bot/config/settings.example.yaml#L32-L42) | 示例阈值 15% 和 22%，卫星风险乘数为 0.65 和 0.35，QQQ 上限系数为 0.75 和 0.50。 |
| 锁存及恢复 | [bot/runner.py 1339–1356](../bot/runner.py#L1339-L1356) `run_watchdog()`，[bot/runner.py 1638–1664](../bot/runner.py#L1638-L1664) `_run_market_open_locked()`，[bot/runner.py 2283–2312](../bot/runner.py#L2283-L2312) `_handle_telegram_update_locked()` | 自动暂停并持久化锁存。正常流程需要人工二次确认解除。试运行期间另有相对锚点下跌 15% 的再锁存逻辑，见 [bot/runner.py 264–296](../bot/runner.py#L264-L296)。 |
| 错误锁存后的实际处置 | [bot/runner.py 825–883](../bot/runner.py#L825-L883) `_apply_breaker_core_action()`、`_ensure_breaker_core_liquidated()`，[bot/runner.py 237–254](../bot/runner.py#L237-L254) `_tighten_satellites_on_breaker()` | 按示例配置，已有 QQQ 目标保留比例为 0，可能触发实际卖单。卫星止损可收紧至最新价的 97% 或既有更高止损。 |

### 2.5 操作锁、并发与等待上限

本版本没有 `check_equity_spot_stop_losses()`，实际入口是 `run_client_sl_guard()`。同进程的同一引擎使用 `threading.RLock()`，见 [bot/runner.py 185–188](../bot/runner.py#L185-L188)。该锁能串行化本地入口，无法让交易所多个余额接口形成原子快照，也不能约束其他进程。

| 入口与源码 | 锁边界 | 资金与止损行为 |
|---|---|---|
| [bot/runner.py 1580–1592](../bot/runner.py#L1580-L1592) `run_market_open()` | 全程持锁 | 先重入看门狗，再进行卫星、核卫和末尾申购。 |
| [bot/runner.py 1376–1385](../bot/runner.py#L1376-L1385) `run_post_close()`，[bot/runner.py 1524–1529](../bot/runner.py#L1524-L1529) `_run_post_close_locked()` | 历史行情提取在锁外，后半段重新持锁 | 无候选时只申购并记录快照，不在此入口执行六秒赎回轮询。申购及快照仍占用操作锁。 |
| [bot/runner.py 1149–1158](../bot/runner.py#L1149-L1158)、[bot/runner.py 1319–1341](../bot/runner.py#L1319-L1341) `run_watchdog()` | 生息预取通常在内层锁外，主体持锁 | 开盘任务调用时外层已持锁。定时巡检会读账户并执行熔断。 |
| [bot/runner.py 956–1009](../bot/runner.py#L956-L1009) `run_client_sl_guard()` | 先拿同一把锁 | 常规判断读取持仓和盘口，无独立 NAV 计算。等待时连止损检查和心跳也无法推进。 |
| [bot/runner.py 2181–2186](../bot/runner.py#L2181-L2186)、[bot/runner.py 2313–2318](../bot/runner.py#L2313-L2318) `handle_telegram_update()`、`_handle_telegram_update_locked()` | 持锁 | `/status` 两次取值，`/pause`、`/flatten` 同样可能延迟执行。 |
| [bot/runner.py 346–355](../bot/runner.py#L346-L355) `run_daily_rebalance_check()`，[bot/runner.py 2906–2910](../bot/runner.py#L2906-L2910) `main()` | 方法本身无操作锁 | 读取账户进行偏离度检查，不直接锁存。美股常驻调度列表未发现该方法作为定时净值线程注册。 |
| [bot/runner.py 2947–2958](../bot/runner.py#L2947-L2958) `main()` | 15 分钟看门狗，默认 15 秒客户端守护 | 守护任务 `max_instances=1`。一个实例阻塞时不能靠额外实例维持每 15 秒完成检查。 |
| [bot/web/dashboard.py 27–44](../bot/web/dashboard.py#L27-L44) `_read_db_overview()` | 只读数据库 | 查看已保存快照，不直接查询交易所。 |
| [bot/verify_simple_earn_micro.py 33–72](../bot/verify_simple_earn_micro.py#L33-L72) `run_micro_verification()` | 单独进程、独立适配器 | 不共享主进程锁，可与机器人发生账户级竞争。 |

| 耗时因素 | 依据与估算 |
|---|---|
| 单笔等待 | [bot/exchange/binance_equity_spot.py 673–698](../bot/exchange/binance_equity_spot.py#L673-L698) `redeem_simple_earn_flexible()` 在提交成功后设置截止时间，每轮先查钱包，再检查时间，最后休眠约 0.05 至 1 秒。没有一次直接休眠 6 秒的调用。 |
| 2 至 4 只卫星 | 若各笔已受理、余额仍允许赎回且均用完整等待预算，名义轮询合计约 12 至 24 秒。若再发生一次 QQQ 赎回，则约 18 至 30 秒。 |
| 每次查询成本 | [bot/exchange/binance_equity_spot.py 542–551](../bot/exchange/binance_equity_spot.py#L542-L551) `_get_funding_asset_free()` 经 [bot/exchange/binance_equity_spot.py 427–455](../bot/exchange/binance_equity_spot.py#L427-L455) `_fetch_wallet_rows()` 顺序查询 Funding、Spot。即使只关心 Funding，也会等 Spot。示例网络超时为 20 秒，见 [bot/config/settings.example.yaml 135–138](../bot/config/settings.example.yaml#L135-L138)。 |
| 超过截止时间 | 最后一次轮询开始前不判断剩余预算。两次钱包请求各耗时约 20 秒时，一次轮询过程可以接近 46 秒。模拟 45.8 秒，五次相同延迟约 229 秒，均未计其余操作。 |
| 额外持锁时间 | [bot/exchange/binance_equity_spot.py 330–364](../bot/exchange/binance_equity_spot.py#L330-L364) `_signed_request()` 默认 GET 最多三次网络尝试并预留校时机会。[bot/exchange/binance_equity_spot.py 1360–1395](../bot/exchange/binance_equity_spot.py#L1360-L1395) `open_position_with_protection()` 有两档买入及查单等待。多次快照还会取股票报价。 |
| 候选次数 | [bot/runner.py 1500–1512](../bot/runner.py#L1500-L1512) `_run_post_close_locked()` 与 [bot/core/portfolio.py 67–77](../bot/core/portfolio.py#L67-L77) `rank_and_filter_candidates()` 保留实盘替补队列。跳过或失败不增加已开槽位，因此四个卫星槽不等于最多四次赎回。 |
| 最坏结论 | 未发现同线程递归获取这把可重入锁导致的必然死锁。当前没有可证明的全流程墙钟硬上限。6 秒只是单笔轮询预算，不能作为 15 秒止损时效保证。 |

### 2.6 缓存、封顶及资金调度

**余额缓存的真实作用。** `_last_simple_earn_cash` 不直接进入权益求和。它决定查询异常时是中止快照还是以零继续，因而缓存漂移能改变风险保护行为。对应第 05 项。

| 场景 | 当前行为 | 影响 |
|---|---|---|
| 冷启动或上次余额不超过 1 | 查询抛异常时返回 0 | 可能漏记大额真实持仓。 |
| 上次可信余额大于 1 | 直接查询异常会中止快照 | 该保护有效，但依赖缓存尚可信。 |
| 远端申购成功、本地超时 | 余额缓存未增加 | 后续异常可能被放过。 |
| 申购成功，下一次返回空列表 | 直接写入 0 | 即使原有缓存很大也会失去保护。 |
| 赎回受理、未到账或金额不符 | 先扣期望值，全赎直接清零 | 可能低估实际持仓。若远端已完成、本地超时，反向也可能留下过高缓存造成误中止。 |
| 同时持有其他稳定币活期 | 全量余额与单币 USDC 查询更新同一缓存 | 后者可能覆盖其他资产的保护依据。 |

| 灰度情景 | 计算与观察 | 处置建议 |
|---|---|---|
| 无持仓，真实权益 5,000，封顶 1,000 | 申购取 5,000 − 20 = 4,980。股票定仓上限不约束此笔资金管理。 | 明确生息资金授权，保留不参与灰度的余额。 |
| 无仓牛市，Funding 20，Earn 4,980 | `eff_eq` 取 1,000，目标 QQQ 按 1,000 计算，模拟买入约 999。 | 保留目标预算计算，并用实际委托上限复核。 |
| 满仓 QQQ 1,000，拟买卫星 150 | 先赎回、再买卫星可使总持仓达到 1,150，随后才尝试卖出 QQQ 150。 | 确认组合预算后再增加敞口，不能依赖后续减仓成功。 |
| 满仓 QQQ 1,000，拟买卫星 37.50 | 报价 100、初始止损 60、ATR 10、风险 15，得 0.375 股。QQQ 目标 962.50，差额 37.50 小于 50 死区，最终 1,037.50。 | 强制总上限优先，死区只适用于预算内再平衡。 |
| 灰度本金 1,000 亏损 350，其余 4,000 不变 | 在无其他流水、初始高点对应 5,000 的假设下，全账户回撤 7%。[bot/core/capital_ledger.py 468–489](../bot/core/capital_ledger.py#L468-L489) `sync_capital_and_nav()` 先按真实权益计算回撤，再计算有效本金。 | 若要求灰度本金独立承受 35% 风控，应单独核算其风险或隔离账户。 |
| 同日赎回又申购 | 赎回公式为 `(need_cash - available_balance) × 1.01 + 1`。QQQ 还加买入余量。超过 20 加 50 的条件才会反向申购，较小缺口未必触发。 | 对当轮资金净需求统一计算，避免重复动用赎回额度。 |

### 2.7 测试覆盖盲区

以下模拟器及测试函数均来自 [bot/tests/test_simple_earn_auto_sweep.py 1–407](../bot/tests/test_simple_earn_auto_sweep.py#L1-L407)。该文件共五个测试函数，其中三个引擎集成测试要创建临时 SQLite 数据库，见 `_make_engine()` 第 208–210 行。本次只运行其中不创建数据库的两个测试，并从其他文件选择三个只读测试。

| 缺失路径 | 函数及行号 | 当前模拟为何会漏检 | 应补充的验收 |
|---|---|---|---|
| 赎回延迟、四只替补 | `FakeEquityEarnBroker.redeem_simple_earn_flexible()` 135–157 | 立即增加 Funding，固定到账为真。 | 延迟 30 秒、前后回执乱序、四候选和 QQQ，共用未决额度。 |
| HTTP 半成功 | `subscribe_simple_earn_flexible()` 121–133，`redeem_simple_earn_flexible()` 143–149 | 异常均发生在余额变动前。 | 远端先扣款再超时，重启后仅对账，不重复提交。 |
| 锁竞争与超时预算 | `_make_engine()` 234–241 | 等待时间固定为 0。 | 独立守护线程和慢钱包查询同时执行，验证最大止损检查间隔。 |
| 非原子净值 | `get_account_snapshot()` 90–98 | 直接相加同一内存状态。 | 缺失、重复、合法空列表、异常结构、冷启动及峰值保护。 |
| 真实持仓价值 | `get_account_snapshot()` 90–98，`open_position_with_protection()` 169–177 | 买卫星扣除资金却未加入卫星市值，可能改变 QQQ 目标并掩盖分账错误。 | 模拟所有股票估值、费用、未成交冻结与权益守恒。 |
| 资金封顶、H1 | `_make_engine()` 213–223 | 固定封顶 0，关闭 H1 和动态定仓。 | 封顶 1,000、实际 5,000，覆盖死区内外及不同回撤档位。 |
| 股票结算 | `close_position_protective()` 190–195 | 卖出立即增加全部可用余额。 | 测试可交易、可申购、可转出和已结算的不同状态，避免重复估值。 |
| 盘后暂停和全平 | 三项开盘测试 325–397 | 未调用 `run_post_close()`。 | 无候选、有候选、暂停、熔断、全平后和恢复失败。 |
| 关闭与赎回失败 | `_make_engine()` 201–241，`test_idle_cash_sweeps_after_open_and_safety_guards()` 369–397 | 虽有失败开关，实际只测试申购异常、正常申购及 paper。 | 缺键、布尔假、字符串假、半自动、演练、关闭核卫、赎回拒绝及限额。 |
| 签名及返回结构 | `test_adapter_subscribe_redeem_and_product_id_cache()` 261–322 | 替换整个 `_signed_request`，只提供正常回执。 | 传输层捕获签名，模拟缺 ID、空正文、字符串假、5xx 和校时重发。 |
| 微额流程 | `test_micro_verification_amount_guard()` 400–407 | 只检查四个有限金额。 | 产品错配、全赎越界、并发申购、NaN、中断、迟到流水及真实余额回归。 |

### 2.8 实际运行的只读测试

| 测试及证据 | 结论 |
|---|---|
| [bot/tests/test_simple_earn_auto_sweep.py 261–322](../bot/tests/test_simple_earn_auto_sweep.py#L261-L322) `test_adapter_subscribe_redeem_and_product_id_cache` | 通过 |
| [bot/tests/test_simple_earn_auto_sweep.py 400–407](../bot/tests/test_simple_earn_auto_sweep.py#L400-L407) `test_micro_verification_amount_guard` | 通过 |
| [bot/tests/test_audit_round4_cleanroom_and_h1.py 111–152](../bot/tests/test_audit_round4_cleanroom_and_h1.py#L111-L152) `test_p0_2_and_p2_1_simple_earn_included_and_sapi_85d_chunked` | 通过，覆盖已有大额缓存后查询抛错。 |
| [bot/tests/test_slippage_and_yield_attribution.py 368–400](../bot/tests/test_slippage_and_yield_attribution.py#L368-L400) `test_simple_earn_rewards_28d_chunking_explicit_endtime_and_ttl_cache` | 通过 |
| [bot/tests/test_equity_spot_adapter.py 34–87](../bot/tests/test_equity_spot_adapter.py#L34-L87) `test_equity_spot_specs_quote_positions_and_unsettled_snapshot` | 通过，只证明给定模拟钱包口径下的计算。 |

只读测试结果为 **5 项通过**。未运行会写临时库的完整套件。提交说明中的 `150/150` 未经本次独立复跑。额外内存模拟属于审计证据，未写入仓库测试集。

<a id="verified"></a>

## 三、已核验安全项清单

### 3.1 代码机制与保护边界

| 机制 | 证据 | 已核验有效的范围 |
|---|---|---|
| 适配器兼容性 | [bot/exchange/base.py 137–159](../bot/exchange/base.py#L137-L159) `get_simple_earn_flexible_balance()`、`subscribe_simple_earn_flexible()`、`redeem_simple_earn_flexible()` | 新增方法提供默认实现，余额为 0，申赎默认返回不支持，未强制既有适配器实现。 |
| 配置兼容性 | [.gitignore 15](../.gitignore#L15)，[bot/runner.py 111–117](../bot/runner.py#L111-L117) `load_configs()`，[bot/runner.py 164–166](../bot/runner.py#L164-L166) `__init__()`，[bot/runner.py 434–441](../bot/runner.py#L434-L441) `_is_simple_earn_auto_sweep_active()` | 正式配置受 Git 忽略且不会与示例自动合并。文件存在、键缺失时默认关。文件本身缺失是不同情形，见第 21 项。 |
| 模式及载体 | [bot/exchange/base.py 14–17](../bot/exchange/base.py#L14-L17)、[bot/exchange/binance_equity_spot.py 122–124](../bot/exchange/binance_equity_spot.py#L122-L124) `supports_native_stop_loss`，[bot/runner.py 434–441](../bot/runner.py#L434-L441) | 当前适配器组合下，paper、半自动、传入演练标记及原生止损载体均不触发自动生息写入。入口以能力标记间接识别载体。 |
| 支付余额隔离 | [bot/exchange/binance_equity_spot.py 719–754](../bot/exchange/binance_equity_spot.py#L719-L754) `get_account_snapshot()` | Spot 和 Earn 只计总权益，不直接增加 Funding 可用余额。多币种混用见第 16 项。 |
| 钱包异常保护 | [bot/exchange/binance_equity_spot.py 427–455](../bot/exchange/binance_equity_spot.py#L427-L455) `_fetch_wallet_rows()` | Funding 或 Spot 任一明确抛异常会中止该轮钱包读取。HTTP 成功但结构错误仍须另行防护。 |
| 外部本金流水 | [bot/exchange/binance_equity_spot.py 823–982](../bot/exchange/binance_equity_spot.py#L823-L982) `get_capital_flows()` | 来源限定为主子账户划转、充值及提现，未将申购和赎回本金直接写成外部流水。真实账户是否产生附带记录仍须复查。 |
| 派息与本金分离 | [bot/exchange/binance_equity_spot.py 1041–1079](../bot/exchange/binance_equity_spot.py#L1041-L1079) `get_passive_yield_records()`，[bot/core/capital_ledger.py 377–405](../bot/core/capital_ledger.py#L377-L405) `sync_capital_and_nav()` | 读取奖励而非申赎本金，按独立生息账入库。生息接口失败单独降级，不将生息再增加到净资产。 |
| 自动派息去重 | [bot/exchange/binance_equity_spot.py 1063–1069](../bot/exchange/binance_equity_spot.py#L1063-L1069)，[bot/storage/state_db.py 263–272](../bot/storage/state_db.py#L263-L272) `_init_schema()`，[bot/storage/state_db.py 897–917](../bot/storage/state_db.py#L897-L917) `record_passive_yield()` | 资产、项目、时间、类型、金额组成外部 ID，相同自动记录通过唯一键及忽略重复插入去重。不同来源的人工补登另见第 28 项。 |
| 月报三拆 | [bot/storage/state_db.py 1589–1616](../bot/storage/state_db.py#L1589-L1616) `get_monthly_attribution()` | 有快照时，含息策略盈亏取权益变动减净外部本金，纯交易盈亏再减派息。账本结果仍依赖输入快照和派息数据完整。 |
| 暂停后的开盘 | [bot/runner.py 1630–1664](../bot/runner.py#L1630-L1664) `_run_market_open_locked()` | 正常暂停或触发熔断时在卫星赎回及末尾申购前返回，允许降风险卖出。盘后不受该早退保护。 |
| 锁重入及锁外取行情 | [bot/runner.py 185–186](../bot/runner.py#L185-L186)、[bot/runner.py 1376–1385](../bot/runner.py#L1376-L1385)、[bot/runner.py 1580–1592](../bot/runner.py#L1580-L1592) | 同线程重入看门狗不会因这把锁自行死锁。盘后历史行情提取已放在操作锁外。 |
| 单次 POST 重试 | [bot/exchange/binance_equity_spot.py 335–364](../bot/exchange/binance_equity_spot.py#L335-L364) `_signed_request()` | 普通网络超时模拟只出现一次资金 POST。明确的 `-1021` 时间戳错误另有校时重试。业务上跨候选重复提交不受此保护。 |

### 3.2 币安接口与签名核对

依据币安官方 [活期及定期接口规范](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)、[通用请求和签名规则](https://developers.binance.com/en/docs/products/simple-earn/general-info) 及 [接口变更记录](https://developers.binance.com/en/docs/products/simple-earn/change-log)。表内省略的接口前缀为 `/sapi/v1/simple-earn/flexible/`。

| 核验项 | 当前实现及位置 | 结论 |
|---|---|---|
| 申购 | [bot/exchange/binance_equity_spot.py 626–646](../bot/exchange/binance_equity_spot.py#L626-L646) `subscribe_simple_earn_flexible()`，`POST subscribe` | `productId`、`amount`、`sourceAccount=FUND`、`autoSubscribe=false` 与公开参数相符。 |
| 赎回 | [bot/exchange/binance_equity_spot.py 667–709](../bot/exchange/binance_equity_spot.py#L667-L709) `redeem_simple_earn_flexible()`，`POST redeem` | `destAccount=FUND` 有效。部分赎回传 `amount` 并利用 `redeemAll` 默认假值；全赎传 `redeemAll=true`，不传金额。 |
| 布尔值与编码 | [bot/exchange/binance_equity_spot.py 312–354](../bot/exchange/binance_equity_spot.py#L312-L354) `_signed_request()` | 查询串中的小写 `false`、`true` 与布尔值表示相符。POST 可以使用查询串。 |
| 请求鉴权 | [bot/exchange/binance_equity_spot.py 116–120](../bot/exchange/binance_equity_spot.py#L116-L120) `__init__()`，[bot/exchange/binance_equity_spot.py 322–328](../bot/exchange/binance_equity_spot.py#L322-L328) `_signed_request()` | 请求头使用 `X-MBX-APIKEY`。查询串先编码，再计算 HMAC-SHA256 十六进制签名。毫秒时间戳加本地偏移，默认 `recvWindow=5000`。三种申赎请求的离线签名重算均一致。 |
| 金额精度 | [bot/exchange/binance_equity_spot.py 620–622](../bot/exchange/binance_equity_spot.py#L620-L622)、[bot/exchange/binance_equity_spot.py 667–678](../bot/exchange/binance_equity_spot.py#L667-L678) | 两位小数是本地策略。官方金额字段未保证所有产品固定两位，且存在第 25 项浮点误差。 |
| 持仓 | [bot/exchange/binance_equity_spot.py 515–532](../bot/exchange/binance_equity_spot.py#L515-L532)、[bot/exchange/binance_equity_spot.py 590–607](../bot/exchange/binance_equity_spot.py#L590-L607) `GET position` | `totalAmount` 对应总持仓。实际可赎量还要结合 `productId`、`canRedeem`、`collateralAmount`。 |
| 产品与额度 | [bot/exchange/binance_equity_spot.py 553–582](../bot/exchange/binance_equity_spot.py#L553-L582) `_resolve_simple_earn_product_id()` | `GET list` 可核实产品、最低申购额、售罄和申赎许可。`GET personalLeftQuota` 返回 `leftPersonalQuota`，不可将其直接当成当日快速赎回额度。 |
| 派息 | [bot/exchange/binance_equity_spot.py 1041–1066](../bot/exchange/binance_equity_spot.py#L1041-L1066) `GET history/rewardsRecord` | `type=ALL` 有效。28 天窗口小于官方 30 天限制，接口返回 `asset`、`projectId`、`type`、`rewards`、`time`。 |
| 权限和终态 | [bot/exchange/binance_equity_spot.py 457–468](../bot/exchange/binance_equity_spot.py#L457-L468)、[bot/exchange/binance_equity_spot.py 636–646](../bot/exchange/binance_equity_spot.py#L636-L646)、[bot/exchange/binance_equity_spot.py 680–709](../bot/exchange/binance_equity_spot.py#L680-L709) | 官方两项资金接口要求现货及杠杆交易权限。`success` 和业务 ID 要求严格校验，仍需确认最终状态。 |

### 3.3 售罄、限额、派息和交割

| 事项 | 核验结论与处理边界 |
|---|---|
| 售罄或产品暂停 | 显式产品 ID 会跳过列表。明确业务拒绝通常被上层捕获，不能保证自动告警完整或当轮不再提交。应区分不可申购、不可赎回、超过额度和频率限制。[官方错误码](https://developers.binance.com/en/docs/products/simple-earn/error-code) |
| 赎回延迟 | 官方确认存在每日赎回限制，极端行情、网络或大量并发均可能导致延迟。未查到超额活期赎回一定自动切换为 T+1 的承诺。[活期产品说明第 3 节](https://www.binance.com/en/support/faq/detail/3bd1a6eba20a445da1e94bf6cfa52e80/) |
| 实时基础奖励 | 每分钟累计至活期持仓，关闭平台自动申购不阻止实时奖励累积。[活期产品说明第 6 节](https://www.binance.com/en/support/faq/detail/3bd1a6eba20a445da1e94bf6cfa52e80/) |
| 阶梯奖励与 Spot | 符合资格账户的阶梯奖励进入 Spot。官方说明子账户享有实时奖励，但不享有阶梯奖励。普通子账户一般不会因这一项长期触发 Spot 告警。其他来源的 Spot 闲钱超过 5 仍会反复告警，见 [bot/exchange/binance_equity_spot.py 740–744](../bot/exchange/binance_equity_spot.py#L740-L744)。[活期产品说明第 6、12 节](https://www.binance.com/en/support/faq/detail/3bd1a6eba20a445da1e94bf6cfa52e80/) |
| 美股 T+1 | 官方说明股票交割前卖出资金可用于现货、股票交易和赚币申购。该规则不能证明 Funding 的 `free` 与未结算余额互斥。此处保留为实盘回执核验项，不能认定已发生双计。[股票交易结算规则](https://www.binance.com/en/support/faq/detail/a7469c7703524024b5bc2d492b03639d) |
| 钱包迁移 | 官方已公布资金账户迁移及更名安排，USDC 在保留的股票结算资产内。迁移后应重新核对 `FUND` 路由，不推断未来兼容性。[账户迁移说明](https://www.binance.com/en/support/faq/detail/d33306bf39ba4afca2b96833f74dc423) |

### 3.4 `3fe3b8c` 换股和 Telegram 改动

| 换出 | 换入 | 当前行业 | 配置与筛选器依据 |
|---|---|---|---|
| QCOM | PANW | 软件与网络安全 | [bot/config/universe_34.yaml 31](../bot/config/universe_34.yaml#L31)，[bot/tools/universe_screener.py 76](../bot/tools/universe_screener.py#L76) |
| JPM | SHOP | 消费与零售 | [bot/config/universe_34.yaml 50](../bot/config/universe_34.yaml#L50)，[bot/tools/universe_screener.py 91](../bot/tools/universe_screener.py#L91) |
| GS | ACN | 大型科技与云计算 | [bot/config/universe_34.yaml 51](../bot/config/universe_34.yaml#L51)，[bot/tools/universe_screener.py 73](../bot/tools/universe_screener.py#L73) |
| XOM | REGN | 医药与医疗 | [bot/config/universe_34.yaml 53](../bot/config/universe_34.yaml#L53)，[bot/tools/universe_screener.py 106](../bot/tools/universe_screener.py#L106) |
| NFLX | SPOT | 通信与媒体 | [bot/config/universe_34.yaml 55](../bot/config/universe_34.yaml#L55)，[bot/tools/universe_screener.py 97](../bot/tools/universe_screener.py#L97) |

| 核验项目 | 证据与结果 |
|---|---|
| 数量与行业 | [bot/config/universe_34.yaml 16–55](../bot/config/universe_34.yaml#L16-L55)，[bot/tools/universe_screener.py 238–243](../bot/tools/universe_screener.py#L238-L243) `infer_sector()`。34 个内部代码、34 个不同 Yahoo 代码。28 只正股、6 只 ETF；科技 20、非科技 8，半导体与 AI 算力 8/28，约 28.57%。全池显式行业与筛选器推断差异为 0。 |
| 存量调出持仓 | [bot/exchange/binance_equity_spot.py 147–157](../bot/exchange/binance_equity_spot.py#L147-L157) `register_tracked_positions()`，[bot/runner.py 309–337](../bot/runner.py#L309-L337) `_build_fetch_universe_with_open_positions()`，[bot/core/strategy_us_v3b.py 351–398](../bot/core/strategy_us_v3b.py#L351-L398) `evaluate_post_close()`。池外在仓标的继续纳入估值、补取行情及移损退出评估。 |
| 离线历史 | [bot/tools/universe_screener.py 1510–1529](../bot/tools/universe_screener.py#L1510-L1529) `_load_offline_us_bars()`。当前静态库覆盖 25/34。缺失或不足 210 根日线的九只为 CRWD、PDD、PANW、CCL、SHOP、ACN、RKT、REGN、SPOT。 |
| 实盘可交易性 | [bot/exchange/binance_equity_spot.py 366–409](../bot/exchange/binance_equity_spot.py#L366-L409) `get_contract_specs()`、`get_24h_quote_volumes()`。有交易状态检查，但成交额函数返回固定高值，不构成真实成交量证明。本次未连接交易所核实五只新股在该账户的实时交易资格。 |
| Telegram 帮助文本 | [bot/runner.py 2593–2610](../bot/runner.py#L2593-L2610)、[bot/crypto_runner.py 1718–1733](../bot/crypto_runner.py#L1718-L1733) `_handle_telegram_update_locked()`，[bot/notify/telegram_bot.py 138–149](../bot/notify/telegram_bot.py#L138-L149) `_send_sync()`。金额占位符改为 `&lt;金额&gt;`，与 HTML 消息解析方式一致，未改动入金、出金命令处理分支。 |

<a id="micro"></a>

## 四、`$2` 微额验证补充观察项及放行条件

### 4.1 执行前的保护条件

现有 [bot/verify_simple_earn_micro.py 33–114](../bot/verify_simple_earn_micro.py#L33-L114) `run_micro_verification()` 未满足下列条件。此处是修复后的验收标准，本次没有执行实盘验证。

| 前置条件 | 核验要求 |
|---|---|
| 资产和金额 | 只允许 USDC，查询实际产品 ID 并绑定资产。输入与最终请求均检查有限数及 0.10 至 5.00 USDC 区间，本次目标 2.00。 |
| 防止误赎 | 禁止显式及隐式 `redeemAll`，不得处置存量资金。隔离其他自动或人工申赎，发现外部余额变化则中止并对账。 |
| 权限和账户 | 核对目标子账户，确认必要权限可用、提现关闭。报告只记录脱敏信息，不保存密钥、签名原文或完整请求地址。 |
| 中断恢复 | 明确记录受理时间、申购 ID、赎回 ID、已确认金额、当前状态和未完成步骤。中断后先查历史，避免重复申购或盲目补偿。 |
| 数据完整性 | 任一查询失败、回执字段缺失、金额不符或时间窗口不足均判为未验证。不能仅凭脚本打印的成功提示放行。 |

### 4.2 应保存的官方字段与合格条件

字段依据币安 [Simple Earn 活期 REST API](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)。写请求中的账户枚举为 `FUND`，历史回执中的资金钱包可能表示为 `FUNDING`。混合钱包出资字段可能仅在相应来源类型下返回。

| 阶段 | 只读观察或应保存的返回字段 | 合格条件 |
|---|---|---|
| 产品资格 | `list` 中的 `asset`、`productId`、`status`、`canPurchase`、`isSoldOut`、`canRedeem` | 资产及产品一致，状态 `PURCHASING`，未售罄，可申购、可赎回。 |
| 额度 | `minPurchaseAmount`、`leftPersonalQuota` | 最低申购额不高于 2，个人申购余量至少 2。独立核算赎回限制。 |
| 操作前 | Funding 和 Spot 的 `free`、`locked`、`freeze`，Earn 的 `totalAmount`、`collateralAmount` | 记录目标币种精确基线，区分冻结、抵押与可用额，同时记录未交割现金和持仓估值。 |
| 申购受理 | `success`、`purchaseId` | 严格布尔真，取得有效申购 ID。此时仅标记已受理。 |
| 申购完成 | `history/subscriptionRecord` 的 `purchaseId`、`productId`、`asset`、`amount`、`status` | 对应同一笔 2 USDC，最终为 `SUCCESS`。`PURCHASING` 时继续待核验，`FAILED` 时核实资金回归。 |
| 资金来源 | `sourceAccount`，若返回则核对 `amtFromFunding`、`amtFromSpot` | 资金全部来自 Funding，Spot 无扣款。 |
| 活期持仓 | `position` 的 `productId`、`totalAmount`、`autoSubscribe`、`canRedeem` | 指定产品余额增加约 2，Funding 同额减少。自动申购状态符合预期，未误动其他产品。 |
| 赎回受理 | `success`、`redeemId`，同时保留适配器 `redeem_all`、`arrived_in_funding` | 严格布尔真，赎回 ID 有效，确认按额赎回。适配器的到账标记仅作辅助。 |
| 赎回完成 | `history/redemptionRecord` 的 `redeemId`、`projectId`、`asset`、`amount`、`destAccount`、`status` | 金额 2，回到 Funding，终态 `PAID`。`CREATED` 为未决，`FAILED` 需核对原持仓。 |
| 余额回归 | Funding、Spot、Earn、冻结余额、未结算余额 | 分别与基线比较，仅允许可核实的奖励和精度残差。不可用其他无关入金抵消差额。 |
| 外部流水 | 主子账户 `tranId`、充提 ID、金额、时间与状态，`last_flow_fetch_had_error` | 查询完整且无错误。对比前后 ID 集合，延迟复核，不将无关真流水误认成申赎。 |
| 奖励与账本 | `history/rewardsRecord` 的 `projectId`、`asset`、`type`、`rewards`、`time` | 申赎本金不得记为收益。短时没有奖励记录不等于全天派息归因已经正确。 |
| 净值 | 总权益、份额、净投入本金、单位净值、峰值、回撤、暂停和锁存状态 | 无其他资金变动时份额、本金不变，总权益及峰值无划转造成的跳变。禁止通过手动补记出入金掩盖差异。 |

### 4.3 资金守恒示例与时延记录

下表假设初始 Funding 有 100 USDC，Spot、Earn、未结算款和股票持仓均为零。验证期间无其他活动，未计入可解释的微小利息。

| 阶段 | Funding | 活期 | Spot | 权益合计 | 份额变化 |
|---|---:|---:|---:|---:|---:|
| 初始 | 100.00 | 0.00 | 0.00 | 100.00 | 0 |
| 申购完成 | 98.00 | 2.00 | 0.00 | 100.00 | 0 |
| 定额赎回完成 | 100.00 | 0.00 | 0.00 | 100.00 | 0 |
| 延迟复查 | 100.00 | 仅可解释残息 | 0.00 | 100.00 加已核实奖励 | 0 |

[bot/verify_simple_earn_micro.py 93–107](../bot/verify_simple_earn_micro.py#L93-L107) 只要求 Funding 最终绝对误差不超过 0.02。对于 2 USDC，该容差相当于 1%，不足以证明零手续费。应比较原始精度金额、费用记录和净额，区分手续费、残息和在途余额。

| 时间指标 | 记录目的 |
|---|---|
| 申购受理、Funding 扣款、Earn 增加各自首次可见的时刻 | 量化双边漏记或重复计入窗口。 |
| 赎回受理、Earn 减少、Funding 实际入账各自首次可见的时刻 | 评估单笔到账耗时与当前 6 秒预算，单次成功不代表最长时延。 |
| 业务受理至申购 `SUCCESS`、赎回 `PAID` 的时差 | 区分接口受理和最终完成，验证历史查询可用性。 |
| 操作期间最长止损心跳间隔及未决状态持续时间 | 确认资金等待没有挤占止损执行，且超时后能受控恢复。 |

### 4.4 复审放行清单

| 顺序 | 对应编号 | 必须提供的复审证据 |
|---|---|---|
| 1 | 01、02、05、17 | 双边缺失、双计、空列表、冷启动、交割查询失败均不能污染份额和峰值。正常恢复不触发错误熔断。 |
| 2 | 03、22、32 | 慢请求、连续候选及异常等待参数下，止损能独立运行，有可核验的心跳与最长延迟。 |
| 3 | 04、11、12、13、15 | 未决赎回跨候选、跨进程重启保持幂等。5xx、半成功、缺 ID 时先对账，拒绝重复提交。 |
| 4 | 06、10、14、16 | 满仓 QQQ、死区内外、核卫关闭、混合币种和部分成交下均满足授权资金与持仓上限。 |
| 5 | 09、20、21、23 | 暂停、锁存、全平后及恢复失败保持安全状态。缺配置、缺权限或未明确启用时不得静默划转。 |
| 6 | 07、08、18、19、26 | 微额验证严格按额、产品绑定、无全赎，支持中断恢复，查询失败不得假通过。 |
| 7 | 24、25、27、28、29 | 减少同轮反向资金操作，十进制精度、分页完整性、手工补登和长时间派息故障均有回归证据。 |
| 8 | 30、31 | 新增标的、旧仓行业、离线数据覆盖名单与实际行情资格逐项核实。 |
| 9 | 全部 | 在隔离环境完成回归后，另行授权微额验证。保留脱敏回执、对账记录及最终复审结论。 |

**最终意见。** 保留换股和帮助文本改动。当前 `aed6fb6` 维持 **No-Go**。本报告没有实施任何修复，也没有批准真实资金操作。单次微额往返只能验证该账户在当时的正常路径，不能替代并发、极端延迟、限额和异常恢复验证。
