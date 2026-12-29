# 第一阶段交接单 · 修复美股及加密只读筛选

2026 年 12 月 29 日 · 本地基线 `dc4d408` · [本轮范围](01_SPEC.md) · [前期诊断](../20261229_universe_review/02_HANDOFF.md)

**本地已完成筛选器修复。** 离线报告的半导体占比恢复为 8/28（28.6%）。原 95 只正股样本中，关闭主题分后倒序造成的名次变化由 73 只降为 0 只。流动性或持仓未知时保留诊断，不生成未经核验的替换对。

本轮只修改 [universe_screener.py](../../../bot/tools/universe_screener.py) 与 [test_universe_screener.py](../../../bot/tests/test_universe_screener.py)，新增本目录的任务说明与交接单。其他轮次的文件原样保留。没有更改实盘交易策略、信号、止损、仓位、观察池、配置、密钥、生产 Pine、运行器或历史回测。没有部署、推送、连接生产账户或真实发送通知。

## 一、改动与结果

| 问题 | 本轮处理 | 本地验证 |
|---|---|---|
| 同值排序和缓冲 | [并列平均百分位](../../../bot/tools/universe_screener.py#L606)，同综合分用固定代码次序。拒绝重复标的与不同日期混排 | 95 只及 99 只，默认主题和清零主题两种设置，每组倒序一次、乱序 100 次。名次、量化分、综合分、缓冲状态变化均为 0 |
| 行业与覆盖 | 使用配置中的行业和全部正股作分母。补读本地已有的 CCL、CRWD、PDD、RKT 日线。缺失名单保留 | 美股 2026-12-07 有效数从 25/34 增至 29/34。半导体由错误的 42.1% 恢复为 28.6%。缺 PANW、SHOP、ACN、REGN、SPOT，未补造数据 |
| 排名范围 | 以同一已收盘交易日为准。快速模式只看单股诊断分，另列上次在架全盘的排名与收盘日。离线、快速、全市场追踪、截断及覆盖不足均不出正式替换对 | 快速模式排名数为 0。模拟正常全盘可出 1 对，持仓未知、持仓锁定、缺数和过期时均为 0 对。不完整的扫描未改写完整排名缓存 |
| [持仓保护](../../../bot/tools/universe_screener.py#L249) | 所有行情请求结束后读取持仓。只读地址用标准文件网址编码，区分未挂载、读取失败、确定空仓。持仓中的红牌或缓冲外黄牌单列待自然退出。池外已持有标的也不作为替补 | 复核中文、空格、`#`、`%` 路径，缺库不创库。模拟扫描中新增持仓后仍受保护 |
| [美股流动性](../../../bot/tools/universe_screener.py#L1021) | 复用现有只读行情凭据。核对候选在架、场内 24 小时成交额和点差。对前 25 之外仍符合纳入条件的在架替补也查盘口。未报价和请求失败分别标记，不能推断休市。按原始精度比较门槛 | 30 个模拟候选全部探测。超时、倒挂、非有限数、刚刚超过 0.25% 的点差及略低于 500 万美元的成交额均不放行 |
| [加密体检](../../../bot/tools/universe_screener.py#L1131) | 逐币保留结果。按世界协调时只取连续完整日，每日须有 6 根足时正量四小时柱。拉取上限增至 1,500 根，200 日均线不缩短。缺基准不补零。合约、成交额、盘口三路独立核验 | 本地最新完整日 2026-12-02，12 月 3 日残柱剔除。离线六币均待核验。模拟空结果、重复币、缺行情、停牌、过期、缺基准和无效盘口均不会全绿。六币均正常时可全绿 |

## 二、使用和兼容说明

- 只有 `live` 数据源的 `binance_all` 完整扫描用于季度配对。`/screen fast` 只做体检，`/screen all` 用于更广范围追踪。排名少于 45 只、池内缺数、必需候选数据缺失、在架未核实、没有可靠持仓或显式限制扫描范围时，报告给出暂停原因。已有当日行情但历史少于 210 根的池外股单独排除。完整排名参考缓存放在 `bot/data/screener_cache/s7_binance_all.json`，只含日期和名次，不含持仓。未部署，本轮只在临时目录模拟写入。
- [币安普通美股行情文档](https://developers.binance.com/en/docs/catalog/advanced-trading-stocks-trading/api/rest-api/market-data)的交易规则和最新报价接口没有列出场内 24 小时成交额。没有使用券商适配器的固定占位值，也没有用美股日线成交额替代。**默认未提供成交额时，量化达标的候选显示待核验，正式替换对为空。** 当前本地 Telegram 入口没有传入外部成交额快照，仍可查看体检和待核验候选。
- 命令行可选 `--equity-volume-json <文件路径>`，仅在联网数据模式读取。文件需包含 `venue`（固定 `equity_spot`）、`source`（可核实来源说明）、`as_of_utc`（含时区的截止时间）、`quote_volume_24h_usd`（美股代码到场内 24 小时美元成交额的映射，单位为美元）。拒绝未来、超过 24 小时、缺失来源、非法金额或归一化后重复代码。不自动验证外部快照的来源真实性。当前没有接入真实场内成交额数据。
- 加密在线体检要求合约处于交易中、标的类别为加密货币、合约为 USDT 计价永续。行情按接口时间戳检查，晚于本地时钟超过 60 秒、滞后超过 15 分钟或没有时间戳时留待核验。上述时效限制只用于体检。没有调整六币成员、交易引擎或新增选币策略。
- 结构化报告新增 `coverage`、`previous_rank` 和 `quote_status`。`held_symbols` 与行级 `is_held` 未知时为 `null`，确定空仓则为 `[]` 和 `false`。加密缺数据的指标为 `null`。报价统计中的 `closed_market` 更名为 `no_quote`。快速模式的 `scoring_model` 为 `WATCHLIST_DIAGNOSTIC`，当期 `s7_rank` 为 0。

## 三、执行记录

以下命令从工作区根目录执行。全量回归使用独立临时目录。专项测试也在默认含 `#` 的临时路径下运行，覆盖上一轮的读取失败。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest bot/tests/test_universe_screener.py -q -p no:cacheprovider --tb=short
New-Item -ItemType Directory -Path '.pytest_cache' -Force | Out-Null
$testDir = Join-Path '.pytest_cache' ('universe-suite-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest bot/tests -q -p no:cacheprovider --tb=short --basetemp $testDir
git diff --check
git diff --name-only
```

- 首次专项输出 `4 failed, 10 passed in 4.86s`。旧用例假设缺失流动性仍可替换、覆盖仍为 25 只、点差先舍入。为行业上限和缓冲测试补充已核实的模拟报价与成交额，更新覆盖清单，单独断言缺数据拒绝替换并按原始点差判断。随后 `14 passed in 5.38s`。
- 增加模拟测试后 `32 passed in 5.76s`。首次全量输出 `662 passed in 222.97s (0:03:42)`。此后补齐扫描期间持仓变化、缓存刷新、提前收盘及短历史边界。
- 最终专项输出 `33 passed in 5.78s`。最终全量输出 `663 passed in 229.74s (0:03:49)`。
- `git diff --check` 无输出。`git diff --name-only` 仅列出前述两个 Python 文件。新建任务目录另见 `git status --short`。

### 离线报告和排序复核

两份报告各生成 Markdown 与 JSON。使用故意不存在的库，产生两条预期的只读持仓失败警告。程序未创建该库，报告均标明持仓未知。未在生产环境验证外部接口，未测试收益。

<details>
<summary>展开查看命令和实际输出</summary>

```powershell
$review = Join-Path '.pytest_cache' ('screen-report-' + [guid]::NewGuid().ToString('N'))
New-Item -Path $review -ItemType Directory | Out-Null
bot\.venv\Scripts\python.exe -B -X utf8 -m bot.tools.universe_screener --source offline --scope us_broad --us-db "$review/absent.db" --out "$review/full.md" --json-out "$review/full.json"
if ($LASTEXITCODE) { throw '离线报告失败' }
bot\.venv\Scripts\python.exe -B -X utf8 -m bot.tools.universe_screener --source offline --scope watchlist --us-db "$review/absent.db" --out "$review/fast.md" --json-out "$review/fast.json"
if ($LASTEXITCODE) { throw '快速报告失败' }
$review
Get-Content -Encoding UTF8 -LiteralPath "$review/full.md" | Select-Object -First 21
Get-Content -Encoding UTF8 -LiteralPath "$review/fast.md" | Select-Object -First 13
Get-Content -Encoding UTF8 -LiteralPath "$review/full.md" | Select-Object -Last 9
if (Test-Path -LiteralPath "$review/absent.db") { throw '误创建状态库' }
@'
from bot.tools import universe_screener as s
from pathlib import Path
from random import Random
import json
import sys
base=Path(sys.argv[1])
for name in ("full","fast"):
    r=json.loads((base/f"{name}.json").read_text(encoding="utf-8"))
    text=(base/f"{name}.md").read_text(encoding="utf-8")
    card=s.format_screen_telegram_card(r)
    c=r["coverage"]
    assert c["configured"]==34 and c["equities"]==28 and c["valid"]==29
    assert r["held_symbols"] is None and not r["swaps"]
    assert all("全部健康" not in out and "持仓未知" in out and "29/34" in out for out in (text,card))
    assert len(card)<=3600 and r["sector_stats"][0]["weight_pct"]==28.6
    assert "42.1%" not in card and not (base/"absent.db").exists()
    assert len(r["crypto"])==6 and all(v["last_date"]=="2026-12-02" and v["verdict"]=="⚪ 待核验" for v in r["crypto"])
    print(name, "ranked",c["ranked"],"card length",len(card),"swaps",len(r["swaps"]))
    if name=="fast":
        assert c["ranked"]==0 and all(not x["s7_rank"] for x in r["in_pool"]+r["out_pool"])
        continue
    for skip in ({"CRWD","CCL","PDD","RKT"},set()):
        a=[s.UsScreenRow(**row) for row in r["in_pool"] if row["yahoo"] not in skip]
        b=[s.UsScreenRow(**row) for row in r["out_pool"]]
        for neutral in (False,True):
            if neutral:
                for row in a+b: row.awareness_delta=0
            def stats():
                s.apply_s7_cross_sectional_ranking(a,b)
                return {x.yahoo:(x.s7_rank,x.s7_quant_score,x.final_score,x.buffer_status) for x in a+b if x.s7_rank}
            ref=stats()
            a.reverse()
            b.reverse()
            assert stats()==ref
            for i in range(100):
                rng=Random(i)
                rng.shuffle(a)
                rng.shuffle(b)
                assert stats()==ref
            print("ranked",len(ref),"neutral",neutral,"reverse + 100 shuffles: 0 changes")
'@ | bot\.venv\Scripts\python.exe -B -X utf8 - $review
```

```text
full ranked 99 card length 904 swaps 0
ranked 95 neutral False reverse + 100 shuffles: 0 changes
ranked 95 neutral True reverse + 100 shuffles: 0 changes
ranked 99 neutral False reverse + 100 shuffles: 0 changes
ranked 99 neutral True reverse + 100 shuffles: 0 changes
fast ranked 0 card length 383 swaps 0
```

</details>
