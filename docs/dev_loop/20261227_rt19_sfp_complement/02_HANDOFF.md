# RT19 SFP 互补研究交接单

## 2026-12-27 · P1 第 1 轮

分支 `feat/rt19-sfp-complement`，起点 `4428019`。本轮仅按冻结版 v2 第 5 节交付第一阶段离线代码与测试。**真实数据冻结被 6 个 OOS6 候选短柱阻断，尚不满足进入第二阶段的条件。**

### 改动文件

| 文件 | 本轮内容 |
|---|---|
| `backtest/rt19_sfp_detector.py` | 严格左右极值、先扫描再确认、全量清除与最近有效价位、双向原始事件、拒绝区和首次失效、按周期提取候选、基于真实主动成交量的套牢量代理、方向成交量对照、因果分位队列 |
| `backtest/fetch_crypto_sfp_5m_windows.py` | 两个市场的公开行情拉取、原始时间预检、逐窗完整性与对账、复抓与隔离、文件和候选指纹、纯离线重建校验 |
| `backtest/test_rt19_sfp_complement.py` | 价格和量能边界、模拟 HTTP、临时目录冻结和防篡改、真实 4H 候选与短柱验证 |
| `docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md` | 本轮交接与阻断明细 |

### 真实数据复核

从本地 12 份原始 CSV 重建。保留 OOS6 的 2017 年预热，剔除 2021 年起的柱。候选按市场、标的和信号柱开盘毫秒去重。三个周期合计 16,963 个事件记录，对应 6,667 个窗口。320,016 是规约要求的子柱数，尚未下载。

| 数据池 | 周期 4 | 周期 5 | 周期 6 | 去重窗口 | 双向窗口并集 |
|---|---:|---:|---:|---:|---:|
| CORE6 | 4,675 | 3,883 | 3,261 | 4,675 | 26 |
| OOS6 | 1,992 | 1,691 | 1,461 | 1,992 | 5 |
| 合计 | 6,667 | 5,574 | 4,722 | 6,667 | 31 |

下表 6 个候选均命中周期 4、5、6。原始文件位于 `backtest/data/crypto_v8_audit/oos18_{symbol}_4h.csv`。跨度按 `close_time - open_time + 1` 计算，已另用 PowerShell 直接读取原始 CSV 核对。

| 标的 | 开盘时间（UTC） | 开盘毫秒 | 收盘毫秒 | 实际跨度（毫秒） |
|---|---|---:|---:|---:|
| ETHUSDT | 2018-11-14 00:00 | 1542153600000 | 1542160799999 | 7,200,000 |
| BNBUSDT | 2018-07-04 00:00 | 1530662400000 | 1530663746472 | 1,346,473 |
| BNBUSDT | 2019-05-15 00:00 | 1557878400000 | 1557889199999 | 10,800,000 |
| ADAUSDT | 2019-05-15 00:00 | 1557878400000 | 1557889199999 | 10,800,000 |
| ADAUSDT | 2020-12-21 12:00 | 1608552000000 | 1608558441633 | 6,441,634 |
| XRPUSDT | 2019-05-15 00:00 | 1557878400000 | 1557889199999 | 10,800,000 |

连续 48 根完整 5m 需要 14,400,000 毫秒。按第 1.2 节，时间不完整必须阻断，价格或成交量差异的隔离政策仅适用于已通过时间与数值检查的窗口。拉取和校验入口共用预检，在发起 HTTP 或写入冻结目录前报告全部短柱。未删除候选、补零、插值或改写原始时间。**需由设计方明确短柱处置或提供合规的原始数据**，随后才可执行宿主冻结和全量离线验证。

### 实测命令与输出

在工作树根目录使用指定虚拟环境。以下保留关键原始输出。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
```

退出码 `1`，真实冻结目录尚未生成，校验在原始 4H 预检处阻断。

```text
阻断认证：6667 个候选中有 6 个原始 4H 开收盘无法对齐 48 根 5m：OOS6/ETHUSDT 1542153600000..1542160799999，OOS6/BNBUSDT 1530662400000..1530663746472，OOS6/BNBUSDT 1557878400000..1557889199999，OOS6/ADAUSDT 1557878400000..1557889199999，OOS6/ADAUSDT 1608552000000..1608558441633，OOS6/XRPUSDT 1557878400000..1557889199999
```

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -q --tb=short
```

首次沙箱内运行出现 `PermissionError: [WinError 5]`，pytest 临时目录不可访问，输出 `30 passed, 2 warnings, 13 errors in 2.89s`。经授权重跑输出 `43 passed in 4.50s`。补测发现浮点减法把 48 到 48.96 误报为超过 2%，改为十进制比较并增加边界、超时、短柱用例后，输出 `45 passed in 4.94s`。随后增加队列重复检查和分母溢出用例，最终结果见五文件回归。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

两轮均退出 `0`。首轮及最终五文件回归的汇总输出依次如下。最终包含原有 267 项和本轮新增 46 项。

```text
======================= 310 passed in 269.65s (0:04:29) =======================
======================= 313 passed in 274.90s (0:04:34) =======================
```

<details>
<summary>额外只读复核命令及输出</summary>

采用逐个拐点寻找首次严格穿越的独立算法，核对每个周期、时间、方向和目标价。全部断言通过，退出码 `0`。输出末两列依次为去重窗口数、跨周期记录数。

```powershell
@'
from backtest import fetch_crypto_sfp_5m_windows as f
from collections import defaultdict
for s in f.extract_candidate_windows(f.DATA):
    pool = s.pool
    bars = [b for b in f.cr.load_crypto_4h_csv(f.DATA/pool.source.format(s.symbol)) if b.open_ms < pool.end]
    found = defaultdict(dict)
    for k in (4, 5, 6):
        for side in (-1, 1):
            x = [b.high if side < 0 else -b.low for b in bars]
            for j in range(k, len(x)-k):
                level = x[j]
                if level <= max(x[j-k:j] + x[j+1:j+k+1]):
                    continue
                i = j+k+1
                while i < len(x) and x[i] <= level:
                    i += 1
                if i == len(x):
                    continue
                b = bars[i]
                if b.open_ms >= pool.start and max(-side*b.open,-side*b.close) < level:
                    row = found[b.open_ms, k]
                    row[side] = min(row.get(side, level), level)
    actual = {(t,k):{side:-side*p.level for side,p in ((-1,e.bearish),(1,e.bullish)) if p}
              for t,v in s.events.items() for k,e in v.items()}
    assert found == actual
    print(pool.market, s.symbol, len(s.refs), len(actual))
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
CORE6 BTCUSDT 832 2085
CORE6 ETHUSDT 839 2111
CORE6 SOLUSDT 774 1943
CORE6 BNBUSDT 865 2198
CORE6 LINKUSDT 846 2162
CORE6 SUIUSDT 519 1320
OOS6 BTCUSDT 347 890
OOS6 ETHUSDT 362 929
OOS6 BNBUSDT 334 862
OOS6 LINKUSDT 246 630
OOS6 ADAUSDT 356 954
OOS6 XRPUSDT 347 879
```

</details>

### Git 检查

```powershell
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status feat/chan-complement-phase3 HEAD
```

四条命令均退出 `0`。第一条输出如下，后三条无输出。新增文件未暂存，常规差异检查不覆盖未跟踪文件。

```text
?? backtest/fetch_crypto_sfp_5m_windows.py
?? backtest/rt19_sfp_detector.py
?? backtest/test_rt19_sfp_complement.py
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
```

<details>
<summary>本轮新增文件的编码、换行和行尾空白检查</summary>

```powershell
@'
from pathlib import Path
for name in ('backtest/rt19_sfp_detector.py','backtest/fetch_crypto_sfp_5m_windows.py',
             'backtest/test_rt19_sfp_complement.py','docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md'):
    raw = Path(name).read_bytes()
    assert raw.endswith(b'\n') and b'\r' not in raw and not raw.startswith(b'\xef\xbb\xbf')
    assert all(line.rstrip() == line for line in raw.decode('utf-8').splitlines())
    print(name, 'OK')
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

退出码 `0`。

```text
backtest/rt19_sfp_detector.py OK
backtest/fetch_crypto_sfp_5m_windows.py OK
backtest/test_rt19_sfp_complement.py OK
docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md OK
```

</details>

### 范围与遗留假设

- 真实拉取按规格归宿主机在 P1 验收后执行。本轮仅在临时目录模拟 HTTP，200 窗中 1 窗复抓后仍有合理偏差，恰好达到 0.5% 上限，隔离并通过离线验证。未联网，未生成正式冻结文件，未运行属于第二阶段的 `run_rt19_sfp_complement_cert.py` 及其 `--verify`。
- 同名标的的永续和现货分别按市场、标的计 0.5% 上限，全池统一计 15 窗上限。清单按 UTF-8 无 BOM、LF 和固定键顺序重建，原始 4H 指纹覆盖整份源文件。校验可发现指纹不符、窗口增删、数值或时间违规以及隔离明细不符。没有独立可信签名时，无法证明重新计算摘要后仍合法且不改变 4H 聚合的子柱值来自上游。
- 双向事件保留两侧目标，仅供审计，不进入方向队列或生成单向拒绝区。每个有效单向事件只评估一次，各门槛共享同一次计算。5m 主动成交量仍包含未越过目标价的成交。异常跳过交易的计数由第二阶段回放层消费隔离标记后统计。
- 未改禁改文件，未暂存、提交、推送、打标签或部署。任务目录中的 `01_SPEC.md` 与 `01_DESIGN_REVIEW.md` 在本轮开始时已存在且未被跟踪。

---

## 2026-12-27 · P1 第 2 轮定向返工

依据 `03_AUDIT_P1_R1.md` 和 `01_SPEC.md` 第 1.2 节 v2.1 补充裁决，本轮只处理历史维护短柱。任务目录未见 `03_GLOBAL_REVIEW_ELDER.md`。**R1 的 6 个短柱预检阻断已按新裁决解除。** 正式 5m 冻结和真实数据的 `--verify` 由宿主机在本轮验收后执行。

### 修复与回归

本轮仅修改 `backtest/fetch_crypto_sfp_5m_windows.py`、`backtest/test_rt19_sfp_complement.py` 和本交接单。未修改检测器、原始 CSV 或后续阶段代码。

| 审计要求 | 修复说明 | 回归证据 |
|---|---|---|
| 1. 历史维护短柱分流 | 按原始开收盘毫秒判定，保留所有候选的指纹。短柱不请求 HTTP，不写入 5m CSV。清单的 `short_bar_quarantined` 逐条记录市场、标的、窗口键、开收盘时间、跨度及 `exchange_maintenance_short_4h_bar` 原因。 | 模拟 1 毫秒与 14,399,999 毫秒短柱，断言请求序列、原始文件不变及完整明细。 |
| 2. 独立上限与时间完整性 | CORE6 短柱立即阻断。OOS6 单币同时限制为不超过 1% 且不超过 3 窗，全池不超过 10 窗。常规对账异常继续按该市场该标的候选总数计算 0.5% 上限，全池不超过 15 窗，短柱不占用该额度。 | 验证 CORE6 出现 1 窗、OOS6 单币 3/200、4/400 及全池 11 窗均阻断。全池 10 窗通过。2/200 短柱与 1/200 对账差异可同时通过。偏移开盘、收盘早于开盘、跨度超过 4H 均阻断。 |
| 3. 离线独立重建 | 从本地原始 4H 重新提取并分流，逐个校验完整窗的 48 根子柱、300,000 毫秒间隔和首尾对齐。重新生成清单与短柱明细，逐字节核对。 | 漏记、重复、变更跨度、删除完整窗伪装成短柱并同步重算摘要和数量，均被拒绝。 |
| 4. 回归和交接 | 原始候选共 6,667 窗，完整 6,661 窗，短柱 6 窗。两组互斥且并集与原始候选完全相同。 | CORE6 完整 4,675 窗。OOS6 完整 1,986 窗，ETHUSDT、BNBUSDT、ADAUSDT、XRPUSDT 各隔离 1、2、2、1 窗。具体时间见 R1 表格。 |

### 验收命令与输出

因沙箱无法访问 pytest 临时目录和缓存，使用获准的沙箱外环境执行离线测试。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -v
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

```text
============================= 52 passed in 5.98s ==============================
======================= 319 passed in 227.51s (0:03:47) =======================
```

两条命令退出码均为 `0`，五文件回归包含原有 267 项和本轮 52 项专项测试。

<details>
<summary>真实 4H 全量分流复核</summary>

输出各行依次为市场、标的、候选数、完整窗数、短柱数。末行为总候选数、完整窗数、短柱数和应有的 5m 行数。退出码 `0`。

```powershell
@'
from backtest import fetch_crypto_sfp_5m_windows as f
sources = f.extract_candidate_windows(f.DATA)
regular, short = f._preflight(sources)
for s, r in zip(sources, regular, strict=True):
    isolated = {q["bar_4h_ms"] for q in short
                if (q["market"], q["symbol"]) == (s.pool.market, s.symbol)}
    assert set(r.refs).isdisjoint(isolated)
    assert set(r.refs) | isolated == set(s.refs) == set(s.events)
    print(s.pool.market, s.symbol, len(s.refs), len(r.refs), len(isolated))
print(sum(len(s.refs) for s in sources), sum(len(r.refs) for r in regular),
      len(short), 48*sum(len(r.refs) for r in regular))
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
CORE6 BTCUSDT 832 832 0
CORE6 ETHUSDT 839 839 0
CORE6 SOLUSDT 774 774 0
CORE6 BNBUSDT 865 865 0
CORE6 LINKUSDT 846 846 0
CORE6 SUIUSDT 519 519 0
OOS6 BTCUSDT 347 347 0
OOS6 ETHUSDT 362 361 1
OOS6 BNBUSDT 334 332 2
OOS6 LINKUSDT 246 246 0
OOS6 ADAUSDT 356 354 2
OOS6 XRPUSDT 347 346 1
6667 6661 6 319728
```

</details>

<details>
<summary>临时目录全规模模拟 HTTP 与离线验证</summary>

真实 4H 用于确定候选，模拟响应只用于检验数据流程，不代表交易所 5m 数据或实际对账结果。下列命令对完整窗各模拟一次请求，禁止校验阶段创建 HTTP 会话，退出码 `0`。临时目录随测试结束清理。

```powershell
@'
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from backtest import fetch_crypto_sfp_5m_windows as f

sources = f.extract_candidate_windows(f.DATA)
expected = {(s.pool.url, s.symbol, t): b for s in sources for t,b in s.refs.items()
            if b.close_ms - t + 1 == f.sfp.H4}
assert len(expected) == 6661
def mock_get(self, url, *, params, timeout):
    t = params["startTime"]
    b = expected.pop((url, params["symbol"], t))
    assert params["endTime"] == b.close_ms and params["limit"] == 48
    rows = [[k, b.open, b.high, b.low, b.close, b.volume/48, k+299999, 0, 1, b.volume/96]
            for k in range(t, b.close_ms + 1, 300000)]
    return SimpleNamespace(raise_for_status=lambda: None, json=lambda: rows)

with TemporaryDirectory() as tmp, patch.object(f, "OUT_DIR", Path(tmp)/"mock"):
    with patch.object(f.requests.Session, "get", mock_get), patch.object(f.time, "sleep", lambda _: None):
        assert f.main([]) == 0 and not expected
    with patch.object(f.requests, "Session", side_effect=AssertionError):
        assert f.main(["--verify"]) == 0
    assert len(list(f.OUT_DIR.glob("*.csv"))) == 12
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
拉取 CORE6_BTCUSDT_5m.csv，共 832 窗
拉取 CORE6_ETHUSDT_5m.csv，共 839 窗
拉取 CORE6_SOLUSDT_5m.csv，共 774 窗
拉取 CORE6_BNBUSDT_5m.csv，共 865 窗
拉取 CORE6_LINKUSDT_5m.csv，共 846 窗
拉取 CORE6_SUIUSDT_5m.csv，共 519 窗
拉取 OOS6_BTCUSDT_5m.csv，共 347 窗
拉取 OOS6_ETHUSDT_5m.csv，共 361 窗
拉取 OOS6_BNBUSDT_5m.csv，共 332 窗
拉取 OOS6_LINKUSDT_5m.csv，共 246 窗
拉取 OOS6_ADAUSDT_5m.csv，共 354 窗
拉取 OOS6_XRPUSDT_5m.csv，共 346 窗
完成 6661 窗，319728 根，对账异常 0 窗，短柱隔离 6 窗
完成 6661 窗，319728 根，对账异常 0 窗，短柱隔离 6 窗
```

</details>

### Git 检查与范围

```powershell
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status feat/chan-complement-phase3 HEAD
```

四项退出码均为 `0`。首条命令输出如下，后三条无输出。工作树中的未跟踪路径与本轮开始时相同，常规差异检查不覆盖未跟踪内容。

```text
?? backtest/fetch_crypto_sfp_5m_windows.py
?? backtest/rt19_sfp_detector.py
?? backtest/test_rt19_sfp_complement.py
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_session.json
```

清单中 `windows` 和 `rows` 统计完整窗和对应 5m 行数，短柱单列。本轮未联网、未生成正式冻结目录，未执行第二阶段回放与认证。尚无法从模拟结果推断实际对账异常数量。未暂存、提交、推送、打标签或部署。

---

## 2026-12-27 · P1 第 3 轮定向返工

依据 `03_AUDIT_P1_R2.md` 及 `01_SPEC.md` 第 1.2 节 v2.2 修订。本轮仅修改 `backtest/fetch_crypto_sfp_5m_windows.py`、`backtest/test_rt19_sfp_complement.py` 和本交接单。任务目录未见 `03_GLOBAL_REVIEW_ELDER.md`。

### 逐项销项

| 审计要求 | 修复内容 | 回归证据 |
|---|---|---|
| 1. 解除单窗价量幅度二次拦截 | 保留原始时间和数值检查及逐字段容差。超过容差仅复抓该窗一次。复抓后仍有差异就记录最终字段差异及 `anomaly_quarantined = True`，取消 1% 价格和 2% 成交量上限。 | 模拟 BTCUSDT 成交量 31,542.185 与 38,839.086，差异 23.1338%，成功复抓并隔离。另测价格偏差超过 1%、复抓后恢复一致、复抓缺行、非法主动成交量、零基准及数量上限。 |
| 2a. 批量请求 | 同市场、同标的按起止时间合并，跨度含非候选间隔，最多 960 根 5m。遇已隔离候选短柱分批。按开盘时间分窗，非候选子柱不入库。每个完整窗仍严格验证 48 根、间隔及首尾时间。 | 覆盖跨度恰好 960 根和超限拆批、非候选间隔、缺窗、重复时间、差异窗单独复抓。按真实 4H 候选模拟，6,661 窗合并为 3,134 个初次请求。 |
| 2b. 整币断点续拉 | 单币 CSV 先写临时文件，完整校验后逐币替换并保存 `manifest.partial.json`。续拉先复核所有已落盘标的，核对源文件和候选指纹、CSV 摘要、逐窗内容、对账与短柱明细。仅复用通过检查的整币文件，最后才发布正式清单。 | 模拟第二个标的中断，残缺目录无法通过 `--verify`。重启只拉缺失标的。若首个文件损坏，只重拉首个文件。篡改摘要、内容、源文件或异常明细均不复用。全量复用不创建 HTTP 会话。 |

异常数量硬上限保持不变。按同市场标的全部候选计，1/200 通过，1/199 阻断，全池 15 窗通过、16 窗阻断。复用与新拉取的异常合并计数。维护短柱独立统计，未改变 R2 的处置方式。

### 验收命令与实测输出

在工作树根目录使用指定解释器。因沙箱内 pytest 缓存及临时目录权限受限，经授权在沙箱外运行离线测试。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -v
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

专项测试先跑通 64 项，增加首币损坏时后续有效断点仍可复用的回归用例后重跑。以下依次列出两次专项及最终五文件回归的汇总行。

```text
============================= 64 passed in 8.72s ==============================
============================= 65 passed in 9.56s ==============================
======================= 332 passed in 230.80s (0:03:50) =======================
```

三次测试退出码均为 `0`，五文件回归包含原有 267 项及本轮 65 项专项测试。

<details>
<summary>全规模模拟冻结、复用和离线校验</summary>

使用真实 4H 候选，在临时目录以模拟 HTTP 提供 5m 数据，注入审计单指定的 BTCUSDT 时间、最低价与成交量偏差。断言仅目标窗出现两次，禁用网络会话后再次执行冻结和离线校验，确认清单逐字节不变。退出码 `0`。数值行前三列分别是初次批量请求数、含复抓请求数、最大请求根数。

```powershell
@'
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from collections import Counter
from backtest import fetch_crypto_sfp_5m_windows as f

sources, short = f._preflight(f.extract_candidate_windows(f.DATA))
by_key = {(s.pool.url,s.symbol):s for s in sources}
target = ("CORE6","BTCUSDT",1730145600000)
seen, calls = Counter(), []
def mock_get(self, url, *, params, timeout):
    s = by_key[url, params["symbol"]]
    start, limit = params["startTime"], params["limit"]
    assert params["endTime"] == start+limit*300000-1 and 0 < limit <= 960
    calls.append((s.pool.market,s.symbol,start,limit))
    rows = []
    for ts in range(start, params["endTime"], f.sfp.H4):
        key = (s.pool.market,s.symbol,ts)
        assert ts not in s.events or ts in s.refs
        b = s.refs.get(ts)
        if b is not None:
            seen[key] += 1
        else:
            b = s.refs[start]
        low, vol = (69389.0,38839.086) if key == target else (b.low,b.volume)
        for k in range(ts,ts+f.sfp.H4,300000):
            rows.append([k,b.open,b.high,low,b.close,vol/48,k+299999,0,1,vol/96])
    return SimpleNamespace(raise_for_status=lambda: None, json=lambda: rows)

with TemporaryDirectory() as tmp, patch.object(f, "OUT_DIR", Path(tmp)/"mock"):
    with patch.object(f.requests.Session, "get", mock_get), patch.object(f.time, "sleep", lambda _: None):
        assert f.main([]) == 0
    assert len(seen) == 6661 and seen[target] == 2 and sum(seen.values()) == 6662
    assert calls.count((*target,48)) >= 1
    raw = (f.OUT_DIR/"manifest.json").read_bytes()
    anomaly, = json.loads(raw)["reconcile_anomalies"]
    assert anomaly["anomaly_quarantined"] and anomaly["bar_4h_ms"] == target[-1]
    print(len(calls)-1, len(calls), max(c[-1] for c in calls), anomaly["fields"])
    with patch.object(f.requests, "Session", side_effect=AssertionError):
        assert f.main([]) == 0 and f.main(["--verify"]) == 0
    assert raw == (f.OUT_DIR/"manifest.json").read_bytes()
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
拉取 CORE6_BTCUSDT_5m.csv，共 832 窗
拉取 CORE6_ETHUSDT_5m.csv，共 839 窗
拉取 CORE6_SOLUSDT_5m.csv，共 774 窗
拉取 CORE6_BNBUSDT_5m.csv，共 865 窗
拉取 CORE6_LINKUSDT_5m.csv，共 846 窗
拉取 CORE6_SUIUSDT_5m.csv，共 519 窗
拉取 OOS6_BTCUSDT_5m.csv，共 347 窗
拉取 OOS6_ETHUSDT_5m.csv，共 361 窗
拉取 OOS6_BNBUSDT_5m.csv，共 332 窗
拉取 OOS6_LINKUSDT_5m.csv，共 246 窗
拉取 OOS6_ADAUSDT_5m.csv，共 354 窗
拉取 OOS6_XRPUSDT_5m.csv，共 346 窗
完成 6661 窗，319728 根，对账异常 1 窗，短柱隔离 6 窗
3134 3135 960 {'low': {'abs_diff': 91.3, 'aggregate_5m': 69389.0, 'ref_4h': 69480.3, 'rel_diff': 0.0013140415340751263}, 'volume': {'abs_diff': 7296.901, 'aggregate_5m': 38839.086, 'ref_4h': 31542.185, 'rel_diff': 0.23133784168725152}}
校验后复用 CORE6_BTCUSDT_5m.csv，共 832 窗
校验后复用 CORE6_ETHUSDT_5m.csv，共 839 窗
校验后复用 CORE6_SOLUSDT_5m.csv，共 774 窗
校验后复用 CORE6_BNBUSDT_5m.csv，共 865 窗
校验后复用 CORE6_LINKUSDT_5m.csv，共 846 窗
校验后复用 CORE6_SUIUSDT_5m.csv，共 519 窗
校验后复用 OOS6_BTCUSDT_5m.csv，共 347 窗
校验后复用 OOS6_ETHUSDT_5m.csv，共 361 窗
校验后复用 OOS6_BNBUSDT_5m.csv，共 332 窗
校验后复用 OOS6_LINKUSDT_5m.csv，共 246 窗
校验后复用 OOS6_ADAUSDT_5m.csv，共 354 窗
校验后复用 OOS6_XRPUSDT_5m.csv，共 346 窗
完成 6661 窗，319728 根，对账异常 1 窗，短柱隔离 6 窗
完成 6661 窗，319728 根，对账异常 1 窗，短柱隔离 6 窗
```

</details>

### 工作树检查与交接边界

```powershell
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status feat/chan-complement-phase3 HEAD
```

四条命令均退出 `0`。首条输出如下，后三条均无输出。未跟踪路径与本轮开始时相同，常规差异检查不覆盖未跟踪内容。

```text
?? backtest/fetch_crypto_sfp_5m_windows.py
?? backtest/rt19_sfp_detector.py
?? backtest/test_rt19_sfp_complement.py
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_session.json
```

- 断点粒度为单市场单标的。只有 CSV 和对应的临时或正式清单可共同校验时才复用。未完成标的、无清单或校验不符的文件重新拉取。零基准或相对偏差无法表示为有限浮点时，`rel_diff` 记为 `null`，保留原值、聚合值与绝对差。
- 全规模测试的 5m 为模拟数据，请求数不含网络重试。未联网、未写正式冻结目录，实盘配置和原始行情未改动。按审计单，宿主机在本轮验收后执行全量真实拉取及正式 `--verify`，实际对账异常数和下载耗时仍待实测。
- 未修改检测器，未实施后续阶段，未暂存、提交、推送、打标签或部署。

---

## 2026-12-28 · P2 第 1 轮（Stage 2A）

执行依据为 `01_SPEC.md` 第 1.2 节 v2.3、第二至四节及 `03_AUDIT_P1_R3.md` 的 Stage 2A 范围。**本轮完成离线适配、维护窗隔离和核心测试。OOS6 实际 5m 未冻结，当前不能签发全量认证。** 按放行单，宿主机后续续拉 OOS6，P2 R2 再交付认证入口、全量重放 JSON 与六截点校验。未制作第三阶段报告。

### 本轮变更

| 文件 | 落地内容 |
|---|---|
| `backtest/fetch_crypto_sfp_5m_windows.py` | 常规 OOS6 候选单窗复抓后，如实保存 1 至 47 根有效子柱。验证网格、开收时间、顺序、非负有限数与主动量上界。按原始 4H 和 CSV 重建半截窗明细、实有行数及指纹。保留旧 CORE6 断点兼容。 |
| `backtest/rt19_sfp_engine.py` | 新增 SFP 信号、量能证据、加密账户回放、固定网格与消融、独立六门禁及只读归因。原生信号、风险预算、记账与清算只读复用，互补排队、容量、目标、持仓时限独立实现。 |
| `backtest/test_rt19_sfp_complement.py` | 补充恢复窗与篡改、合并上限、断点、双检、原生优先、独立冷却、缺柱、风险和跳空资金费、三类隔离、网格裁决、六池归因和双基准复现测试。 |
| `docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md` | 追加本轮范围、实测证据和剩余依赖。 |

### 实测记录

因沙箱内无法读取宿主机落盘的 CSV 和部分 pytest 临时目录，在授权环境中执行相关只读验证和离线测试。实际工作树中 6 份 CORE6 CSV 及 `manifest.partial.json` 均为宿主机已有文件，本轮没有修改。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
```

正式路径修复前后均退出 `1`。目录缺少 6 份 OOS6 CSV 及正式 `manifest.json`，现有断点不能当作正式认证清单。

```text
阻断认证：冻结目录缺少文件或存在额外文件
```

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -v
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

首次专项测试旧用例 `test_batch_integrity_and_anomaly_count_fail_closed[retry]` 期望 OOS6 复抓 47 根仍抛异常。按 v2.3 修正为核对 47 根落盘和隔离，另补零行复抓阻断及账户三类跳过计数检查。汇总依次为首测、专项复测、五文件回归。

```text
1 failed, 97 passed in 13.22s
99 passed in 13.18s
======================= 366 passed in 240.58s (0:04:00) =======================
```

专项复测与五文件回归均退出 `0`。原有 267 项与本轮 99 项全部通过。另用 `Get-ChildItem backtest/data/crypto_sfp_5m_windows -File | Get-FileHash` 前后核对七个文件，SHA-256 均未变化。

<details>
<summary>临时目录续拉与离线校验（真实 CORE6 加模拟 OOS6）</summary>

复制宿主机已有断点到临时目录。仅对 OOS6 注入模拟响应，复现 BTCUSDT 于 2018-11-14 08:00 UTC 开盘的 4H 窗，09:00 起有 36 根 5m 子柱。禁用 HTTP 会话后再次校验，退出码 `0`。模拟结果仅验证流程，不能替代真实 OOS6 数据。

```powershell
@'
import json, shutil
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from backtest import fetch_crypto_sfp_5m_windows as f
src, short = f._preflight(f.extract_candidate_windows(f.DATA))
coins = {s.symbol:s for s in src if s.pool.market == 'OOS6'}
target = ('BTCUSDT',1542182400000)
calls = []
def mock_get(self, url, *, params, timeout):
    assert url == f.POOLS[1].url
    sym, ts = params['symbol'], params['startTime']
    calls.append((sym,ts,params['limit']))
    rows = []
    for start in range(ts,params['endTime'],f.sfp.H4):
        b = coins[sym].refs.get(start)
        if b is None:
            continue
        skip = 12 if (sym,start) == target else 0
        for i in range(skip,48):
            t = start+i*f.sfp.M5
            rows.append([t,b.open,b.high,b.low,b.close,b.volume/48,t+299999,0,1,b.volume/96])
    return SimpleNamespace(raise_for_status=lambda: None, json=lambda: rows)
with TemporaryDirectory() as tmp:
    out = Path(tmp)/"mock"
    shutil.copytree(f.OUT_DIR,out)
    with patch.object(f,'OUT_DIR',out), patch.object(f.requests.Session,'get',mock_get), patch.object(f.time,'sleep',lambda _: None):
        assert f.main([])==0
        with patch.object(f.requests,'Session',side_effect=AssertionError):
            assert f.main(["--verify"])==0
        m=json.loads((out/'manifest.json').read_bytes())
        q,=m['partial_5m_quarantined']
        assert q['returned_rows']==36 and m['rows']==319716
        assert (*target,48) in calls
        print(q)
        print("OOS6",len(calls))
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
校验后复用 CORE6_BTCUSDT_5m.csv，共 832 窗
校验后复用 CORE6_ETHUSDT_5m.csv，共 839 窗
校验后复用 CORE6_SOLUSDT_5m.csv，共 774 窗
校验后复用 CORE6_BNBUSDT_5m.csv，共 865 窗
校验后复用 CORE6_LINKUSDT_5m.csv，共 846 窗
校验后复用 CORE6_SUIUSDT_5m.csv，共 519 窗
拉取 OOS6_BTCUSDT_5m.csv，共 347 窗
拉取 OOS6_ETHUSDT_5m.csv，共 361 窗
拉取 OOS6_BNBUSDT_5m.csv，共 332 窗
拉取 OOS6_LINKUSDT_5m.csv，共 246 窗
拉取 OOS6_ADAUSDT_5m.csv，共 354 窗
拉取 OOS6_XRPUSDT_5m.csv，共 346 窗
完成 6661 窗，319716 根，对账异常 3 窗，短柱隔离 6 窗，半截窗隔离 1 窗
完成 6661 窗，319716 根，对账异常 3 窗，短柱隔离 6 窗，半截窗隔离 1 窗
{'bar_4h_ms': 1542182400000, 'first_5m_ms': 1542186000000, 'last_5m_ms': 1542196500000, 'market': 'OOS6', 'reason': 'exchange_maintenance_partial_5m_bar', 'returned_rows': 36, 'symbol': 'BTCUSDT'}
OOS6 973
```

</details>

<details>
<summary>CORE6 真实断点只读试跑及原生对照</summary>

下列临时脚本手动传入已校验的 CORE6 断点，仅用于局部测试。正式入口 `load_windows()` 仍必须经过完整目录校验。命令退出码 `0`。两池关闭互补时逐日及逐 4H 净值与已审引擎完全相同，专项测试还对照了洁净室双基准。CORE6 中心周期 3,883 个价格事件，跳过 3 个对账异常，互补成交 461 笔，账户合计平仓 1,311 笔。互补逐日盯市净贡献为 -10,385.156187005887，仅为单腿核对值，未作联合裁决。

```powershell
@'
from backtest import rt19_sfp_engine as rt
f,e=rt.data,rt.e
print(e.WINDOWS, e.d.crypto_cfg())
sources, short=f._preflight(f.extract_candidate_windows(f.DATA))
windows={}
for s in sources[:6]:
    x=f._resume_file(f.OUT_DIR,s,short)
    assert x is not None, s.symbol
    print(s.symbol,x[0]["windows"],len(x[1]),len(x[2]),flush=True)
    windows.update({(s.symbol,t): rows for t,rows in f.iter_windows(f.OUT_DIR/s.filename)})
bundle=e.load_crypto()
for oos in (False,True):
    base=rt.crypto_run(bundle,oos=oos)
    ref=e.crypto_run(bundle,e.BASE_A1,oos=oos)
    e.prev.check_exact(base,ref)
    print("exact",oos,len(base["_eq"]),base["trades"],flush=True)
manifest=rt.gates.strict_json((f.OUT_DIR/f.PARTIAL).read_text(encoding="utf-8"))
manifest["partial_5m_quarantined"]=[]
coins=bundle["coins_main"][40]
prepared=rt.prepare(coins,rt.CORE,5,windows,manifest)
r=rt.crypto_run(bundle,rt.CENTER,prepared=prepared)
print("CORE6",len(prepared.events),prepared.skips,r["comp_fills"],r["trades"])
print(rt.gates.daily_flows(r)["net"])
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

关键输出如下。

```text
BTCUSDT 832 1 0
ETHUSDT 839 1 0
SOLUSDT 774 1 0
BNBUSDT 865 0 0
LINKUSDT 846 0 0
SUIUSDT 519 0 0
exact False 2163 862
exact True 1096 403
CORE6 3883 {'anomaly_skipped_count': 3, 'short_bar_skipped_count': 0, 'partial_5m_skipped_count': 0} 461 1311
-10385.156187005887
```

</details>

<details>
<summary>真实原生交易只读归因抽查</summary>

退出码 `0`。输出依次为数据池、引擎、命中成交数、未平仓数及固定赢家母集笔数。

```powershell
@'
from backtest import rt19_sfp_engine as r
e=r.e
u=e.load_us()
a=e.us_run(u,e.Q4,e.BASE_A1)
b=e.load_crypto()
c=r.crypto_run(b)
for pool,run,assets in [(e.Q4,a,u),(r.CORE,c,b['coins_main'][40])]:
    out=r.attribution(pool,run,assets,run)
    print(pool,out["eng"],len(out["rows"]),out["open_count"],out["winner_population"])
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
Q4_NEW34 A 243 1 242
CORE6 DC 561 0 862
```

</details>

### 工作树检查

```powershell
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status feat/chan-complement-phase3 HEAD
```

四项均退出 `0`。首条输出如下，后三条无输出。未跟踪文件不在常规差异检查覆盖范围内。

```text
?? backtest/data/crypto_sfp_5m_windows/CORE6_BNBUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_BTCUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_ETHUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_LINKUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SOLUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SUIUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/manifest.partial.json
?? backtest/fetch_crypto_sfp_5m_windows.py
?? backtest/rt19_sfp_detector.py
?? backtest/rt19_sfp_engine.py
?? backtest/test_rt19_sfp_complement.py
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R3.md
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_session.json
```

### 口径和后续依赖

- 保留 v2.1 短柱自身限制，再叠加 v2.3 合并上限。分母取该市场该币种全部去重候选数。CORE6 不允许短柱和半截窗，OOS6 的两类合计不得超过单币 2.5% 或全池 30 窗。对账异常另计。按周期统计三类被隔离的原始事件，均先于量能队列和交易过滤跳过。
- 主网格 18 点、单变量消融 10 点配对两种基准，共 56 个参数实例。裁决器仅接受主基准正式中心及完整的 17 个唯一邻点，11 票拒绝、12 票通过邻点要求。此处验证的是参数与裁决逻辑，尚未执行全量认证矩阵。
- 同柱止损优先于止盈，再检查到期。冷却从互补实成交的有效柱序号起计。原生信号时间沿用真实收盘标签，严格次根调度按开盘时间加 4H。方向 2 按信号时刻取纯价格事件，展示宽度不改变失效条件。前 5% 按已审赢家口径，以同池 BASE_A1 全部已平仓原生交易的净收益除以入场权益排序并向上取整。分组 R 则除以实际初始止损风险。置换检验采用双侧绝对差及加一修正，空组或零方差返回空值。
- 未联网、未改禁改文件、未暂存、提交、推送、打标签或部署。

---

## 2026-12-28 · P2 第 2 轮定向返工

依据 `03_AUDIT_P2_R1.md` 和 `01_SPEC.md` 第 1.2 节 v2.4 修订。任务目录未见 `03_GLOBAL_REVIEW_ELDER.md`。本轮只处理对账异常数量上限，沿用已有断点格式。

### 唯一阻塞项及修复

- `backtest/fetch_crypto_sfp_5m_windows.py` 的 `_check_limits` 按市场以整数千分比比较。新拉取、离线校验、断点复用均传入实际市场，累计值包含新旧文件。分母沿用该市场标的去重候选总数，短柱和半截窗继续独立统计。
- `backtest/test_rt19_sfp_complement.py` 增加两个市场的边界测试和模拟冻结、断点复用、离线复核测试。另修正与原上限关联的测试说明。
- 本交接单追加本轮实测。未修改回放引擎、检测器、其他门槛或原始数据。

| 检查项 | 可通过边界 | 阻断样例 |
|---|---|---|
| CORE6 单币 0.5% | 1/200 | 1/199、2/200 |
| OOS6 单币 3.0% | 6/200 | 6/199、7/200 |
| 两市场合计 30 窗 | 16、30 窗 | 31 窗 |

v2.1 短柱段落括注中仍有旧对账上限。本轮对账数量以 v2.4 明文和最新审计单为准，未改动短柱及维护窗规则。

### 验收命令与真实输出

在工作树根目录使用指定虚拟环境。pytest 临时目录及宿主机断点访问沿用经授权的沙箱外离线执行方式。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -v
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

按上述顺序摘录汇总行。

```text
============================ 103 passed in 14.25s =============================
======================= 370 passed in 255.25s (0:04:15) =======================
```

两条命令均退出 `0`。五文件回归包含 267 项原有测试与 103 项 RT19 专项测试。

<details>
<summary>9 份宿主机断点的只读复核</summary>

禁用 HTTP，重建清单与现有 `manifest.partial.json` 逐字节一致，退出码 `0`。输出各行依次为文件名、窗口数、对账异常数、半截窗数。

```powershell
@'
from backtest import fetch_crypto_sfp_5m_windows as f
from unittest.mock import patch
sources, short = f._preflight(f.extract_candidate_windows(f.DATA))
files, anomalies, partial, missing = {}, [], [], []
with patch.object(f.requests, "Session", side_effect=AssertionError):
    for src in sources:
        cached = f._resume_file(f.OUT_DIR, src, short)
        if cached is None:
            missing.append(src.filename)
            continue
        meta, diffs, recovered = cached
        anomalies.extend(diffs)
        partial.extend(recovered)
        f._maintenance_limits(src, short, partial)
        f._check_limits(src.pool.market, len(diffs), len(src.events), len(anomalies))
        files[src.filename] = meta
        print(src.filename, meta['windows'], len(diffs), len(recovered))
assert len(files)==9 and missing==[f"OOS6_{s}USDT_5m.csv" for s in ("LINK","ADA","XRP")]
doc = f._manifest(files, anomalies, short, partial)
assert f._json(doc)==(f.OUT_DIR/f.PARTIAL).read_bytes()
print(len(files),doc["windows"],doc["rows"],len(anomalies),len(partial))
print(missing)
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
CORE6_BTCUSDT_5m.csv 832 1 0
CORE6_ETHUSDT_5m.csv 839 1 0
CORE6_SOLUSDT_5m.csv 774 1 0
CORE6_BNBUSDT_5m.csv 865 0 0
CORE6_LINKUSDT_5m.csv 846 0 0
CORE6_SUIUSDT_5m.csv 519 0 0
OOS6_BTCUSDT_5m.csv 347 0 1
OOS6_ETHUSDT_5m.csv 361 0 0
OOS6_BNBUSDT_5m.csv 332 0 1
9 5715 274296 3 2
['OOS6_LINKUSDT_5m.csv', 'OOS6_ADAUSDT_5m.csv', 'OOS6_XRPUSDT_5m.csv']
```

</details>

<details>
<summary>全池上限的临时目录模拟验证</summary>

复制已有断点，只对缺少的三个标的注入模拟响应。按实际候选数分别加入 7、10、10 个对账异常，与已有 3 窗合计 30 窗。冻结后禁用 HTTP，再执行离线校验及断点复用，三次清单一致。退出码 `0`。这些模拟数量仅用于测试边界，不能推断三个标的实际异常数。

```powershell
@'
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace
from backtest import fetch_crypto_sfp_5m_windows as f

sources, _ = f._preflight(f.extract_candidate_windows(f.DATA))
todo = {s.symbol:s for s in sources if not (f.OUT_DIR/s.filename).exists()}
assert set(todo)=={"LINKUSDT","ADAUSDT","XRPUSDT"}
limits = {k:len(s.events)*3//100 for k,s in todo.items()}
assert sum(limits.values()) == 27
abnormal = {k:set(list(s.refs)[:limits[k]]) for k,s in todo.items()}
def mock_get(self, url, *, params, timeout):
    sym=params["symbol"]
    s=todo[sym]
    assert url==s.pool.url
    rows=[]
    for ts in range(params["startTime"],params["endTime"],f.sfp.H4):
        b=s.refs.get(ts)
        if b is None:
            continue
        vol=b.volume/48 + (1 if ts in abnormal[sym] else 0)
        rows.extend([t,b.open,b.high,b.low,b.close,vol,t+299999,0,1,vol/2]
                    for t in range(ts, b.close_ms, 300000))
    return SimpleNamespace(raise_for_status=lambda:None,json=lambda:rows)
with TemporaryDirectory() as tmp:
    out=Path(tmp)/"mock"
    shutil.copytree(f.OUT_DIR,out)
    with patch.object(f.requests.Session,"get",mock_get), patch.object(f.time,"sleep",lambda _:None):
        doc=f.freeze(f.DATA,out)
    assert len(doc["reconcile_anomalies"])==30
    with patch.object(f.requests,"Session",side_effect=AssertionError):
        assert f.verify(f.DATA,out)==doc==f.freeze(f.DATA,out)
    print(limits, len(doc["reconcile_anomalies"]), doc["windows"])
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

最终输出行如下。

```text
{'LINKUSDT': 7, 'ADAUSDT': 10, 'XRPUSDT': 10} 30 6661
```

</details>

### 工作树及交接范围

```powershell
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status feat/chan-complement-phase3 HEAD
```

四项退出码均为 `0`。首条输出如下，后三条无输出。未跟踪路径与本轮开始时一致，常规差异检查不覆盖未跟踪内容。

```text
?? backtest/data/crypto_sfp_5m_windows/CORE6_BNBUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_BTCUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_ETHUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_LINKUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SOLUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SUIUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_BNBUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_BTCUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_ETHUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/manifest.partial.json
?? backtest/fetch_crypto_sfp_5m_windows.py
?? backtest/rt19_sfp_detector.py
?? backtest/rt19_sfp_engine.py
?? backtest/test_rt19_sfp_complement.py
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R3.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_session.json
```

按审计单，OOS6 的 LINKUSDT、ADAUSDT、XRPUSDT 真实续拉及正式 `--verify` 由宿主机在本轮结束后执行。依赖完整 12 份数据的认证脚本及其重放校验留到 R3。本轮未联网、未写正式冻结目录、未暂存、提交、推送、打标签或部署。

## P2 第 3 轮定向返工（2026-12-28）

已完整阅读 `03_AUDIT_P2_R2.md`，目录内无 `03_GLOBAL_REVIEW_ELDER.md`。审计单未另列新增 P0/P1 逻辑缺陷。本轮只处理该单明确留给 R3 的三项收官验收，未处理 P2/P3 优化项，未进入 Stage 3。

### 改动与逐项销项

1. 在 `backtest/test_rt19_sfp_complement.py` 补 17 项回归。六个真实截点覆盖 CORE6 三处、OOS6 2019 年末和美股两处。加密从截断的 4H、已完成 UTC 日、资金费及 5m 窗口重建指标、三个周期事件、拒绝区、因果分位历史和中心账户，逐项核对订单队列、冷却、持仓、流水与净值。美股重读截断日线，逐柱核对拒绝区、失效及两个方向的三档回看标签。另 11 项覆盖基线账户复用、最小浮点差异、重算摘要后篡改、改判、错版、重复键和非有限数。
2. 新增 `backtest/run_rt19_sfp_complement_cert.py` 和 `backtest/results_rt19_sfp_complement_cert.json`。双基线各复现六单腿、四联合窗，逐日最大误差均为 0.0。每套基线跑 18 个主网格点与 10 个单变量消融点，仅主基准 17 个邻点投票。记录各池及周期的量能分布、门槛覆盖率、预热损失、隔离计数、2021 年拆分、原生挤槽与机会成本、两档摩擦、前 5% 赢家和双短窗各 5,000 次耦合抽样。两套基线均按信号时刻完成六池只读归因，可检组各置换 5,000 次，种子为 20261227。
3. 更新本交接单 `docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md`。认证校验先严格解析和校验摘要，再从原始行情、资金费和经独立核验的冻结窗口重算整份证据与裁决。下附命令和输出。

### 研究结果与口径

- 主基准中心六道门禁均未通过，邻点 0/17，未获 `Complement-Go`。CORE6 和 OOS6 分别成交 461、202 笔，互补净贡献分别为 -10,385.16、-11,179.45，CORE6 的 2021 年净贡献为 -913.44。两池分别挤掉原生订单 30、12 笔，已匹配机会成本分别为 +5,539.52、-789.74，未匹配 8、3 笔不估算。没有调整正式中心或门槛。
- 美股不受加密参数影响。试验侧从日线重新加载数据，为每套基准独立重跑四个美股单腿和四个联合窗的美股输入，同一基准内 28 个加密参数点共享该试验侧结果。逐日误差为 0.0，显式拒绝基线账户或净值数组复用。
- 2019 年末只载入 OOS6 并保留 2017 年预热。23:59 包含该分钟末，12:00 取前一毫秒。量能覆盖率以各周期有效单向事件为分母，隔离按实际命中该周期的事件计数，与三周期并集清单分别披露。
- 认证文件为 UTF-8、LF，4,987,532 字节，SHA-256 为 `ae70605dd59291a6675fc48acd4b7977694f55ac8c9a6b02a17347e8792dcc02`。另用本地只读脚本核对了六个截点、两套各 28 个唯一参数、全部未受影响单腿误差、双短窗抽样次数与种子、归因样本守恒及置换参数。

### 实测命令与输出

以下命令均在本工作树根目录执行，退出码均为 0。六截点专项测试执行于追加防篡改用例之前。五文件 `-v` 输出摘录收集总数、末条及汇总。

```text
> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
完成 6661 窗，319704 根，对账异常 8 窗，短柱隔离 6 窗，半截窗隔离 2 窗

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -k physical_cut -q --tb=short
......                                                                   [100%]
6 passed, 103 deselected in 52.30s

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -k test_cert_ -q
...........                                                              [100%]
11 passed, 109 deselected in 0.39s

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
生成 results_rt19_sfp_complement_cert.json
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py --verify
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
全量原始数据重放核验通过
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
collecting ... collected 387 items
backtest/test_rt19_sfp_complement.py::test_cert_verify_rejects_invalid_evidence[{"inputs":1e999}] PASSED [100%]

======================= 387 passed in 298.64s (0:04:58) =======================

> git status --short --untracked-files=all
?? backtest/data/crypto_sfp_5m_windows/CORE6_BNBUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_BTCUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_ETHUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_LINKUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SOLUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SUIUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_ADAUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_BNBUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_BTCUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_ETHUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_LINKUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_XRPUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/manifest.json
?? backtest/fetch_crypto_sfp_5m_windows.py
?? backtest/results_rt19_sfp_complement_cert.json
?? backtest/rt19_sfp_detector.py
?? backtest/rt19_sfp_engine.py
?? backtest/run_rt19_sfp_complement_cert.py
?? backtest/test_rt19_sfp_complement.py
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R3.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_session.json
> git diff --check
> git diff --cached --check
> git diff --name-status feat/chan-complement-phase3 HEAD
```

三条 `git diff` 命令均无输出。任务目录及数据原已处于未跟踪状态，差异检查不覆盖未跟踪文件，另查本轮两个 Python 文件均无行尾空白。此次未修改冻结档案、引擎或禁改文件，未暂存、提交、推送、打标签或部署。

## P3 第 1 轮 · 中文终审报告与全量验收（2026-12-28）

本轮按根目录 `AGENTS.md`、`01_SPEC.md` 第 5 节和 `03_AUDIT_P2_R3.md` 的放行范围执行。仅以下两份文档有内容变更。

- 新增 [中文终审研究报告](../../rt19_sfp_complement_cert_20261227.md)（`docs/rt19_sfp_complement_cert_20261227.md`）。列明 8 窗对账异常的全部超差字段、6 窗维护短柱和 2 窗半截窗，披露三个拐点周期的真实相对量分布、覆盖率、预热损失和隔离计数。对照上一阶段震荡补位的原生挤槽、未匹配笔数与可匹配机会成本，比较主动成交量、涨跌方向量和因果分位，列出双基线 56 个实例、六道门禁、耦合抽样及六池只读归因。
- 追加 `docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md` 本节。未改引擎、测试代码、原始数据或任何禁改文件。按验收命令重新生成 `backtest/results_rt19_sfp_complement_cert.json`，重算前后用 `Get-FileHash backtest/results_rt19_sfp_complement_cert.json` 核得相同 SHA-256，均为 `AE70605DD59291A6675FC48ACD4B7977694F55AC8C9A6B02A17347E8792DCC02`。

### 验收结果和研究结论

规格书八条命令退出码均为 0。五文件回归通过 387 项，两套基线、独立美股重跑及六个物理截点最大误差均为 0.0。全量离线重放与认证结果一致。正式中心通过 0/6 道门禁，邻点 0/17，不签发 `Complement-Go`。核心池较旧路线少阻挡 7 笔原生订单，但按未舍入值计算，可匹配机会成本增加 565.08 美元。未调参，未改原生交易规则。

### 实测命令与真实输出

以下为工作树根目录实测记录。五文件详细输出摘录收集数、最后一项和汇总，三条差异检查均无输出。

```text
> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
完成 6661 窗，319704 根，对账异常 8 窗，短柱隔离 6 窗，半截窗隔离 2 窗

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
collecting ... collected 387 items
backtest/test_rt19_sfp_complement.py::test_cert_verify_rejects_invalid_evidence[{"inputs":1e999}] PASSED [100%]

======================= 387 passed in 316.78s (0:05:16) =======================

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
生成 results_rt19_sfp_complement_cert.json
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py --verify
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
全量原始数据重放核验通过
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False

> git status --short --untracked-files=all
?? backtest/data/crypto_sfp_5m_windows/CORE6_BNBUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_BTCUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_ETHUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_LINKUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SOLUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/CORE6_SUIUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_ADAUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_BNBUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_BTCUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_ETHUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_LINKUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/OOS6_XRPUSDT_5m.csv
?? backtest/data/crypto_sfp_5m_windows/manifest.json
?? backtest/fetch_crypto_sfp_5m_windows.py
?? backtest/results_rt19_sfp_complement_cert.json
?? backtest/rt19_sfp_detector.py
?? backtest/rt19_sfp_engine.py
?? backtest/run_rt19_sfp_complement_cert.py
?? backtest/test_rt19_sfp_complement.py
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R3.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R3.md
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_session.json
?? docs/rt19_sfp_complement_cert_20261227.md

> git diff --check

> git diff --cached --check

> git diff --name-status feat/chan-complement-phase3 HEAD
```

另用同一解释器执行只读核对，直接比较报告、冻结清单、新旧认证文件和本地链接。首次临时核对命令的引号被终端解析，出现 `NameError: name 'rel_trap_vol' is not defined`。调整该命令引号后重新核对通过，实测输出如下。

```text
中文表格 24 本地链接 7 隔离窗口 16，量能分布与覆盖率 6 组，主基准归因 72 行，检查通过
双基线 56 个实例的双短窗卡尔玛差、两池新旧方案成交与机会成本校验通过
```

### 遗留假设与边界

- 量能分母按周期取有效单向事件。越价五分钟子柱中仍含未越价部分的主动成交量，不能还原逐笔套牢量。因果分位预热损失按事件统计。
- 机会成本仅估算同信号可配对部分，未匹配订单不计入估值。新旧方案多项设置同时改变，无法单独识别槽位上限的因果影响。
- 方向二只读归因以信号时刻为准，未平仓单列，三档回看样本存在重叠，置换概率未作多重比较校正。动态池沿用既有候选母池，仍有幸存者偏差。
- 既有任务文件在本工作树中未跟踪，常规差异检查不含这些文件。未暂存、提交、推送、打标签、部署或触发实盘操作。

## P3 第 2 轮定向返工（2026-12-28）

已完整核对 `03_AUDIT_P3_R1.md`、`03_GLOBAL_REVIEW_ELDER.md` 和 `03_AUDIT_P4_R1.md`。阶段验收单通过，独立复核发现 P0 零项、P1 一项。本轮只处理 **P1-01 正常 Git 检出后冻结数据无法通过离线认证**。P2-01 和 P3-01 至 P3-03 保留原状。

### 复现与修复范围

在 `feat/rt19-sfp-complement` 的 `7dc1444` 上，用 `git -c core.autocrlf=true cat-file --filters HEAD:<路径>` 读取检出字节并逐项对比清单。修复前输出如下。

```text
5m CSV 0 / 12
manifest CRLF True
cert CRLF True
```

| 本轮修改文件 | 与阻塞项的关系 |
|---|---|
| `.gitattributes` | 保留既有首行，追加三条规则，固定五分钟数据、清单和认证文件检出为 LF。 |
| `backtest/fetch_crypto_sfp_5m_windows.py` | 只对既有四小时原始输入将 CRLF 归一为 LF 后计算来源指纹。冻结 CSV 的字节指纹、格式及隔离校验保持严格。 |
| `backtest/run_rt19_sfp_complement_cert.py` | 对 125 份既有输入在回放前后使用相同的规范化指纹，核对输入集合。认证文件直接读取字节，拒绝回车、字节序标记和缺少末尾换行。 |
| `backtest/test_rt19_sfp_complement.py` | 新增六项回归，覆盖 Git 实际检出过滤两种设置、125 份输入的换行与内容差异、认证文件三种非法格式。已有防篡改样本使用有效的 LF 结尾，继续检查摘要和独立重放。 |
| `backtest/data/crypto_sfp_5m_windows/manifest.json` | 从原始候选与已有十二份冻结文件离线重建。只替换十二个来源指纹。 |
| `backtest/results_rt19_sfp_complement_cert.json` | 全量重算原始指纹、清单、代码指纹及派生摘要。 |
| `docs/rt19_sfp_complement_cert_20261227.md` | 仅同步末尾的认证文件 SHA-256。 |
| `docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md` | 追加本轮记录。 |

### 离线重建与结果核对

使用主仓虚拟环境的 `python.exe -c` 在内存调用 `extract_candidate_windows`、`_preflight`、`_read_file`、`_maintenance_limits` 和 `_manifest`，核对旧清单与已提交对象、旧来源指纹及所有非来源字段后写入清单。未调用下载流程，未发起 HTTP 请求。另以 `git show HEAD:backtest/results_rt19_sfp_complement_cert.json` 为对照，逐项比较重算前后证据。实测输出如下。

```text
离线重建清单，12 份冻结 CSV 指纹及全部隔离明细一致，仅更新 12 个原始 4H 指纹
剔除源文件、原始输入指纹及其派生摘要后全部证据与裁决一致
6fc4b2f7f17818af0f8310f67dc8138f82093e947ffbf00ed4d9e309250fa6b8
```

原认证文件 SHA-256 为 `ae70605dd59291a6675fc48acd4b7977694f55ac8c9a6b02a17347e8792dcc02`。研究结论保持不签发，六门禁 0/6，邻点 0/17。

### 当前工作树实测

以下专项回归与规格书八条命令均退出 0。五文件详细输出摘录收集数、末条及汇总。沙箱内的附加统计 `git diff --stat` 首次因无法读取冻结清单而失败，改用宿主环境只读复查通过。换行提示涉及普通源码和报告，不涉及冻结文件。相对基线的差异命令展示已提交的历史文件，本轮未暂存变更应以工作树状态为准。

```text
> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_rt19_sfp_complement.py -q -k 'git_checkout or git_input or cert_requires or test_cert_verify' --tb=short
................                                                         [100%]
16 passed, 110 deselected in 2.08s

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
完成 6661 窗，319704 根，对账异常 8 窗，短柱隔离 6 窗，半截窗隔离 2 窗

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
collecting ... collected 393 items
backtest/test_rt19_sfp_complement.py::test_cert_requires_utf8_lf[{}] PASSED [100%]

======================= 393 passed in 310.01s (0:05:10) =======================

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
生成 results_rt19_sfp_complement_cert.json
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False

> ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py --verify
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
全量原始数据重放核验通过
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False

> git status --short --untracked-files=all
 M .gitattributes
 M backtest/data/crypto_sfp_5m_windows/manifest.json
 M backtest/fetch_crypto_sfp_5m_windows.py
 M backtest/results_rt19_sfp_complement_cert.json
 M backtest/run_rt19_sfp_complement_cert.py
 M backtest/test_rt19_sfp_complement.py
 M docs/rt19_sfp_complement_cert_20261227.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_rt19_sfp_complement/01_SPEC.md
?? docs/dev_loop/20261227_rt19_sfp_complement/02_HANDOFF.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P1_R3.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R2.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P2_R3.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P3_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_AUDIT_P4_R1.md
?? docs/dev_loop/20261227_rt19_sfp_complement/03_GLOBAL_REVIEW_ELDER.md
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_elder_session.json
?? docs/dev_loop/20261227_rt19_sfp_complement/codex_session.json

> git diff --check
warning: in the working copy of 'backtest/fetch_crypto_sfp_5m_windows.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/run_rt19_sfp_complement_cert.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/test_rt19_sfp_complement.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/rt19_sfp_complement_cert_20261227.md', LF will be replaced by CRLF the next time Git touches it

> git diff --cached --check

> git diff --name-status feat/chan-complement-phase3 HEAD
A	backtest/data/crypto_sfp_5m_windows/CORE6_BNBUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/CORE6_BTCUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/CORE6_ETHUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/CORE6_LINKUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/CORE6_SOLUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/CORE6_SUIUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/OOS6_ADAUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/OOS6_BNBUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/OOS6_BTCUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/OOS6_ETHUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/OOS6_LINKUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/OOS6_XRPUSDT_5m.csv
A	backtest/data/crypto_sfp_5m_windows/manifest.json
A	backtest/fetch_crypto_sfp_5m_windows.py
A	backtest/results_rt19_sfp_complement_cert.json
A	backtest/rt19_sfp_detector.py
A	backtest/rt19_sfp_engine.py
A	backtest/run_rt19_sfp_complement_cert.py
A	backtest/test_rt19_sfp_complement.py
A	docs/rt19_sfp_complement_cert_20261227.md
```

### 全新工作树检出复验

在 Windows 主机用系统临时目录分别创建隔离的本地克隆，基于 `7dc1444` 在临时索引中加入本轮七个已跟踪文件的工作树内容。通过 `git write-tree` 取得待测快照，用 `git worktree add --detach --no-checkout`、`git read-tree <树对象>` 和 `git checkout-index --all` 全新检出。所有临时操作均与交付工作树的索引、主仓配置隔离。以下命令均使用规格书指定的同一解释器，测试使用绝对路径，摘录实测输出。

两种设置分别核对原始四小时文件、十四份冻结文件和全部 125 份原始 Git 对象。额外比对两棵树时，首次直接比较 `.gitattributes` 原文触发 `AssertionError`。用 `git diff --name-only <树一> <树二>` 确认仅此文件不同，按 LF 规范化后复核通过。两份属性文件仅自身换行不同，规则和其余文件均一致。

#### 自动换行开启

```text
检出树 427e914732d9d435531c305701f9d70a7e70f55d core.autocrlf true
4H CRLF 12/12，冻结文件 LF 14/14，原始 Git 对象与规范化指纹一致 125/125
> C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
完成 6661 窗，319704 根，对账异常 8 窗，短柱隔离 6 窗，半截窗隔离 2 窗
> C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py --verify
> C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
全量原始数据重放核验通过
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False
collecting ... collected 393 items ======================= 393 passed in 310.41s (0:05:10) =======================
```

#### 自动换行关闭

```text
检出树 7ae6ad70d49ca1b9e7d679b05e12df82ff07c7d2 core.autocrlf false
4H LF 12/12，冻结文件 LF 14/14，原始 Git 对象与规范化指纹一致 125/125
> C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/fetch_crypto_sfp_5m_windows.py --verify
完成 6661 窗，319704 根，对账异常 8 窗，短柱隔离 6 窗，半截窗隔离 2 窗
> C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_rt19_sfp_complement_cert.py --verify
冻结候选 6667 窗，量能分布核对完成
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE_A1 四条美股单腿独立重跑最大误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
物理截断 2019-12-31 23:59 误差 0.0
BASE_A1 主网格 18 点，消融 10 点
BASE_A1 六池只读归因完成
BASE 六单腿与四联合窗逐日最大误差 0.0
BASE 四条美股单腿独立重跑最大误差 0.0
BASE 主网格 18 点，消融 10 点
BASE 六池只读归因完成
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
全量原始数据重放核验通过
rt19_sfp_complement_v1 双基线实例 56 邻点通过 0 / 17 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 通过 False
```

### 销项及验证边界

**P1-01 已销项。** 当前工作树和自动换行开启的全新工作树各通过五文件 393 项测试。两种全新检出下，两条离线校验均退出 0。自动换行关闭的测试在同一 Windows 主机验证了与 Git 对象一致的 LF 原始输入，未单独使用 Linux 主机。除 CRLF 归一化外，原始数据的其他字节差异仍会改变指纹。未修改历史阶段模块、策略参数、冻结 CSV 或禁改文件，未在交付工作树暂存、提交、推送、打标签或部署。
