# 抓取 SOP_US_v2 新增 8 只跨行业非科技美股龙头 + 黄金 GLD 近 10 年日线 1D（独立目录 backtest/data/us_v2_expand/）
# 并合并原有 us_core_10y 28 只标的 + ^VIX 生成 37 标的统一索引 meta_37.json
# 绝不修改任何既有数据目录

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir  = Join-Path $BaseDir 'data\us_v2_expand'
$TenDir  = Join-Path $BaseDir 'data\us_core_10y'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$NowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'

$NewTickers = @(
    @{ sym='LLYUSDT';  yahoo='LLY';  cat='nontech_us'; cn='礼来' }
    @{ sym='WMTUSDT';  yahoo='WMT';  cat='nontech_us'; cn='沃尔玛' }
    @{ sym='COSTUSDT'; yahoo='COST'; cat='nontech_us'; cn='开市客' }
    @{ sym='JPMUSDT';  yahoo='JPM';  cat='nontech_us'; cn='摩根大通' }
    @{ sym='GSUSDT';   yahoo='GS';   cat='nontech_us'; cn='高盛' }
    @{ sym='XOMUSDT';  yahoo='XOM';  cat='nontech_us'; cn='埃克森美孚' }
    @{ sym='CATUSDT';  yahoo='CAT';  cat='nontech_us'; cn='卡特彼勒' }
    @{ sym='NFLXUSDT'; yahoo='NFLX'; cat='nontech_us'; cn='奈飞' }
    @{ sym='XAUUSDT';  yahoo='GLD';  cat='gold';       cn='黄金ETF(XAU)' }
)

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

    $tsArr = $res.timestamp; $q = $res.indicators.quote[0]
    $daysMap = New-Object 'System.Collections.Generic.SortedDictionary[int, object]'
    $todayUtcKey = [int]([DateTimeOffset]::UtcNow.ToString('yyyyMMdd'))

    for ($i = 0; $i -lt $tsArr.Count; $i++) {
        $t = $tsArr[$i]; $o = $q.open[$i]; $h = $q.high[$i]; $l = $q.low[$i]; $c = $q.close[$i]; $v = $q.volume[$i]
        if ($null -eq $t -or $null -eq $o -or $null -eq $h -or $null -eq $l -or $null -eq $c) { continue }
        $ms = [long]$t * 1000L
        $dtUtc = [DateTimeOffset]::FromUnixTimeMilliseconds($ms).UtcDateTime
        $dk = [int]($dtUtc.ToString('yyyyMMdd'))
        if ($dk -ge $todayUtcKey) { continue }
        $dayOpenMs = [DateTimeOffset]::new($dtUtc.Year, $dtUtc.Month, $dtUtc.Day, 0, 0, 0, [TimeSpan]::Zero).ToUnixTimeMilliseconds()
        $daysMap[$dk] = [pscustomobject]@{
            openMs=$dayOpenMs; closeMs=($dayOpenMs + 86399999L);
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
        count=$cnt
        startStr = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).UtcDateTime.ToString('yyyy-MM-dd') } else { '-' }
        endStr   = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).UtcDateTime.ToString('yyyy-MM-dd') } else { '-' }
    }
}

$tenMeta = Get-Content (Join-Path $TenDir 'meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$all37 = New-Object 'System.Collections.Generic.List[object]'

foreach ($it in $tenMeta.items) {
    $cat = if ($it.group -eq 'us') { 'tech_us' } elseif ($it.symbol -eq 'SQQQUSDT' -or $it.symbol -eq 'SOXSUSDT') { 'etf_inv' } else { 'etf_pos' }
    $all37.Add([pscustomobject]@{
        symbol=$it.symbol; yahoo=$it.yahoo; cnName=$it.cnName; cat=$cat;
        dir='us_core_10y'; csv=$it.csv10y1d; bars=$it.bars10y1d; start=$it.start10y1d; end=$it.end10y1d
    })
}

Write-Output '=== 抓取 SOP_US_v2 新增 8 只跨板块龙头 + 黄金 GLD 近 10 年日线 ==='
foreach ($t in $NewTickers) {
    $csvName = "{0}_{1}_1d.csv" -f $t.cat, $t.sym
    $r = Fetch-YahooDaily10Y -YahooSym $t.yahoo -OutPath (Join-Path $OutDir $csvName)
    $all37.Add([pscustomobject]@{
        symbol=$t.sym; yahoo=$t.yahoo; cnName=$t.cn; cat=$t.cat;
        dir='us_v2_expand'; csv=$csvName; bars=$r.count; start=$r.startStr; end=$r.endStr
    })
    Write-Output ("  [{0,-10}] {1,-9} ({2,-7}) | 10Y_1D={3,4}根 ({4} ~ {5})" -f $t.cat, $t.sym, $t.cn, $r.count, $r.startStr, $r.endStr)
    Start-Sleep -Milliseconds 120
}

$payload = [pscustomobject]@{
    fetchedAtBjt = [DateTimeOffset]::FromUnixTimeMilliseconds($NowMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm:ss')
    vix          = [pscustomobject]@{ dir='us_core_10y'; csv=$tenMeta.vix.csv; bars=$tenMeta.vix.bars }
    totalCount   = $all37.Count
    items        = $all37
}
$metaOut = Join-Path $OutDir 'meta_37.json'
[System.IO.File]::WriteAllText($metaOut, ($payload | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
Write-Output ("FETCH_US_V2_EXPAND_DONE -> {0} (total={1})" -f $metaOut, $all37.Count)
