$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $BaseDir 'data'
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}

$Symbols = @(
    @{ Code = '588000'; Name = '科创50ETF'; Market = 'SH'; Plate = 'STAR_ETF' },
    @{ Code = '159915'; Name = '创业板ETF'; Market = 'SZ'; Plate = 'CHINEXT_ETF' },
    @{ Code = '688981'; Name = '中芯国际';  Market = 'SH'; Plate = 'STAR' },
    @{ Code = '688041'; Name = '海光信息';  Market = 'SH'; Plate = 'STAR' },
    @{ Code = '688256'; Name = '寒武纪';    Market = 'SH'; Plate = 'STAR' },
    @{ Code = '688012'; Name = '中微公司';  Market = 'SH'; Plate = 'STAR' },
    @{ Code = '688111'; Name = '金山办公';  Market = 'SH'; Plate = 'STAR' },
    @{ Code = '300750'; Name = '宁德时代';  Market = 'SZ'; Plate = 'CHINEXT' },
    @{ Code = '300308'; Name = '中际旭创';  Market = 'SZ'; Plate = 'CHINEXT' },
    @{ Code = '300059'; Name = '东方财富';  Market = 'SZ'; Plate = 'CHINEXT' },
    @{ Code = '300274'; Name = '阳光电源';  Market = 'SZ'; Plate = 'CHINEXT' },
    @{ Code = '300502'; Name = '新易盛';    Market = 'SZ'; Plate = 'CHINEXT' }
)

$UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
$Inv = [System.Globalization.CultureInfo]::InvariantCulture
$ShTz = [System.TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time')

function DateToOpenCloseMs([string]$dateStr) {
    $dtOpen = [DateTimeOffset]::ParseExact($dateStr + ' 09:30:00 +08:00', 'yyyy-MM-dd HH:mm:ss zzz', $Inv)
    $dtClose = [DateTimeOffset]::ParseExact($dateStr + ' 15:00:00 +08:00', 'yyyy-MM-dd HH:mm:ss zzz', $Inv)
    return @{
        OpenMs = $dtOpen.ToUnixTimeMilliseconds()
        CloseMs = $dtClose.ToUnixTimeMilliseconds()
    }
}

function Fetch-EastMoney([hashtable]$sym) {
    $prefix = if ($sym.Market -eq 'SH') { '1' } else { '0' }
    $secid = "$prefix.$($sym.Code)"
    $url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=$secid&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57&klt=101&fqt=1&end=20500101&lmt=800"
    $headers = @{ 'User-Agent' = $UA; 'Accept' = 'application/json'; 'Referer' = 'https://quote.eastmoney.com/' }
    $resp = Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 20
    if ($null -eq $resp.data -or $null -eq $resp.data.klines -or $resp.data.klines.Count -eq 0) {
        throw "Empty EastMoney klines for $($sym.Code)"
    }
    $rows = New-Object System.Collections.Generic.List[object]
    foreach ($line in $resp.data.klines) {
        $parts = ([string]$line).Split(',')
        if ($parts.Length -lt 6) { continue }
        $dateStr = $parts[0]
        $o = 0.0; $c = 0.0; $h = 0.0; $l = 0.0; $v = 0.0
        $ok = [double]::TryParse($parts[1], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$o) -and
              [double]::TryParse($parts[2], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$c) -and
              [double]::TryParse($parts[3], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$h) -and
              [double]::TryParse($parts[4], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$l) -and
              [double]::TryParse($parts[5], [System.Globalization.NumberStyles]::Float, $Inv, [ref]$v)
        if (-not $ok) { continue }
        if ($o -le 0 -or $h -le 0 -or $l -le 0 -or $c -le 0) { continue }
        $ts = DateToOpenCloseMs $dateStr
        $rows.Add([pscustomobject]@{
            DateStr = $dateStr
            OpenMs  = $ts.OpenMs
            CloseMs = $ts.CloseMs
            O = $o; H = $h; L = $l; C = $c; V = $v
        })
    }
    return @{ Rows = $rows; Source = 'EastMoney(fqt=1)' }
}

function Fetch-Yahoo([hashtable]$sym) {
    $suffix = if ($sym.Market -eq 'SH') { 'SS' } else { 'SZ' }
    $ticker = "$($sym.Code).$suffix"
    $bases = @(
        'https://query1.finance.yahoo.com/v8/finance/chart',
        'https://query2.finance.yahoo.com/v8/finance/chart'
    )
    $lastErr = $null
    foreach ($base in $bases) {
        try {
            $url = "$base/$([uri]::EscapeDataString($ticker))?range=3y&interval=1d&includePrePost=false&events=div,splits"
            $headers = @{ 'User-Agent' = $UA; 'Accept' = 'application/json' }
            $resp = Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 20
            $res = $resp.chart.result[0]
            if ($null -eq $res -or $null -eq $res.timestamp) {
                throw "Empty Yahoo result for $ticker"
            }
            $q = $res.indicators.quote[0]
            $rows = New-Object System.Collections.Generic.List[object]
            for ($i = 0; $i -lt $res.timestamp.Count; $i++) {
                $t = $res.timestamp[$i]
                $o = $q.open[$i]; $h = $q.high[$i]; $l = $q.low[$i]; $c = $q.close[$i]; $v = $q.volume[$i]
                if ($null -eq $t -or $null -eq $o -or $null -eq $h -or $null -eq $l -or $null -eq $c) { continue }
                $do = [double]$o; $dh = [double]$h; $dl = [double]$l; $dc = [double]$c
                $dv = if ($null -ne $v) { [double]$v } else { 0.0 }
                if ([double]::IsNaN($do) -or [double]::IsNaN($dh) -or [double]::IsNaN($dl) -or [double]::IsNaN($dc)) { continue }
                if ($do -le 0 -or $dh -le 0 -or $dl -le 0 -or $dc -le 0) { continue }
                $dto = [DateTimeOffset]::FromUnixTimeSeconds([long]$t)
                $shDt = [System.TimeZoneInfo]::ConvertTime($dto, $ShTz)
                $dateStr = $shDt.ToString('yyyy-MM-dd', $Inv)
                $ts = DateToOpenCloseMs $dateStr
                $rows.Add([pscustomobject]@{
                    DateStr = $dateStr
                    OpenMs  = $ts.OpenMs
                    CloseMs = $ts.CloseMs
                    O = $do; H = $dh; L = $dl; C = $dc; V = $dv
                })
            }
            return @{ Rows = $rows; Source = "Yahoo($ticker)" }
        } catch {
            $lastErr = $_
        }
    }
    throw $lastErr
}

function Validate-AndNormalize($rows, [string]$code) {
    $map = @{}
    foreach ($r in $rows) {
        $map[$r.OpenMs] = $r
    }
    $sorted = $map.Values | Sort-Object -Property OpenMs
    if ($sorted.Count -lt 450) {
        throw "$code : insufficient bars ($($sorted.Count) < 450)"
    }
    for ($i = 1; $i -lt $sorted.Count; $i++) {
        if ($sorted[$i].OpenMs -le $sorted[$i - 1].OpenMs) {
            throw "$code : non-ascending timestamp at $i"
        }
    }
    return $sorted
}

$summary = New-Object System.Collections.Generic.List[string]
$failures = New-Object System.Collections.Generic.List[string]
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

foreach ($sym in $Symbols) {
    $fetched = $null
    try {
        $res = Fetch-EastMoney $sym
        $norm = Validate-AndNormalize $res.Rows $sym.Code
        $fetched = @{ Rows = $norm; Source = $res.Source }
    } catch {
        $emMsg = $_.Exception.Message
        try {
            $resY = Fetch-Yahoo $sym
            $normY = Validate-AndNormalize $resY.Rows $sym.Code
            $fetched = @{ Rows = $normY; Source = $resY.Source }
        } catch {
            $yMsg = $_.Exception.Message
            $failures.Add("$($sym.Code) ($($sym.Name)): EM=[$emMsg] | Yahoo=[$yMsg]")
        }
    }

    if ($null -ne $fetched) {
        $outPath = Join-Path $DataDir "cn_$($sym.Code)_1d.csv"
        $sb = New-Object System.Text.StringBuilder
        [void]$sb.AppendLine('timestamp_ms,close_ms,open,high,low,close,volume')
        foreach ($r in $fetched.Rows) {
            $line = [string]::Format($Inv, "{0},{1},{2},{3},{4},{5},{6}", $r.OpenMs, $r.CloseMs, $r.O, $r.H, $r.L, $r.C, $r.V)
            [void]$sb.AppendLine($line)
        }
        [System.IO.File]::WriteAllText($outPath, $sb.ToString(), $utf8NoBom)
        $first = $fetched.Rows[0].DateStr
        $last = $fetched.Rows[$fetched.Rows.Count - 1].DateStr
        $summary.Add("$($sym.Code) ($($sym.Name), $($sym.Plate)) [$($fetched.Source)]: $($fetched.Rows.Count) bars ($first .. $last)")
    }
}

Write-Output "Downloaded $($summary.Count)/$($Symbols.Count) A-share datasets:"
foreach ($s in $summary) { Write-Output "  $s" }
if ($failures.Count -gt 0) {
    Write-Error ("Failures ($($failures.Count)):`n  " + ($failures -join "`n  "))
    exit 1
}
