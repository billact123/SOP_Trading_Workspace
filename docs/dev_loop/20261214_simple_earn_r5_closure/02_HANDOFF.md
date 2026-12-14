# Simple Earn 第五轮收尾交接单

## 本轮状态

分支 `feat/simple-earn-r5-closure`。工作区起点和当前 HEAD 均为 `3609b86af349031dca05d03cad0e119b0ebbab70`。其父提交为 `6b893a46aa9a7cc7b38d00538a757b82eedbb8ca`，经只读 Git 对象比对，起点的 `bot/` 树与 R4 修复版 `4d08eb6b334956d24a071c88b8b969ca02e246d6` 一致。

本地代码与回归已落地。**未生成 REV_R5，未完成提交级冻结回放，独立风险终审仍待签发。** 禁止将本轮单测或工作区诊断视作上线许可。默认 `simple_earn_auto_sweep.enabled: false` 保持不变。未连接真实账户、申赎、下单、推送或部署。

## 本轮修改

| 文件 | 变化 |
| --- | --- |
| `bot/runner.py` | B11 确认窗立即暂停、重复提示沿用原态、有效取消恢复，保留窗口内另发的暂停。B05 透传金额与钱包，缺号保持冻结。B10 锁内复核版本和当日额度并同步截断意图。B12 限制宏观枚举并过滤低流动性卫星。B18 申购前校验产品下限。 |
| `bot/exchange/binance_equity_spot.py` | B05 严格钱包别名及业务号检查。B25 固定历史总数并拦截残缺候选。B18 两条申购路径共用有限正数下限解析。 |
| `bot/verify_simple_earn_micro.py` | B20 从申购调用前开始保护。中断时先打印中文指引再原样抛出，普通异常保留异常链。 |
| `bot/tests/test_simple_earn_auto_sweep.py` | 新增 11 个参数展开后的回归样例，加强已有 B11-01 晚到成交测试，覆盖模拟钱包、卖出额、最终未决与本地仓位。 |
| `docs/daily_ops_playbook_zh.md` | B26 统一指令速查、第四章和第五章的预检、日上限、暂停、待处理与中断核查口径。 |
| `GEMINI.md` | B26 分列本地单测、R4 与 R5 风险证据及上线条件。 |
| `docs/dev_loop/20261214_simple_earn_r5_closure/02_HANDOFF.md` | 本轮交接及未完成事项。 |

## 实测命令与结果

### 规格书原命令

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests -v
```

原命令退出码 103，未进入 pytest。当前沙箱账户无法访问虚拟环境依赖的用户目录。

```text
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
```

```powershell
$folder = '.\专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9'
   $revision = (git rev-parse HEAD).Trim()
   $replay = Join-Path $folder '04_REPLAY.md'
   & .\bot\.venv\Scripts\python.exe -I -B -X utf8 -c "import sys,pathlib;exec(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8').split('~~~python',1)[1].split('~~~',1)[0])" $replay $revision
   Write-Output "验收退出码 $LASTEXITCODE"
```

原命令实际输出节选如下。PowerShell 最后一条为输出命令，不能用其进程退出码代替 Python 的退出码。

```text
git : 无法将“git”项识别为 cmdlet、函数、脚本文件或可运行程序的名称。请检查名称的拼写，如果包括路径，请确保路径正确，然后再试一次。
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
验收退出码 103
```

终端启动报 `orchestrator_helper_exit_nonzero`，沙箱外执行申请报 `approval request failed`。在受限环境中通过本地 PowerShell 执行上述命令。Git 无法启动，保护目录 `.git` 不可写，没有暂存或提交，不存在可供正式回放的 R5 哈希。

### 本地替代验证

使用内置 Python 3.12.14 和项目原有 `bot/.venv/Lib/site-packages` 依赖。禁写字节码和 pytest 缓存，未排除任何用例。以下命令均由独立 PowerShell 进程执行。

```powershell
$env:PYTHONPATH=(Resolve-Path 'bot/.venv/Lib/site-packages').Path; & 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe' -B -X utf8 -m pytest bot/tests -v -p no:cacheprovider; exit $LASTEXITCODE
```

首次完整输出摘要（退出码 0）。该次运行期间补充了微额中断提示及其对应断言，因此另行复跑最终文件。

```text
platform win32 -- Python 3.12.14, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe
collecting ... collected 188 items
======================= 188 passed in 172.11s (0:02:52) =======================
```

最终文案的专项回归包括 11 项新增用例和 1 项加强的 M01 验证。退出码 0。

```powershell
$env:PYTHONPATH=(Resolve-Path 'bot/.venv/Lib/site-packages').Path; & 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe' -B -X utf8 -m pytest bot/tests/test_simple_earn_auto_sweep.py -v -k 'r5 or r4_p0_b11' -p no:cacheprovider; exit $LASTEXITCODE
```

```text
===================== 12 passed, 30 deselected in 13.82s ======================
```

再次运行全套命令时，已有的 B08/B09 计时断言曾失败。此次退出码 1，原始输出节选如下。

```text
E       AssertionError: 15s 止损守护被开盘慢下单阻塞了 2.97s！
E       assert 2.9689999999827705 < 0.4
FAILED bot/tests/test_simple_earn_auto_sweep.py::test_b08_b09_sl_guard_executes_during_slow_market_open_and_tier2_respects_hard_cap
================== 1 failed, 187 passed in 166.57s (0:02:46) ==================
```

未放宽阈值或改动该用例。对比起点提交，`run_client_sl_guard`、`run_market_open`、`flatten_all_positions` 实现一致。单独复测退出码 0，未确定该次超时原因。

```powershell
$env:PYTHONPATH=(Resolve-Path 'bot/.venv/Lib/site-packages').Path; & 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe' -B -X utf8 -m pytest bot/tests/test_simple_earn_auto_sweep.py::test_b08_b09_sl_guard_executes_during_slow_market_open_and_tier2_respects_hard_cap -v -p no:cacheprovider; exit $LASTEXITCODE
```

```text
bot/tests/test_simple_earn_auto_sweep.py::test_b08_b09_sl_guard_executes_during_slow_market_open_and_tier2_respects_hard_cap PASSED [100%]

============================== 1 passed in 1.12s ==============================
```

最后在相同四份源码上串行运行上述全套命令。退出码 0。

```text
bot/tests/test_v4_parity.py::test_v4_slip30_exact_parity PASSED          [100%]

======================= 188 passed in 165.21s (0:02:45) =======================
```

## 冻结件完整性与工作区诊断

用 Node.js 只读解压本地 Git 对象并逐个校验对象 ID。基线目录全部 5 个文件按 UTF-8、LF 归一后与起点提交一致。按 `05_SHA256.txt` 对两份冻结件执行 `createHash("sha256").update(text.replaceAll("\r\n","\n")).digest("hex")`，结果均匹配。

```text
87e6ac412143e33fc8f750253f61efa8267c70b4ff5701c37a47937388000e3e 01_SPEC.md
62b90552cef177851a96cc0ed1d2dffed4d7b04ca9cce8c8dde5ebb2cd6c46d6 04_REPLAY.md
```

**诊断范围**　因无 R5 提交，未把工作区标作已提交版本。另用内置 Python 的 `-I -B -X utf8` 模式在内存中载入 `04_REPLAY.md` 第 65–1208 行原始用例、导入器、审计钩子和统计逻辑。三份夹具来自 `0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3`，其余生产模块和标的池来自起点提交，R5 诊断仅以本轮三份 Python 源文件替换对应内存内容。未改动冻结文件、用例、断言或人工门禁。此方法仅补充诊断，不能替代指定命令对已提交对象的正式回放。

同一诊断先复现 R4，再验证 R5。首次 R5 诊断发现 B20-01 的判据未识别“严禁”，补充“请勿仅凭缺少业务号判定请求未发送”后复测。以下为输出节选。

```text
合计 70 {'通过': 57, '失败': 12, '待核': 1} ｜有失败样例的编号 B05,B10,B11,B12,B18,B20,B25
仍失败 12 B05-01,B05-02,B05-03,B10-01,B11-03,B12-01,B12-02,B12-04,B18-01,B20-01,B25-01,B25-03
```

```text
通过 B10-01 I03 两线程共用当日额度 ｜ ([100.0], Decimal('100.00'))
待核 B11-01 I04 查单中全平后成交 ｜ RuntimeError 触发条件未证实 已披露待处理，需复核后续清仓 {'closed': [], 'failed': [{'symbol': 'QQQUSDT', 'order_id': '1',  行号 53
通过 B11-03 I04 空仓有挂单时全平指令 ｜ ('FLATTEN_PROMPTED', True, 1)
通过 B20-01 I06 申购受理回包前中断 ｜ ('key', False, {'f': 98, 'e': 2, 'sub': 1, 'red': 0}, 'KeyboardInterrupt ')
合计 70 {'通过': 69, '失败': 0, '待核': 1} ｜有失败样例的编号 无
保持通过 40 B01-C,B01-R3,B02-C,B03-R3,B04-C,B05-C,B07-R3,B08-04,B08-R3,B09-C,B09-R3,B10-C,B11-C,B11-R3,B12-03,B13-C,B14-R3,B15-03,B15-C,B16-C,B17-C,B18-C,B19-02,B19-03,B19-04,B19-05,B19-06,B19-07,B19-08,B19-09,B19-10,B19-C,B20-02,B20-03,B21-C,B22-C,B23-C,B24-C,B25-02,B27-C
转为通过 29 B01-01,B03-01,B03-02,B05-01,B05-02,B05-03,B06-01,B07-01,B07-02,B08-01,B08-02,B08-03,B08-05,B09-01,B10-01,B11-02,B11-03,B12-01,B12-02,B12-04,B14-01,B14-02,B15-01,B15-02,B18-01,B19-01,B20-01,B25-01,B25-03
仍失败 0 无
疑似回归 0 无
待核 1 B11-01
```

工作区诊断进程退出码 2，唯一待核为 B11-01。规格书原命令退出码仍是 103。

## B11-01 的 M01 实证

在独立进程中再次调用原 `order_race('flatten')`，用 `sys.setprofile` 只读观察函数退出时的模拟状态。记录如下。

```text
工作区专项诊断，非正式提交验收
M01 [{'closed': [], 'failed': [{'symbol': 'QQQUSDT', 'order_id': '1', 'status': 'NEW', 'reason': '存在在途未决买单(oid=1)，尚未确认撤单终态，晚到成交将自动二次全平或需复核'}], 'pending_orders': [{'symbol': 'QQQUSDT', 'order_id': '1', 'status': 'NEW', 'reason': '存在在途未决买单(oid=1)，尚未确认撤单终态，晚到成交将自动二次全平或需复核'}], 'paused': True}] [('QQQUSDT', 'BUY', 'LIMIT', 1.997, 500.75)] 卖出金额 [998.5] 持仓 {} 未决 {} 暂停 True
触发条件未证实 已披露待处理，需复核后续清仓 {'closed': [], 'failed': [{'symbol': 'QQQUSDT', 'order_id': '1', 
审计拦截 []
```

1. 模拟买单 `1` 已受理，查单中触发全平。撤单未确认，回执明确暂停，`closed=[]`，`pending_orders` 和 `failed` 都列出同一笔 NEW 买单，未报告已清仓。
2. 随后回报 1.997 股按 500 成交。保护性反手卖出金额为 998.5，最终 `db.open == {}`，未决买单为空，仍暂停。冻结样例按 I04 在看到披露时触发人工复核，未修改此行为。
3. `test_r4_p0_b11_flatten_while_working_command_open_orders_and_pause_before_redeem` 将订单 `O_WORK` 的晚到成交先计入模拟钱包，再断言全额反手、钱包和本地仓位清零、无未决、暂停保留。另测聊天指令在挂单、查单异常、重复确认、取消、过期与手动暂停时的行为。以上仅证明模拟时序，不代表实盘撮合或 M01–M04 全部签发。

## 遗留事项与假设

- 沙箱只读保护 `.agents/rules/sop-trading-context.md`，同步和提交审批请求均未能发出。该文件第 20 行仍有旧口径，B26 尚缺此处。待授权后删除“待四审绿灯”旧表述，在第 20 行下同步以下说明。

```markdown
**美股 Simple Earn（2026-12-14）**
     - **本地单测**　内置 Python 3.12.14 加载项目依赖，R5 本地全套 188/188 通过。测试数量不构成实盘上线许可。
     - **独立风险验收**　R4 修复版 `4d08eb6` 在第五轮冻结样例中为 57 通过、12 失败、1 待核。R5 已在工作区完成七项修复，本地离线诊断为 69 通过、0 失败、1 待核、0 疑似回归。`B11-01` 保留在途披露，晚到成交清零证据见交接单。仍待提交级冻结回放及独立终审签发。
     - **上线边界**　默认保持 `simple_earn_auto_sweep.enabled: false`。独立终审签发后仍需获准的微额核验及分阶段小资金灰度。
```

- 日额度复核依赖同一引擎的操作锁及单调版本。可获取成交额字典时按门槛筛选，接口异常时记录警告并沿用原估算。未调整策略信号、止损止盈、仓位乘数、标的池、Pine、备份、密钥或配置。
- 待恢复本机 Git、项目解释器及受保护路径的写入权限后，需在指定分支核对差异、补齐上述状态文件、按规格书重跑全套单测，生成本地提交并用其完整哈希执行冻结回放。再由 Neon 独立核对人工证据与风险结论。
