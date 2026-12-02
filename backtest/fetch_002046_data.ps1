$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $BaseDir 'data'
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}

$UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
$Inv = [System.Globalization.CultureInfo]::InvariantCulture
$ShTz = [System.TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time')
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function DateToOpenCloseMs([string]$dateStr) {
    $dtOpen = [DateTimeOffset]::ParseExact($dateStr + ' 09:30:00 +08:00', 'yyyy-MM-dd HH:mm:ss zzz', $Inv)
    $dtClose = [DateTimeOffset]::ParseExact($dateStr + ' 15:00:00 +08:00', 'yyyy-MM-dd HH:mm:ss zzz', $Inv)
    return @{ OpenMs = $dtOpen.ToUnixTimeMilliseconds(); CloseMs = $dtClose.ToUnixTimeMilliseconds() }
}

function Fetch-EastMoney1D([string]$secid) {
    $url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=$secid&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57&klt=101&fqt=1&end=20500101&lmt=800"
    $headers = @{ 'User-Agent' = $UA; 'Accept' = 'application/json'; 'Referer' = 'https://quote.eastmoney.com/' }
    $resp = Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 20
    if ($null -eq $resp.data -or $null -eq $resp.data.klines) { throw "Empty EastMoney 1D klines" }
    $rows = New-Object System.Collections.Generic.List[object]
    foreach ($line in $resp.data.klines) {
        $p = ([string]$line).Split(',')
        if ($p.Length -lt 6) { continue }
        $o = 0.0; $c = 0.0; $h = 0.0; $l = 0.0; $v = 0.0
        $ok = [double]::TryParse($p[1], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$o) -and
              [double]::TryParse($p[2], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$c) -and
              [double]::TryParse($p[3], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$h) -and
              [double]::TryParse($p[4], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$l) -and
              [double]::TryParse($p[5], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$v)
        if (-not $ok -or $o -le 0 -or $c -le 0) { continue }
        $ts = DateToOpenCloseMs $p[0]
        $rows.Add([pscustomobject]@{ DateStr = $p[0]; OpenMs = $ts.OpenMs; CloseMs = $ts.CloseMs; O = $o; H = $h; L = $l; C = $c; V = $v })
    }
    return $rows
}

function Fetch-EastMoney60m([string]$secid) {
    $url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=$secid&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57&klt=60&fqt=1&end=20500101&lmt=2000"
    $headers = @{ 'User-Agent' = $UA; 'Accept' = 'application/json'; 'Referer' = 'https://quote.eastmoney.com/' }
    $resp = Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 20
    if ($null -eq $resp.data -or $null -eq $resp.data.klines) { throw "Empty EastMoney 60m klines" }
    $bars60 = New-Object System.Collections.Generic.List[object]
    foreach ($line in $resp.data.klines) {
        $p = ([string]$line).Split(',')
        if ($p.Length -lt 6) { continue }
        $o = 0.0; $c = 0.0; $h = 0.0; $l = 0.0; $v = 0.0
        $ok = [double]::TryParse($p[1], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$o) -and
              [double]::TryParse($p[2], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$c) -and
              [double]::TryParse($p[3], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$h) -and
              [double]::TryParse($p[4], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$l) -and
              [double]::TryParse($p[5], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$v)
        if (-not $ok -or $o -le 0 -or $c -le 0) { continue }
        $dtStr = $p[0] # e.g. "2026-07-15 10:30"
        $dtClose = [DateTimeOffset]::ParseExact($dtStr + ':00 +08:00', 'yyyy-MM-dd HH:mm:ss zzz', $Inv)
        $datePart = $dtStr.Substring(0, 10)
        $hhmm = $dtStr.Substring(11, 5)
        $bars60.Add([pscustomobject]@{ DateStr = $datePart; HHMM = $hhmm; CloseMs = $dtClose.ToUnixTimeMilliseconds(); O = $o; H = $h; L = $l; C = $c; V = $v })
    }
    return $bars60
}

function Fetch-Yahoo([string]$ticker, [string]$range, [string]$interval) {
    $bases = @('https://query1.finance.yahoo.com/v8/finance/chart', 'https://query2.finance.yahoo.com/v8/finance/chart')
    foreach ($base in $bases) {
        try {
            $url = "$base/$([uri]::EscapeDataString($ticker))?range=$range&interval=$interval&includePrePost=false"
            $resp = Invoke-RestMethod -Uri $url -Headers @{ 'User-Agent' = $UA } -TimeoutSec 20
            $res = $resp.chart.result[0]
            $q = $res.indicators.quote[0]
            $rows = New-Object System.Collections.Generic.List[object]
            for ($i = 0; $i -lt $res.timestamp.Count; $i++) {
                $t = $res.timestamp[$i]
                $o = $q.open[$i]; $h = $q.high[$i]; $l = $q.low[$i]; $c = $q.close[$i]; $v = $q.volume[$i]
                if ($null -eq $t -or $null -eq $o -or $null -eq $h -or $null -eq $l -or $null -eq $c) { continue }
                $dto = [DateTimeOffset]::FromUnixTimeSeconds([long]$t)
                $shDt = [System.TimeZoneInfo]::ConvertTime($dto, $ShTz)
                $dateStr = $shDt.ToString('yyyy-MM-dd', $Inv)
                $hhmm = $shDt.ToString('HH:mm', $Inv)
                $rows.Add([pscustomobject]@{ DateStr = $dateStr; HHMM = $hhmm; OpenMs = $dto.ToUnixTimeMilliseconds(); CloseMs = ($dto.ToUnixTimeMilliseconds() + 3600000); O = [double]$o; H = [double]$h; L = [double]$l; C = [double]$c; V = [double]($(if ($null -ne $v) { $v } else { 0 })) })
            }
            return $rows
        } catch { }
    }
    throw "Yahoo failed for $ticker $interval"
}

function Aggregate-AShare2H($bars60) {
    $buckets = @{}
    foreach ($b in $bars60) {
        # EastMoney 60m close times: 10:30, 11:30 (AM); 14:00, 15:00 (PM)
        # Yahoo 60m open times: 09:30, 10:30 (AM); 13:00, 14:00 (PM)
        $isAm = ($b.HHMM -le '11:35')
        $sess = if ($isAm) { 'AM' } else { 'PM' }
        $key = "$($b.DateStr)_$sess"
        if (-not $buckets.ContainsKey($key)) {
            $openStr = if ($isAm) { "$($b.DateStr) 09:30:00 +08:00" } else { "$($b.DateStr) 13:00:00 +08:00" }
            $closeStr = if ($isAm) { "$($b.DateStr) 11:30:00 +08:00" } else { "$($b.DateStr) 15:00:00 +08:00" }
            $openMs = [DateTimeOffset]::ParseExact($openStr, 'yyyy-MM-dd HH:mm:ss zzz', $Inv).ToUnixTimeMilliseconds()
            $closeMs = [DateTimeOffset]::ParseExact($closeStr, 'yyyy-MM-dd HH:mm:ss zzz', $Inv).ToUnixTimeMilliseconds()
            $buckets[$key] = [pscustomobject]@{
                Key = $key; OpenMs = $openMs; CloseMs = $closeMs;
                O = $b.O; H = $b.H; L = $b.L; C = $b.C; V = $b.V
            }
        } else {
            $cur = $buckets[$key]
            $cur.H = [Math]::Max($cur.H, $b.H)
            $cur.L = [Math]::Min($cur.L, $b.L)
            $cur.C = $b.C
            $cur.V += $b.V
        }
    }
    return $buckets.Values | Sort-Object -Property OpenMs
}

function Write-BarCsv([string]$path, $rows) {
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.AppendLine('timestamp_ms,close_ms,open,high,low,close,volume')
    foreach ($r in $rows) {
        [void]$sb.AppendLine([string]::Format($Inv, '{0},{1},{2},{3},{4},{5},{6}', $r.OpenMs, $r.CloseMs, $r.O, $r.H, $r.L, $r.C, $r.V))
    }
    [System.IO.File]::WriteAllText($path, $sb.ToString(), $Utf8NoBom)
}

$secid = '0.002046'
$bars1d = $null
$src1d = 'EastMoney(fqt=1)'
try {
    $bars1d = Fetch-EastMoney1D $secid | Sort-Object -Property OpenMs
} catch {
    $src1d = 'Yahoo(002046.SZ)'
    $y1d = Fetch-Yahoo '002046.SZ' '3y' '1d'
    $bars1d = foreach ($r in $y1d) {
        $ts = DateToOpenCloseMs $r.DateStr
        [pscustomobject]@{ DateStr = $r.DateStr; OpenMs = $ts.OpenMs; CloseMs = $ts.CloseMs; O = $r.O; H = $r.H; L = $r.L; C = $r.C; V = $r.V }
    }
    $bars1d = $bars1d | Sort-Object -Property OpenMs
}

$bars2h = $null
$src2h = 'Yahoo(60m->2H)'
try {
    $raw60Y = Fetch-Yahoo '002046.SZ' '730d' '60m'
    if ($raw60Y.Count -lt 200) { throw "Too few Yahoo 60m bars: $($raw60Y.Count)" }
    $bars2h = Aggregate-AShare2H $raw60Y
} catch {
    try {
        $src2h = 'Sina(60m->2H)'
        $sinaUrl = 'https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_data=/CN_MarketDataService.getKLineData?symbol=sz002046&scale=60&ma=no&datalen=1023'
        $rawTxt = (Invoke-WebRequest -Uri $sinaUrl -Headers @{ 'User-Agent' = $UA; 'Referer' = 'https://finance.sina.com.cn/' } -TimeoutSec 20).Content
        $jsonStart = $rawTxt.IndexOf('[')
        $jsonEnd = $rawTxt.LastIndexOf(']')
        if ($jsonStart -lt 0 -or $jsonEnd -le $jsonStart) { throw "Invalid Sina response" }
        $arr = $rawTxt.Substring($jsonStart, $jsonEnd - $jsonStart + 1) | ConvertFrom-Json
        $bars60S = New-Object System.Collections.Generic.List[object]
        foreach ($item in $arr) {
            $dtStr = [string]$item.day # "2026-07-15 10:30:00"
            $datePart = $dtStr.Substring(0, 10)
            $hhmm = $dtStr.Substring(11, 5)
            $bars60S.Add([pscustomobject]@{
                DateStr = $datePart; HHMM = $hhmm;
                O = [double]$item.open; H = [double]$item.high; L = [double]$item.low; C = [double]$item.close; V = [double]$item.volume
            })
        }
        $bars2h = Aggregate-AShare2H $bars60S
    } catch {
        $src2h = 'EastMoney(60m->2H)'
        $raw60 = Fetch-EastMoney60m $secid
        $bars2h = Aggregate-AShare2H $raw60
    }
}

Write-BarCsv (Join-Path $DataDir 'cn_002046_1d.csv') $bars1d
Write-BarCsv (Join-Path $DataDir 'cn_002046_2h.csv') $bars2h

$d1First = [DateTimeOffset]::FromUnixTimeMilliseconds($bars1d[0].OpenMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd', $Inv)
$d1Last = [DateTimeOffset]::FromUnixTimeMilliseconds($bars1d[-1].OpenMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd', $Inv)
$d2First = [DateTimeOffset]::FromUnixTimeMilliseconds($bars2h[0].OpenMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm', $Inv)
$d2Last = [DateTimeOffset]::FromUnixTimeMilliseconds($bars2h[-1].OpenMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm', $Inv)

Write-Output "002046 1D [$src1d]: $($bars1d.Count) bars ($d1First .. $d1Last)"
Write-Output "002046 2H [$src2h]: $($bars2h.Count) bars ($d2First .. $d2Last)"
