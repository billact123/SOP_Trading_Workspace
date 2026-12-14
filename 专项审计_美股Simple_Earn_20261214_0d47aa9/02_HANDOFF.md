# 美股 Simple Earn 第四轮独立审计交接单

2026 年 12 月 14 日　·　[四审报告](美股Simple_Earn_四审独立复查报告_0d47aa9.md)　·　[三审回放原件](../专项审计_美股Simple_Earn_20261214_4aeaccc/02_HANDOFF.md)

## 一、交付及复查边界

| 项目 | 实际记录 |
|---|---|
| 交付文件 | 本目录 `美股Simple_Earn_四审独立复查报告_0d47aa9.md` 和 `02_HANDOFF.md`。未修改旧报告、业务程序、测试文件、配置、数据库和暂存区。 |
| 版本 | `git rev-parse HEAD HEAD^` 得到 `0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3`、`4aeaccc845fb8682686e4ef4aa098a042e42310f`。 |
| 差异 | `git diff --shortstat 4aeaccc..0d47aa9` 输出 `10 files changed, 1321 insertions(+), 426 deletions(-)`。`git diff --check 4aeaccc..0d47aa9` 无输出。 |
| 结论 | No-Go。按原 B 编号统计，已关闭 10 项，P0 未关闭 8 项、P1 未关闭 7 项、P2 未关闭 2 项。详见同目录主报告。 |
| 复现环境 | Windows，工作区根目录的虚拟环境。下方三段为本轮实测命令和记录，可分别从根目录执行。仅以 `live` 选择本地逻辑分支。独立进程内的假凭据、模拟传输、内存状态和空通知器隔离了外部系统。Python 审计钩子拒绝文件写入、目录变动、SQLite 连接、域名解析和套接字连接等行为。 |
| 解释边界 | 原始 pytest 与故障回放分开统计。回放打印中间结果，脚本正常退出表示时序已执行。打印出越界或误熔断即表示复现了缺陷。内存对象记录提交给数据库的参数，未验证 SQLite 提交、回滚、迁移或断电恢复。未核验 VPS、实际账户、真实行情和交易所故障发生概率。 |

## 二、实测输出

### 2.1 原始只读 pytest

```text
...................                                                      [100%]
19 passed in 0.26s
```

### 2.2 三审七项原始场景在新版本的输出

```text
B01 [] 4
B03 1.0 0.0 False
B07 [(5000.0, False, False), (20.0, True, False), (20.0, True, False), (20.0, True, False)]
B07 [(5000.0, False, False), (3000.0, True, False), (3000.0, True, False), (3000.0, True, False)]
B08 [('guard', 'NVDAUSDT', 5.0)]
B09 NEW [(1.997, 500.75)] 999.9978
B11 True [] []
B14 DEPOSIT_QUEUED 7000.0 0.0 ['SUB:123']
```

### 2.3 四审新增反例及对照组

| 输出片段 | 对应项与读法 |
|---|---|
| `next_symbol`、`reserved` | B09。前者将真实买入逻辑接入测试券商，后者用真实股票适配器计算现金和发单，模拟传输层已扣减可用并增加锁定。观察两笔委托名义额之和。 |
| `flow gate`、`flow` | B01。最终回调前经独立同步写入流水降级，观察是否仍发买单。 |
| `flatten`、`command empty`、`funding gate` | B11、B06。分别观察已受理买单晚到、空仓有委托时的指令回执和赎回发起前最后一次钱包读取。 |
| `sell`、`stale flatten`、`end snapshot lock`、`post close lock` | B08。`sell` 后第一个布尔值代表是否正盘。两条锁探针的真值表示 150 毫秒内可取锁。未测得永久死锁。 |
| `daily parallel` | B10。依次为两次赎回请求、账本累计数及遗留意图。 |
| `manual`、`stale_after_done`、`next` | B14、B03。`next` 输出下轮看门狗回撤百分比、熔断结果和锁存位。线程间两条输出先后可交换。 |
| `restart`、`gradual`、`wallet first`、`fully paid` | B07、B03。四元组依次为权益、峰值、快照是否不可信、是否触发硬熔断。 |
| `reconcile`、`total changed` | B05、B25。前者依次为用例名、对账是否返回成功、意图是否被清除。后者模拟跨页总数变化。 |
| `macro`、`no liquidity`、`min direct`、`min engine` | B12、B18。比较预估与准入、直接路径与自动路径。 |
| `ledger`、`flow watchdog` | B15。每组账本输出依次为场景、外部流水降级、单位净值、熔断、本金和最近权益。`nan` 代表非有限数。 |
| `ok` 至 `key` | B19、B20。`f/e/sub/red` 分别为钱包、活期、申购次数和赎回次数。输出中每个异常消息仅保留前 122 个字符。`bad_dict True` 是异常输入仍被接受。 |

```text
next_symbol [('NVDAUSDT', 'BUY', 'LIMIT', 1.5, 100.15), ('QQQUSDT', 'BUY', 'LIMIT', 1.997, 500.75)] 1150.22275 False [] [{'symbol': 'NVDAUSDT', 'reason': '[美股现货] 保护性限价买单未成交 (NVDAUSDT)'}]
flow gate before final submit True 1
flow [('QQQUSDT', 'BUY', 'LIMIT', 1.997, 500.75)] 999.99775 False [] []
flatten while working {'closed': [], 'failed': [], 'paused': True} [('QQQUSDT', 'BUY', 'LIMIT', 1.997, 500.75)]
flatten [('QQQUSDT', 'BUY', 'LIMIT', 1.997, 500.75)] 999.99775 True ['QQQUSDT'] []
sell True [('NVDAUSDT', 'SELL', 'LIMIT', 5.0, 99.85), ('NVDAUSDT', 'SELL', 'MARKET', 5.0, None)] False
sell False [('NVDAUSDT', 'SELL', 'LIMIT', 5.0, 99.5), ('NVDAUSDT', 'SELL', 'LIMIT', 5.0, 98.5)] False
funding gate fail [] SENT_UNKNOWN False
pause while reading Funding PAUSED
funding gate pause ['990.43'] FAILED True
daily parallel [100.0, 100.0] 100.00 HIST_DONE_WAIT_BALANCE
manual 5080.0 [20.0, 5080.0] None 4
manual result DEPOSIT
manual NAV 2.016 5049.603174603175
next 49.9 True 1
stale_after_done 4980.0 [20.0, 4980.0] None 4
stale post (9980.0, 1.996, False, False)
next 49.9 True 1
before restart (5000.0, 1.0, False, False)
after restart (20.0, 1.0, False, True) True 1
gradual [(5000.0, 1.0, False, False), (4320.0, 1.0, False, False), (3720.0, 1.0, False, False), (3220.0, 1.0, False, True)]
start (5000.0, 1.0, False, False)
wallet first (9000.0, 1.0, True, False)
clear True None
fully paid [(5000.0, 1.0, True, False), (5000.0, 1.0, True, False), (5000.0, 1.0, True, False), (5000.0, 1.0, True, False)]
reconcile known_wrong_amount True True
reconcile known_wrong_wallet True True
reconcile missing_id True True
reconcile incomplete_dict True True
reconcile cut False False
reconcile ok True True
macro { (-99, 0.0) []
macro {"regime":2.9} (2, 1.0) [990.43]
macro {"regime":true} (1, 0.5) [486.17]
bad macro with satellite [132.43]
no liquidity [{'symbol': 'NVDAUSDT', 'reason': '24H成交额不足(0.00M < 5M)'}] [132.43]
ledger bad_dict False 0.6 True 5000.0 3000.0
flow watchdog 40.0 1
ledger bad_type True 0.6 False 5000.0 5000.0
ledger bad_amount False 300000000000.0 False nan 3000.0
ledger ok False 1.0 False 3000.0 3000.0
min direct amount_below_product_min(100.00)
min engine [{'productId': 'USDC001', 'amount': '80.00', 'sourceAccount': 'FUND', 'autoSubscribe': 'false'}]
ok True {'f': 100, 'e': 0, 'sub': 1, 'red': 1}
bad RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn {'f': 98, 'e': 2, 'sub': 1, 'red': 0}
wallet RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn {'f': 98, 'e': 2, 'sub': 1, 'red': 0}
badflow RuntimeError 外部资金流水查询存在部分/全部失败 (last_flow_fetch_had_error=True)，拒绝假通过！ {'f': 100, 'e': 0, 'sub': 0, 'red': 0}
locked RuntimeError [中断恢复指引] 阶段=赎回终态与全字段回归核验, purchaseId=10, redeemId=20, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Ea {'f': 100, 'e': 0, 'sub': 1, 'red': 1}
no_pid RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn {'f': 98, 'e': 2, 'sub': 1, 'red': 0}
nan RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn {'f': 98, 'e': 2, 'sub': 1, 'red': 0}
nan_unsettled RuntimeError [中断恢复指引] 阶段=赎回终态与全字段回归核验, purchaseId=10, redeemId=20, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Ea {'f': 100, 'e': 0, 'sub': 1, 'red': 1}
badrow RuntimeError 外部资金流水查询存在部分/全部失败 (last_flow_fetch_had_error=True)，拒绝假通过！ {'f': 100, 'e': 0, 'sub': 0, 'red': 0}
spot_mid RuntimeError [中断恢复指引] 阶段=申购终态与双侧核验, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn {'f': 98, 'e': 2, 'sub': 1, 'red': 0}
innerfail RuntimeError [中断恢复指引] 阶段=发起定额赎回, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn 余额 {'f': 98, 'e': 2, 'sub': 1, 'red': 0}
unknown RuntimeError [中断恢复指引] 阶段=发起定额赎回, purchaseId=10, redeemId=未生成, 金额 2.00 USDC，请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn 余额 {'f': 100, 'e': 0, 'sub': 1, 'red': 1}
bad_dict True {'f': 100, 'e': 0, 'sub': 1, 'red': 1}
key KeyboardInterrupt  {'f': 98, 'e': 2, 'sub': 1, 'red': 0}
stale flatten [('MainThread', 'NVDAUSDT', 5.0), ('flatten', 'NVDAUSDT', 5.0)] [] [{'symbol': 'NVDAUSDT', 'reason': 'no position'}]
end snapshot lock True
reserved [('NVDA', 1.5, 100.15), ('QQQ', 1.997, 500.75)] 1150.22275 [{'symbol': 'NVDAUSDT', 'reason': '[美股现货] 保护性限价买单未成交 (NVDAUSDT)'}]
command empty FLATTEN_EMPTY False 0
manual NaN WITHDRAW nan 1e-08 510000000000.0
post close lock False
total changed True None 2
```

## 三、实测命令

### 3.1 原始用例清单与只读约束

```powershell
$env:GIT_OPTIONAL_LOCKS='0'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:PYTHONUTF8='1'
@'
import sys,os
def readonly(event, args):
    if event in ('socket.connect','socket.getaddrinfo','sqlite3.connect','os.remove','os.rename','os.mkdir','os.rmdir','os.chmod') or (event=='open' and args[2] & (os.O_CREAT|os.O_WRONLY|os.O_RDWR|os.O_TRUNC|os.O_APPEND)):
        raise RuntimeError('no writing or network: '+event)
sys.addaudithook(readonly)
import pytest
raise SystemExit(pytest.main(['bot/tests/test_simple_earn_auto_sweep.py::test_r3_p0_b07_unexplained_earn_drop_never_auto_trusts_and_required_fields_strict',
'-p','no:cacheprovider','-p','no:logging','--capture=sys','-q','--noconftest',
'bot/tests/test_universe_screener.py::test_five_new_q4_s7_stocks_ohlcv_and_trading_eligibility',
'bot/tests/test_simple_earn_auto_sweep.py::test_b07_malformed_responses_empty_earn_drop_and_thread_safe_degraded',
'bot/tests/test_universe_screener.py::test_trend_smoothness_prefers_clean_uptrend_over_jagged_chop',
'bot/tests/test_universe_screener.py::test_s7_cross_sectional_ranking_weights_and_order',
'bot/tests/test_universe_screener.py::test_hysteresis_buffer_protects_yellow_inside_top45_but_never_shields_red',
'bot/tests/test_equity_spot_adapter.py::test_equity_spot_open_engine_a_and_b_tokenize_false',
'bot/tests/test_equity_spot_adapter.py::test_equity_spot_replace_sl_normal_and_breached',
'bot/tests/test_equity_spot_adapter.py::test_equity_spot_poll_retries_486218_and_history_fallback',
'bot/tests/test_equity_spot_adapter.py::test_equity_spot_close_ignores_sub_notional_dust_remainder',
'bot/tests/test_slippage_and_yield_attribution.py::test_calc_adverse_slippage_bps_long_and_short_all_sides',
'bot/tests/test_audit_round4_cleanroom_and_h1.py::test_p1_2_peak_fav_persisted_before_sl_moves','--tb=short',
'bot/tests/test_universe_screener.py::test_hard_quant_elimination_cannot_be_overridden_by_awareness',
'bot/tests/test_universe_screener.py::test_out_of_pool_candidate_and_swap_respects_sector_cap',
'bot/tests/test_simple_earn_auto_sweep.py::test_adapter_decimal_strict_validation_no_implicit_redeem_all_and_product_binding',
'bot/tests/test_simple_earn_auto_sweep.py::test_micro_script_guards_and_sector_map_fallback',
'bot/tests/test_audit_round4_cleanroom_and_h1.py::test_p0_2_and_p2_1_simple_earn_included_and_sapi_85d_chunked',
'bot/tests/test_slippage_and_yield_attribution.py::test_simple_earn_rewards_28d_chunking_explicit_endtime_and_ttl_cache',
'bot/tests/test_equity_spot_adapter.py::test_equity_spot_specs_quote_positions_and_unsettled_snapshot']))
'@ | & .\bot\.venv\Scripts\python.exe -B -
```

### 3.2 三审原样回放

```powershell
$env:GIT_OPTIONAL_LOCKS='0'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:PYTHONUTF8='1'
@'
import sys, os

def readonly(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'sqlite3.connect', 'os.remove', 'os.rename', 'os.mkdir', 'os.rmdir', 'os.chmod') or (event == 'open' and args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND)):
        raise RuntimeError('no writing or network: ' + event)
sys.addaudithook(readonly)
import yaml, logging, time, math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from bot.runner import SopBotEngine
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.tests.test_simple_earn_auto_sweep import DummyNotifier, FakeEquityEarnBroker
from bot.core.models import SymbolConfig, PositionRecord, ContractSpec
from bot.core.portfolio import resolve_symbol_sector
logging.disable(logging.CRITICAL)

class Memory:

    def __init__(self):
        self.st = dict(nav_initialized='1')
        self.nav = dict(shares=5000.0, peak_nav=1.0, net_principal=5000.0, last_equity=5000.0, last_sync_ms=int(time.time() * 1000), nav_init_ms=1)
        self.open = {}
        self.snaps = []
        self.pending = []

    def get_state(self, k, d=None):
        return self.st.get(k, d)

    def set_state(self, k, v):
        self.st[k] = v

    def set_paused(self, b):
        self.st['paused'] = int(b)

    def is_paused(self):
        return bool(self.st.get('paused'))

    def get_open_positions(self):
        return self.open.copy()

    def get_nav_state(self):
        return self.nav.copy()

    def ensure_nav_initialized(self, *a, **k):
        return self.nav.copy()

    def save_nav_state_atomic(self, **kw):
        self.st.update(kw.get('extra_state', {}))
        self.nav.update({k: v for k, v in kw.items() if k in self.nav and v is not None})
        return []

    def record_equity_snapshot(self, *a, **kw):
        self.snaps.append((a[0], kw['nav'], a[3]))

    def get_pending_signals(self, *a):
        return self.pending

    def open_new_position(self, pos):
        self.open[pos.symbol] = pos

    def get_recent_category_slippage_stats(self, *a, **kw):
        return dict(count=0)

    def nop(self, *a, **kw):
        pass
    log_audit = save_pending_signals = update_pending_signal_status = record_execution_fill = nop

def engine(b):
    cfg = yaml.safe_load(Path('bot/config/settings.example.yaml').read_text('utf8'))
    cfg['capital']['capital_cap_usdt'] = 1000
    cfg['simple_earn_auto_sweep']['enabled'] = True
    cfg['_earn_api_perm_ok'] = True
    e = SopBotEngine(cfg, {}, [], 'live', Memory(), b, None, DummyNotifier())
    return e

def test_adapter(fund, earn):
    b = BinanceEquitySpotAdapter([], api_key='fake', api_secret='fake')

    def offline(method, path, p=None, **kw):
        if path.endswith('get-funding-asset'):
            return [dict(asset='USDC', free=str(fund.pop(0) if len(fund) > 1 else fund[0]))]
        if path.endswith('/position'):
            v = earn.pop(0) if len(earn) > 1 else earn[0]
            if isinstance(v, Exception):
                raise v
            return dict(rows=[dict(asset='USDC', totalAmount=str(v))]) if v else dict(rows=[])
        return []
    b._signed_request = Mock(side_effect=offline)
    return b
import json, threading
F = FakeEquityEarnBroker
tm = int(time.time() * 1000)
D = '2026-12-14'

def E(b, cap=1000, prob=False):
    e = engine(b)
    e.settings['capital']['capital_cap_usdt'] = cap
    e.db.st.update(last_macro_json='{"regime":2}', resume_probation_anchor_nav='1', resume_probation_active=str(int(prob)))
    return e
Memory.apply_close_position_atomic = Memory.nop

def sync(e):
    return e._sync_nav_status(notify_flows=False, sync_passive_yield=False)
patch('bot.runner.is_us_settlement_blackout_now', return_value=False).start()
from decimal import Decimal
Memory.has_capital_flow = lambda self, *a, **kw: False
Memory.find_similar_official_flow = lambda self, *a, **kw: None
Memory.find_unbound_similar_manual_flow = lambda self, *a, **kw: None

def remember(self, **kw):
    self.kw = kw
    self.st.update(kw.get('extra_state', {}))
    self.nav.update({k: v for k, v in kw.items() if k in self.nav and v is not None})
    return kw.get('flows_to_insert', [])
Memory.save_nav_state_atomic = remember
info = dict(productId='USDC001', asset='USDC', canRedeem=True, canPurchase=True, isSoldOut=False, status='PURCHASING', minPurchaseAmount='0.01')

def ab(f=20, bal=4980):
    b = test_adapter([f], [bal])
    b.get_simple_earn_product_info = Mock(return_value=info)
    b.get_simple_earn_personal_left_quota = Mock(return_value=Decimal('10000'))
    return b
b = F(5000, 0)
e = E(b)
e.earn_sweep_cfg['enabled'] = False
orig = b.get_account_snapshot
reads = []

def switched():
    r = orig()
    reads.append(1)
    if len(reads) >= 3:
        r.unsettled_degraded = True
    return r
b.get_account_snapshot = switched
e.run_market_open(exec_date_override=D)
print('B01', b.core_buys, len(reads))
b = ab(5000, 0)
e = E(b, 0)
ready, go = (threading.Event(), threading.Event())
wallet = [5000.0, 0.0]

def wire(m, path, p=None, **kw):
    if path.endswith('get-funding-asset'):
        old_f = wallet[0]
        return [dict(asset='USDC', free=str(old_f))]
    if path.endswith('/position') and threading.current_thread().name == 'reader' and (not ready.is_set()):
        ready.set()
        assert go.wait(3)
    if path.endswith('/position'):
        return {'rows': [dict(**info, totalAmount=str(wallet[1]))], 'total': 1}
    if path.endswith('/subscribe'):
        amt = float(p['amount'])
        wallet[0] -= amt
        wallet[1] += amt
        return dict(success=True, purchaseId=21)
    if path.endswith('subscriptionRecord'):
        return dict(rows=[dict(amount='4980', status='SUCCESS', asset='USDC', productId='USDC001', sourceAccount='FUNDING', purchaseId=21, time=tm)])
    return []
b._signed_request = Mock(side_effect=wire)
states = []
t = threading.Thread(target=lambda: states.append(e.run_watchdog(skip_yield_sync=True)), name='reader')
t.start()
assert ready.wait(2)
e._sweep_idle_cash_to_simple_earn('x')
go.set()
t.join()
first = e.db.nav['peak_nav']
second = e.run_watchdog(skip_yield_sync=True)
print('B03', first, second['dd_pct'], second['tripped'])
for seq in [[4980, 0], [4980, 2980]]:
    b = test_adapter([20], seq)
    e = E(b)
    print('B07', [(s.real_equity, s.snapshot_untrusted, s.tripped) for s in (sync(e) for _ in range(4))])
from bot.core.models import ExecutionResult
b = F(4600, 0, nvda_px=80)
b.sat_qtys['NVDAUSDT'] = 5.0
e = E(b)
e.db.open_new_position(PositionRecord('NVDAUSDT', 'nvda', 'A', 5.0, 100.0, 90.0, 90.0, None, 100.0, 'CLIENT', '', D, 1))
ready, go = (threading.Event(), threading.Event())
orders = []

def sell(sym, qty, *a, **kw):
    orders.append((threading.current_thread().name, sym, qty))
    if not ready.is_set():
        ready.set()
        assert go.wait(3)
    return ExecutionResult(False, 'CLOSE', sym, 0, 0, '', '', 'mock')
b.close_position_protective = sell
t = threading.Thread(target=lambda: e.run_client_sl_guard(force_session_open=True), name='guard')
t.start()
assert ready.wait(2)
e.flatten_all_positions()
go.set()
t.join()
print('B08', orders)
for final_st in ('NEW',):
    b = ab()
    b._get_funding_symbol_qty = Mock(return_value=0.0)
    b.get_book_ticker = Mock(return_value=(499.95, 500.0))
    orders = []

    def place(**kw):
        orders.append((kw['qty'], kw['price']))
        return len(orders)
    b._place_equity_order = place
    b._signed_request = Mock(side_effect=TimeoutError('cancel timeout'))
    b._poll_order_detail = lambda oid, timeout_sec: (final_st, 0.0, 0.0) if oid == 1 else ('FILLED', *orders[-1])
    spec = F(5000, 0).get_contract_specs(['QQQUSDT'])['QQQUSDT']
    res = b.open_position_with_protection('QQQUSDT', 'CORE', 1.998, 0.0, spec, max_notional_budget=1000.0, max_cash_budget=5000.0)
    print('B09', final_st, orders, round(sum((q * p for q, p in orders)), 4))
b = F(5000, 0)
e = E(b)
e.earn_sweep_cfg['enabled'] = False
ready, go = (threading.Event(), threading.Event())

def slow(sym):
    if not ready.is_set():
        ready.set()
        assert go.wait(3)
    return (500.0, 500.0)
b.get_book_ticker = slow
out = []
t = threading.Thread(target=lambda: out.append(e.run_market_open(exec_date_override=D)))
t.start()
assert ready.wait(2)
paused = e.flatten_all_positions()['paused']
go.set()
t.join()
print('B11', paused, b.core_buys, list(e.db.open))
b = F(7000, 0, unsettled_degraded=True)
e = E(b)
e.earn_sweep_cfg['enabled'] = False
queue = e.handle_telegram_update({'message': {'text': '/deposit 2000', 'message_id': 7}})
b.unsettled_degraded = False
b.get_capital_flows = Mock(return_value=[dict(external_id='SUB:123', ts_ms=tm, asset='USDC', amount_usdt=2000.0)])
result = e.run_watchdog(skip_yield_sync=True)
print('B14', queue, e.db.nav['net_principal'], result['dd_pct'], [x['external_id'] for x in e.db.kw['flows_to_insert']])
'@ | & .\bot\.venv\Scripts\python.exe -B -
```

### 3.3 四审扩展回放

```powershell
$env:GIT_OPTIONAL_LOCKS='0'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:PYTHONUTF8='1'
@'
import sys,os
def readonly(event, args):
    if event in ('socket.connect','socket.getaddrinfo','sqlite3.connect','os.remove','os.rename','os.mkdir','os.rmdir','os.chmod') or (event=='open' and args[2] & (os.O_CREAT|os.O_WRONLY|os.O_RDWR|os.O_TRUNC|os.O_APPEND)):
        raise RuntimeError('no writing or network: '+event)
sys.addaudithook(readonly)
import yaml,logging,time,math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from bot.runner import SopBotEngine
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.tests.test_simple_earn_auto_sweep import DummyNotifier, FakeEquityEarnBroker
from bot.core.models import SymbolConfig, PositionRecord, ContractSpec
from bot.core.portfolio import resolve_symbol_sector
logging.disable(logging.CRITICAL)
class Memory:
    def __init__(self):
        self.st=dict(nav_initialized='1')
        self.nav=dict(shares=5000.,peak_nav=1.,net_principal=5000.,last_equity=5000.,last_sync_ms=int(time.time()*1000),nav_init_ms=1)
        self.open={}
        self.snaps=[]
        self.pending=[]
    def get_state(self,k,d=None): return self.st.get(k,d)
    def set_state(self,k,v): self.st[k]=v
    def set_paused(self,b): self.st['paused']=int(b)
    def is_paused(self):return bool(self.st.get('paused'))
    def get_open_positions(self): return self.open.copy()
    def get_nav_state(self):return self.nav.copy()
    def ensure_nav_initialized(self,*a,**k):return self.nav.copy()
    def save_nav_state_atomic(self,**kw):
        self.st.update(kw.get('extra_state',{}))
        self.nav.update({k:v for k,v in kw.items() if k in self.nav and v is not None})
        return []
    def record_equity_snapshot(self,*a,**kw): self.snaps.append((a[0],kw['nav'],a[3]))
    def get_pending_signals(self,*a):return self.pending
    def open_new_position(self,pos):self.open[pos.symbol]=pos
    def get_recent_category_slippage_stats(self,*a,**kw):return dict(count=0)
    def nop(self,*a,**kw):pass
    log_audit=save_pending_signals=update_pending_signal_status=record_execution_fill=nop
def engine(b):
    cfg=yaml.safe_load(Path('bot/config/settings.example.yaml').read_text('utf8'))
    cfg['capital']['capital_cap_usdt']=1000
    cfg['simple_earn_auto_sweep']['enabled']=True
    cfg['_earn_api_perm_ok']=True
    e=SopBotEngine(cfg,{},[],'live',Memory(),b,None,DummyNotifier())
    return e
def test_adapter(fund,earn):
    b=BinanceEquitySpotAdapter([],api_key='fake',api_secret='fake')
    def offline(method,path,p=None,**kw):
        if path.endswith('get-funding-asset'):return [dict(asset='USDC',free=str(fund.pop(0) if len(fund)>1 else fund[0]))]
        if path.endswith('/position'):
            v=earn.pop(0) if len(earn)>1 else earn[0]
            if isinstance(v,Exception): raise v
            return dict(rows=[dict(asset='USDC',totalAmount=str(v))]) if v else dict(rows=[])
        return []
    b._signed_request=Mock(side_effect=offline)
    return b

import json,threading
F=FakeEquityEarnBroker
tm=int(time.time()*1000)
D='2026-12-14'
def E(b,cap=1000,prob=False,pend=False):
    e=engine(b)
    e.settings['capital']['capital_cap_usdt']=cap
    e.db.st.update(last_macro_json='{"regime":2}',resume_probation_anchor_nav='1',resume_probation_active=str(int(prob)))
    if pend:e._set_pending_earn_op(op())
    return e
def op(bid='R0',amt=900):
    return dict(op_type='REDEEM',asset='USDC',product_id='USDC001',amount=amt,created_ms=tm,status='IN_FLIGHT',biz_id=bid)
Memory.apply_close_position_atomic=Memory.nop
def sync(e):
    return e._sync_nav_status(notify_flows=False,sync_passive_yield=False)
patch('bot.runner.is_us_settlement_blackout_now',return_value=False).start()

from decimal import Decimal
from bot.core.capital_ledger import apply_manual_capital_flow
from bot.verify_simple_earn_micro import run_micro_verification
import io,contextlib
Memory.has_capital_flow=lambda self,*a,**kw:False
Memory.find_similar_official_flow=lambda self,*a,**kw:None
Memory.find_unbound_similar_manual_flow=lambda self,*a,**kw:None
def remember(self,**kw):
    self.kw=kw
    self.st.update(kw.get('extra_state',{}))
    self.nav.update({k:v for k,v in kw.items() if k in self.nav and v is not None})
    return kw.get('flows_to_insert',[])
Memory.save_nav_state_atomic=remember
info=dict(productId='USDC001',asset='USDC',canRedeem=True,canPurchase=True,isSoldOut=False,status='PURCHASING',minPurchaseAmount='0.01')
def ab(f=20,bal=4980):
    b=test_adapter([f],[bal]);b.get_simple_earn_product_info=Mock(return_value=info);b.get_simple_earn_personal_left_quota=Mock(return_value=Decimal('10000'))
    return b
def intent(**kw):
    v=dict(op('R1',100),baseline_funding=20,baseline_earn=4980,op_id='op1',amount_str='100.00')
    v.update(kw)
    return v
def sat(sym='NVDAUSDT'):
    return dict(symbol=sym,status='PENDING',signal_close=100.,initial_sl=90.,atr14=5,rs63=.2,id=1,engine='A',cn_name='abc')

Memory.set_states_atomic=lambda self,kv:self.st.update(kv)
def navrow(e):
    n=sync(e)
    return (n.real_equity,n.peak_nav,n.snapshot_untrusted,n.tripped)
def fakenet(b):
    b._get_funding_symbol_qty=Mock(return_value=0.)
    b._cancel_order=Mock(return_value=False)
    b.cancel_all_orders=Mock()
    b.get_book_ticker=F(5000,0).get_book_ticker
    b.orders=[]
    def place(**kw):
        b.orders.append((kw['symbol'],kw['side'],kw['order_type'],kw['qty'],kw.get('price')))
        return str(len(b.orders))
    b._place_equity_order=place
    b._poll_order_detail=lambda oid,timeout_sec: ('NEW',0.,0.)

# B01 / B09 / B11
for case in ('next_symbol','flow','flatten'):
    b=F(5000,0)
    e=E(b)
    e.earn_sweep_cfg['enabled']=False
    ad=ab()
    fakenet(ad)
    b.open_position_with_protection=ad.open_position_with_protection
    if case=='next_symbol':
        e.db.pending=[sat()]
    elif case=='flow':
        def quote(sym):
            def broken(*a,**kw):
                b.last_flow_fetch_had_error=True
                return []
            b.get_capital_flows=broken
            print('flow gate before final submit',sync(e).flow_sync_degraded,e.db.st.get('flow_sync_degraded'))
            return 500.,500.
        ad.get_book_ticker=quote
    else:
        def poll(oid,timeout_sec):
            print("flatten while working",e.flatten_all_positions(),ad.orders)
            return 'FILLED',ad.orders[-1][3],500.
        ad._poll_order_detail=poll
    result=e.run_market_open(exec_date_override=D)
    print(case,ad.orders,round(sum(t[3]*t[4] for t in ad.orders),6),e.db.is_paused(),list(e.db.open),result.get('skipped'))

# B08
for rth in (True, False):
    b=ab()
    fakenet(b)
    b._get_funding_symbol_qty=Mock(return_value=5.)
    spec=F(5000,0).get_contract_specs()['NVDAUSDT']
    with patch('bot.exchange.binance_equity_spot.is_nyse_rth_now',return_value=rth):
        res=b.close_position_protective('NVDAUSDT',5.,spec)
    print('sell',rth,b.orders,res.success)

# B06 / B11
for case in ('fail','pause'):
    b=ab()
    e=E(b)
    old=b._signed_request.side_effect
    writes=[]
    def wire(m,path,p=None,**kw):
        if path.endswith('/redeem'):
            writes.append(p['amount'])
            return dict(success=True,redeemId=123)
        return old(m,path,p,**kw)
    b._signed_request=Mock(side_effect=wire)
    b.get_simple_earn_flexible_balance=Mock(return_value=4980.)
    b.get_simple_earn_op_status=Mock(return_value=dict(terminal=True,ok=False,status='FAILED'))
    def final_read(*a,**kw):
        if case=='fail':raise TimeoutError('last funding')
        print('pause while reading Funding',e.handle_telegram_update({'message':{'text':'/pause'}}))
        return 20.
    b.get_funding_asset_free=final_read
    e.run_pre_open_earn_redeem(exec_date_override=D)
    print('funding gate',case,writes,(e._get_pending_earn_op() or {}).get('status'),e.db.is_paused())

# B10
b=F(20,4980)
e=E(b)
e.earn_sweep_cfg['max_manage_usdt']=100
oldcap=e._get_daily_redeemed_amount
ready,go=threading.Event(),threading.Event()
def readcap(d):
    v=oldcap(d)
    if threading.current_thread().name=='first' and not ready.is_set():
        ready.set()
        assert go.wait(4)
    return v
e._get_daily_redeemed_amount=readcap
def run_once(): e.run_pre_open_earn_redeem(exec_date_override=D)
t=threading.Thread(target=run_once,name='first')
t.start()
assert ready.wait(3)
run_once()
go.set()
t.join()
print('daily parallel',b.redeem_calls,oldcap(D),(e._get_pending_earn_op() or {}).get('status'))

# B03 / B14
for case in ('manual','stale_after_done'):
    b=ab()
    e=E(b,0)
    ready,go=threading.Event(),threading.Event()
    wallet=[5100. if case=='manual' else 5000.,0.]
    amt=wallet[0]-20.
    stale=False
    def wire(m,path,p=None,**kw):
        if path.endswith('get-funding-asset'):
            return [dict(asset='USDC',free=str(5000. if stale else wallet[0]))]
        if path.endswith('/position'):
            if threading.current_thread().name=='manual' and not ready.is_set():
                ready.set()
                assert go.wait(4)
            return {'rows':[dict(**info,totalAmount=str(wallet[1]))],'total':1}
        if path.endswith('/subscribe'):
            paid=float(p['amount'])
            wallet[0]-=paid
            wallet[1]+=paid
            return dict(success=True,purchaseId=21)
        if path.endswith('subscriptionRecord'):
            return dict(rows=[dict(amount=str(amt),status='SUCCESS',asset='USDC',productId='USDC001',sourceAccount='FUNDING',purchaseId=21,time=tm)])
        return []
    b._signed_request=Mock(side_effect=wire)
    if case=='manual':
        t=threading.Thread(target=lambda:print('manual result',e.handle_telegram_update({'message':{'text':'/deposit 100','message_id':99}})),name='manual')
        t.start()
        assert ready.wait(3)
    submitted=e._sweep_idle_cash_to_simple_earn('test')
    print(case,submitted['amount'],wallet,e._get_pending_earn_op(),e.db.st['simple_earn_op_epoch'])
    if case=='manual':
        go.set()
        t.join()
        print('manual NAV',e.db.nav['peak_nav'],e.db.nav['shares'])
    else:
        stale=True
        print('stale post',navrow(e))
        stale=False
    wd=e.run_watchdog(skip_yield_sync=True)
    print('next',wd['dd_pct'],wd['tripped'],e.db.st.get('breaker_latched'))

# B07
b=test_adapter([20],[4980])
e=E(b)
print('before restart',navrow(e))
e.broker=test_adapter([20],[0])
print('after restart',navrow(e),e.run_watchdog(skip_yield_sync=True)['tripped'],e.db.st.get('breaker_latched'))
b=test_adapter([20],[4980,4300,3700,3200])
e=E(b)
print('gradual',[navrow(e) for i in range(4)])

# B03
b=ab()
e=E(b)
f,ag,detail=20.,4980.,4980.
def wire(m,path,p=None,**kw):
    if path.endswith('get-funding-asset'): return [dict(asset='USDC',free=str(f))]
    if path.endswith('/position'):
        q=detail if (p or {}).get('productId') else ag
        return {'total':1,'rows':[dict(**info,totalAmount=str(q))]}
    return []
b._signed_request=Mock(side_effect=wire)
print('start',navrow(e))
e._set_pending_earn_op(intent(status='HIST_DONE_WAIT_BALANCE',amount=4000.,amount_str='4000.00'))
f=4020.
print('wallet first',navrow(e))
ag=detail=980.
print('clear',e._reconcile_pending_earn_op(),e._get_pending_earn_op())
print('fully paid',[navrow(e) for i in range(4)])

# B05 B25
for case in ('known_wrong_amount', 'known_wrong_wallet','missing_id','incomplete_dict','cut','ok'):
    b=ab()
    e=E(b)
    args=intent()
    row=dict(asset='USDC',status='PAID',projectId='USDC001',destAccount='FUNDING',time=tm,amount='100',redeemId='R1')
    rows=[row]
    if case=='known_wrong_amount':row.update(amount='1')
    if case=='known_wrong_wallet':row.update(status='FAILED',destAccount='SPOT',amount='1')
    if case in ('missing_id','incomplete_dict','cut'):
        args.update(biz_id='',status='SENT_UNKNOWN')
        row.update(status='FAILED')
    if case=='missing_id':del row['redeemId']
    if case=='incomplete_dict':rows.append(dict(row,status='PAID',redeemId='R2',time=None))
    b._signed_request=Mock(return_value={'rows':rows,'total':2 if case=='cut' else len(rows)})
    b.get_simple_earn_flexible_balance=Mock(return_value=4880.)
    b.get_funding_asset_free=Mock(return_value=120.)
    e._set_pending_earn_op(args)
    print("reconcile",case,e._reconcile_pending_earn_op(),e._get_pending_earn_op() is None)
# B12
for macro in ('{','{"regime":2.9}','{"regime":true}'):
    b=F(20,4980)
    e=E(b)
    e.db.st['last_macro_json']=macro
    e.run_pre_open_earn_redeem(exec_date_override=D)
    print('macro',macro,e._get_core_shield_frac(),b.redeem_calls)
b=F(20,4980)
e=E(b)
e.db.st['last_macro_json']='{'
e.db.pending=[sat()]
e.run_pre_open_earn_redeem(exec_date_override=D)
print('bad macro with satellite',b.redeem_calls)
b=F(20,4980)
e=E(b)
b.get_24h_quote_volumes=lambda:{'NVDAUSDT':0.}
e.db.pending=[sat()]
e.core_cfg['enabled']=False
print('no liquidity',e.run_market_open(exec_date_override=D)['skipped'],b.redeem_calls)
# B15
for case in ('bad_dict','bad_type','bad_amount','ok'):
    b=ab(3000,0)
    e=E(b)
    old=b._signed_request.side_effect
    def wire(m,path,p=None,**kw):
        if path.endswith('subUserHistory'):
            data=dict(qty='2000',asset='USDC',type=2,time=tm,tranId=71)
            if case=='bad_dict':del data['qty']
            if case=='bad_type':return [None]
            if case=='bad_amount':data.update(qty='NaN')
            return [data]
        return old(m,path,p,**kw)
    b._signed_request=Mock(side_effect=wire)
    st=sync(e)
    print('ledger',case,st.flow_sync_degraded,st.nav,st.tripped,e.db.nav['net_principal'],e.db.nav['last_equity'])
    if case=='bad_dict':
        print('flow watchdog',e.run_watchdog(skip_yield_sync=True)['dd_pct'],e.db.st.get('breaker_latched'))
# B18
b=ab(100,0)
e=E(b)
b.get_simple_earn_product_info=Mock(return_value=dict(info,minPurchaseAmount='100.00'))
old=b._signed_request.side_effect
def wire(m,path,p=None,**kw):
    if path.endswith('/subscribe'):return dict(success=True,purchaseId=41)
    return old(m,path,p,**kw)
b._signed_request=Mock(side_effect=wire)
print("min direct",b.subscribe_simple_earn_flexible(80).get('reason'))
e._sweep_idle_cash_to_simple_earn('x')
print("min engine",[x.args[2] for x in b._signed_request.call_args_list if x.args[1].endswith('/subscribe')])

def micro(scenario):
    b=ab();state=dict(f=100,e=0,sub=0,red=0)
    def w(m,path,p=None,**kw):
        leaf=path.rsplit('/',1)[-1]
        if leaf=='apiRestrictions':return dict(enableWithdrawals=False,enableSpotAndMarginTrading=True)
        if leaf=='get-funding-asset':return [dict(asset='USDC',free=state['f'],locked=('15' if state['red'] and scenario=='locked' else '0'))]
        if leaf=='getUserAsset':return [dict(asset='USDC',free='30' if scenario=='spot_mid' and state['e']==2 else '0')]
        if leaf=='unsettled-balance':return [dict(asset='USDC',unsettledBalance=('NaN' if scenario=='nan_unsettled' and state['red'] else '0'))]
        if leaf=='position':return {'rows':[dict(**info,collateralAmount='0',totalAmount=str(state['e']))]}
        if leaf=='subscribe':
            state.update(f=98,e=2,sub=1)
            if scenario=='key':raise KeyboardInterrupt()
            return dict(success=True,purchaseId=10)
        if leaf=='redeem':
            state.update(f=100,e=0,red=1)
            if scenario=='unknown':raise TimeoutError('unknown')
            return dict(success=True,redeemId=20)
        if leaf in ('subscriptionRecord','redemptionRecord'):
            is_sub=leaf=='subscriptionRecord'
            d=dict(asset='USDC',time=tm,amount={'bad':'0.25','nan':'NaN'}.get(scenario,'2'))
            if is_sub:d.update(status='SUCCESS',sourceAccount=('SPOT' if scenario=='wallet' else 'FUNDING'),purchaseId=10,productId='USDC001')
            else:d.update(status='PAID',destAccount='FUNDING',redeemId=20,projectId='USDC001')
            if scenario=='no_pid':d.pop('productId' if is_sub else 'projectId')
            return dict(rows=[d],total=1)
        if leaf in ('subUserHistory','hisrec','history'):
            if scenario=='badflow':return {}
            if scenario=='badrow':return [None]
            if scenario=='bad_dict' and state['red'] and leaf=='subUserHistory':
                return [dict(asset='USDC',time=tm,type=2,tranId=77)]
        return []
    b._signed_request=Mock(side_effect=w)
    if scenario=='innerfail':b.get_simple_earn_product_info=Mock(side_effect=[info,info,TimeoutError('preflight')])
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            res=run_micro_verification(adapter=b,recheck_delay_sec=0,wait_sec=1)
        print(scenario,res['ok'],state)
    except BaseException as exc:print(scenario,type(exc).__name__,str(exc)[:122],state)
for scenario in ('ok','bad','wallet','badflow','locked','no_pid','nan','nan_unsettled','badrow','spot_mid','innerfail','unknown','bad_dict','key'):micro(scenario)

# B08
b=F(4600,0,nvda_px=80)
b.sat_qtys['NVDAUSDT']=5.
e=E(b)
e.db.open_new_position(PositionRecord('NVDAUSDT','NVDA','A',5.,100.,90.,90.,None,100.,'CLIENT','',D,1))
e.db.apply_close_position_atomic=lambda **kw:(bool(e.db.open.pop(kw['pos'].symbol,None)),0.)
ready,go=threading.Event(),threading.Event()
prior=b.get_contract_specs
def specs(*a,**k):
    if threading.current_thread().name=='flatten':
        ready.set()
        assert go.wait(4)
    return prior(*a,**k)
b.get_contract_specs=specs
prior_close=b.close_position_protective
sells=[]
def close(sym,q,*a,**kw):
    sells.append((threading.current_thread().name,sym,q))
    if len(sells)>1:raise RuntimeError('no position')
    return prior_close(sym,q,*a,**kw)
b.close_position_protective=close
result=[]
t=threading.Thread(target=lambda:result.append(e.flatten_all_positions()),name='flatten')
t.start()
assert ready.wait(3)
e.run_client_sl_guard(force_session_open=True)
go.set()
t.join()
print("stale flatten",sells,list(e.db.open),result[0]['failed'])

# B08
b=F(5000,0)
e=E(b)
e.earn_sweep_cfg['enabled']=False
ready,go=threading.Event(),threading.Event()
orig=b.get_account_snapshot
def probe():
    if e.db.get_state('last_market_open_date')==D:
        ready.set()
        assert go.wait(4)
    return orig()
b.get_account_snapshot=probe
t=threading.Thread(target=lambda:e.run_market_open(exec_date_override=D))
t.start()
assert ready.wait(3)
got=e._op_lock.acquire(timeout=0.15)
if got:e._op_lock.release()
go.set()
t.join()
print("end snapshot lock",got)

# B09 with actual adapter and locked funds
b=ab(5000,0)
e=E(b)
e.earn_sweep_cfg['enabled']=False
e.db.pending=[sat()]
b.get_contract_specs=F(5000,0).get_contract_specs
b.get_book_ticker=F(5000,0).get_book_ticker
b.get_24h_quote_volumes=F(5000,0).get_24h_quote_volumes
orders=[]
def api(m,path,p=None,**kw):
    if path.endswith('get-funding-asset'):
        locked=sum(q*px for s,q,px in orders)
        return [dict(asset='USDC',free=str(5000-locked),locked=str(locked))]
    if path.endswith('position'):return {'total':0,'rows':[]}
    if path.endswith('/place'):
        orders.append((p['symbol'],float(p['quantity']),float(p['price'])))
        return {'orderId':len(orders)}
    if path.endswith('/cancel'):raise TimeoutError('pending')
    return []
b._signed_request=Mock(side_effect=api)
b._poll_order_detail=lambda oid,timeout_sec: ('NEW',0.,0.)
b.sync_server_time=Mock()
res=e.run_market_open(exec_date_override=D)
print('reserved',orders,round(sum(q*px for s,q,px in orders),6),res.get('skipped'))

# B11
b=F(5000,0)
e=E(b)
b.get_open_orders=Mock(return_value=[dict(symbol='QQQUSDT',side='BUY',status='NEW',orderId='W1')])
print('command empty',e.handle_telegram_update({'message':{'text':'/flatten'}}),e.db.is_paused(),b.get_open_orders.call_count)
# B14
b=F(5100,0)
e=E(b)
print('manual NaN',e.handle_telegram_update({'message':{'text':'/deposit NaN','message_id':81}}),e.db.nav['net_principal'],e.db.nav['shares'],e.db.nav['peak_nav'])

# B08 post close
b=F(5000,0)
e=E(b)
e.earn_sweep_cfg["enabled"]=False
e.strategy.evaluate_post_close=Mock(return_value=SimpleNamespace(signal_date=D,trailing_updates=[],exit_plans=[],new_candidates=[],macro=SimpleNamespace(regime=0,regime_text='test',qqq_close=400,vix_close=32)))
e.fetcher=Mock()
e.fetcher.fetch_universe_daily.return_value=([],[],[],{},{})
ready,go=threading.Event(),threading.Event()
orig=b.get_account_snapshot
def slow():
    if e.db.get_state("last_post_close_date")==D:
        ready.set()
        assert go.wait(4)
    return orig()
b.get_account_snapshot=slow
t=threading.Thread(target=e.run_post_close)
t.start()
assert ready.wait(3)
got=e._op_lock.acquire(timeout=0.15)
if got:e._op_lock.release()
go.set()
t.join()
print("post close lock",got)

# B25
b=ab()
def pages(m,path,p,**kw):
    if p['current']==1:
        return dict(total=205,rows=[dict(asset='USDC',projectId='USDC001',destAccount='FUNDING',time=tm,redeemId=str(i+50),amount=('100' if i==0 else '5'),status='FAILED') for i in range(100)])
    return dict(total=101,rows=[dict(asset='USDC',projectId='USDC001',destAccount='FUNDING',time=tm,redeemId='160',amount='5',status='PAID')])
b._signed_request=Mock(side_effect=pages)
e=E(b)
e._set_pending_earn_op(intent(biz_id='',status='SENT_UNKNOWN'))
print('total changed',e._reconcile_pending_earn_op(),e._get_pending_earn_op(),b._signed_request.call_count)
'@ | & .\bot\.venv\Scripts\python.exe -B -
```
