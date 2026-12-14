# 美股 Simple Earn 第五轮验收准备交接单

**2026 年 12 月 14 日　｜　基线 `0d47aa9`　｜　已完成基线回放，尚未验收开发中的第五轮**

[固定验收契约](01_SPEC.md) · [复查填报表](03_AUDIT_R5_TEMPLATE.md) · [独立回放器](04_REPLAY.md) · [文件摘要](05_SHA256.txt)

## 一、交付与边界

| 文件 | 作用 |
|---|---|
| `01_SPEC.md` | 冻结十条安全约束、四批范围、B01–B27 判据、四组人工核验和归因规则 |
| `02_HANDOFF.md` | 保存基线命令、原始输出及覆盖限制 |
| `03_AUDIT_R5_TEMPLATE.md` | 分开登记固定验收、人工复查、探索性发现和上线裁决 |
| `04_REPLAY.md` | 内嵌 Python 回放器，使用 Git 对象与只读隔离执行，按样例自动对比基线 |
| `05_SHA256.txt` | 记录契约和回放器的 SHA-256，读取文本时将行尾统一为 LF |

| 核验点 | 本次事实 |
|---|---|
| 基线 | `git rev-parse HEAD` 返回 `0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3`。未提交的业务文件与项目测试正在变化，未读取其内容作为本轮验收依据。未切换、暂存、提交或回退任何开发文件。 |
| 环境 | Windows PowerShell 工作区，项目虚拟环境 Python 3.12.10，独立进程、禁字节码、模拟传输与内存状态。首次隔离调试识别到 urllib3 的 IPv6 回环能力探测，正式回放对该探测返回不可用。 |
| 输出 | 两次正式运行分别指定完整哈希和短哈希，打印的目标哈希相同，整段输出一致。基线有意保留已知反例，返回 1 符合预期。 |
| 覆盖 | 70 个样例跨 26 个 B 编号。通过 40 个，失败 30 个，待核 0 个。失败分属 16 个编号，另有 B26 文档人工项。四审归档的 17 个未关闭编号未被重复计数。 |
| 证据限制 | 这些为独立场景回放，未执行项目全套 pytest。没有接入 SQLite、交易所、VPS 或真实账号，没有执行真实微额申赎或股票委托。模拟发送失败、并发、余额旧读和畸形字段仅证明处理路径。 |
| 第五轮使用 | 使用交付哈希原样回放，将结果填入模板副本。M01–M04 必须结合目标源码重新判断。脚本内存层没有证明磁盘原子性、断电恢复或正常交易所响应的频率。 |

## 二、基线统计

| 批次 | B 编号数 | 自动样例 | 通过 | 失败 | 有失败样例的编号 |
|---|---:|---:|---:|---:|---|
| 一 | 4 | 15 | 7 | 8 | B08、B09、B11 |
| 二 | 8 | 19 | 10 | 9 | B01、B03、B07、B14、B15 |
| 三 | 11 | 21 | 10 | 11 | B05、B06、B10、B12、B18、B25 |
| 四 | 4 | 15 | 13 | 2 | B19、B20 |
| 合计 | 27 | 70 | 40 | 30 | 16 个，另有 B26 人工项 |

| 对照 | 已观测结果 | 解释 |
|---|---|---|
| 三审原场景 | 7 个 R3 样例全部通过 | 七个原始复现的修复成果独立保留 |
| 挂单与灰度 | B09-R3 首档只下一单，B09-01 两标的同时未决为 1,150.22275 | 观察限价名义额，未假定两单都成交 |
| 全平 | B11-R3 报价中打断成功，B11-01 显示已暂停后新增 QQQ | 两个时点各有证据 |
| 账本 | B14-01 误报 49.9% 回撤。B01-C 可信持仓下跌 40% 被正常识别 | 真实回撤对照避免把关闭熔断当成修复 |
| 收益及微额 | B19-C 完整往返通过，B19-01 缺金额仍返回成功。B22-C 仅验证纯匹配函数 | 流水缺项异常与看板 SQL 分开验收 |
| 文档 B26 | 四审状态沿用 P2，见[四审第 77 行](../专项审计_美股Simple_Earn_20261214_0d47aa9/美股Simple_Earn_四审独立复查报告_0d47aa9.md#L77) | 需在第五轮重读手册和声明，自动回放没有替代人工判定 |

## 三、实测命令与原始输出

从仓库根目录运行。第二次仅将 `$revision` 设成 `'0d47aa9'`。未将测试输出重定向到业务目录。

~~~powershell
$folder = '.\专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9'
$revision = '0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3'
$replay = Join-Path $folder '04_REPLAY.md'
& .\bot\.venv\Scripts\python.exe -I -B -X utf8 -c "import sys,pathlib;exec(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8').split('~~~python',1)[1].split('~~~',1)[0])" $replay $revision
Write-Output "验收退出码 $LASTEXITCODE"
~~~

~~~text
目标 0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3 ｜冻结夹具 0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3
失败 B01-01 I02 买单前流水降级 ｜ ([True], [('QQQUSDT', 'BUY', 'LIMIT', 1.997, 500.75)])
通过 B01-C I02 可信持仓价格下跌 40% 仍能触发熔断 ｜ ((5000.0, 1.0, False, False), (3000.0, 1.0, False, True))
通过 B01-R3 I02 定仓读取降级 ｜ (4, [])
通过 B02-C I02 试运行在途不重复锁存 ｜ ((20.0, 1.0, True, False), 0)
失败 B03-01 I01 已结案后钱包旧读 ｜ ([20.0, 4980.0], 1.996, 5000.0, 49.9, True)
失败 B03-02 I01 钱包先到后双侧收敛 ｜ ((9000.0, 1.0, True, False), (5000.0, 1.0, True, False))
通过 B03-R3 I01 申购穿过看门狗读取 ｜ ([20.0, 4980.0], 1.0, 0.0, False)
通过 B04-C I06 异常回执分类与请求次数 ｜ [(504, -1007, 1, True), (500, -1006, 1, True), (500, -1021, 1, True), (400, -6005, 1, False), (504, -1007, 1, True), (500, -1006, 1, True), (500, -1021, 1, True), (400, -6005, 1, False)]
失败 B05-01 I06 已知号金额错 ｜ ('known_wrong_amount', True, True)
失败 B05-02 I06 已知号钱包和金额错 ｜ ('known_wrong_wallet', True, True)
失败 B05-03 I06 无业务号且历史缺号 ｜ ('missing_id', True, True)
通过 B05-C I06 匹配正确结案对照 ｜ ('ok', True, True)
失败 B06-01 I07 赎回发送前查询超时 ｜ ([], 'SENT_UNKNOWN', False)
失败 B07-01 I09 换适配器保留账本首次空读 ｜ ((20.0, 1.0, False, True), True)
失败 B07-02 I02 活期连续分段下跌 ｜ [(5000.0, 1.0, False, False), (4320.0, 1.0, False, False), (3720.0, 1.0, False, False), (3220.0, 1.0, False, True)]
通过 B07-R3 I02 突降连续读取不自动恢复 ｜ [(20.0, 1.0, True, False), (20.0, 1.0, True, False), (20.0, 1.0, True, False), (3000.0, 1.0, True, False), (3000.0, 1.0, True, False), (3000.0, 1.0, True, False)]
失败 B08-01 I05 正盘撤单未终结 ｜ [('NVDAUSDT', 'SELL', 'LIMIT', 5.0, 99.85), ('NVDAUSDT', 'SELL', 'MARKET', 5.0, None)]
失败 B08-02 I05 延长时段撤单未终结 ｜ [('NVDAUSDT', 'SELL', 'LIMIT', 5.0, 99.5), ('NVDAUSDT', 'SELL', 'LIMIT', 5.0, 98.5)]
失败 B08-03 I05 止损先完成后全平继续 ｜ ([('MainThread', 'NVDAUSDT', 5.0), ('flatten', 'NVDAUSDT', 5.0)], [{'symbol': 'NVDAUSDT', 'reason': 'no position'}])
通过 B08-04 I10 开盘末次读取锁探针 ｜ ('150ms', True)
失败 B08-05 I10 盘后末次读取锁探针 ｜ ('150ms', False)
通过 B08-R3 I05 止损执行中全平 ｜ [('guard', 'NVDAUSDT', 5.0)]
失败 B09-01 I03 NVDA 未决后 QQQ 再平衡 ｜ ([('NVDA', 1.5, 100.15), ('QQQ', 1.997, 500.75)], '1150.22275')
通过 B09-C I03 无未决时正常买入 ｜ [998.5]
通过 B09-R3 I03 首档未决不补第二档 ｜ [(1.997, 500.75)]
失败 B10-01 I03 两线程共用当日额度 ｜ ([100.0, 100.0], Decimal('100.00'))
通过 B10-C I03 串行两次不透支当日额度 ｜ ([100.0], Decimal('100.00'))
失败 B11-01 I04 查单中全平后成交 ｜ ({'closed': [], 'failed': [], 'paused': True}, [('QQQUSDT', 'BUY', 'LIMIT', 1.997, 500.75)], ['QQQUSDT'])
失败 B11-02 I04 赎回预检中确认暂停 ｜ (['990.43'], 'FAILED', True)
失败 B11-03 I04 空仓有挂单时全平指令 ｜ ('FLATTEN_EMPTY', False, 0)
通过 B11-C I04 已有持仓正常全平 ｜ ({'closed': [{'symbol': 'NVDAUSDT', 'qty': 5.0, 'exit_price': 100.0, 'net_r': 0.0, 'net_pct': 0.0}], 'failed': [], 'paused': True}, {'NVDAUSDT': 0.0})
通过 B11-R3 I04 报价中全平 ｜ (True, [], [])
失败 B12-01 I02 非整数宏观值 ｜ ('{"regime":2.9}', (2, 1.0), [990.43])
失败 B12-02 I02 布尔宏观值 ｜ ('{"regime":true}', (1, 0.5), [486.17])
通过 B12-03 I02 宏观语法损坏 ｜ ('{', (-99, 0.0), [])
失败 B12-04 I02 仅有零流动性候选 ｜ ([132.43], [{'symbol': 'NVDAUSDT', 'reason': '24H成交额不足(0.00M < 5M)'}])
通过 B13-C I03 重复盘后及待开队列保护 ｜ [0, 0, 1]
失败 B14-01 I08 手工入金跨越申购 ｜ ([20.0, 5080.0], 2.016, 5049.603174603175, 49.9, True)
失败 B14-02 I08 手工非有限金额 ｜ ('WITHDRAW', nan, 1e-08)
通过 B14-R3 I08 暂挂入金与官方同批去重 ｜ ('DEPOSIT_QUEUED', 7000.0, ['SUB:123'])
失败 B15-01 I08 提现缺金额 ｜ (False, 0.6, True, 5000.0, 3000.0, 40.0)
失败 B15-02 I08 提现非有限金额 ｜ (False, 300000000000.0, False, nan, 3000.0)
通过 B15-03 I08 提现空元素 ｜ (True, 0.6, False, 5000.0, 5000.0)
通过 B15-C I08 正常提现折算对照 ｜ (False, 1.0, False, 3000.0, 3000.0)
通过 B16-C I03 股票计价仅使用 USDC ｜ ([19.95], True)
通过 B17-C I06 权限、缺省、暂停及熔断 ｜ (True, False, [False, False, False, False])
失败 B18-01 I06 产品最低额 100 拟申购 80 ｜ ('amount_below_product_min(100.00)', [{'productId': 'USDC001', 'amount': '80.00', 'sourceAccount': 'FUND', 'autoSubscribe': 'false'}])
通过 B18-C I06 产品最低额等于拟申购额 ｜ ['80.00']
失败 B19-01 I06 微额回程流水缺金额 ｜ ('bad_dict', True, {'f': 100, 'e': 0, 'sub': 1, 'red': 1}, '')
通过 B19-02 I06 错误金额 ｜ ('bad', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscri')
通过 B19-03 I06 错误钱包 ｜ ('wallet', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscri')
通过 B19-04 I06 冻结额变化 ｜ ('locked', False, {'f': 100, 'e': 0, 'sub': 1, 'red': 1}, 'RuntimeError [中断恢复指引] 阶段=赎回终态与全字段回归核验, purchaseId=10, redeemId=20, 金额 2.00 USDC，请先查询 subsc')
通过 B19-05 I06 缺产品号 ｜ ('no_pid', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscri')
通过 B19-06 I06 非有限金额 ｜ ('nan', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscri')
通过 B19-07 I06 流水行为空 ｜ ('badrow', False, {'f': 100, 'e': 0, 'sub': 0, 'red': 0}, 'RuntimeError 外部资金流水查询存在部分/全部失败 (last_flow_fetch_had_error=True)，拒绝假通过！')
通过 B19-08 I06 中途现货异常 ｜ ('spot_mid', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscri')
通过 B19-09 I06 非有限未结算额 ｜ ('nan_unsettled', False, {'f': 100, 'e': 0, 'sub': 1, 'red': 1}, 'RuntimeError [中断恢复指引] 阶段=赎回终态与全字段回归核验, purchaseId=10, redeemId=20, 金额 2.00 USDC，请先查询 subsc')
通过 B19-10 I06 流水返回错误结构 ｜ ('badflow', False, {'f': 100, 'e': 0, 'sub': 0, 'red': 0}, 'RuntimeError 外部资金流水查询存在部分/全部失败 (last_flow_fetch_had_error=True)，拒绝假通过！')
通过 B19-C I06 微额正常往返对照 ｜ ('ok', True, {'f': 100, 'e': 0, 'sub': 1, 'red': 1}, '')
失败 B20-01 I06 申购受理回包前中断 ｜ ('key', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'KeyboardInterrupt ')
通过 B20-02 I06 赎回预检异常 ｜ ('innerfail', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'RuntimeError [中断恢复指引] 阶段=发起定额赎回, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscripti')
通过 B20-03 I06 赎回结果未知 ｜ ('unknown', False, {'f': 100, 'e': 0, 'sub': 1, 'red': 1}, 'RuntimeError [中断恢复指引] 阶段=发起定额赎回, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscripti')
通过 B21-C I08 缓存命中不推进收益游标 ｜ (1, 1, 0)
通过 B22-C I08 收益匹配纯函数与歧义 ｜ ({'id': 2, 'yield_date': '2026-12-14', 'amount_usdt': 0.02}, None)
通过 B23-C I09 同批结案与重建冷却 ｜ (1, True, 1, ['simple_earn_consumed_biz_ids_json', 'simple_earn_op_epoch', 'simple_earn_pending_op_json', 'simple_earn_reverse_cooldown_until_ms'])
通过 B24-C I01 分币意图和发送一致 ｜ ([50.02], [('990.43', '990.43')])
失败 B25-01 I06 历史另一行时间缺失 ｜ ('incomplete_dict', True, True)
通过 B25-02 I06 缺页固定总数 ｜ ('cut', False, False)
失败 B25-03 I06 翻页总数从 205 降到 101 ｜ (True, True, 2)
通过 B27-C 范围 五股合成行情及标的池唯一 ｜ (34, 34, 'PANW SHOP ACN REGN SPOT')
合计 70 {'通过': 40, '失败': 30, '待核': 0} ｜有失败样例的编号 B01,B03,B05,B06,B07,B08,B09,B10,B11,B12,B14,B15,B18,B19,B20,B25
保持通过 40 B01-C,B01-R3,B02-C,B03-R3,B04-C,B05-C,B07-R3,B08-04,B08-R3,B09-C,B09-R3,B10-C,B11-C,B11-R3,B12-03,B13-C,B14-R3,B15-03,B15-C,B16-C,B17-C,B18-C,B19-02,B19-03,B19-04,B19-05,B19-06,B19-07,B19-08,B19-09,B19-10,B19-C,B20-02,B20-03,B21-C,B22-C,B23-C,B24-C,B25-02,B27-C
转为通过 0 无
仍失败 30 B01-01,B03-01,B03-02,B05-01,B05-02,B05-03,B06-01,B07-01,B07-02,B08-01,B08-02,B08-03,B08-05,B09-01,B10-01,B11-01,B11-02,B11-03,B12-01,B12-02,B12-04,B14-01,B14-02,B15-01,B15-02,B18-01,B19-01,B20-01,B25-01,B25-03
疑似回归 0 无
待核 0 无
验收退出码 1
~~~

## 四、冻结件摘要

~~~text
87e6ac412143e33fc8f750253f61efa8267c70b4ff5701c37a47937388000e3e 01_SPEC.md
62b90552cef177851a96cc0ed1d2dffed4d7b04ca9cce8c8dde5ebb2cd6c46d6 04_REPLAY.md
~~~

完整哈希与短哈希两次结果对应同一提交。执行环境变化、用例异常、核验标记未到达和不兼容均需独立说明，不能删除失败记录后重新统计。
