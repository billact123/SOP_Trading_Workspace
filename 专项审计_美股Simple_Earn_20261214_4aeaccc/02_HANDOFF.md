# 美股 Simple Earn 第三轮审计交接单

2026 年 12 月 14 日　·　`2049120..4aeaccc`　·　[独立复查报告](美股Simple_Earn_三审独立复查报告_4aeaccc.md)

## 一、范围与结果

| 项目 | 实测记录 |
|---|---|
| 交付 | 仅新增同一专项目录下的 `美股Simple_Earn_三审独立复查报告_4aeaccc.md` 和 `02_HANDOFF.md`。未修改旧报告、程序、配置、数据库或暂存区。 |
| 版本 | `git rev-parse HEAD HEAD^` 分别返回 `4aeaccc845fb8682686e4ef4aa098a042e42310f`、`20491201a212343f06bf315fc8b550bfdad055a2`。 |
| 差异 | `git diff --shortstat 2049120..4aeaccc` 输出 `13 files changed, 2676 insertions(+), 851 deletions(-)`。`git diff --check 2049120..4aeaccc` 无输出。 |
| 结论 | **No-Go**。关闭 B02、B13、B17、B18、B24、B27，余 21 项部分修复。7 项 P0 重放结果见第三节。 |
| 测试 | 18 项不同的只读 pytest 用例两轮通过。另在内存中注入事件、假回执和异常，逐项对照 B01–B27。没有运行需要建库的用例、实际微额脚本入口或连接真实交易账户。 |
| 剩余假设 | 未核验线上配置、权限、余额及券商实际延迟。内存状态仅用于观察传给数据库的数值和业务逻辑。未测试 SQLite 崩溃恢复和跨进程竞争。交易所允许的返回结构与故障注入的刻意畸形数据应分别看待。 |

## 二、实测命令与 pytest 输出

以下两段分别从工作区根目录通过 PowerShell 标准输入独立运行。使用虚拟环境，禁用字节码与 pytest 自动插件。Python 审计钩子拒绝文件写入、创建目录、数据库连接、地址解析和套接字连接等操作。两段代码只存于交接单中。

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
raise SystemExit(pytest.main(['-p','no:cacheprovider','-p','no:logging','--capture=sys','-q','--noconftest',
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

首次用例集输出为 `18 passed in 0.28s`。下方是同一批用例交付前复跑的完整摘要。

```text
..................                                                       [100%]
18 passed in 0.27s
```

## 三、七项 P0 最小离线回放

本段是从本轮完整回放中抽出的独立复现。`live` 只用于选择引擎分支。账户与委托由测试替身或显式模拟传输处理，通知使用 `DummyNotifier`。初始状态没有已提交的手工或官方流水，`save_nav_state_atomic` 替身记录当批入参。开盘任务使用固定执行日期，结算禁用窗口在进程内设为假，便于复现正常可交易时段。线程等待上限只为防止测试自身挂起。

| 编号 | 如何解读输出 | 修复后应满足 |
|---|---|---|
| B01 | 买入金额列表、账户读取次数 | 最新定仓读取降级，新增买入为空。 |
| B03 | 首轮峰值、次轮回撤百分比、是否熔断 | 同一笔申购不能推高峰值或触发回撤。 |
| B07 | 各轮的权益、是否不可信、是否熔断 | 无证据的资产消失，重复读空也不得成为可信基准。 |
| B08 | 线程、标的、卖出数量 | 同一持仓只有一个有效退出请求。 |
| B09 | 第一档状态、两档委托、名义额之和 | 未确认撤单前预留第一档预算，总在险名义额不超过 1,000。 |
| B11 | 全平是否暂停、后续买入金额、最终仓位 | 已暂停时旧买单失效，保持空仓。 |
| B14 | 暂挂状态、本金、回撤百分比、送入事务的流水编号 | 同一笔入金只折算一次，本金 7,000，回撤 0。 |

### 原始输出

```text
B01 [998.5] 4
B03 1.996 49.9 True
B07 [(5000.0, False, False), (20.0, True, False), (20.0, True, False), (20.0, False, True)]
B07 [(5000.0, False, False), (3000.0, False, True), (3000.0, False, True), (3000.0, False, True)]
B08 [('guard', 'NVDAUSDT', 5.0), ('MainThread', 'NVDAUSDT', 5.0)]
B09 NEW [(1.997, 500.75), (1.995, 501.25)] 1999.9915
B11 True [998.5] ['QQQUSDT']
B14 DEPOSIT_QUEUED 9000.0 40.0 ['SUB:123', 'MANUAL:TG:7']
```

### 回放命令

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
