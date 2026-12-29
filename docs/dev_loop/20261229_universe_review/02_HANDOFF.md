# 美股与加密选池评估交接单

2026 年 12 月 29 日 · 本地基线 `dc4d408` · 只读分析

**优先让同一批行情得到可复现的名单，并把“没有数据”单列。** 在此基础上，美股验证每次替换能否增加可成交的独立机会，加密验证备选是否持续具备流动性。保留目前的池子规模和人工审批。下文的数字衡量名单变化或数据质量，不代表新增收益。

## 当前如何选池

| 环节 | 美股 | 加密 |
|---|---|---|
| 观察范围 | [34 只](../../../bot/config/universe_34.yaml)中 28 只正股参加筛选，6 只基金不参与换股。QQQ 用作底仓，SPY 用作强弱基准 | [六个核心永续](../../../bot/config/crypto_universe_6.yaml)为 BTC、ETH、SOL、BNB、LINK、SUI |
| 筛选方法 | S7 取横截面百分位。126 日成交额中位数占 35%，126 日波幅占 25%，126 日相对 SPY 超额占 25%，63 日上涨平滑度占 15%。财报和主题影响综合分 | 核心币的日成交额低于 2,000 万美元或点差超过 0.20% 时提示关注。池外按 24 小时成交额排序，至少 5,000 万美元且点差不超过 0.20%，列出至多五个备选 |
| 进出约束 | 池外须满足波幅、长期趋势、双周期相对强度及日均成交额等条件。前 20 优先。黄牌跌出前 45 后才考虑换，替补需高出 3 分以上。红牌不享受缓冲。行业上限 35%，单次建议至多 5 对 | [治理手册](../../universe_governance_sop_zh.md)要求季度内持续跌出前 20 或有重大风险才复核，单季最多换一个。当前程序只做快照，未追踪整季名次 |
| 与开仓的关系 | [引擎 A](../../../bot/core/strategy_us_v3b.py#L311)从正股找日线突破，[按相对强弱排序](../../../bot/core/portfolio.py#L22)，最多 4 个卫星仓 | [四小时双引擎](../../../bot/core/strategy_crypto_v7.py#L480)做多和做空，最多 3 仓。体检里的相对强度和均线未用于自动换币 |

[筛选器](../../../bot/tools/universe_screener.py#L1937)和 [Telegram 入口](../../../bot/runner.py#L5306)只生成报告。上次[实盘前复核](../../reports/universe_review_s7_live_20261214.md)采用空主题、空个股备注和财报加分，最后两席由人工决定。缺少本地专用文件时，当前代码会读取[带主题分的示例配置](../../../bot/config/universe_awareness.example.yaml)。本轮不推断远端使用哪份配置。

## 一、先修复会改变判断的问题

| 发现 | 本地证据 | 建议验收标准 |
|---|---|---|
| 离线缺股引发行业误报 | 现有 34 只仅载入 25 只，其中正股 19 只。半导体 8 只按完整配置为 28.6%，按成功取数的行数变成 42.1%。[现有测试](../../../bot/tests/test_universe_screener.py#L125)明确记录了 9 只缺口 | 同时显示配置数、有效数、缺失名单。行业分母用完整 28 只。覆盖不足时仅给诊断，暂停正式替换建议 |
| 同值因子受输入顺序影响 | 2026-12-07 离线宽池中，95 只正股有 43 只平滑度为零。[百分位算法](../../../bot/tools/universe_screener.py#L580)给相同值依次分配不同名次。仅反转池内、池外各自顺序，默认配置有 71 只变名次。清零主题分后有 73 只变化，最大 14 位，前 20 和前 45 各换一席 | 每项因子并列取平均百分位，总分相同固定排序。临时替换百分位函数后，客观版倒序测试变化为 0。正式验收还应覆盖随机乱序、临界分与重复记录 |
| 不同范围的排名互相混用 | 本地快速扫描只有 22 只正股，均落在前 45。全盘扫描有 95 只。上次线上归档有 514 只有效标的 | 快速模式只体检，显示上一次完整排名与时间。季度换股只用同一范围、同一收盘时点的排名，标明参与排名的正股数 |
| 美股流动性检查不完整 | [数据装载](../../../bot/tools/universe_screener.py#L1698)把场内成交额设为空，[候选判断](../../../bot/tools/universe_screener.py#L516)允许空值通过。[盘口探测](../../../bot/tools/universe_screener.py#L979)只覆盖在架池内股与排名靠前的 25 只在架池外股。未取到点差也可能被展示为休市 | 区分通过、未通过、待核验。每个拟换入标的单独核验在架、点差及成交额来源。场内成交额无法取到时显式披露，不能用美股日线成交额冒充 |
| 加密体检会误报健康 | 模拟流动性接口失败，六币均有历史行情时全部为绿色。模拟六币行情也全部缺失时，[摘要](../../../bot/tools/universe_screener.py#L2202)仍报全部健康。另有 999 根四小时柱在本例只聚合出 168 个自然日，[均线周期被缩短](../../../bot/tools/universe_screener.py#L1163) | 逐币报告缺数、过期或不可交易。仅六币全部核验通过才显示全绿。只用完整收盘日，少于 200 日时均线显示样本不足 |
| 持仓未知会被当作空仓 | [持仓读取](../../../bot/tools/universe_screener.py#L246)失败返回空集合。临时数据库路径含 `#` 时复现。已知持仓仍可能出现在替换建议中并带锁标记 | 持仓未知时保留排名，暂缓可执行清单。已持有的移出计划单列为待自然退出，不改变现有止损或仓位 |

## 二、先把回测和实际规则对齐

[27 年对比报告](../../stock_selection_27y_tournament_20261213.md#L39)的季度缓冲组年化 17.31% 只能归到当时的实验。至少有三处差异。

1. **平滑度方向不同。** [历史公式](../../../backtest/audit_2adb957_cleanroom/cleanroom_core.py#L1002)对净位移取绝对值，连续下跌也可以有较高效率。[现用公式](../../../bot/tools/universe_screener.py#L325)合并上涨效率和正斜率拟合度。用同一组 99 只历史母池、相同前三项、并列取平均，只替换这 15% 的定义。2000 年至 2026 年共 108 个季度，99 季的前 20 名不同，平均每季变 2.76 席。这里比较入围名单，未模拟最终换股或收益。
2. **容量和缓冲不同。** [季度缓冲试验](../../../backtest/run_stock_selection_27y_tournament.py#L571)设为 30 只、行业比例参数 1.0。行业 35% 在另一组年换试验中比较。现有[换股规则](../../../bot/tools/universe_screener.py#L897)用 28 只、红黄牌、分差、行业限制与单次换股上限。前 20 是优先条件，后续可以递补。
3. **同名静态池成分不同。** [A1 的 Q4 名单](../../../backtest/run_a1_h1_cert.py#L57)仍含 GS、JPM、NFLX、QCOM、XOM。现配置已换入 ACN、PANW、REGN、SHOP、SPOT。旧名单仍可作固定对照，单列当前版本并写明生效时间。离线筛选漏掉的另外四只 CCL、CRWD、PDD、RKT 已有本地日线，[历史引擎会额外装载](../../../backtest/audit_2adb957_cleanroom/cleanroom_core.py#L1028)。

## 三、值得验证的两个方向

### 美股按组合新增机会评价替换

保持 28 只和 4 个卫星仓。每季在同一时点并排保存原池、按现规则生成的建议名单和人工终选名单。先做记录，下一季分别按原交易引擎回放。每个换股对回答三个问题。

- 新股发出有效信号时，有多少次仍有空位且通过开盘校验？有多少次和已有行业同时突破？
- 这次替换增加了哪些成交，挤掉了哪些原本能成交的股票？计入闲置资金转投 QQQ 的差异后，净贡献如何？
- 去掉贡献最大的一只股票、提高交易摩擦后，结论能否保持？同时核对最大回撤、头部盈利损失、换手和 65/35 联合账户。

先验证“同等质量下优先带来独立机会”的假设。只用决策前已知的数据生成候选，把下一季结果留作检验。历史缺失的在架状态、财报披露时点、报价及人工判断须单列。[已测的一种季度动态方案](../../dir_b_us_alpha_expansion_cert_20261222.md#L7)虽在 5.9 年联合账户缩小回撤 1.095 个百分点，年化也减少 0.505 个百分点。该方案另有排序和留任规则，不能据此判定当前 S7 无效。

### 加密分开监控突发风险和备选稳定性

保留六币，短期成交额、点差和交易状态用于当日预警。另建只读备选记录，统计 30 日成交额中位数、整季处于主流排名的天数、点差高分位、资金费和同向止损重叠。长期排名不能冲掉当天停牌或流动性异常。

本地做了小范围验证。2026-09-17 至 12-15，固定 34 币历史样本排除六个核心，余下 28 个合约。仅为隔离窗口差异，选取有连续 119 个完整日的 27 个合约，排除 TON。采用四小时收盘价乘成交量的日合计近似成交额，保留 5,000 万美元门槛，比较每日前五名。89 次相邻日比较中，单日榜有 **48 次**改变成分，30 日中位数榜有 **2 次**。后者反应较慢，适合评估持续性。

这组比较使用事后固定样本，缺历史点差和全市场上下架记录，不是实时备选榜或收益回测。后续采集可用[币安官方行情接口](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)中的合约类别、滚动 24 小时 `quoteVolume` 与已收盘 K 线的计价成交额字段，分别保存快照和完整日数据。

[扩至 12 币的两套方案](../../dir_c_crypto_pit_expansion_cert_20261222.md#L42)同时改变了仓位槽数等条件，均未通过，不能把表现变化全部归到币数。[近期亏损复盘](../20261228_crypto_loss_review/03_FINDINGS.md#L45)也显示历史上同一时刻三笔 V6 空单的 11 批中有 9 批合计盈利。先按批次拆解共同损失和共同盈利，暂不据最近几笔亏损换币。

## 四、实测与交接

本轮为直接咨询，没有指定开发派单。唯一新增文件为本交接单。没有修改策略、配置、测试、行情或既有回测结果。没有访问生产账户、VPS、TradingView 或发送通知。本轮未跑收益认证。

在工作区根目录运行筛选器专项测试，默认临时目录含 `#`，首次为 `1 failed, 13 passed in 1.00s`，失败项为 `test_readonly_open_position_lock_and_real_offline_run`。首次指定临时目录时父目录尚不存在，得到 `9 passed, 5 errors in 0.53s`。创建父目录后用不含 `#` 的新路径复跑，原代码 **`14 passed in 4.66s`**。此结果不代表上述缺口已经修复。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest bot/tests/test_universe_screener.py -q -p no:cacheprovider
New-Item -ItemType Directory -Path '.pytest_cache' -Force | Out-Null
$testDir = Join-Path '.pytest_cache' ('pool-review-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest bot/tests/test_universe_screener.py -q -p no:cacheprovider --basetemp $testDir
```

以下为三个只读诊断的复现命令。第一个通过临时模拟数据源测试接口故障，未向外发起行情请求。各段独立执行。

<details>
<summary>快照、顺序与缺数据测试</summary>

```powershell
@'
import ast, logging, sqlite3, tempfile, yaml
from pathlib import Path
from collections import Counter
from unittest.mock import patch
from bot.tools import universe_screener as s
cfg=yaml.safe_load(Path("bot/config/universe_34.yaml").read_text(encoding="utf-8"))["symbols"]
syms={x["symbol"] for x in cfg}
us=[x for x in cfg if x["category"]!="etf_pos"]
a1=next(set(ast.literal_eval(n.value)) for n in ast.parse(Path("backtest/run_a1_h1_cert.py").read_text(encoding="utf-8-sig")).body if isinstance(n,ast.AnnAssign) and n.target.id=="Q4_NEW34_SYMS")
print("only in config",sorted(syms-a1),"only in Q4",sorted(a1-syms))
r=s.run_screening(source="offline",scope="us_broad")
a=[s.UsScreenRow(**x) for x in r["in_pool"]]
b=[s.UsScreenRow(**x) for x in r["out_pool"]]
print("coverage",len(a),len(b),sorted(syms-{x.symbol for x in a}))
print("sector",Counter(x["sector"] for x in us).most_common(1),len(us),r["sector_stats"][0]["weight_pct"])
print("dates",Counter(x.last_date for x in a+b))
print("offline crypto",Counter((x["last_date"],x["vol_24h_m"],x["spread_pct"],x["verdict"]) for x in r["crypto"]))

def rank(a,b):
    s.apply_s7_cross_sectional_ranking(a,b)
    return {x.yahoo:x.s7_rank for x in a+b if x.s7_rank}
def midrank(vals):
    n=len(vals)
    return [(sum(x<v for x in vals)+(vals.count(v)-1)/2)/(n-1) for v in vals]
first,second=rank(a,b),rank(a[::-1],b[::-1])
print("default",sum(first[k]!=second[k] for k in first))
for x in a+b: x.awareness_delta=0
old=rank(a,b)
new=rank(a[::-1],b[::-1])
print("ranked, zero smoothness, reordered, largest move",len(old),sum(x.s7_rank>0 and x.smoothness_pct==0 for x in a+b),sum(old[k]!=new[k] for k in old),max(abs(old[k]-new[k]) for k in old))
for n in (20,45):
    print("boundary",n, sorted(k for k in old if old[k]<=n<new[k]), sorted(k for k in old if new[k]<=n<old[k]))
with patch.object(s,"_pct_ranks",midrank):
    x,y=rank(a,b),rank(a[::-1],b[::-1])
    print("midrank",sum(x[k]!=y[k] for k in x))
backup=s._load_4h_bars
def local(sym,**kw):
    return backup(Path("backtest/data/v6_longterm")/f"crypto_{sym}_4h.csv")[-999:]
logging.disable(logging.WARNING)
with patch.object(s.requests.Session,"get",side_effect=OSError("test")):
    for bars in (local,lambda *args,**kw: []):
        with patch.object(s,"_fetch_binance_futures_4h",bars):
            rows,_=s.evaluate_crypto_universe(Path("bot/config/crypto_universe_6.yaml"),source="live")
            card=s.format_screen_telegram_card(dict(r,crypto=[s.asdict(x) for x in rows]))
            print("received",len(rows),card.splitlines()[-1])
print("daily bars",len(s.aggregate_utc_daily(local("BTCUSDT"))))
Path(".pytest_cache").mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=".pytest_cache") as d:
    for name in ("demo.db","demo#1.db"):
        p=(Path(d)/name).resolve()
        with sqlite3.connect(str(p)) as db:
            db.execute("create table positions(symbol text,status text)")
            db.execute("insert into positions values ('EXAMPLE','OPEN')")
        db.close()
        print(name, s.read_open_position_symbols(str(p)))
'@ | bot\.venv\Scripts\python.exe -B -X utf8 -
```

实际输出

```text
only in config ['ACNUSDT', 'PANWUSDT', 'REGNUSDT', 'SHOPUSDT', 'SPOTUSDT'] only in Q4 ['GSUSDT', 'JPMUSDT', 'NFLXUSDT', 'QCOMUSDT', 'XOMUSDT']
coverage 25 76 ['ACNUSDT', 'CCLUSDT', 'CRWDUSDT', 'PANWUSDT', 'PDDUSDT', 'REGNUSDT', 'RKTUSDT', 'SHOPUSDT', 'SPOTUSDT']
sector [('半导体与AI算力', 8)] 28 42.1
dates Counter({'2026-12-07': 101})
offline crypto Counter({('2026-12-03', None, None, '🟢 核心保留'): 6})
default 71
ranked, zero smoothness, reordered, largest move 95 43 73 14
boundary 20 ['DELL'] ['HOOD']
boundary 45 ['MRK'] ['GE']
midrank 0
received 6 🪙 <b>加密6核:</b> 🟢 全部健康保留
received 0 🪙 <b>加密6核:</b> 🟢 全部健康保留
daily bars 168
demo.db {'EXAMPLE'}
demo#1.db set()
```

</details>

<details>
<summary>按季度比较两种平滑度</summary>

```powershell
@'
from backtest import run_stock_selection_27y_tournament as t
from bot.tools.universe_screener import calc_trend_smoothness
from statistics import fmean
from collections import Counter
from itertools import groupby
data=t.load_all_clean_us_data()
qqq,spy=data["QQQUSDT"],data["SPYUSDT"]
stocks=[u for k,u in data.items() if k not in ("QQQUSDT","SPYUSDT","VIX")
        and u.cat not in ("macro","etf_pos","etf_inv","gold")]
qdates={}
for b in qqq.bars:
    if 2000<=b["year"]<=2026:
        qdates.setdefault((b["year"],(b["month"]-1)//3),b["date"])
def twice_midrank(v):
    m={}
    used=0
    for x,g in groupby(sorted(v)):
        n=len(list(g))
        m[x]=2*used+n-1
        used+=n
    return [m[x] for x in v]
diff=[]
for date in qdates.values():
    f={}
    for u in stocks:
        i=u.by_date.get(date)
        if i is None: continue
        x=t.compute_stock_features_causal(u,spy,i,date)
        if x is None: continue
        x["smooth"]=calc_trend_smoothness(u.close[i-64:i])[0]
        f[u.symbol]=x
    def top20(smooth):
        score=dict.fromkeys(f,0)
        for key,w in (("med_dv",35),("atr_med126",25),("rs126_ex",25),(smooth,15)):
            for k,r in zip(f,twice_midrank([z[key] for z in f.values()])):
                score[k]+=w*r
        return set(sorted(score,key=lambda k:(-score[k],k))[:20])
    assert len(f)>=20
    diff.append(len(top20("er63")-top20("smooth")))
print(len(stocks),len(diff),min(qdates.values()),max(qdates.values()),sum(d>0 for d in diff),sum(diff),round(fmean(diff),2),sorted(Counter(diff).items()))
'@ | bot\.venv\Scripts\python.exe -B -X utf8 -
```

实际输出

```text
99 108 2000-01-03 2026-10-01 99 298 2.76 [(0, 9), (1, 27), (2, 23), (3, 11), (4, 17), (5, 8), (6, 9), (7, 2), (8, 2)]
```

</details>

<details>
<summary>加密备选名单稳定性</summary>

```powershell
@'
from datetime import date,timedelta
from pathlib import Path
from statistics import median,fmean
from collections import defaultdict
import math,json,csv,yaml
root=Path("backtest/data/crypto_xs_25_pit")
meta=json.loads((root/"manifest.json").read_text(encoding="utf-8"))
core={x["symbol"] for x in yaml.safe_load(Path("bot/config/crypto_universe_6.yaml").read_text(encoding="utf-8"))["symbols"]}
last=date.fromisoformat(meta["end_boundary_utc"][:10])-timedelta(days=1)
end=(last-date(1970,1,1)).days
h4=14400000
by={}
for sym in meta["symbols"]:
    if sym in core: continue
    grouped=defaultdict(list)
    with (root/f"fapi_{sym}_4h.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            t=int(r["open_time"])
            d,j=divmod(t,6*h4)
            if d<end-118 or d>end: continue
            o,h,l,c,v=[float(r[k]) for k in ("open","high","low","close","volume")]
            if j%h4==0 and int(r["close_time"])==t+h4-1 and 0<l<=min(o,c)<=max(o,c)<=h and v>0 and math.isfinite(c*v):
                grouped[d].append((j//h4,c*v/1e6))
    by[sym]={d:math.fsum(x[1] for x in rows) for d,rows in grouped.items() if sorted(i for i,_ in rows)==list(range(6))}
eligible=[s for s,q in by.items() if len(q)==119]
print(last-timedelta(days=89),last,len(by),len(eligible),sorted(set(by)-set(eligible)))
for days in (1,30):
    pools=[]
    for d in range(end-89,end+1):
        values={s:median(by[s][k] for k in range(d-days+1,d+1)) for s in eligible}
        pools.append(tuple(s for s in sorted(values,key=lambda s:(-values[s],s)) if values[s]>=50)[:5])
    change=[len(set(b)-set(a)) for a,b in zip(pools,pools[1:])]
    print(days,min(map(len,pools)),max(map(len,pools)),len(set().union(*pools)),sum(bool(x) for x in change),sum(change),round(fmean(change),2))
'@ | bot\.venv\Scripts\python.exe -B -X utf8 -
```

实际输出

```text
2026-09-17 2026-12-15 28 27 ['TONUSDT']
1 5 5 18 48 55 0.62
30 5 5 6 2 2 0.02
```

</details>
