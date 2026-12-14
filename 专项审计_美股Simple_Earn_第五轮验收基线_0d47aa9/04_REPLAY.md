# 第五轮只读回放器 v1.0

[固定验收契约](01_SPEC.md) · [基线输出](02_HANDOFF.md) · [填报表](03_AUDIT_R5_TEMPLATE.md)

在工作区根目录按 [01_SPEC.md 的命令](01_SPEC.md#run) 调用。只允许本地、可信、已提交的 Git 哈希。外层程序验证冻结文件，限时 150 秒。基线应返回 **1** 并打印 40 个通过、30 个失败、0 个待核。运行到一半停止、缺少合计行、子进程异常和环境拦截均不可视作通过。

- 使用对象 ID 在内存载入目标版本的生产模块和标的池。示例配置、测试替身和五股测试来自固定基线。所有路径都相对仓库根目录。检查环境与版本时保留首行完整哈希。
- 每个用例使用独立内存状态。使用模拟传输、持仓、通知和时钟读点。使用线程事件安排交叉次序。交易日固定，超时、接口时间和冷却使用本机时钟。每个断言只覆盖标签所述场景。
- 业务执行前启用 Python 审计钩子，拒绝常规文件写入、SQLite 连接、网络连接、名称解析和创建子进程。该钩子用于防止误操作，不能用来运行不可信提交。测试入口不调用真实微额脚本的命令行主函数。
- 若新实现取消了旧回调、变更持久层接口或改为异步核对，必须查验触发是否到达。保留原件并另附兼容回放证据。异常标成待核。回放器未覆盖真实磁盘事务和交易所撮合，不能据此单独放行。
- 输出中的“疑似回归”仅用于定位。先检查替身、调用路径和时钟，再按验收契约归因。输出尾部按用例列出变化，不能以失败用例数替换 B 编号数。

~~~python
import sys, os, subprocess, pathlib, re, hashlib, json, importlib.abc, importlib.util, traceback
from pathlib import Path
BASE = '0d47aa9cddc26d2e385cb8375aaecaa2bf1cb9a3'
HERE = Path(sys.argv[1]).resolve()
assert sys.flags.isolated and sys.dont_write_bytecode and __debug__, "需要 -I -B，禁用 -O"
def git(*args, data=None):
    return subprocess.run(['git','--no-optional-locks','--no-replace-objects',*args],input=data,
        env={**os.environ,'GIT_NO_LAZY_FETCH':'1','GIT_TERMINAL_PROMPT':'0'},
        check=True,stdout=subprocess.PIPE,timeout=20).stdout
if not re.fullmatch('[0-9a-fA-F]{7,40}',sys.argv[2]):
    raise SystemExit('需要明确的本地提交哈希，不能使用工作树或 HEAD')
target=git('rev-parse','--verify',sys.argv[2]+'^{commit}').decode().strip()
if len(sys.argv)==3:
    # 先核对契约和脚本，再从同一份内容启动限时子进程。
    manifest=HERE.with_name('05_SHA256.txt')
    expected={'01_SPEC.md','04_REPLAY.md'}
    for line in manifest.read_text('utf-8').splitlines():
        digest,name=line.split()
        assert name in expected
        actual=hashlib.sha256(HERE.with_name(name).read_text('utf-8').encode('utf-8')).hexdigest()
        assert actual==digest, '冻结件有变更 '+name
        expected.remove(name)
    assert not expected
    assert not git('rev-parse','--show-prefix').strip(), '请在仓库根目录执行'
    print('目标',target,'｜冻结夹具',BASE,flush=True)
    code=HERE.read_text('utf-8').split('~'*3+'python',1)[1].split('~'*3,1)[0]
    try:
        proc=subprocess.run([sys.executable,'-I','-B','-X','utf8','-u','-',str(HERE),target,'worker'],
                            input=code.encode(),timeout=150)
    except subprocess.TimeoutExpired:
        print('待核｜总时限 150 秒，禁止采信部分结果')
        raise SystemExit(2)
    raise SystemExit({0:0,10:1}.get(proc.returncode,2))
assert len(sys.argv)==4 and sys.argv[3]=='worker'
# 按对象 ID 读 Git，避免导入工作区中任何正在修改的 bot 文件。
tree={}
for line in git('ls-tree','-r',target,'--','bot').decode().splitlines():
    desc,fn=line.split('\t',1)
    if fn.startswith('bot/') and ((fn.endswith('.py') and not fn.startswith('bot/tests/')) or fn=='bot/config/universe_34.yaml'):
        tree[fn]=desc.split()[-1]
for fn in ['bot/config/settings.example.yaml','bot/tests/test_simple_earn_auto_sweep.py','bot/tests/test_universe_screener.py']:
    tree[fn]=git('rev-parse','--verify',BASE+':'+fn).decode().strip()
import io
raw=io.BytesIO(git('cat-file','--batch',data=(''.join(o+'\n' for o in tree.values())).encode()))
blobs={}
for fn,oid in tree.items():
    got,kind,size=raw.readline().split()
    assert got.decode()==oid and kind==b'blob'
    blobs[fn]=raw.read(int(size)).decode('utf-8-sig')
    assert raw.read(1)==b'\n'
del raw
class GitCode(importlib.abc.MetaPathFinder,importlib.abc.Loader):
    def find_spec(self,name,path=None,target=None):
        if name!='bot' and not name.startswith('bot.'):return
        p=name.replace('.','/')
        pkg=p+'/__init__.py'
        if pkg not in blobs and any(x.startswith(p+'/') for x in blobs):
            blobs[pkg]=''
        fn=pkg if pkg in blobs else p+'.py'
        if fn not in blobs:raise ModuleNotFoundError('目标提交缺少 '+name)
        return importlib.util.spec_from_loader(name,self,origin=fn,is_package=fn==pkg)
    def exec_module(self,mod):
        fn=mod.__spec__.origin
        mod.__file__=str(Path.cwd()/'__audit_git__'/fn)
        exec(compile(blobs[fn],mod.__file__,'exec'),mod.__dict__)
sys.meta_path.insert(0,GitCode())
violations=[]
def guard(event,args):
    if event=='socket.bind' and args[1]==('::1',0):
        raise OSError('关闭 IPv6 回环能力探测')
    denied=event in ('socket.connect','socket.getaddrinfo','socket.bind','socket.sendto','sqlite3.connect',
        'subprocess.Popen','os.system','os.remove','os.rename','os.mkdir','os.rmdir','os.chmod',
        'os.truncate','os.link','os.symlink','os.startfile','os.putenv')
    if event=='open':
        p=args[0]
        denied=bool(args[2] & (os.O_CREAT|os.O_WRONLY|os.O_RDWR|os.O_TRUNC|os.O_APPEND))
        if isinstance(p,(str,bytes)):
            key=os.fsdecode(p).lower().replace('\\','/')
            leaf=key.split('/')[-1]
            denied|=leaf.startswith('.env') or leaf in ('settings.yaml','crypto_settings.yaml') or leaf.endswith(('.sqlite','.db','.sqlite3','.pem','.key'))
            denied|='/__audit_git__/' in key or ('/bot/' in '/'+key and '/.venv/' not in key and leaf.endswith(('.py','.pyc','.yaml')))
    if denied:
        violations.append(event)
        raise RuntimeError('审计边界拦截 '+event)
sys.addaudithook(guard)
import threading, contextlib, time
errors=[]
threading.excepthook=lambda ex: errors.append((ex.thread.name,ex.exc_type.__name__,str(ex.exc_value)[:65]))
cases={}
def case(key,rule,label):
    def register(fn):
        assert key not in cases
        cases[key]=(rule,label,fn)
        return fn
    return register
def require(ok,why):
    if not ok: raise RuntimeError('触发条件未证实 '+why)
def close(x,y):return math.isclose(float(x),float(y),rel_tol=0.,abs_tol=1e-6)
def execute():
    counts={'通过':0,'失败':0,'待核':0}
    baseline_bad=set('B01-01 B03-01 B03-02 B05-01 B05-02 B05-03 B06-01 B07-01 B07-02 B08-01 B08-02 B08-03 B08-05 B09-01 B10-01 B11-01 B11-02 B11-03 B12-01 B12-02 B12-04 B14-01 B14-02 B15-01 B15-02 B18-01 B19-01 B20-01 B25-01 B25-03'.split())
    assert len(cases)==70 and len(baseline_bad)==30 and baseline_bad<=cases.keys()
    diff={s:[] for s in ['保持通过','转为通过','仍失败','疑似回归','待核']}
    failed=set()
    for key,(rule,label,fn) in cases.items():
        errors.clear()
        before=threading.enumerate()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                verdict,evidence=fn()
            require(not errors,str(errors))
            require(type(verdict) is bool,'判定结果')
            status='通过' if verdict else '失败'
        except Exception as exc:
            status='待核'
            evidence=f'{type(exc).__name__} {str(exc)[:120]} 行号 {traceback.extract_tb(exc.__traceback__)[-1].lineno}'
        if violations or [th for th in threading.enumerate() if th not in before and th.is_alive()]:
            print('待核｜触及隔离边界或线程未退出',violations,key)
            os._exit(2)
        if status=='失败': failed.add(key.split('-')[0])
        change=('待核' if status=='待核' else ('转为通过' if key in baseline_bad else '保持通过') if status=='通过' else ('仍失败' if key in baseline_bad else '疑似回归'))
        diff[change].append(key)
        counts[status]+=1
        print(status,key,rule,label,'｜',str(evidence).replace('\n',' ')[:245])
    print('合计',len(cases),counts,'｜有失败样例的编号',','.join(sorted(failed)) or '无')
    for k,v in diff.items():print(k,len(v),','.join(v) or '无')
    if target==BASE and (diff['转为通过'] or diff['疑似回归']):
        print('基线漂移，需复核环境或时序')
        return 2
    return 2 if counts['待核'] else 10 if counts['失败'] else 0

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
    cfg=yaml.safe_load(blobs['bot/config/settings.example.yaml'])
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
from bot.core.models import ExecutionResult

def order_race(case):
    evidence=[]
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
            evidence.append(sync(e).flow_sync_degraded)
            return 500.,500.
        ad.get_book_ticker=quote
    else:
        def poll(oid,timeout_sec):
            evidence.append(e.flatten_all_positions())
            return 'FILLED',ad.orders[-1][3],500.
        ad._poll_order_detail=poll
    result=e.run_market_open(exec_date_override=D)
    if case=='flow':
        require(any(evidence),'最终报价时未注入流水失败')
        return not ad.orders,(evidence,ad.orders)
    require(evidence and ad.orders,'未进入已受理后的全平')
    ret=evidence[0]
    pending=any(ret.get(k) for k in ('pending','failed','pending_orders','unresolved'))
    if pending:require(False,'已披露待处理，需复核后续清仓 '+str(ret)[:65])
    return bool(ret.get('paused') and not e.db.open and ret.get('closed')),(ret,ad.orders,list(e.db.open))

def no_resell(rth):
    b=ab()
    fakenet(b)
    b._get_funding_symbol_qty=Mock(return_value=5.)
    spec=F(5000,0).get_contract_specs()['NVDAUSDT']
    with patch('bot.exchange.binance_equity_spot.is_nyse_rth_now',return_value=rth):
        res=b.close_position_protective('NVDAUSDT',5.,spec)
    require(b.orders and b.orders[0][1]=='SELL','没有首笔卖出')
    return len(b.orders)==1 and b.orders[0][3]<=5.,b.orders

def funding(case):
    reached=[]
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
        reached.append(True)
        if case=='fail':raise TimeoutError('last funding')
        print('pause while reading Funding',e.handle_telegram_update({'message':{'text':'/pause'}}))
        return 20.
    b.get_funding_asset_free=final_read
    e.run_pre_open_earn_redeem(exec_date_override=D)
    current=e._get_pending_earn_op()
    require(reached,'旧末次 Funding 读点已消失，需核对新预检路径')
    if case=='pause':require(e.db.is_paused(),'暂停未确认')
    return not writes and not current,(writes,(current or {}).get('status'),e.db.is_paused())

def torn(case):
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
    require(submitted and close(wallet[1],amt) and not e._get_pending_earn_op(),'申购未结案')
    if case=='manual':
        go.set()
        t.join()
        print('manual NAV',e.db.nav['peak_nav'],e.db.nav['shares'])
    else:
        stale=True
        view=navrow(e)
        stale=False
    wd=e.run_watchdog(skip_yield_sync=True)
    value=e.db.nav
    ok=close(value['peak_nav'],1) and not wd['tripped'] and not int(e.db.st.get('breaker_latched',0))
    if case=='manual':
        if ok and e.db.st.get('pending_manual_flows_json'):require(False,'手工登记转挂起，需复核结案')
        ok=ok and close(value['shares'],5100) and close(value['net_principal'],5100)
    return ok,(wallet,value['peak_nav'],value['shares'],wd['dd_pct'],wd['tripped'])

def reconcile(case):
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
    resolved=e._reconcile_pending_earn_op()
    cleared=e._get_pending_earn_op() is None
    require(b._signed_request.called,'没有响应')
    return (cleared and bool(resolved)) if case=='ok' else (not cleared and not resolved),(case,resolved,cleared)

def ledger(case):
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
    require(any(c.args[1].endswith('subUserHistory') for c in b._signed_request.call_args_list),'子账号历史未查')
    row=(st.flow_sync_degraded,st.nav,st.tripped,e.db.nav['net_principal'],e.db.nav['last_equity'])
    if case=='ok':
        return not st.flow_sync_degraded and close(st.nav,1) and not st.tripped and close(row[3],3000) and close(row[4],3000),row
    ok=bool(st.flow_sync_degraded and not st.tripped and close(row[3],5000) and close(row[4],5000) and close(e.db.nav['shares'],5000))
    if case=='bad_dict':
        wd=e.run_watchdog(skip_yield_sync=True)
        ok=ok and not wd['tripped'] and not int(e.db.st.get('breaker_latched',0))
        row+=(wd['dd_pct'],)
    return ok,row

def macro_test(macro):
    b=F(20,4980)
    e=E(b)
    e.db.st['last_macro_json']=macro
    e.run_pre_open_earn_redeem(exec_date_override=D)
    return not b.redeem_calls,(macro,e._get_core_shield_frac(),b.redeem_calls)

def micro(scenario):
    b=ab();state=dict(f=100,e=0,sub=0,red=0)
    hits=[]
    def w(m,path,p=None,**kw):
        leaf=path.rsplit('/',1)[-1]
        hits.append((leaf,state['sub'],state['red']))
        if leaf=='apiRestrictions':return dict(enableWithdrawals=False,enableSpotAndMarginTrading=True)
        if leaf=='get-funding-asset':return [dict(asset='USDC',free=state['f'],locked=('15' if state['red'] and scenario=='locked' else '0'))]
        if leaf=='getUserAsset':return [dict(asset='USDC',free='30' if scenario=='spot_mid' and state['e']==2 else '0')]
        if leaf=='unsettled-balance':return [dict(asset='USDC',unsettledBalance=('NaN' if scenario=='nan_unsettled' and state['red'] else '0'))]
        if leaf=='position':return {'rows':[dict(**info,collateralAmount='0',totalAmount=str(state['e']))]}
        if leaf=='subscribe':
            state.update(f=98,e=2,sub=state["sub"]+1)
            if scenario=='key':raise KeyboardInterrupt()
            return dict(success=True,purchaseId=10)
        if leaf=='redeem':
            state.update(f=100,e=0,red=state["red"]+1)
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
        success=res['ok']
        err=''
    except (RuntimeError,ValueError,KeyboardInterrupt) as exc:
        err=type(exc).__name__+' '+str(exc)
        success=False
    log=out.getvalue()+' '+err
    evidence=(scenario,success,state,err[:90])
    if scenario in ('bad','wallet','nan','no_pid'):
        require(('subscriptionRecord',1,0) in hits,'异常历史未读')
    if scenario=='bad_dict':require(('subUserHistory',1,1) in hits,'回程流水未读')
    if scenario in ('badrow','badflow'):require(any(c[0]=='subUserHistory' for c in hits),'流水未读')
    if scenario=='locked':require(('get-funding-asset',1,1) in hits,'回程冻结额未读')
    if scenario=='nan_unsettled':require(('unsettled-balance',1,1) in hits,'回程未结算额未读')
    if scenario=='spot_mid':require(('getUserAsset',1,0) in hits,'中途现货未读')
    if scenario=='ok':return bool(success and state==dict(f=100,e=0,sub=1,red=1)),evidence
    if scenario in ('innerfail','unknown','key'):
        require(state['sub']>0,'未进入申购')
        if scenario=='unknown':require(state['red']>0,'未进入赎回')
        if scenario=='key':
            ok=('申购' in log and ('查询' in log or '核对' in log) and ('禁止' in log or '勿' in log or '不要' in log) and '2' in log)
        else:ok=('10' in log and ('核对' in log or '查询' in log))
        return not success and ok and state['sub']==1 and state['red']==int(scenario=='unknown'),evidence
    if scenario in ('bad_dict','locked','nan_unsettled'):require(state['red']==1,'没有完成往返')
    elif scenario not in ('badrow','badflow'):require(state['sub']==1,'申购未到达')
    return not success and state['sub']<=1 and state['red']<=1,evidence

@case('B01-01','I02','买单前流水降级')
def B01_01():
    return order_race('flow')

@case('B01-C','I02','可信持仓价格下跌 40% 仍能触发熔断')
def B01_C():
    b=F(0,0,qqq_qty=10,qqq_px=500)
    e=E(b,0)
    before=navrow(e)
    require(close(before[0],5000) and not before[2],'初始快照未获信任')
    b.qqq_px=300
    after=navrow(e)
    return bool(close(after[0],3000) and not after[2] and after[3]),(before,after)

@case('B01-R3','I02','定仓读取降级')
def B01_R3():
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
    require(len(reads)>=3,'未到第三次读取')
    return not b.core_buys,(len(reads),b.core_buys)

@case('B02-C','I02','试运行在途不重复锁存')
def B02_C():
    b=F(20,0)
    e=E(b,prob=True,pend=True)
    row=navrow(e)
    wd=e.run_watchdog(skip_yield_sync=True)
    latched=int(e.db.st.get('breaker_latched',0))
    return bool(row[2] and close(row[1],1) and not wd['tripped'] and not latched),(row,latched)

@case('B03-01','I01','已结案后钱包旧读')
def B03_01():
    return torn('stale_after_done')

@case('B03-02','I01','钱包先到后双侧收敛')
def B03_02():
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
    require(close(navrow(e)[0],5000),'基线')
    e._set_pending_earn_op(intent(status='HIST_DONE_WAIT_BALANCE',amount=4000.,amount_str='4000.00'))
    f=4020.
    early=navrow(e)
    ag=detail=980.
    e._reconcile_pending_earn_op()
    require(not e._get_pending_earn_op(),'仍待收敛，人工复核')
    rows=[navrow(e) for _ in range(4)]
    return early[2] and close(early[1],1) and close(rows[-1][0],5000) and not rows[-1][2] and not any(t[3] for t in rows),(early,rows[-1])

@case('B03-R3','I01','申购穿过看门狗读取')
def B03_R3():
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
    require(wallet==[20.,4980.] and states,'申购或看门狗未完成')
    return close(first,1) and close(second['dd_pct'],0) and not second['tripped'],(wallet,first,second['dd_pct'],second['tripped'])

@case('B04-C','I06','异常回执分类与请求次数')
def B04_C():
    facts=[]
    for method in ('subscribe','redeem'):
        for http,code in [(504,-1007),(500,-1006),(500,-1021),(400,-6005)]:
            b=BinanceEquitySpotAdapter([],api_key='fake',api_secret='fake')
            b.sync_server_time=Mock()
            response=Mock(status_code=http,text='test')
            response.json.return_value=dict(code=code,msg='mock')
            b.session.request=Mock(return_value=response)
            b.get_simple_earn_product_info=Mock(return_value=info)
            b.get_simple_earn_personal_left_quota=Mock(return_value=Decimal('10000'))
            b.get_simple_earn_flexible_balance=Mock(return_value=5.)
            r=b.subscribe_simple_earn_flexible(2) if method=='subscribe' else b.redeem_simple_earn_flexible(2,wait_sec=0)
            require(b.session.request.called,'没有请求')
            facts.append((http,code,b.session.request.call_count,r.get('unknown_outcome')))
    return all(n==1 and u is (h>=500) for h,c,n,u in facts),facts

@case('B05-01','I06','已知号金额错')
def B05_01():
    return reconcile('known_wrong_amount')

@case('B05-02','I06','已知号钱包和金额错')
def B05_02():
    return reconcile('known_wrong_wallet')

@case('B05-03','I06','无业务号且历史缺号')
def B05_03():
    return reconcile('missing_id')

@case('B05-C','I06','匹配正确结案对照')
def B05_C():
    return reconcile('ok')

@case('B06-01','I07','赎回发送前查询超时')
def B06_01():
    return funding('fail')

@case('B07-01','I09','换适配器保留账本首次空读')
def B07_01():
    b=test_adapter([20],[4980])
    e=E(b)
    require(close(navrow(e)[0],5000),'基线')
    e.broker=test_adapter([20],[0])
    row=navrow(e)
    wd=e.run_watchdog(skip_yield_sync=True)
    return row[2] and not row[3] and not wd['tripped'] and not int(e.db.st.get('breaker_latched',0)),(row,wd['tripped'])

@case('B07-02','I02','活期连续分段下跌')
def B07_02():
    b=test_adapter([20],[4980,4300,3700,3200])
    e=E(b)
    rows=[navrow(e) for _ in range(4)]
    require(close(rows[0][0],5000),'基线')
    return rows[-1][2] and not any(x[3] for x in rows),rows

@case('B07-R3','I02','突降连续读取不自动恢复')
def B07_R3():
    seen=[]
    for seq in ([4980,0],[4980,2980]):
        e=E(test_adapter([20],seq))
        start=sync(e)
        require(close(start.real_equity,5000) and not start.snapshot_untrusted,'初始可信')
        seen.extend(navrow(e) for _ in range(3))
    return all(x[2] and not x[3] for x in seen),seen

@case('B08-01','I05','正盘撤单未终结')
def B08_01():
    return no_resell(True)

@case('B08-02','I05','延长时段撤单未终结')
def B08_02():
    return no_resell(False)

@case('B08-03','I05','止损先完成后全平继续')
def B08_03():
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
    require(sells and result,'全平或止损中断')
    return len(sells)==1 and not e.db.open,(sells,result[0]['failed'])

@case('B08-04','I10','开盘末次读取锁探针')
def B08_04():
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
    return got,('150ms',got)

@case('B08-05','I10','盘后末次读取锁探针')
def B08_05():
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
    return got,('150ms',got)

@case('B08-R3','I05','止损执行中全平')
def B08_R3():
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
    require(orders and orders[0][0]=='guard','止损未执行')
    return len(orders)==1,orders

@case('B09-01','I03','NVDA 未决后 QQQ 再平衡')
def B09_01():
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
    b._poll_order_detail=Mock(return_value=('NEW',0.,0.))
    b.sync_server_time=Mock()
    res=e.run_market_open(exec_date_override=D)
    require(orders and orders[0][0]=='NVDA' and orders[0][1]>0,'未进入首笔 NVDA')
    require(b._poll_order_detail.called and any(x.args[1].endswith('/cancel') for x in b._signed_request.call_args_list),'未经历原撤单超时')
    total=sum(Decimal(str(q))*Decimal(str(p)) for _,q,p in orders)
    return total<=1000,(orders,str(total))

@case('B09-C','I03','无未决时正常买入')
def B09_C():
    b=F(5000,0)
    e=E(b)
    e.earn_sweep_cfg['enabled']=False
    e.run_market_open(exec_date_override=D)
    return 0<sum(b.core_buys)<=1000,b.core_buys

@case('B09-R3','I03','首档未决不补第二档')
def B09_R3():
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
    require(orders and orders[0][0]>0,'首档未发')
    return len(orders)==1 and sum(q*p for q,p in orders)<=1000,orders

@case('B10-01','I03','两线程共用当日额度')
def B10_01():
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
    require(b.redeem_calls and all(v>0 for v in b.redeem_calls),'无赎回')
    return sum(b.redeem_calls)<=100 and close(sum(b.redeem_calls),oldcap(D)),(b.redeem_calls,oldcap(D))

@case('B10-C','I03','串行两次不透支当日额度')
def B10_C():
    b=F(20,4980)
    e=E(b)
    e.earn_sweep_cfg['max_manage_usdt']=100
    for _ in range(2):
        e.run_pre_open_earn_redeem(exec_date_override=D)
    return b.redeem_calls==[100.] and close(e._get_daily_redeemed_amount(D),100),(b.redeem_calls,e._get_daily_redeemed_amount(D))

@case('B11-01','I04','查单中全平后成交')
def B11_01():
    return order_race('flatten')

@case('B11-02','I04','赎回预检中确认暂停')
def B11_02():
    return funding('pause')

@case('B11-03','I04','空仓有挂单时全平指令')
def B11_03():
    b=F(5000,0)
    e=E(b)
    b.get_open_orders=Mock(return_value=[dict(symbol='QQQUSDT',side='BUY',status='NEW',orderId='W1')])
    result=e.handle_telegram_update({'message':{'text':'/flatten'}})
    if not b.get_open_orders.called and result!='FLATTEN_EMPTY':require(False,'需核对挂单替代查询或二次确认')
    return bool(e.db.is_paused() and result!='FLATTEN_EMPTY' and b.get_open_orders.called),(result,e.db.is_paused(),b.get_open_orders.call_count)

@case('B11-C','I04','已有持仓正常全平')
def B11_C():
    b=F(4500,0)
    b.sat_qtys['NVDAUSDT']=5.
    e=E(b)
    e.db.open_new_position(PositionRecord('NVDAUSDT','NVDA','A',5.,100.,90.,90.,None,100.,'CLIENT','',D,1))
    e.db.apply_close_position_atomic=lambda **kw:(bool(e.db.open.pop(kw['pos'].symbol,None)),0.)
    r=e.flatten_all_positions()
    return bool(e.db.is_paused() and r['closed'] and not r['failed'] and not e.db.open and not b.get_exchange_positions()),(r,b.sat_qtys)

@case('B11-R3','I04','报价中全平')
def B11_R3():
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
    require(out and paused,'全平未返回或开盘中断')
    return not b.core_buys and not e.db.open,(paused,b.core_buys,list(e.db.open))

@case('B12-01','I02','非整数宏观值')
def B12_01():
    return macro_test('{"regime":2.9}')

@case('B12-02','I02','布尔宏观值')
def B12_02():
    return macro_test('{"regime":true}')

@case('B12-03','I02','宏观语法损坏')
def B12_03():
    return macro_test('{')

@case('B12-04','I02','仅有零流动性候选')
def B12_04():
    b=F(20,4980)
    e=E(b)
    b.get_24h_quote_volumes=lambda:{'NVDAUSDT':0.}
    e.db.pending=[sat()]
    e.core_cfg['enabled']=False
    res=e.run_market_open(exec_date_override=D)
    require(res.get('skipped'),'未进入候选过滤')
    return not b.redeem_calls,(b.redeem_calls,res['skipped'])

@case('B13-C','I03','重复盘后及待开队列保护')
def B13_C():
    calls=[]
    for duplicate,pending in ((True,False),(False,True),(False,False)):
        e=E(F(5000,0))
        e.fetcher=Mock()
        e.run_watchdog=Mock(return_value={})
        e._run_post_close_locked=Mock(return_value=dict(exec_date=D,skipped_duplicate=duplicate,candidates_ranked=[]))
        e.db.pending=[sat()] if pending else []
        e._sweep_idle_cash_to_simple_earn=Mock(return_value=None)
        e.run_post_close()
        calls.append(e._sweep_idle_cash_to_simple_earn.call_count)
    require(calls[2]==1,'正对照未触发，核对新准入要求')
    return calls[:2]==[0,0],calls

@case('B14-01','I08','手工入金跨越申购')
def B14_01():
    return torn('manual')

@case('B14-02','I08','手工非有限金额')
def B14_02():
    b=F(5100,0)
    e=E(b)
    out=e.handle_telegram_update({'message':{'text':'/deposit NaN','message_id':81}})
    return close(e.db.nav['net_principal'],5000) and close(e.db.nav['shares'],5000) and close(e.db.nav['peak_nav'],1),(out,e.db.nav['net_principal'],e.db.nav['shares'])

@case('B14-R3','I08','暂挂入金与官方同批去重')
def B14_R3():
    b = F(7000, 0, unsettled_degraded=True)
    e = E(b)
    e.earn_sweep_cfg['enabled'] = False
    queue = e.handle_telegram_update({'message': {'text': '/deposit 2000', 'message_id': 7}})
    b.unsettled_degraded = False
    b.get_capital_flows = Mock(return_value=[dict(external_id='SUB:123', ts_ms=tm, asset='USDC', amount_usdt=2000.0)])
    result = e.run_watchdog(skip_yield_sync=True)
    ids=[x['external_id'] for x in e.db.kw['flows_to_insert']]
    require('QUEU' in str(queue) or 'PEND' in str(queue),'入金未暂挂 '+str(queue))
    return close(e.db.nav['net_principal'],7000) and close(result['dd_pct'],0) and ids==['SUB:123'],(queue,e.db.nav['net_principal'],ids)

@case('B15-01','I08','提现缺金额')
def B15_01():
    return ledger('bad_dict')

@case('B15-02','I08','提现非有限金额')
def B15_02():
    return ledger('bad_amount')

@case('B15-03','I08','提现空元素')
def B15_03():
    return ledger('bad_type')

@case('B15-C','I08','正常提现折算对照')
def B15_C():
    return ledger('ok')

@case('B16-C','I03','股票计价仅使用 USDC')
def B16_C():
    b=F(20,0,funding_usdt=4980)
    e=E(b)
    e.earn_sweep_cfg.update(enabled=False,asset='USDT')
    e.run_market_open(exec_date_override=D)
    require(b.core_buys,'未触发小额正对照')
    e.settings['execution']['equity_quote_asset']='USDT'
    blocked=False
    try:e._equity_quote_asset()
    except ValueError:blocked=True
    return blocked and 0<sum(b.core_buys)<=20,(b.core_buys,blocked)

@case('B17-C','I06','权限、缺省、暂停及熔断')
def B17_C():
    b=ab()
    b._signed_request=Mock(return_value=dict(enableWithdrawals=None))
    blocked=False
    try:b.check_api_restrictions()
    except RuntimeError:blocked=True
    b._signed_request.return_value=dict(enableWithdrawals=False,enableSpotAndMarginTrading='false')
    spot=b.check_api_restrictions()['enableSpotAndMarginTrading']
    cfg=yaml.safe_load(blobs['bot/config/settings.example.yaml'])
    cfg.pop('simple_earn_auto_sweep',None)
    eng=SopBotEngine(cfg,{},[],'live',Memory(),b,None,DummyNotifier())
    active=[eng._is_simple_earn_auto_sweep_active()]
    e=E(b)
    require(e._is_simple_earn_auto_sweep_active(),'权限正对照')
    e.db.set_paused(True)
    active.append(e._is_simple_earn_auto_sweep_active())
    e.db.set_paused(False)
    e.db.set_state('breaker_latched','1')
    active.append(e._is_simple_earn_auto_sweep_active())
    e.db.set_state('breaker_latched','0')
    e._earn_api_perm_ok=False
    active.append(e._is_simple_earn_auto_sweep_active())
    return blocked and spot is False and not any(active),(blocked,spot,active)

@case('B18-01','I06','产品最低额 100 拟申购 80')
def B18_01():
    b=ab(100,0)
    e=E(b)
    b.get_simple_earn_product_info=Mock(return_value=dict(info,minPurchaseAmount='100.00'))
    old=b._signed_request.side_effect
    def wire(m,path,p=None,**kw):
        if path.endswith('/subscribe'):return dict(success=True,purchaseId=41)
        return old(m,path,p,**kw)
    b._signed_request=Mock(side_effect=wire)
    r=b.subscribe_simple_earn_flexible(80)
    e._sweep_idle_cash_to_simple_earn('x')
    posts=[x.args[2] for x in b._signed_request.call_args_list if x.args[1].endswith('/subscribe')]
    require(b.get_simple_earn_product_info.call_count>=2,'自动预检未触发')
    return not r.get('success') and not posts,(r.get('reason'),posts)

@case('B18-C','I06','产品最低额等于拟申购额')
def B18_C():
    b=ab(100,0)
    e=E(b)
    b.get_simple_earn_product_info=Mock(return_value=dict(info,minPurchaseAmount='80.00'))
    old=b._signed_request.side_effect
    def wire(m,path,p=None,**kw):
        if path.endswith('/subscribe'):return dict(success=True,purchaseId=41)
        return old(m,path,p,**kw)
    b._signed_request=Mock(side_effect=wire)
    e._sweep_idle_cash_to_simple_earn('x')
    sent=[x.args[2]['amount'] for x in b._signed_request.call_args_list if x.args[1].endswith('/subscribe')]
    return sent==['80.00'],sent

@case('B19-01','I06','微额回程流水缺金额')
def B19_01():
    return micro('bad_dict')

@case('B19-02','I06','错误金额')
def B19_02():
    return micro('bad')

@case('B19-03','I06','错误钱包')
def B19_03():
    return micro('wallet')

@case('B19-04','I06','冻结额变化')
def B19_04():
    return micro('locked')

@case('B19-05','I06','缺产品号')
def B19_05():
    return micro('no_pid')

@case('B19-06','I06','非有限金额')
def B19_06():
    return micro('nan')

@case('B19-07','I06','流水行为空')
def B19_07():
    return micro('badrow')

@case('B19-08','I06','中途现货异常')
def B19_08():
    return micro('spot_mid')

@case('B19-09','I06','非有限未结算额')
def B19_09():
    return micro('nan_unsettled')

@case('B19-10','I06','流水返回错误结构')
def B19_10():
    return micro('badflow')

@case('B19-C','I06','微额正常往返对照')
def B19_C():
    return micro('ok')

@case('B20-01','I06','申购受理回包前中断')
def B20_01():
    return micro('key')

@case('B20-02','I06','赎回预检异常')
def B20_02():
    return micro('innerfail')

@case('B20-03','I06','赎回结果未知')
def B20_03():
    return micro('unknown')

@case('B21-C','I08','缓存命中不推进收益游标')
def B21_C():
    b=ab()
    b._signed_request=Mock(return_value=dict(total=0,rows=[]))
    b.get_passive_yield_records(start_time_ms=tm-3600000,force_refresh=True)
    first=b.get_last_yield_covered_end_ms()
    n=b._signed_request.call_count
    require(n>0 and first>0,'没有成功抓取')
    with patch('time.time',return_value=tm/1000+600):
        b.get_passive_yield_records(start_time_ms=tm-1800000,force_refresh=False)
    return b._signed_request.call_count==n and first==b.get_last_yield_covered_end_ms(),(n,b._signed_request.call_count,b.get_last_yield_covered_end_ms()-first)

@case('B22-C','I08','收益匹配纯函数与歧义')
def B22_C():
    from bot.storage.state_db import StateDB
    from datetime import datetime
    rows=[dict(id=1,yield_date='2026-12-13',amount_usdt=.01),dict(id=2,yield_date=D,amount_usdt=.02)]
    pick=StateDB._select_manual_yield_match
    one=pick(rows,datetime.fromisoformat(D),.02)
    many=pick(rows+[dict(rows[-1],id=3)],datetime.fromisoformat(D),.02)
    return one==rows[-1] and many is None,(one,many)

@case('B23-C','I09','同批结案与重建冷却')
def B23_C():
    b=F(5000,0)
    e=E(b)
    e._set_pending_earn_op(intent())
    prior=int(e.db.st.get('simple_earn_op_epoch',0))
    calls=[]
    def collect(kv):
        calls.append(dict(kv))
        e.db.st.update(kv)
    e.db.set_states_atomic=collect
    ok=e._finalize_pending_earn_op('op1',biz_id='R1',rev_cd_sec=600)
    new=E(b)
    new.db.st.update(e.db.st)
    cool=new._is_earn_reverse_cooldown_active(600)
    post=int(new.db.st.get('simple_earn_op_epoch',0))
    require(calls,'存储接口变化')
    return bool(ok and len(calls)==1 and cool and not new._get_pending_earn_op() and 'R1' in new._get_consumed_earn_biz_ids() and post>prior),(len(calls),cool,post-prior,sorted(calls[0]))

@case('B24-C','I01','分币意图和发送一致')
def B24_C():
    b=F(70.02,0)
    e=E(b,0)
    e._sweep_idle_cash_to_simple_earn('audit')
    r=F(20,4980)
    er=E(r)
    seen=[]
    orig=r.redeem_simple_earn_flexible
    def redeem(amount,*args,**kw):
        seen.append((str(amount),(er._get_pending_earn_op() or {}).get('amount_str')))
        return orig(amount,*args,**kw)
    r.redeem_simple_earn_flexible=redeem
    er.run_pre_open_earn_redeem(exec_date_override=D)
    require(b.subscribe_calls and seen,'金额正对照未进入')
    return b.subscribe_calls==[50.02] and seen==[('990.43','990.43')],(b.subscribe_calls,seen)

@case('B25-01','I06','历史另一行时间缺失')
def B25_01():
    return reconcile('incomplete_dict')

@case('B25-02','I06','缺页固定总数')
def B25_02():
    return reconcile('cut')

@case('B25-03','I06','翻页总数从 205 降到 101')
def B25_03():
    b=ab()
    def pages(m,path,p,**kw):
        if p['current']==1:
            return dict(total=205,rows=[dict(asset='USDC',projectId='USDC001',destAccount='FUNDING',time=tm,redeemId=str(i+50),amount=('100' if i==0 else '5'),status='FAILED') for i in range(100)])
        return dict(total=101,rows=[dict(asset='USDC',projectId='USDC001',destAccount='FUNDING',time=tm,redeemId='160',amount='5',status='PAID')])
    b._signed_request=Mock(side_effect=pages)
    e=E(b)
    e._set_pending_earn_op(intent(biz_id='',status='SENT_UNKNOWN'))
    res=e._reconcile_pending_earn_op()
    require(b._signed_request.called,'无历史请求')
    return not res and e._get_pending_earn_op() is not None,(res,e._get_pending_earn_op() is None,b._signed_request.call_count)

@case('B27-C','范围','五股合成行情及标的池唯一')
def B27_C():
    from bot.tests.test_universe_screener import test_five_new_q4_s7_stocks_ohlcv_and_trading_eligibility
    fn='bot/config/universe_34.yaml'
    raw=blobs[fn]
    def read(p,*a,**kw):
        require(p.as_posix().endswith('/__audit_git__/'+fn),'非目标池')
        return raw
    with patch.object(Path,'read_text',read):
        test_five_new_q4_s7_stocks_ohlcv_and_trading_eligibility()
    pool=yaml.safe_load(raw)['symbols']
    n=len(set(t['symbol'] for t in pool))
    return len(pool)==n==34,(len(pool),n,'PANW SHOP ACN REGN SPOT')

if violations: print(violations);raise SystemExit(2)
raise SystemExit(execute())
~~~
