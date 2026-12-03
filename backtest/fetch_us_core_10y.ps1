# 抓取美股核心 20 正股 + 8 基金 + ^VIX 近 10 年日线 1D 数据（独立目录 backtest/data/us_core_10y/）
# 同时索引已有 Yahoo 2.9 年含盘前盘后 4H（v6_longterm）与币安真实 24x7 美股永续 4H（v4_scale）
# 绝不修改任何原有数据目录

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BaseDir  = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir   = Join-Path $BaseDir 'data\us_core_10y'
$LongDir  = Join-Path $BaseDir 'data\v6_longterm'
$ScaleDir = Join-Path $BaseDir 'data\v4_scale'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$NowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'

function Invoke-RestWithRetry {
    param([string]$Uri, [int]$MaxRetry = 4, [hashtable]$Headers = $null)
    for ($attempt = 1; $attempt -le $MaxRetry; $attempt++) {
        try {
            if ($Headers) { return Invoke-RestMethod -Uri $Uri -Headers $Headers -TimeoutSec 30 }
            else { return Invoke-RestMethod -Uri $Uri -TimeoutSec 30 }
        } catch {
            if ($attempt -eq $MaxRetry) { throw }
            Start-Sleep -Milliseconds (500 * $attempt)
        }
    }
}

function Fetch-YahooDaily10Y {
    param([string]$YahooSym, [string]$OutPath)
    $hdr = @{ 'User-Agent' = $UA; 'Accept' = 'application/json' }
    $hosts = @('https://query1.finance.yahoo.com/v8/finance/chart', 'https://query2.finance.yahoo.com/v8/finance/chart')
    $res = $null; $lastErr = $null
    foreach ($h in $hosts) {
        try {
            $u = "{0}/{1}?range=10y&interval=1d&includePrePost=false&events=div,splits" -f $h, [Uri]::EscapeDataString($YahooSym)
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
        $ms = [long]$t * 1000L
        $dtUtc = [DateTimeOffset]::FromUnixTimeMilliseconds($ms).UtcDateTime
        $dk = [int]($dtUtc.ToString('yyyyMMdd'))
        if ($dk -ge $todayUtcKey) { continue }
        $dayOpenMs = [DateTimeOffset]::new($dtUtc.Year, $dtUtc.Month, $dtUtc.Day, 0, 0, 0, [TimeSpan]::Zero).ToUnixTimeMilliseconds()
        $dayCloseMs = $dayOpenMs + 86399999L
        $daysMap[$dk] = [pscustomobject]@{
            openMs=$dayOpenMs; closeMs=$dayCloseMs;
            o=[double]$o; h=[double]$h; l=[double]$l; c=[double]$c;
            v=if($null -ne $v){[double]$v}else{0.0}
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
        count=$cnt; firstTs=$firstTs; lastTs=$lastTs
        startStr = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).UtcDateTime.ToString('yyyy-MM-dd') } else { '-' }
        endStr   = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).UtcDateTime.ToString('yyyy-MM-dd') } else { '-' }
    }
}

$longMeta  = Get-Content (Join-Path $LongDir 'longterm_meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$scaleMeta = Get-Content (Join-Path $ScaleDir 'universe_meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$scaleMap = @{}
foreach ($s in $scaleMeta.items) { $scaleMap[$s.symbol] = $s }

Write-Output '=== [1/2] 抓取宏观波动率指数 ^VIX 近 10 年日线 ==='
$vixFile = 'macro_VIX_1d.csv'
$vixRes = Fetch-YahooDaily10Y -YahooSym '^VIX' -OutPath (Join-Path $OutDir $vixFile)
Write-Output ("  [MACRO] ^VIX | 1D={0,4}根 ({1} ~ {2})" -f $vixRes.count, $vixRes.startStr, $vixRes.endStr)

Write-Output '=== [2/2] 抓取美股 20 正股 + 8 基金 近 10 年日线 (2016-12 ~ 2026-12) ==='
$itemsOut = New-Object 'System.Collections.Generic.List[object]'
foreach ($u in $longMeta.usItems) {
    $sym = $u.symbol; $ys = $u.yahoo; $grp = $u.group; $cn = $u.cnName
    $sc = $scaleMap[$sym]
    if ($null -eq $sc) { throw "v4_scale 缺失标的: $sym" }
    $csv10y = "{0}_{1}_1d.csv" -f $grp, $sym
    $r10 = Fetch-YahooDaily10Y -YahooSym $ys -OutPath (Join-Path $OutDir $csv10y)
    $itemsOut.Add([pscustomobject]@{
        symbol      = $sym
        yahoo       = $ys
        cnName      = $cn
        group       = $grp
        rank        = $u.rank
        csv10y1d    = $csv10y
        bars10y1d   = $r10.count
        start10y1d  = $r10.startStr
        end10y1d    = $r10.endStr
        yahooCsv4h  = $u.csv4h
        yahooBars4h = $u.bars4h
        yahooStart4h= $u.start4h
        yahooEnd4h  = $u.end4h
        scaleCsv4h  = $sc.csvFile
        scaleBars4h = $sc.bars
        scaleStart4h= $sc.startBjt
        scaleEnd4h  = $sc.endBjt
    })
    Write-Output ("  [{0,-3}] {1,-9} ({2,-7}) | 10Y_1D={3,4}根 ({4}~{5}) | YH4H={6,4}根 | BN4H={7,4}根" -f $grp.ToUpper(), $sym, $cn, $r10.count, $r10.startStr, $r10.endStr, $u.bars4h, $sc.bars)
    Start-Sleep -Milliseconds 120
}

$payload = [pscustomobject]@{
    fetchedAtMs  = $NowMs
    fetchedAtBjt = [DateTimeOffset]::FromUnixTimeMilliseconds($NowMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm:ss')
    vix          = [pscustomobject]@{ csv=$vixFile; bars=$vixRes.count; start=$vixRes.startStr; end=$vixRes.endStr }
    items        = $itemsOut
}

$metaOut = Join-Path $OutDir 'meta.json'
[System.IO.File]::WriteAllText($metaOut, ($payload | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
Write-Output ("FETCH_US_CORE_10Y_DONE -> {0}" -f $metaOut)
