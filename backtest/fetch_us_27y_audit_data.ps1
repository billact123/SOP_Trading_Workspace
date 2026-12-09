# 抓取美股 27 年（1999-01 ~ 2026-12）日线 1D 历史数据集（独立目录 backtest/data/us_27y_audit/）
# 覆盖：宏观(QQQ/SPY/^VIX) + 主池34 + 2000s传统衰落巨头 + 19暴雷成长股 + 34零重叠传统蓝筹独立池
# 用法：powershell -ExecutionPolicy Bypass -File backtest\fetch_us_27y_audit_data.ps1

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir  = Join-Path $BaseDir 'data\us_27y_audit'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
$Period1 = 915148800L  # 1999-01-01T00:00:00Z
$Period2 = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

function Invoke-RestWithRetry {
    param([string]$Uri, [int]$MaxRetry = 3, [hashtable]$Headers = $null)
    for ($attempt = 1; $attempt -le $MaxRetry; $attempt++) {
        try {
            if ($Headers) { return Invoke-RestMethod -Uri $Uri -Headers $Headers -TimeoutSec 25 }
            else { return Invoke-RestMethod -Uri $Uri -TimeoutSec 25 }
        } catch {
            if ($attempt -eq $MaxRetry) { throw }
            Start-Sleep -Milliseconds (600 * $attempt)
        }
    }
}

function Fetch-YahooDaily27Y {
    param([string]$YahooSym, [string]$OutPath)
    if ((Test-Path -LiteralPath $OutPath) -and ((Get-Item -LiteralPath $OutPath).Length -gt 2000)) {
        $lines = [System.IO.File]::ReadAllLines($OutPath)
        if ($lines.Count -gt 50) {
            $firstP = $lines[1].Split(',')
            $lastP  = $lines[$lines.Count - 1].Split(',')
            $fMs = [long]$firstP[0]; $lMs = [long]$lastP[0]
            return @{
                count    = $lines.Count - 1
                firstTs  = $fMs
                lastTs   = $lMs
                startStr = [DateTimeOffset]::FromUnixTimeMilliseconds($fMs).UtcDateTime.ToString('yyyy-MM-dd')
                endStr   = [DateTimeOffset]::FromUnixTimeMilliseconds($lMs).UtcDateTime.ToString('yyyy-MM-dd')
                cached   = $true
            }
        }
    }

    $hdr = @{ 'User-Agent' = $UA; 'Accept' = 'application/json' }
    $hosts = @('https://query1.finance.yahoo.com/v8/finance/chart', 'https://query2.finance.yahoo.com/v8/finance/chart')
    $res = $null; $lastErr = $null
    foreach ($h in $hosts) {
        try {
            $u = "{0}/{1}?period1={2}&period2={3}&interval=1d&includePrePost=false&events=div,splits" -f $h, [Uri]::EscapeDataString($YahooSym), $Period1, $Period2
            $json = Invoke-RestWithRetry -Uri $u -MaxRetry 3 -Headers $hdr
            $res = $json.chart.result[0]
            if ($null -eq $res -or $null -eq $res.timestamp) { throw "Empty Yahoo result for $YahooSym" }
            break
        } catch { $lastErr = $_ }
    }
    if ($null -eq $res) { throw $lastErr }

    $tsArr = $res.timestamp
    $q = $res.indicators.quote[0]
    $daysMap = New-Object 'System.Collections.Generic.SortedDictionary[int, object]'
    $todayUtcKey = [int]([DateTimeOffset]::UtcNow.ToString('yyyyMMdd'))

    for ($i = 0; $i -lt $tsArr.Count; $i++) {
        $t = $tsArr[$i]
        $o = $q.open[$i]; $h = $q.high[$i]; $l = $q.low[$i]; $c = $q.close[$i]; $v = $q.volume[$i]
        if ($null -eq $t -or $null -eq $o -or $null -eq $h -or $null -eq $l -or $null -eq $c) { continue }
        if ([double]$c -le 0 -or [double]$o -le 0) { continue }
        $ms = [long]$t * 1000L
        $dtUtc = [DateTimeOffset]::FromUnixTimeMilliseconds($ms).UtcDateTime
        $dk = [int]($dtUtc.ToString('yyyyMMdd'))
        if ($dk -ge $todayUtcKey) { continue }
        $dayOpenMs = [DateTimeOffset]::new($dtUtc.Year, $dtUtc.Month, $dtUtc.Day, 0, 0, 0, [TimeSpan]::Zero).ToUnixTimeMilliseconds()
        $dayCloseMs = $dayOpenMs + 86399999L
        $daysMap[$dk] = [pscustomobject]@{
            openMs = $dayOpenMs; closeMs = $dayCloseMs
            o = [double]$o; h = [double]$h; l = [double]$l; c = [double]$c
            v = if ($null -ne $v) { [double]$v } else { 0.0 }
        }
    }

    $rows = New-Object 'System.Collections.Generic.List[string]'
    $rows.Add('open_time,close_time,open,high,low,close,volume')
    $firstTs = 0L; $lastTs = 0L; $cnt = 0
    foreach ($kv in $daysMap.GetEnumerator()) {
        $b = $kv.Value
        if ($firstTs -eq 0L) { $firstTs = $b.openMs }
        $lastTs = $b.openMs
        $rows.Add(("{0},{1},{2},{3},{4},{5},{6}" -f $b.openMs, $b.closeMs,
            $b.o.ToString([System.Globalization.CultureInfo]::InvariantCulture),
            $b.h.ToString([System.Globalization.CultureInfo]::InvariantCulture),
            $b.l.ToString([System.Globalization.CultureInfo]::InvariantCulture),
            $b.c.ToString([System.Globalization.CultureInfo]::InvariantCulture),
            [Math]::Round($b.v, 2).ToString([System.Globalization.CultureInfo]::InvariantCulture)))
        $cnt++
    }
    [System.IO.File]::WriteAllLines($OutPath, $rows, [System.Text.UTF8Encoding]::new($false))
    return @{
        count    = $cnt
        firstTs  = $firstTs
        lastTs   = $lastTs
        startStr = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).UtcDateTime.ToString('yyyy-MM-dd') } else { '-' }
        endStr   = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).UtcDateTime.ToString('yyyy-MM-dd') } else { '-' }
        cached   = $false
    }
}

# 定义标的池（自动按 yahoo 去重并合并 tags）
$registry = [ordered]@{}
function Add-Ticker {
    param([string]$Symbol, [string]$Yahoo, [string]$CnName, [string]$Cat, [string]$Tag)
    $key = $Yahoo.ToUpper()
    if (-not $registry.Contains($key)) {
        $safeFile = ($Yahoo -replace '[^A-Za-z0-9\-]', '_')
        $registry[$key] = [ordered]@{
            symbol = $Symbol
            yahoo  = $Yahoo
            cnName = $CnName
            cat    = $Cat
            csv    = "us27y_${safeFile}_1d.csv"
            tags   = [System.Collections.Generic.List[string]]::new()
        }
    }
    if (-not $registry[$key].tags.Contains($Tag)) {
        $registry[$key].tags.Add($Tag)
    }
}

# 1) 宏观基准
Add-Ticker -Symbol 'VIX'     -Yahoo '^VIX'  -CnName '恐慌指数VIX'  -Cat 'macro'   -Tag 'macro'
Add-Ticker -Symbol 'QQQUSDT' -Yahoo 'QQQ'   -CnName '纳指100 ETF'  -Cat 'etf_pos' -Tag 'macro'
Add-Ticker -Symbol 'SPYUSDT' -Yahoo 'SPY'   -CnName '标普500 ETF'  -Cat 'etf_pos' -Tag 'macro'

# 2) 主池 34 (对齐 universe_34.yaml)
$main34 = @(
    @('NVDAUSDT','NVDA','英伟达','tech_us'),
    @('AAPLUSDT','AAPL','苹果','tech_us'),
    @('MSFTUSDT','MSFT','微软','tech_us'),
    @('AMZNUSDT','AMZN','亚马逊','tech_us'),
    @('GOOGLUSDT','GOOGL','谷歌A','tech_us'),
    @('METAUSDT','META','Meta平台','tech_us'),
    @('AVGOUSDT','AVGO','博通','tech_us'),
    @('TSLAUSDT','TSLA','特斯拉','tech_us'),
    @('TSMUSDT','TSM','台积电','tech_us'),
    @('BRKBUSDT','BRK-B','伯克希尔B','tech_us'),
    @('ORCLUSDT','ORCL','甲骨文','tech_us'),
    @('BABAUSDT','BABA','阿里巴巴','tech_us'),
    @('PLTRUSDT','PLTR','Palantir','tech_us'),
    @('AMDUSDT','AMD','AMD','tech_us'),
    @('QCOMUSDT','QCOM','高通','tech_us'),
    @('INTCUSDT','INTC','英特尔','tech_us'),
    @('ARMUSDT','ARM','Arm控股','tech_us'),
    @('MUUSDT','MU','美光科技','tech_us'),
    @('DELLUSDT','DELL','戴尔科技','tech_us'),
    @('MRVLUSDT','MRVL','迈威尔科技','tech_us'),
    @('QQQUSDT','QQQ','纳指100 ETF','etf_pos'),
    @('SPYUSDT','SPY','标普500 ETF','etf_pos'),
    @('IWMUSDT','IWM','罗素2000 ETF','etf_pos'),
    @('SMHUSDT','SMH','半导体 ETF','etf_pos'),
    @('SOXLUSDT','SOXL','三倍做多芯片','etf_pos'),
    @('TQQQUSDT','TQQQ','三倍做多纳指','etf_pos'),
    @('LLYUSDT','LLY','礼来','nontech_us'),
    @('WMTUSDT','WMT','沃尔玛','nontech_us'),
    @('COSTUSDT','COST','开市客','nontech_us'),
    @('JPMUSDT','JPM','摩根大通','nontech_us'),
    @('GSUSDT','GS','高盛','nontech_us'),
    @('XOMUSDT','XOM','埃克森美孚','nontech_us'),
    @('CATUSDT','CAT','卡特彼勒','nontech_us'),
    @('NFLXUSDT','NFLX','奈飞','nontech_us')
)
foreach ($x in $main34) { Add-Ticker $x[0] $x[1] $x[2] $x[3] 'main34' }

# 3) 2000 年代传统/衰落巨头 (16 只，用于 2000-2016 混合池与 PIT 宽池)
$legacy2000 = @(
    @('CSCOUSDT','CSCO','思科','tech_us'),
    @('IBM_USDT','IBM','IBM','tech_us'),
    @('GE_USDT','GE','通用电气','nontech_us'),
    @('C_USDT','C','花旗集团','nontech_us'),
    @('AIGUSDT','AIG','美国国际集团','nontech_us'),
    @('F_USDT','F','福特汽车','nontech_us'),
    @('XRXUSDT','XRX','施乐','tech_us'),
    @('HPQUSDT','HPQ','惠普','tech_us'),
    @('NOKUSDT','NOK','诺基亚','tech_us'),
    @('T_USDT','T','AT&T','nontech_us'),
    @('VZ_USDT','VZ','威瑞森','nontech_us'),
    @('TXNUSDT','TXN','德州仪器','tech_us'),
    @('AMATUSDT','AMAT','应用材料','tech_us'),
    @('KLACUSDT','KLAC','科磊','tech_us'),
    @('LRCXUSDT','LRCX','泛林集团','tech_us'),
    @('ADBEUSDT','ADBE','Adobe','tech_us')
)
foreach ($x in $legacy2000) { Add-Ticker $x[0] $x[1] $x[2] $x[3] 'legacy2000' }

# 4) 19 只近年腰斩/暴雷成长股 (crashed19)
$crashed19 = @(
    @('PYPLUSDT','PYPL','PayPal','tech_us'),
    @('ZM_USDT','ZM','Zoom','tech_us'),
    @('PTONUSDT','PTON','Peloton','nontech_us'),
    @('MRNAUSDT','MRNA','Moderna','nontech_us'),
    @('RIVNUSDT','RIVN','Rivian','nontech_us'),
    @('LCIDUSDT','LCID','Lucid','nontech_us'),
    @('SNAPUSDT','SNAP','Snap','tech_us'),
    @('ROKUUSDT','ROKU','Roku','tech_us'),
    @('XYZUSDT','XYZ','Block(Square)','tech_us'),
    @('TDOCUSDT','TDOC','Teladoc','nontech_us'),
    @('NIOUSDT','NIO','蔚来','nontech_us'),
    @('BYNDUSDT','BYND','BeyondMeat','nontech_us'),
    @('DOCUUSDT','DOCU','DocuSign','tech_us'),
    @('CHWYUSDT','CHWY','Chewy','nontech_us'),
    @('ETSYUSDT','ETSY','Etsy','tech_us'),
    @('COINUSDT','COIN','Coinbase','tech_us'),
    @('HOODUSDT','HOOD','Robinhood','tech_us'),
    @('U_USDT','U','Unity','tech_us'),
    @('WBDUSDT','WBD','华纳兄弟探索','nontech_us')
)
foreach ($x in $crashed19) { Add-Ticker $x[0] $x[1] $x[2] $x[3] 'crashed19' }

# 5) 34 只零重叠传统蓝筹独立池 (indep34)
$indep34 = @(
    @('JNJUSDT','JNJ','强生','nontech_us'),
    @('PG_USDT','PG','宝洁','nontech_us'),
    @('KO_USDT','KO','可口可乐','nontech_us'),
    @('PEPUSDT','PEP','百事可乐','nontech_us'),
    @('UNHUSDT','UNH','联合健康','nontech_us'),
    @('V_USDT','V','Visa','nontech_us'),
    @('MA_USDT','MA','万事达','nontech_us'),
    @('HD_USDT','HD','家得宝','nontech_us'),
    @('DISUSDT','DIS','迪士尼','nontech_us'),
    @('MCDUSDT','MCD','麦当劳','nontech_us'),
    @('NKEUSDT','NKE','耐克','nontech_us'),
    @('SBUXUSDT','SBUX','星巴克','nontech_us'),
    @('HONUSDT','HON','霍尼韦尔','nontech_us'),
    @('BA_USDT','BA','波音','nontech_us'),
    @('MMMUSDT','MMM','3M','nontech_us'),
    @('CVXUSDT','CVX','雪佛龙','nontech_us'),
    @('COPUSDT','COP','康菲石油','nontech_us'),
    @('SLBUSDT','SLB','斯伦贝谢','nontech_us'),
    @('BACUSDT','BAC','美国银行','nontech_us'),
    @('WFCUSDT','WFC','富国银行','nontech_us'),
    @('AXPUSDT','AXP','美国运通','nontech_us'),
    @('BLKUSDT','BLK','贝莱德','nontech_us'),
    @('PFEUSDT','PFE','辉瑞','nontech_us'),
    @('MRKUSDT','MRK','默沙东','nontech_us'),
    @('ABBVUSDT','ABBV','艾伯维','nontech_us'),
    @('TMOUSDT','TMO','赛默飞世尔','nontech_us'),
    @('DHRUSDT','DHR','丹纳赫','nontech_us'),
    @('UNPUSDT','UNP','联合太平洋','nontech_us'),
    @('UPSUSDT','UPS','联合包裹','nontech_us'),
    @('LOWUSDT','LOW','劳氏','nontech_us'),
    @('GILDUSDT','GILD','吉利德科学','nontech_us'),
    @('MDTUSDT','MDT','美敦力','nontech_us'),
    @('DE_USDT','DE','迪尔农机','nontech_us'),
    @('RTXUSDT','RTX','雷神技术','nontech_us')
)
foreach ($x in $indep34) { Add-Ticker $x[0] $x[1] $x[2] $x[3] 'indep34' }

Write-Output ("=== 开始抓取 27 年美股历史数据（去重后共 {0} 只标的） ===" -f $registry.Count)

$itemsOut = New-Object 'System.Collections.Generic.List[object]'
$failedOut = New-Object 'System.Collections.Generic.List[object]'
$idx = 0
foreach ($kv in $registry.GetEnumerator()) {
    $idx++
    $it = $kv.Value
    $outPath = Join-Path $OutDir $it.csv
    $ys = $it.yahoo
    try {
        $r = Fetch-YahooDaily27Y -YahooSym $ys -OutPath $outPath
        $itemsOut.Add([pscustomobject]@{
            symbol   = $it.symbol
            yahoo    = $ys
            cnName   = $it.cnName
            cat      = $it.cat
            csv      = $it.csv
            tags     = @($it.tags)
            bars     = $r.count
            startStr = $r.startStr
            endStr   = $r.endStr
        })
        if (-not $r.cached) { Start-Sleep -Milliseconds 140 }
        if (($idx % 15) -eq 0 -or $idx -eq $registry.Count) {
            Write-Output ("  进度 {0}/{1}: {2} ({3} 根, {4} ~ {5})" -f $idx, $registry.Count, $ys, $r.count, $r.startStr, $r.endStr)
        }
    } catch {
        $errMsg = $_.Exception.Message
        if ($ys -eq 'XYZ') {
            try {
                $r2 = Fetch-YahooDaily27Y -YahooSym 'SQ' -OutPath $outPath
                $itemsOut.Add([pscustomobject]@{
                    symbol   = $it.symbol
                    yahoo    = 'SQ'
                    cnName   = $it.cnName
                    cat      = $it.cat
                    csv      = $it.csv
                    tags     = @($it.tags)
                    bars     = $r2.count
                    startStr = $r2.startStr
                    endStr   = $r2.endStr
                })
                continue
            } catch { $errMsg = $_.Exception.Message }
        }
        Write-Warning ("  [失败] {0}: {1}" -f $ys, $errMsg)
        $failedOut.Add([pscustomobject]@{ yahoo = $ys; symbol = $it.symbol; error = $errMsg })
    }
}

$meta = [ordered]@{
    generatedAtUtc = [DateTimeOffset]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
    totalRequested = $registry.Count
    totalSuccess   = $itemsOut.Count
    totalFailed    = $failedOut.Count
    failed         = $failedOut.ToArray()
    items          = $itemsOut.ToArray()
}
$metaPath = Join-Path $OutDir 'meta_27y.json'
$meta | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $metaPath -Encoding UTF8
Write-Output ("=== 抓取完成: 成功 {0}/{1}, 失败 {2}, 元数据已保存至 {3} ===" -f $itemsOut.Count, $registry.Count, $failedOut.Count, $metaPath)
