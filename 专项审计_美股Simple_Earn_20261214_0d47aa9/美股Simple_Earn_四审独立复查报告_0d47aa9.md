# 美股 Simple Earn 与开盘交易引擎第四轮独立审计

**审计日 2026 年 12 月 14 日　·　`4aeaccc..0d47aa9`　·　No-Go，暂缓真实资金全自动上线**

[一、裁决](#decision)　[二、未关闭缺陷](#findings)　[三、已核验机制与测试](#verified)　[四、微额验证](#micro)　[回放与交接单](02_HANDOFF.md)

<a id="decision"></a>

## 一、最终上线裁决

**B01–B27 仍未全部关闭。** 三审留存的 7 个 P0 原始回放全部通过。换到相邻的执行时点后，仍能复现超额委托、全平后重新持仓及没有投资损失的硬熔断。即使关闭自动生息，股票订单和主账风险仍在。

| 核心决定 | 四审结果 | 对上线的影响 |
|---|---|---|
| 整体真实资金 `live` | **No-Go** | 1,000 灰度下，两笔同时未决买单的限价名义额达 **1,150.22275**。全平函数返回空仓和已暂停后，先前受理的买单仍能成交。 |
| 35% 永久锁存 | **保护不足** | 手工入金遇上正常申购、申购结案后单侧旧读、重启后首次空读、主流水缺金额，均能在回放中触发错误锁存。 |
| 自动申赎 | **暂缓启用** | 赎回在登记意图后仍查 Funding。该查询超时可造成零笔支付请求却长期冻结。查询途中确认暂停后仍可发出支付请求。 |
| 微额脚本 | **未执行真实交易** | 三审的五个假通过样例已拒绝。新增的缺金额字典行仍通过，中断保护尚未覆盖申购请求本身。 |
| 按二审编号统计 | **10 项关闭，17 项未关闭** | 未关闭中 P0 共 8 项，P1 共 7 项，P2 共 2 项。每个 B 编号只计一次，按本轮仍能造成的最高影响分级。 |
| 与三审对照 | 5 项新增关闭，1 项重新打开 | 新增关闭 B04、B16、B21、B22、B23。B18 的最低申购额检查在新自动路径被跳过。B15 因能导致误熔断上调为 P0。 |

### 1.1 证据范围

| 核验维度 | 实际边界 |
|---|---|
| 版本与范围 | 工作区 `HEAD=0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3`，直接父提交 `4aeaccc845fb8682686e4ef4aa098a042e42310f`。10 个文件增加 1,321 行、删除 426 行。`git diff --check 4aeaccc..0d47aa9` 无输出。代码行号均按本轮目标版本。 |
| 参照基线 | [二审 B01–B27 原始定义](../专项审计_美股Simple_Earn_20261214_2049120/美股Simple_Earn_二审复查报告_2049120.md)及[三审报告](../专项审计_美股Simple_Earn_20261214_4aeaccc/美股Simple_Earn_三审独立复查报告_4aeaccc.md)。已重新执行[三审保留的七项离线回放](../专项审计_美股Simple_Earn_20261214_4aeaccc/02_HANDOFF.md)。新增测试改变时序、字段及调用层，核对同一资金保护目标。 |
| 关闭标准 | 原问题的触发样例消失，并且本轮在同一保护目标下没有找到可复现反例，才记为已关闭。原用例已过但仍有相邻反例时保留原编号，并标明触发条件。实施状态与线上运行状态分别说明。 |
| 验证方式 | 19 项原始只读 pytest 通过。另在 Python 进程内使用真实引擎、账本计算、股票适配器和微额校验函数，向传输、时钟、报价、成交及状态存储边界注入替身。线程事件控制时序。测试输入和关键输出见[四审交接单](02_HANDOFF.md)。 |
| 限制 | 只新增本专项目录的两份 Markdown。没有改动程序、配置、数据库、旧报告或暂存区。没有读取真实密钥、登录 VPS、连接交易账户、发送消息或产生委托和申赎。没有执行 SQLite，写账结论来自送往事务的参数与 SQL 审阅。未独立复跑项目所称的 169 项全套测试。未断言交易所实际会返回特定畸形响应或让两笔委托都成交。 |

### 1.2 决定裁决的四个复现实例

| 编号 | 输入与事件顺序 | 实际观测 | 验收基准 |
|---|---|---|---|
| B09 | Funding 5,000、封顶 1,000，NVDA 卫星先买 1.5 股，限价 100.15。撤单超时，复查仍为 `NEW`。钱包把 150.225 从可用转入锁定。QQQ 随后再平衡。 | 股票适配器又提交 1.997 股 QQQ，限价 500.75。两笔合计 `150.225 + 999.99775 = 1,150.22275`。两笔均模拟未成交。 | 未决委托占用组合预算，QQQ 剩余额度最多 849.775。成交、撤单或拒绝状态不明时不释放。 |
| B11 | 自动生息关闭。QQQ 买单已发出，等待查单时进入 `flatten_all_positions`，本地及券商持仓都为空。返回后买单报告成交。 | 函数返回 `closed=[]、failed=[]、paused=True`。稍后本地新增 1.997 股 QQQ。另从聊天入口测试，仅有未成交买单时返回 `FLATTEN_EMPTY`，仍未暂停。 | 先阻止新请求，确认或取消在途买单，再按最新持仓退出。无法判定时必须明确列为待处理。 |
| B14 | 原有 5,000 份，真实新增 100，钱包 5,100。`/deposit 100` 已读完钱包，在读活期时停住。另一线程正常申购 5,080，确认历史及余额并清标记。恢复手工线程。 | 旧钱包 5,100 加新活期 5,080 得 10,180。峰值写为 `(10,180−100)/5,000=2.016`，份额约 5,049.6032。下轮真实权益 5,100，回撤 **49.9%**，锁存为 1。 | 变化跨越读取窗口就重新取数或暂挂。正确份额 5,100，峰值 1，回撤 0。此例不需要交易所返回错误数据。 |
| B15 | 原有 5,000 份，真实转出 2,000，钱包 3,000。主子划转记录具有币种、方向、交易号、时间，唯独缺 `qty`。 | 解析按 0 跳过，没有降级。净值 0.6，回撤 **40%**，看门狗锁存为 1。对照组补齐 `qty=2000` 后，净值为 1，本金 3,000，未触发熔断。 | 缺关键字段应保持旧基线，等完整流水恢复后再折算。真实投资回撤越线时仍需锁存。 |

<a id="findings"></a>

## 二、分级别缺陷清单

以下 17 个编号均未达到关闭条件。表内“提交”“成交”“写入”“锁存”均指相应离线模拟，线上发生概率未测。修复列为建议，未改动实现。

### 2.1 P0　阻断真实资金上线

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| B01 | P0 | [bot/runner.py 256–265](../bot/runner.py#L256-L265) `_can_submit_new_buy`、[bot/runner.py 1630–1647](../bot/runner.py#L1630-L1647) `_buy_core_position`、[bot/runner.py 1732–1742](../bot/runner.py#L1732-L1742) `_rebalance_core_sweep`、[bot/runner.py 2981–2992](../bot/runner.py#L2981-L2992)、[bot/runner.py 3008–3031](../bot/runner.py#L3008-L3031) `_run_market_open_locked`，[bot/exchange/binance_equity_spot.py 2074–2104](../bot/exchange/binance_equity_spot.py#L2074-L2104) `open_position_with_protection` | **下单前最后检查漏掉新发生的流水降级。** 定仓快照本身降级时现已拒绝。回放在适配器再次读报价时，让另一次同步把 `flow_sync_degraded` 写为 1。最终回调只检查暂停、锁存与生息在途，仍发 QQQ 1.997 股、限价 500.75。 | 将最近一次主账可信状态及版本纳入发送许可。报价、钱包、合规确认后，每档真正发单前都要检查。发生降级时废弃旧定仓决定。 |
| B03 | P0 | [bot/core/capital_ledger.py 174–210](../bot/core/capital_ledger.py#L174-L210)、[bot/core/capital_ledger.py 673–701](../bot/core/capital_ledger.py#L673-L701) `sync_capital_and_nav`，[bot/runner.py 769–813](../bot/runner.py#L769-L813) `_verify_earn_op_balance_converged`、[bot/runner.py 1434–1451](../bot/runner.py#L1434-L1451) `_sweep_idle_cash_to_simple_earn`，[bot/exchange/binance_equity_spot.py 619–659](../bot/exchange/binance_equity_spot.py#L619-L659) `_fetch_simple_earn_flexible_cash_with_status`、[bot/exchange/binance_equity_spot.py 1327–1369](../bot/exchange/binance_equity_spot.py#L1327-L1369) `get_account_snapshot` | **结案后旧余额仍可进入峰值。** 申购 4,980 已核对到 20 和 4,980，操作版本为 4。在途标记已清，下一次钱包暂返旧 5,000，活期仍为 4,980。读前读后版本一致，误写 9,980、峰值 1.996，下一轮恢复后锁存 49.9%。另见 2.4 的反向冻结。 | 结案时原子保存已核实的双侧余额及时间。后续快照与结案基线显著矛盾时，先核实成交、划转与交割，再允许更新峰值。统一管理缓存，禁止用未决或废弃读数替换可信基线。 |
| B07 | P0 | [bot/exchange/binance_equity_spot.py 95–101](../bot/exchange/binance_equity_spot.py#L95-L101) `BinanceEquitySpotAdapter.__init__`、[bot/exchange/binance_equity_spot.py 628–659](../bot/exchange/binance_equity_spot.py#L628-L659) `_fetch_simple_earn_flexible_cash_with_status`，[bot/core/capital_ledger.py 638–644](../bot/core/capital_ledger.py#L638-L644) `sync_capital_and_nav`，[bot/runner.py 2359–2370](../bot/runner.py#L2359-L2370) `run_watchdog` | **重启或分段下降绕过突降保护。** 保留 5,000 份的原账本，重建适配器，首次读 Funding 20、Earn 空页。缓存从零开始，比对未触发，99.6% 虚跌得到可信判定并锁存。连续读 4,980→4,300→3,700→3,200，每步都小于 15%，累计权益跌至 3,220，35.6% 仍触线。 | 持久化最后有依据的资金组成，重启首读先核对。以未解释的累计变化及距熔断线的余额为依据，不得逐次移动比较基线。真实市场跌幅和现金缺口分开处理。 |
| B08 | P0 | [bot/runner.py 242–254](../bot/runner.py#L242-L254) `_try_begin_symbol_exit`、`_end_symbol_exit`，[bot/runner.py 2028–2059](../bot/runner.py#L2028-L2059)、[bot/runner.py 2098](../bot/runner.py#L2098) `run_client_sl_guard`、[bot/runner.py 3206–3249](../bot/runner.py#L3206-L3249) `flatten_all_positions`，[bot/exchange/binance_equity_spot.py 2255–2283](../bot/exchange/binance_equity_spot.py#L2255-L2283)、[bot/exchange/binance_equity_spot.py 2317–2344](../bot/exchange/binance_equity_spot.py#L2317-L2344) `close_position_protective` | **同一标的仍可能二次卖出。** 全平先查到 NVDA 5 股，获取规格时停住。止损先卖完并释放登记，全平随后成功取得登记，仍取先前的交易所数量，再提交 5 股，替身拒绝第二单。另测撤销失败且仍 `NEW`、钱包数量未变，正盘另发 5 股市价单，延长时段另发 5 股限价单。没有认定实际会卖出 10 股。 | 取得退出权后重查未决单与可卖股数，并校验持仓版本。保持退出登记至确定终态。未确认撤销的剩余股数不得用于兜底卖单。 |
| B09 | P0 | [bot/exchange/binance_equity_spot.py 2113–2153](../bot/exchange/binance_equity_spot.py#L2113-L2153)、[bot/exchange/binance_equity_spot.py 2172–2182](../bot/exchange/binance_equity_spot.py#L2172-L2182) `open_position_with_protection`，[bot/runner.py 3092–3125](../bot/runner.py#L3092-L3125) `_run_market_open_locked`、[bot/runner.py 1743–1754](../bot/runner.py#L1743-L1754)、[bot/runner.py 1768–1791](../bot/runner.py#L1768-L1791) `_rebalance_core_sweep` | **单只股票的二档保护没有延伸至组合。** 首档 `NEW` 已不会在同一次调用中补第二档，但零成交返回普通 `EQUITY_OPEN_UNFILLED`。上层标失败后照常为其他股票分配敞口。即使冻结现金，未成交额也不在 `total_notional` 内。见 1.2 超额案例。部分成交时亦须保留未决部分。 | 增加持久化的未决买单状态和组合预算预留，按客户单号跨标的、任务和重启跟踪。状态未知时至少暂停新买入及闲钱扫入，直至账实一致。 |
| B11 | P0 | [bot/runner.py 3204–3220](../bot/runner.py#L3204-L3220) `flatten_all_positions`、[bot/runner.py 3413–3432](../bot/runner.py#L3413-L3432)、[bot/runner.py 3442–3461](../bot/runner.py#L3442-L3461)、[bot/runner.py 3760–3770](../bot/runner.py#L3760-L3770) `_handle_telegram_update_locked`、[bot/runner.py 1217–1246](../bot/runner.py#L1217-L1246) `run_pre_open_earn_redeem`，[bot/exchange/binance_equity_spot.py 1231–1239](../bot/exchange/binance_equity_spot.py#L1231-L1239) `redeem_simple_earn_flexible`、[bot/exchange/binance_equity_spot.py 2101–2118](../bot/exchange/binance_equity_spot.py#L2101-L2118) `open_position_with_protection` | **停机回执没有覆盖已发未成交订单和仍在预检的赎回。** 见 1.2。另在登记 `SENDING` 后、适配器查 Funding 期间执行 `/pause`，已返回 `PAUSED`，恢复读取后仍提交 990.43 赎回。本次注入的历史最终为失败，证据限于发送行为。 | 停机前列出全部未决买入和资金请求，空仓也检查挂单。申赎的所有只读检查提前，最后一步以停机版本取得发送权。暂停回执区分尚未发送、已发待查及已确认，晚到成交应再次纳入全平。 |
| B14 | P0 | [bot/runner.py 3331–3335](../bot/runner.py#L3331-L3335) `handle_telegram_update`、[bot/runner.py 3712–3736](../bot/runner.py#L3712-L3736) `_handle_telegram_update_locked`，[bot/core/capital_ledger.py 769–812](../bot/core/capital_ledger.py#L769-L812)、[bot/core/capital_ledger.py 903–923](../bot/core/capital_ledger.py#L903-L923)、[bot/core/capital_ledger.py 940–953](../bot/core/capital_ledger.py#L940-L953) `apply_manual_capital_flow`，[bot/runner.py 1405–1425](../bot/runner.py#L1405-L1425) `_sweep_idle_cash_to_simple_earn` | **手工折算只检查读取后是否在途。** 同批暂挂与官方流水去重已通过。普通手工登记仍直接读快照，完整申购可在读取中发生，见 1.2。另注入 `/deposit NaN`，仅检查正负值未拦截，返回 `WITHDRAW`，送入存储的本金为非有限值、份额降至 `1e-8`。此项只验证了入参。 | 手工登记复用与主账相同的读前、读后和提交时版本校验。不一致则挂起。命令入口及账本层对金额、折算前净值、份额和本金分别验证有限性与取值范围。 |
| B15 | P0 | [bot/exchange/binance_equity_spot.py 1492–1516](../bot/exchange/binance_equity_spot.py#L1492-L1516)、[bot/exchange/binance_equity_spot.py 1540–1563](../bot/exchange/binance_equity_spot.py#L1540-L1563)、[bot/exchange/binance_equity_spot.py 1590–1612](../bot/exchange/binance_equity_spot.py#L1590-L1612) `get_capital_flows`，[bot/core/capital_ledger.py 118–128](../bot/core/capital_ledger.py#L118-L128)、[bot/core/capital_ledger.py 304–315](../bot/core/capital_ledger.py#L304-L315)、[bot/core/capital_ledger.py 457–481](../bot/core/capital_ledger.py#L457-L481)、[bot/core/capital_ledger.py 638–644](../bot/core/capital_ledger.py#L638-L644)、[bot/core/capital_ledger.py 688–702](../bot/core/capital_ledger.py#L688-L702) `sync_capital_and_nav`，[bot/runner.py 2359–2370](../bot/runner.py#L2359-L2370) `run_watchdog` | **不完整的字典行仍被判为完整流水。** 已标记错误的部分批次不会折算。缺 `qty` 被默认成 0，见 1.2。另将 `qty` 设为字符串 `NaN`，降级标志仍为假，传入写账的本金为非有限值、净值为 3,000 亿。充值和提现也仍允许缺状态时按成功解释。 | 逐类先验证业务号、币种、方向或状态、时间和有限正金额，再筛选本策略范围。任何无法可靠解释的相关行均使整批降级。另在份额计算与事务入口检查数值，非有限则拒绝提交。 |

### 2.2 P1　申赎对账、额度及微额验收

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| B05 | P1 | [bot/exchange/binance_equity_spot.py 930–959](../bot/exchange/binance_equity_spot.py#L930-L959)、[bot/exchange/binance_equity_spot.py 998–1025](../bot/exchange/binance_equity_spot.py#L998-L1025)、[bot/exchange/binance_equity_spot.py 1057–1070](../bot/exchange/binance_equity_spot.py#L1057-L1070) `get_simple_earn_op_status` 及内层 `_row_matches_strict`，[bot/runner.py 869–939](../bot/runner.py#L869-L939) `_reconcile_pending_earn_op`、[bot/runner.py 1442–1451](../bot/runner.py#L1442-L1451) `_sweep_idle_cash_to_simple_earn` | **严格匹配的选项未贯穿真实调用。** 已知 ID 的生产查询未传预期金额和钱包。意图 100，历史为 1、同 ID 且看似有 100 余额变化时能结案。再将失败记录设为 SPOT、金额 1，也清标记。无号意图遇到金额与时间相符却缺业务号的失败行，仍会被清除。 | 已知和未知业务号均传入金额及预期钱包，成功与失败同等验证。候选回执必须有可追踪业务号，标记已用后才能解除冻结。 |
| B06 | P1 | [bot/runner.py 1217–1253](../bot/runner.py#L1217-L1253) `run_pre_open_earn_redeem`，[bot/exchange/binance_equity_spot.py 1180–1195](../bot/exchange/binance_equity_spot.py#L1180-L1195)、[bot/exchange/binance_equity_spot.py 1231–1245](../bot/exchange/binance_equity_spot.py#L1231-L1245) `redeem_simple_earn_flexible`，[bot/runner.py 816–851](../bot/runner.py#L816-L851) `_reconcile_pending_earn_op` | **未发送的请求仍能冻结账户。** 跳过重复产品查询后，等待参数大于零仍需在意图登记后读取 Funding。该读取超时，模拟赎回 POST 为 0，状态却为 `SENT_UNKNOWN`。未发请求没有对应历史，超时升级告警也无法自动证明其未发送。 | 复用经过校验的 Funding 基线，或在登记前完成最后读取。适配器明确区分未发送与已进入提交阶段，前者按匹配的操作号释放。 |
| B10 | P1 | [bot/runner.py 658–668](../bot/runner.py#L658-L668) `_get_daily_redeemed_amount`、[bot/runner.py 689–716](../bot/runner.py#L689-L716) `_finalize_pending_earn_op`、[bot/runner.py 1134–1149](../bot/runner.py#L1134-L1149)、[bot/runner.py 1187–1227](../bot/runner.py#L1187-L1227) `run_pre_open_earn_redeem`、[bot/runner.py 2621–2627](../bot/runner.py#L2621-L2627) `run_market_open`、[bot/runner.py 4154–4155](../bot/runner.py#L4154-L4155) `main` | **累计额度只覆盖串行请求。** 上限 100，第一线程读到已用 0 后暂停。第二线程完成赎回 100 并结案。第一线程恢复时无在途记录且仓位版本未变，仍按旧额度再赎 100。模拟调用两笔共 200，累计字段只记 100，后单因旧基线停在 `HIST_DONE_WAIT_BALANCE`。调度分开，需两次预检实际重叠才触发。 | 登记意图时同一事务重新读取当日已用和预留、验证操作版本、预占额度。结案转为已用，确定拒绝才返还，未知结果保留预占。 |
| B12 | P1 | [bot/runner.py 1066–1122](../bot/runner.py#L1066-L1122) `_estimate_pre_open_cash_need`、[bot/runner.py 1153–1164](../bot/runner.py#L1153-L1164) `run_pre_open_earn_redeem`、[bot/runner.py 1516–1532](../bot/runner.py#L1516-L1532) `_get_core_shield_frac`、[bot/runner.py 2863–2886](../bot/runner.py#L2863-L2886) `_run_market_open_locked` | **宏观字段仍宽松转换，预赎回与交易准入不完全一致。** 非法 JSON 的纯 QQQ 计划已跳过，但 `regime=2.9` 被截为 2，布尔真被转为 1，分别模拟赎回 990.43 和 486.17。另设卫星 24 小时成交额为零且关闭核心，先赎 132.43，再因成交额不足拒买。 | 使用策略定义的整数枚举并拒绝布尔和小数。预估与实际下单复用可提前获取的交易资格及流动性判断，明确哪些条件必须等开盘才可确认。 |
| B19 | P1 | [bot/verify_simple_earn_micro.py 163–168](../bot/verify_simple_earn_micro.py#L163-L168) `_fetch_flow_ids_strict`、[bot/verify_simple_earn_micro.py 356–379](../bot/verify_simple_earn_micro.py#L356-L379) `run_micro_verification`，[bot/exchange/binance_equity_spot.py 1492–1516](../bot/exchange/binance_equity_spot.py#L1492-L1516) `get_capital_flows` | **微额验收仍会把坏行当成零污染。** 正确完成模拟 2 USDC 往返后，新增具有 USDC、转出方向、时间及 `tranId=77` 的字典行，唯独缺 `qty`。行被跳过，查询错误位为假，返回 `ok=True`。非字典坏行已能拦截。 | 与 B15 复用严格解析，逐路返回完整性与异常行数。任何来源不完整时报告“未能验证”，即使新增 ID 数是零也不得通过。 |
| B20 | P1 | [bot/verify_simple_earn_micro.py 249–260](../bot/verify_simple_earn_micro.py#L249-L260)、[bot/verify_simple_earn_micro.py 295–317](../bot/verify_simple_earn_micro.py#L295-L317)、[bot/verify_simple_earn_micro.py 366–375](../bot/verify_simple_earn_micro.py#L366-L375) `run_micro_verification`，[bot/exchange/binance_equity_spot.py 1127–1148](../bot/exchange/binance_equity_spot.py#L1127-L1148) `subscribe_simple_earn_flexible` | **恢复保护从拿到申购号之后才开始。** 赎回前检查异常已带申购号和阶段。反向在模拟申购已扣款、尚未收到响应时注入 `KeyboardInterrupt`，直接抛出，Funding 98、活期 2、赎回 0 次，缺少恢复指引。 | 申购请求前即记录阶段、金额、时间和测试标识。把申购调用与业务号解析纳入保护。无号也标记结果待查，不盲目重发。若要求跨断电恢复，需在请求前持久化待核验记录。 |
| B25 | P1 | [bot/exchange/binance_equity_spot.py 980–1022](../bot/exchange/binance_equity_spot.py#L980-L1022)、[bot/exchange/binance_equity_spot.py 1026–1055](../bot/exchange/binance_equity_spot.py#L1026-L1055) `get_simple_earn_op_status`，[bot/runner.py 876–899](../bot/runner.py#L876-L899)、[bot/runner.py 932–939](../bot/runner.py#L932-L939) `_reconcile_pending_earn_op` | **分页间总数变化和残缺候选仍能造成错误唯一匹配。** 固定 `total=2` 只见一条时已保留未知。改为首页总数 205 且返回 100 行，第二页总数变 101 且只返回 1 行，覆盖旧总数后接受一条失败记录并清意图。另一例中同额已付行缺时间被跳过，只剩失败行，也清除。 | 固定查询口径，检测总数漂移、重叠和相关行缺字段。出现矛盾时保留未知，重新读取完整窗口。有效记录唯一且相关异常全部排除后才能结案。 |

### 2.3 P2　预检回退与运维表述

| 编号 | 严重级 | 文件与行号 | 漏洞根因与实盘触发路径 | 最小修复方案 |
|---|---|---|---|---|
| B18 | P2 | [bot/runner.py 1335–1338](../bot/runner.py#L1335-L1338)、[bot/runner.py 1362–1384](../bot/runner.py#L1362-L1384)、[bot/runner.py 1417–1425](../bot/runner.py#L1417-L1425) `_sweep_idle_cash_to_simple_earn`，[bot/exchange/binance_equity_spot.py 1087–1112](../bot/exchange/binance_equity_spot.py#L1087-L1112) `subscribe_simple_earn_flexible` | **本次回归。** 外层检查本地门槛、产品状态、可赎和个人额度，却没有核对产品最低额，随后传 `skip_precheck=True`。模拟最低额 100、Funding 100、保留 20。直接调用适配器拒绝 80，自动路径却提交 80.00。未认定交易所接受该金额。 | 将产品最低额与本地门槛取较大值，在登记前统一验证。自动与直接路径使用相同产品校验函数，缺失或非法金额需明确处理。 |
| B26 | P2 | [docs/daily_ops_playbook_zh.md 178–182](../docs/daily_ops_playbook_zh.md#L178-L182) 全自动扫钱模式与异常处置，[GEMINI.md 9](../GEMINI.md#L9) 项目状态，[bot/runner.py 1187–1227](../bot/runner.py#L1187-L1227) `run_pre_open_earn_redeem`、[bot/exchange/binance_equity_spot.py 1231–1239](../bot/exchange/binance_equity_spot.py#L1231-L1239) `redeem_simple_earn_flexible`、[bot/runner.py 256–265](../bot/runner.py#L256-L265) `_can_submit_new_buy` | **手册与项目声明仍超出实测。** 文档称只读预检全部前置、累计额度有效、降级必禁新买入、三审问题已全部关闭。B06、B10、B01 给出了相应反例。值班者可能把未决当作未发或把已暂停当作已撤单。 | 更新可验证范围、停机回执含义、未决查单和余额恢复步骤。测试通过数与独立风险验收分别列示。 |

### 2.4 影响值守的补充时序

| 关联编号 | 精确位置 | 观察与处置 |
|---|---|---|
| B03、B07　到账仍冻结 | [bot/exchange/binance_equity_spot.py 628–659](../bot/exchange/binance_equity_spot.py#L628-L659) `_fetch_simple_earn_flexible_cash_with_status`、[bot/exchange/binance_equity_spot.py 1364–1368](../bot/exchange/binance_equity_spot.py#L1364-L1368) `get_account_snapshot`，[bot/runner.py 851–867](../bot/runner.py#L851-L867) `_reconcile_pending_earn_op` | 初始 Funding 20、活期 4,980。赎回 4,000 在途时先读到钱包 4,020、活期仍为 4,980。主账知道在途，适配器却更新钱包缓存。随后活期回到 980，双侧对账成功，意图已清。接连四次真实合计 5,000 的模拟快照仍判不可信，因为缓存中的钱包增量已变成 0。应在结案时一次性更新对应的可信快照，并验证真实下跌仍能触发保护。 |
| B08　15 秒守护 | [bot/runner.py 1934–1956](../bot/runner.py#L1934-L1956) `run_client_sl_guard`、[bot/runner.py 2400–2409](../bot/runner.py#L2400-L2409) `run_post_close`、[bot/runner.py 2560–2570](../bot/runner.py#L2560-L2570) `_run_post_close_locked`、[bot/runner.py 3171–3189](../bot/runner.py#L3171-L3189) `_record_equity_snapshot`、[bot/runner.py 2359–2370](../bot/runner.py#L2359-L2370) `run_watchdog`、[bot/runner.py 4156–4161](../bot/runner.py#L4156-L4161) `main` | `/status` 和开盘末尾慢快照期间，其他线程已能取锁。盘后分支持锁执行净值读取，将该读取挂起，其他线程 150 毫秒内取锁失败。看门狗锁存时也持锁触发核心退出。未测得永久死锁，150 毫秒只是下界。止损 15 秒和看门狗 15 分钟均为调度间隔，慢请求及循环没有统一的墙钟上限。将慢读取与平仓移出全局锁。 |
| B06、B11　超时含义 | [bot/runner.py 1145–1147](../bot/runner.py#L1145-L1147)、[bot/runner.py 1227–1246](../bot/runner.py#L1227-L1246) `run_pre_open_earn_redeem`，[bot/exchange/binance_equity_spot.py 1167–1176](../bot/exchange/binance_equity_spot.py#L1167-L1176)、[bot/exchange/binance_equity_spot.py 1231–1239](../bot/exchange/binance_equity_spot.py#L1231-L1239)、[bot/exchange/binance_equity_spot.py 1258–1306](../bot/exchange/binance_equity_spot.py#L1258-L1306) `redeem_simple_earn_flexible` | 引擎默认等待 10 秒，适配器直接调用默认 6 秒，轮询参数上限 30 秒。预读 Funding、发送请求都在倒计时之前，循环内连续两次余额读取分别使用同一个剩余时间。等待在全局锁外，不能把 30 秒当作整个请求的时限。建议每个步骤按统一截止时间重新计算剩余预算。 |

<a id="verified"></a>

## 三、已核验安全项清单

### 3.1 按原问题关闭的十项

| 编号 | 状态 | 文件、函数与行号 | 实证及范围 |
|---|---|---|---|
| B02 | 已关闭 | [bot/runner.py 356–380](../bot/runner.py#L356-L380) `_resolve_risk_throttle`、[bot/runner.py 411–427](../bot/runner.py#L411-L427) `_check_probation_relatch`、[bot/runner.py 3493–3499](../bot/runner.py#L3493-L3499) `_handle_telegram_update_locked` | 已标在途，5,000 仅可见 20，未触发试运行二次锁存，峰值保持 1。`/status` 读到 1.996 时试运行仍在。上游错误判可信的风险另见 B03、B07。 |
| B04 | 已关闭 | [bot/exchange/binance_equity_spot.py 342–370](../bot/exchange/binance_equity_spot.py#L342-L370) `_signed_request`、[bot/exchange/binance_equity_spot.py 443–450](../bot/exchange/binance_equity_spot.py#L443-L450) `_is_unknown_outcome_api_error`、[bot/exchange/binance_equity_spot.py 1137–1142](../bot/exchange/binance_equity_spot.py#L1137-L1142) `subscribe_simple_earn_flexible`、[bot/exchange/binance_equity_spot.py 1240–1245](../bot/exchange/binance_equity_spot.py#L1240-L1245) `redeem_simple_earn_flexible` | 504 配 `-1007`、500 配 `-1006`、500 配 `-1021` 均判未知，申购、赎回各一次模拟 POST。400 配 `-6005` 判明确拒绝。5xx 判定已先于校时重发，符合币安[通用接口规范](https://developers.binance.com/en/docs/products/simple-earn/general-info)与[错误码说明](https://developers.binance.com/en/docs/products/simple-earn/error-code)。 |
| B13 | 已关闭 | [bot/runner.py 2400–2431](../bot/runner.py#L2400-L2431) `run_post_close` | 重复盘后任务与明确空候选但执行日仍有待开队列的两种回放均未申购。 |
| B16 | 已关闭 | [bot/runner.py 316–323](../bot/runner.py#L316-L323) `_equity_quote_asset`、[bot/runner.py 942–950](../bot/runner.py#L942-L950) `_quote_cash_available`、[bot/runner.py 1774–1789](../bot/runner.py#L1774-L1789) `_rebalance_core_sweep`、[bot/runner.py 2830–2831](../bot/runner.py#L2830-L2831) `_run_market_open_locked`，[bot/exchange/binance_equity_spot.py 1823–1837](../bot/exchange/binance_equity_spot.py#L1823-L1837) `_place_equity_order` | 20 USDC 与 4,980 USDT 混放，仅改生息资产时模拟股票买入 19.95。显式股票计价币 USDT 在取计价币时抛错，未发订单。真实委托省略 `quoteAsset`，与[股票委托默认 USDC](https://developers.binance.com/en/docs/catalog/advanced-trading-stocks-trading/api/rest-api/trade)一致。此为调用时校验。 |
| B17 | 已关闭 | [bot/runner.py 175–177](../bot/runner.py#L175-L177) `SopBotEngine.__init__`、[bot/runner.py 589–604](../bot/runner.py#L589-L604) `_is_simple_earn_auto_sweep_active`、[bot/runner.py 4025–4038](../bot/runner.py#L4025-L4038) `build_engine`，[bot/exchange/binance_equity_spot.py 507–526](../bot/exchange/binance_equity_spot.py#L507-L526) `check_api_restrictions` | 提现权限 `null` 报错，现货交易权限字符串 `"false"` 返回布尔假。缺核验标志默认拒绝自动资金操作。未验证线上账户实际权限。 |
| B21 | 已关闭 | [bot/runner.py 530–546](../bot/runner.py#L530-L546) `_prefetch_passive_yield_outside_lock`，[bot/exchange/binance_equity_spot.py 1678–1687](../bot/exchange/binance_equity_spot.py#L1678-L1687)、[bot/exchange/binance_equity_spot.py 1774–1779](../bot/exchange/binance_equity_spot.py#L1774-L1779) `get_passive_yield_records`、[bot/exchange/binance_equity_spot.py 1782–1784](../bot/exchange/binance_equity_spot.py#L1782-L1784) `get_last_yield_covered_end_ms`，[bot/core/capital_ledger.py 56–68](../bot/core/capital_ledger.py#L56-L68) `compute_passive_yield_since_ms`、[bot/core/capital_ledger.py 568–574](../bot/core/capital_ledger.py#L568-L574) `sync_capital_and_nav` | 上次成功在 4 天前，失败与恢复均回看 6 天。缓存有效期内时钟前移 600 秒，远程查询计数仍为 1，游标保持初次抓取截止值。 |
| B22 | 已关闭 | [bot/storage/state_db.py 999–1026](../bot/storage/state_db.py#L999-L1026) `_select_manual_yield_match`、[bot/storage/state_db.py 1052–1092](../bot/storage/state_db.py#L1052-L1092) `record_official_passive_yield_atomic`、[bot/storage/state_db.py 967–978](../bot/storage/state_db.py#L967-L978) `get_total_passive_yield`、[bot/storage/state_db.py 1701–1704](../bot/storage/state_db.py#L1701-L1704) `get_monthly_attribution`，[bot/web/dashboard.py 87–99](../bot/web/dashboard.py#L87-L99)、[bot/web/dashboard.py 126](../bot/web/dashboard.py#L126) `_read_db_overview` | 纯函数对前日 0.01、当日 0.02 选中当日手工行。静态核对发现看板现已排除已绑定行及归档、基线、核销记录，并兼容无绑定列的旧表。按该 SQL 推算，官方 0.02 入账后同月均为 0.03。未连接 SQLite。 |
| B23 | 已关闭 | [bot/runner.py 627–655](../bot/runner.py#L627-L655) `_set_pending_earn_op`、`_cas_update_pending_earn_op`、[bot/runner.py 689–716](../bot/runner.py#L689-L716) `_finalize_pending_earn_op`、[bot/runner.py 1405–1414](../bot/runner.py#L1405-L1414) `_sweep_idle_cash_to_simple_earn`，[bot/storage/state_db.py 497–524](../bot/storage/state_db.py#L497-L524) `set_states_atomic` | 清意图、已用业务号、版本递增和赎回冷却进入同一批写入。延迟结案后冷却生效，保留状态重建引擎及预检中新增冷却两例均未反向申购。事务原子性按代码确认，未做断电实验。 |
| B24 | 已关闭 | [bot/runner.py 340–354](../bot/runner.py#L340-L354) `_dec_money`、[bot/runner.py 1187–1214](../bot/runner.py#L1187-L1214)、[bot/runner.py 1230–1246](../bot/runner.py#L1230-L1246) `run_pre_open_earn_redeem`、[bot/runner.py 1362–1367](../bot/runner.py#L1362-L1367)、[bot/runner.py 1386–1425](../bot/runner.py#L1386-L1425) `_sweep_idle_cash_to_simple_earn`，[bot/exchange/binance_equity_spot.py 704–724](../bot/exchange/binance_equity_spot.py#L704-L724) `_quantize_money` | 70.02 扣缓冲 20 得 50.02。赎回意图字符串 `990.43` 与传入适配器的 `Decimal('990.43')` 一致。此结论限于原来的分币偏差。 |
| B27 | 已关闭 | [bot/tests/test_universe_screener.py 83](../bot/tests/test_universe_screener.py#L83)、[bot/tests/test_universe_screener.py 118–130](../bot/tests/test_universe_screener.py#L118-L130) `test_readonly_open_position_lock_and_real_offline_run`、[bot/tests/test_universe_screener.py 698–747](../bot/tests/test_universe_screener.py#L698-L747) `test_five_new_q4_s7_stocks_ohlcv_and_trading_eligibility` | 缺离线元数据时显式跳过。实跑五股合成样例，PANW、SHOP、ACN、REGN、SPOT 的行业、260 根模拟日线及模拟交易资格转换均通过。不能证明当日交易资格或历史数据覆盖。 |

### 3.2 三审七项原样复测与本轮差异

| 三审编号 | 原回放在本提交的输出 | 本轮新增的必要验收 |
|---|---|---|
| B01 | 中途快照标记降级，买单列表为空。另测缺腿净值下的半仓调仓也没有卖出。 | 在最后读价之后把流水状态改为降级，仍应零买入。 |
| B03 | 申购跨越一次主账读取，重读后峰值 1、回撤 0、未熔断。 | 覆盖结案后的旧读、在途期间提前更新缓存与恢复后正常真实回撤。 |
| B07 | 连续空页和 4,980 降至 2,980 持续降级，未熔断。 | 保留账本重启、累计小跌、真实外部提现与已核实赎回都要区分。 |
| B08 | 止损正在调用时，全平未重复卖同一 5 股。异标的慢买不阻塞另一标的止损。 | 止损在全平取得退出权前刚好结束、撤单仍为 `NEW`、盘后慢读取期间守护延迟。 |
| B09 | 首档未决只提交一笔，限价名义额 999.99775。另测调用内部抛 `TypeError`，只调用一次。 | 对所有标的合计已成交和未决敞口。成交后返回异常时还需恢复持仓记录。 |
| B11 | 首次读取 QQQ 价格时全平，暂停后无买入、无仓位。 | 已有挂单但尚无持仓、查单时全平、赎回读钱包时暂停三项均须通过。 |
| B14 | 同笔 2,000 入金的官方流水与暂挂手工记录同批到达，只保留 `SUB:123`，本金 7,000，回撤 0。 | 手工快照跨越一次完整申购时不写错误峰值。非有限手工金额不得送往事务。 |

### 3.3 其他保护、测试覆盖与局限

| 核验项 | 已确认结果 | 边界与证据 |
|---|---|---|
| 默认关闭 | 缺区块、`enabled="true"` 都未启用，严格布尔真才允许。已暂停或已锁存时，调用扫钱助手均无申购。 | [bot/config/settings.example.yaml 99–114](../bot/config/settings.example.yaml#L99-L114) `simple_earn_auto_sweep`、[bot/runner.py 175–177](../bot/runner.py#L175-L177) `SopBotEngine.__init__`、[bot/runner.py 589–604](../bot/runner.py#L589-L604) `_is_simple_earn_auto_sweep_active`。未查看 VPS 文件。 |
| 四候选与核心关闭 | 四候选延迟赎回只提交一笔 988.62，后续未买入。关闭核心后，单个合格卫星仍可预赎 132.43 并模拟买入 1.5 股。 | [bot/runner.py 1124–1159](../bot/runner.py#L1124-L1159) `run_pre_open_earn_redeem`、[bot/runner.py 2621–2641](../bot/runner.py#L2621-L2641) `run_market_open`。串行日上限 100 只赎一次。并行反例见 B10。 |
| 局部防线 | 旧或空操作号不能清除新意图。余额超额移动、历史先到而钱包未变时拒绝结案。活期总额 900 与直查 0 矛盾时不申购。真实可信回撤触线、试运行再锁存条件成立时拒绝预赎。 | [bot/runner.py 637–655](../bot/runner.py#L637-L655) `_cas_update_pending_earn_op`、[bot/runner.py 769–813](../bot/runner.py#L769-L813) `_verify_earn_op_balance_converged`、[bot/runner.py 952–997](../bot/runner.py#L952-L997) `_authorized_earn_subscribe_room`、[bot/runner.py 1153–1159](../bot/runner.py#L1153-L1159) `run_pre_open_earn_redeem`。 |
| 现有 pytest | 本轮独立实跑 `19 passed in 0.26s`。自动扫钱 4、股票适配器 5、筛选器 6、H1 与账本 2、滑点与派息 2。 | 扫钱测试文件共 23 项，19 项依赖临时路径，本轮未执行。新加 8 项中直接运行了 [bot/tests/test_simple_earn_auto_sweep.py 1100–1125](../bot/tests/test_simple_earn_auto_sweep.py#L1100-L1125) 的 B07。内存回放单列，不计为 pytest 通过数。 |
| 关键漏测 | 账本实验主要覆盖主同步入口，止损试验在首次退出仍占用登记时检查，预算用例仅调用单笔适配器，全平用例在买单提交前打断。 | [bot/tests/test_simple_earn_auto_sweep.py 1032–1097](../bot/tests/test_simple_earn_auto_sweep.py#L1032-L1097)、[bot/tests/test_simple_earn_auto_sweep.py 1128–1224](../bot/tests/test_simple_earn_auto_sweep.py#L1128-L1224)、[bot/tests/test_simple_earn_auto_sweep.py 1227–1245](../bot/tests/test_simple_earn_auto_sweep.py#L1227-L1245)。应加入 1.2 的跨函数场景并断言最后状态。 |
| 综合用例 | 用例直接传 `expected_wallet` 测试查单，实际有号对账入口没传。额度只验证现存余额矛盾，预检超时只模拟申购产品读取，坏行只传 `[None]`。 | [bot/tests/test_simple_earn_auto_sweep.py 1249–1327](../bot/tests/test_simple_earn_auto_sweep.py#L1249-L1327)、[bot/tests/test_simple_earn_auto_sweep.py 1330–1378](../bot/tests/test_simple_earn_auto_sweep.py#L1330-L1378)。增加真实引擎到适配器的参数断言，分别注入缺键字典、数字异常、总数变化及并发日额度。 |

**重新评审条件**　先验证未决买卖单占用、全平承诺、余额可信基线与主账份额四类阻断风险。分别覆盖无损失的资金移动和真实损失越线，避免通过长期关闭风控来消除误报。启用自动生息之前，还需验证交易状态、限额、未发送与已发未知的区分、微额中断恢复和产品门槛。

<a id="micro"></a>

## 四、给 `verify_simple_earn_micro.py` 的 2 USDC 补充观察项

**本轮仅注入模拟适配器执行校验逻辑，未启动实盘脚本。** 以下为修复后在获得独立授权的微额验证中需要留存的脱敏证据。不要记录密钥、签名、完整请求地址或凭据。

| 观察时点 | 必查字段与预期 | 如何判断 |
|---|---|---|
| 请求前 | [bot/verify_simple_earn_micro.py 30–65](../bot/verify_simple_earn_micro.py#L30-L65) `validate_micro_amount`、`validate_micro_asset`、`validate_wait_sec` 和 [bot/verify_simple_earn_micro.py 205–246](../bot/verify_simple_earn_micro.py#L205-L246) `run_micro_verification`。限定 USDC，向下取两位后的允许范围 0.10 至 5.00，本次目标 2.00。权限字段 `checked=true`、`enableWithdrawals=false`、`enableSpotAndMarginTrading=true` 均须为布尔值。 | 依据[币安活期产品接口](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)，核对 USDC、USDC001、`PURCHASING`、可购可赎、未售罄、最低额不高于 2、个人剩余额度不低于 2。记录 `collateralAmount` 和可赎余额。个人剩余申购额不能证明可快速赎回。 |
| 申购受理 | [bot/exchange/binance_equity_spot.py 328–346](../bot/exchange/binance_equity_spot.py#L328-L346) `_signed_request`、[bot/exchange/binance_equity_spot.py 1127–1157](../bot/exchange/binance_equity_spot.py#L1127-L1157) `subscribe_simple_earn_flexible`。`productId=USDC001`、`amount=2.00`、`sourceAccount=FUND`、`autoSubscribe=false`，响应 `success=true` 且 `purchaseId` 非空。 | [接口通用规范](https://developers.binance.com/en/docs/products/simple-earn/general-info)允许 POST 携带查询参数。代码对含 `timestamp`、`recvWindow` 的编码串计算 HMAC-SHA256。两位小数是本地策略，只有真实回执能确认该账户本次接受。 |
| 申购完成 | [bot/verify_simple_earn_micro.py 128–160](../bot/verify_simple_earn_micro.py#L128-L160) `_verify_history_record_strict`、[bot/verify_simple_earn_micro.py 260–293](../bot/verify_simple_earn_micro.py#L260-L293) `run_micro_verification`。核对 `subscriptionRecord` 同一业务号、时间、资产、产品、金额 2.00、`SUCCESS`、`sourceAccount=FUNDING`，若有 `amtFromSpot` 则为零。 | Funding 可用减少 2，活期总额增加 2。中间时点也要核对 Spot、冻结、未交割和抵押不变。脚本金额容差 0.005。所有比较先拒绝缺失及非有限值。 |
| 赎回及到账 | [bot/exchange/binance_equity_spot.py 1219–1251](../bot/exchange/binance_equity_spot.py#L1219-L1251) `redeem_simple_earn_flexible` 和 [bot/verify_simple_earn_micro.py 295–350](../bot/verify_simple_earn_micro.py#L295-L350) `run_micro_verification`。只按 `amount=2.00`、`destAccount=FUND` 赎回。定额路径省略 `redeemAll`，按[官方申赎字段](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)默认为假。 | `success=true` 且 `redeemId` 非空。查 `redemptionRecord`，业务号、USDC、`projectId` 或等价产品号、时间、金额、`destAccount=FUNDING`、`PAID` 全部匹配。受理与实际到账分别记录，确认 Funding 和 Earn 均恢复。 |
| 流水与净值 | [bot/verify_simple_earn_micro.py 163–177](../bot/verify_simple_earn_micro.py#L163-L177) `_fetch_flow_ids_strict`、`run_micro_verification`，[bot/verify_simple_earn_micro.py 356–365](../bot/verify_simple_earn_micro.py#L356-L365) `run_micro_verification`、[bot/verify_simple_earn_micro.py 392–406](../bot/verify_simple_earn_micro.py#L392-L406) `main`。逐路核对子账户划转、充值、提现的完整性与新增业务号。函数默认复查延迟 0 秒，命令行默认 3 秒。 | 确认期间无其他交易干扰。缺字段即待核验。短期无新增 ID 不能证明后续没有延迟入账。另查净本金、份额、峰值、在途记录、最后可信余额及冷却时间，脚本自身不验证主引擎并发。 |
| 后续奖励 | [bot/exchange/binance_equity_spot.py 1357–1361](../bot/exchange/binance_equity_spot.py#L1357-L1361) `get_account_snapshot`、[bot/exchange/binance_equity_spot.py 1712–1754](../bot/exchange/binance_equity_spot.py#L1712-L1754) `get_passive_yield_records`。按[币安活期收益说明](https://www.binance.com/en-GB/earn-faq/dark/simple-earn/abc)，实时收益累积到 Earn，适用的阶梯奖励发至 Spot。 | 核对产品实际奖励类型及落点，Spot 闲置稳定币超过 5 可能持续告警。确认奖励只入账一次。短时往返不能证明日额度、未来到账速度或股票 T+1 结算行为。 |
| 任意中断 | 记录最后阶段、发起时间、产品、金额、已知业务号。`-1006`、`-1007`、5xx、传输中断均先按未知结果处置，参见[错误码](https://developers.binance.com/en/docs/products/simple-earn/error-code)及[通用规范](https://developers.binance.com/en/docs/products/simple-earn/general-info)。 | 若申购已成、赎回未确认，2 USDC 可能仍在活期。先只读查询两类历史及三处钱包，必要时等记录完整。不得凭脚本退出或单侧余额自行重跑、重复赎回或清除未决标记。 |

**四审维持 No-Go。** 一笔真实微额往返即使成功，也只能证明该笔请求与回执。组合预算、全平与熔断保护必须独立通过上述故障回放。
