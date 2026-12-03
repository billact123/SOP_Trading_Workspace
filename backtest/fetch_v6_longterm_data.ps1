# 抓取 SOP v6 跨牛熊长周期验真数据集
# 1) 加密主流 10 币：币安合约 2021-01-01 至今真实 4H K线（约 5.9 年）
# 2) 美股高流动性 20 正股 + 8 ETF：Yahoo Finance 2 年含盘前盘后 1H 合成 4H + 6 年日线 1D

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir  = Join-Path $BaseDir 'data\v6_longterm'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$NowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$CryptoStartMs = [DateTimeOffset]::Parse('2021-01-01T00:00:00Z').ToUnixTimeMilliseconds()
$UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'

$CryptoUniverse = @(
    @{ sym='BTCUSDT';  cn='比特币';   rank=1 }
    @{ sym='ETHUSDT';  cn='以太坊';   rank=2 }
    @{ sym='SOLUSDT';  cn='索拉纳';   rank=3 }
    @{ sym='BNBUSDT';  cn='币安币';   rank=4 }
    @{ sym='XRPUSDT';  cn='瑞波币';   rank=5 }
    @{ sym='DOGEUSDT'; cn='狗狗币';   rank=6 }
    @{ sym='ADAUSDT';  cn='艾达币';   rank=7 }
    @{ sym='AVAXUSDT'; cn='雪崩协议'; rank=8 }
    @{ sym='LINKUSDT'; cn='Chainlink';rank=9 }
    @{ sym='SUIUSDT';  cn='Sui';      rank=10 }
)

$UsUniverse = @(
    @{ sym='NVDAUSDT';  yahoo='NVDA';  group='us';  cn='英伟达';       rank=1 }
    @{ sym='AAPLUSDT';  yahoo='AAPL';  group='us';  cn='苹果';         rank=2 }
    @{ sym='MSFTUSDT';  yahoo='MSFT';  group='us';  cn='微软';         rank=3 }
    @{ sym='AMZNUSDT';  yahoo='AMZN';  group='us';  cn='亚马逊';       rank=4 }
    @{ sym='GOOGLUSDT'; yahoo='GOOGL'; group='us';  cn='谷歌A';        rank=5 }
    @{ sym='METAUSDT';  yahoo='META';  group='us';  cn='Meta平台';     rank=6 }
    @{ sym='AVGOUSDT';  yahoo='AVGO';  group='us';  cn='博通';         rank=7 }
    @{ sym='TSLAUSDT';  yahoo='TSLA';  group='us';  cn='特斯拉';       rank=8 }
    @{ sym='TSMUSDT';   yahoo='TSM';   group='us';  cn='台积电';       rank=9 }
    @{ sym='BRKBUSDT';  yahoo='BRK-B'; group='us';  cn='伯克希尔B';    rank=10 }
    @{ sym='ORCLUSDT';  yahoo='ORCL';  group='us';  cn='甲骨文';       rank=15 }
    @{ sym='BABAUSDT';  yahoo='BABA';  group='us';  cn='阿里巴巴';     rank=20 }
    @{ sym='PLTRUSDT';  yahoo='PLTR';  group='us';  cn='Palantir';     rank=23 }
    @{ sym='AMDUSDT';   yahoo='AMD';   group='us';  cn='AMD';          rank=27 }
    @{ sym='QCOMUSDT';  yahoo='QCOM';  group='us';  cn='高通';         rank=32 }
    @{ sym='INTCUSDT';  yahoo='INTC';  group='us';  cn='英特尔';       rank=37 }
    @{ sym='ARMUSDT';   yahoo='ARM';   group='us';  cn='Arm控股';      rank=39 }
    @{ sym='MUUSDT';    yahoo='MU';    group='us';  cn='美光科技';     rank=40 }
    @{ sym='DELLUSDT';  yahoo='DELL';  group='us';  cn='戴尔科技';     rank=49 }
    @{ sym='MRVLUSDT';  yahoo='MRVL';  group='us';  cn='迈威尔科技';   rank=50 }

    @{ sym='QQQUSDT';   yahoo='QQQ';   group='etf'; cn='纳指100 ETF';  rank=1 }
    @{ sym='SPYUSDT';   yahoo='SPY';   group='etf'; cn='标普500 ETF';  rank=2 }
    @{ sym='IWMUSDT';   yahoo='IWM';   group='etf'; cn='罗素2000 ETF'; rank=3 }
    @{ sym='SMHUSDT';   yahoo='SMH';   group='etf'; cn='半导体 ETF';   rank=4 }
    @{ sym='SOXLUSDT';  yahoo='SOXL';  group='etf'; cn='三倍做多芯片'; rank=5 }
    @{ sym='TQQQUSDT';  yahoo='TQQQ';  group='etf'; cn='三倍做多纳指'; rank=6 }
    @{ sym='SQQQUSDT';  yahoo='SQQQ';  group='etf'; cn='三倍做空纳指'; rank=7 }
    @{ sym='SOXSUSDT';  yahoo='SOXS';  group='etf'; cn='三倍做空芯片'; rank=8 }
)

function Invoke-RestWithRetry {
    param([string]$Uri, [int]$MaxRetry = 3, [hashtable]$Headers = $null)
    for ($attempt = 1; $attempt -le $MaxRetry; $attempt++) {
        try {
            if ($Headers) {
                return Invoke-RestMethod -Uri $Uri -Headers $Headers -TimeoutSec 30
            } else {
                return Invoke-RestMethod -Uri $Uri -TimeoutSec 30
            }
        } catch {
            if ($attempt -eq $MaxRetry) { throw }
            Start-Sleep -Milliseconds (400 * $attempt)
        }
    }
}

function Fetch-BinanceFutures4H {
    param([string]$Symbol, [long]$StartMs, [string]$OutPath)
    $allRows = New-Object 'System.Collections.Generic.List[string]'
    $allRows.Add('open_time,close_time,open,high,low,close,volume')
    $curStart = $StartMs
    $count = 0
    $firstTs = 0L
    $lastTs = 0L

    while ($curStart -lt $NowMs) {
        $url = "https://fapi.binance.com/fapi/v1/klines?symbol=$Symbol&interval=4h&startTime=$curStart&limit=1500"
        $resp = Invoke-RestWithRetry -Uri $url
        if ($null -eq $resp -or $resp.Count -eq 0) { break }

        $added = 0
        foreach ($k in $resp) {
            $openTs = [long]$k[0]
            $closeTs = [long]$k[6]
            if ($closeTs -gt $NowMs) { continue }
            if ($firstTs -eq 0L) { $firstTs = $openTs }
            $lastTs = $openTs
            $line = "{0},{1},{2},{3},{4},{5},{6}" -f $openTs, $closeTs, $k[1], $k[2], $k[3], $k[4], $k[5]
            $allRows.Add($line)
            $count++
            $added++
            $curStart = $openTs + 1L
        }
        if ($resp.Count -lt 1500 -or $added -eq 0) { break }
        Start-Sleep -Milliseconds 90
    }

    [System.IO.File]::WriteAllLines($OutPath, $allRows, [System.Text.UTF8Encoding]::new($false))
    return @{
        count    = $count
        firstTs  = $firstTs
        lastTs   = $lastTs
        startBjt = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm') } else { '-' }
        endBjt   = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm') } else { '-' }
    }
}

function Fetch-YahooChart {
    param([string]$YahooSym, [string]$Range, [string]$Interval, [bool]$IncludePrePost)
    $pp = if ($IncludePrePost) { 'true' } else { 'false' }
    $hdr = @{ 'User-Agent' = $UA; 'Accept' = 'application/json' }
    $hosts = @('https://query1.finance.yahoo.com/v8/finance/chart', 'https://query2.finance.yahoo.com/v8/finance/chart')
    $lastErr = $null
    foreach ($h in $hosts) {
        try {
            $u = "{0}/{1}?range={2}&interval={3}&includePrePost={4}&events=div,splits" -f $h, [Uri]::EscapeDataString($YahooSym), $Range, $Interval, $pp
            $json = Invoke-RestWithRetry -Uri $u -MaxRetry 3 -Headers $hdr
            $res = $json.chart.result[0]
            if ($null -eq $res -or $null -eq $res.timestamp) { throw "Empty Yahoo result for $YahooSym" }
            return $res
        } catch {
            $lastErr = $_
        }
    }
    throw $lastErr
}

function Save-YahooAggregated4H {
    param([string]$YahooSym, [string]$OutPath)
    $res = Fetch-YahooChart -YahooSym $YahooSym -Range '720d' -Interval '1h' -IncludePrePost $true
    $tsArr = $res.timestamp
    $q = $res.indicators.quote[0]
    $buckets = New-Object 'System.Collections.Generic.SortedDictionary[long, object]'
    $fourH = 14400000L

    for ($i = 0; $i -lt $tsArr.Count; $i++) {
        $t = $tsArr[$i]
        $o = $q.open[$i]; $h = $q.high[$i]; $l = $q.low[$i]; $c = $q.close[$i]; $v = $q.volume[$i]
        if ($null -eq $t -or $null -eq $o -or $null -eq $h -or $null -eq $l -or $null -eq $c) { continue }
        $ms = [long]$t * 1000L
        $bOpen = [long]([Math]::Floor([double]$ms / [double]$fourH)) * $fourH
        $bClose = $bOpen + $fourH - 1L
        if ($bClose -gt $NowMs) { continue }
        $do = [double]$o; $dh = [double]$h; $dl = [double]$l; $dc = [double]$c
        $dv = if ($null -ne $v) { [double]$v } else { 0.0 }

        if (-not $buckets.ContainsKey($bOpen)) {
            $buckets[$bOpen] = [pscustomobject]@{ openMs=$bOpen; closeMs=$bClose; o=$do; h=$dh; l=$dl; c=$dc; v=$dv }
        } else {
            $cur = $buckets[$bOpen]
            if ($dh -gt $cur.h) { $cur.h = $dh }
            if ($dl -lt $cur.l) { $cur.l = $dl }
            $cur.c = $dc
            $cur.v += $dv
        }
    }

    $rows = New-Object 'System.Collections.Generic.List[string]'
    $rows.Add('open_time,close_time,open,high,low,close,volume')
    $firstTs = 0L; $lastTs = 0L; $cnt = 0
    foreach ($kv in $buckets.GetEnumerator()) {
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
        startBjt = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm') } else { '-' }
        endBjt   = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm') } else { '-' }
    }
}

function Save-YahooDaily1D {
    param([string]$YahooSym, [string]$OutPath)
    $res = Fetch-YahooChart -YahooSym $YahooSym -Range '6y' -Interval '1d' -IncludePrePost $false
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
        if ($dk -ge $todayUtcKey) { continue } # 只保留已收盘自然日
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
        startBjt = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd') } else { '-' }
        endBjt   = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd') } else { '-' }
    }
}

$cryptoMeta = New-Object 'System.Collections.Generic.List[object]'
Write-Output '=== [1/2] 抓取加密 10 币 5.9 年币安合约 4H K线 (2021-01 ~ 今) ==='
foreach ($item in $CryptoUniverse) {
    $sym = $item.sym
    $csv4h = "crypto_{0}_4h.csv" -f $sym
    $res = Fetch-BinanceFutures4H -Symbol $sym -StartMs $CryptoStartMs -OutPath (Join-Path $OutDir $csv4h)
    $cryptoMeta.Add([pscustomobject]@{
        symbol=$sym; cnName=$item.cn; rank=$item.rank; group='crypto'; csv4h=$csv4h;
        bars4h=$res.count; startBjt=$res.startBjt; endBjt=$res.endBjt
    })
    Write-Output ("  [CR] {0,-10} ({1,-6}) | 4H={2,5}根 | {3} ~ {4}" -f $sym, $item.cn, $res.count, $res.startBjt, $res.endBjt)
}

$usMeta = New-Object 'System.Collections.Generic.List[object]'
Write-Output '=== [2/2] 抓取美股 20 正股 + 8 ETF 长周期 (2年 4H + 6年 1D) ==='
foreach ($item in $UsUniverse) {
    $sym = $item.sym; $ys = $item.yahoo; $grp = $item.group
    $csv4h = "{0}_{1}_4h.csv" -f $grp, $sym
    $csv1d = "{0}_{1}_1d.csv" -f $grp, $sym
    $r4 = Save-YahooAggregated4H -YahooSym $ys -OutPath (Join-Path $OutDir $csv4h)
    $r1 = Save-YahooDaily1D -YahooSym $ys -OutPath (Join-Path $OutDir $csv1d)
    $usMeta.Add([pscustomobject]@{
        symbol=$sym; yahoo=$ys; cnName=$item.cn; rank=$item.rank; group=$grp;
        csv4h=$csv4h; bars4h=$r4.count; start4h=$r4.startBjt; end4h=$r4.endBjt;
        csv1d=$csv1d; bars1d=$r1.count; start1d=$r1.startBjt; end1d=$r1.endBjt
    })
    Write-Output ("  [{0,-3}] {1,-10} ({2,-7}) | 4H={3,4}根 ({4}~{5}) | 1D={6,4}根 ({7}~{8})" -f $grp.ToUpper(), $sym, $item.cn, $r4.count, $r4.startBjt, $r4.endBjt, $r1.count, $r1.startBjt, $r1.endBjt)
    Start-Sleep -Milliseconds 120
}

$payload = [pscustomobject]@{
    fetchedAtMs  = $NowMs
    fetchedAtBjt = [DateTimeOffset]::FromUnixTimeMilliseconds($NowMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm:ss')
    cryptoItems  = $cryptoMeta
    usItems      = $usMeta
}
$metaOut = Join-Path $OutDir 'longterm_meta.json'
[System.IO.File]::WriteAllText($metaOut, ($payload | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
Write-Output ("FETCH_LONGTERM_DONE -> {0}" -f $metaOut)
