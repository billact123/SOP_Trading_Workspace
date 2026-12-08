$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$OutDir = Join-Path $PSScriptRoot "data\tbill_etf"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$Headers = @{
    "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

$Targets = @(
    @{ Sym = "BOXX"; File = "BOXX_1d.csv"; Start = "2022-12-01" },
    @{ Sym = "SGOV"; File = "SGOV_1d.csv"; Start = "2020-05-01" },
    @{ Sym = "SHV";  File = "SHV_1d.csv";  Start = "2016-01-01" },
    @{ Sym = "BIL";  File = "BIL_1d.csv";  Start = "2016-01-01" },
    @{ Sym = "^IRX"; File = "IRX_1d.csv";  Start = "2016-01-01" }
)

$Period2 = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

foreach ($t in $Targets) {
    $sym = $t.Sym
    $encSym = [System.Uri]::EscapeDataString($sym)
    $p1 = ([DateTimeOffset]::ParseExact($t.Start, "yyyy-MM-dd", $null, [System.Globalization.DateTimeStyles]::AssumeUniversal)).ToUnixTimeSeconds()
    $url = "https://query1.finance.yahoo.com/v8/finance/chart/${encSym}?period1=${p1}&period2=${Period2}&interval=1d&events=div"
    $resp = Invoke-RestMethod -Uri $url -Headers $Headers -TimeoutSec 25
    $res = $resp.chart.result[0]
    if (-not $res) { throw "未返回数据: $sym" }

    $ts = $res.timestamp
    $q = $res.indicators.quote[0]
    $adj = $null
    if ($res.indicators.adjclose -and $res.indicators.adjclose.Count -gt 0) {
        $adj = $res.indicators.adjclose[0].adjclose
    }

    $divByDate = @{}
    if ($res.events -and $res.events.dividends) {
        foreach ($prop in $res.events.dividends.PSObject.Properties) {
            $dv = $prop.Value
            $dtStr = ([DateTimeOffset]::FromUnixTimeSeconds([long]$dv.date)).UtcDateTime.ToString("yyyy-MM-dd")
            $amt = [double]$dv.amount
            if ($divByDate.ContainsKey($dtStr)) {
                $divByDate[$dtStr] = [double]$divByDate[$dtStr] + $amt
            } else {
                $divByDate[$dtStr] = $amt
            }
        }
    }

    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add("Date,Open,High,Low,Close,AdjClose,Dividend,Volume")
    $divCount = 0
    $divTotal = 0.0
    $firstDt = ""
    $lastDt = ""

    for ($i = 0; $i -lt $ts.Count; $i++) {
        $o = $q.open[$i]; $h = $q.high[$i]; $l = $q.low[$i]; $c = $q.close[$i]
        if ($null -eq $o -or $null -eq $h -or $null -eq $l -or $null -eq $c) { continue }
        $dtStr = ([DateTimeOffset]::FromUnixTimeSeconds([long]$ts[$i])).UtcDateTime.ToString("yyyy-MM-dd")
        $ac = if ($adj -and $null -ne $adj[$i]) { [double]$adj[$i] } else { [double]$c }
        $v = if ($null -ne $q.volume[$i]) { [double]$q.volume[$i] } else { 0.0 }
        $dv = if ($divByDate.ContainsKey($dtStr)) { [double]$divByDate[$dtStr] } else { 0.0 }
        if ($dv -gt 0.0) { $divCount++; $divTotal += $dv }
        if ($firstDt -eq "") { $firstDt = $dtStr }
        $lastDt = $dtStr
        $lines.Add(("{0},{1:F6},{2:F6},{3:F6},{4:F6},{5:F6},{6:F6},{7:F0}" -f $dtStr, [double]$o, [double]$h, [double]$l, [double]$c, $ac, $dv, $v))
    }

    $outPath = Join-Path $OutDir $t.File
    [System.IO.File]::WriteAllLines($outPath, $lines, [System.Text.UTF8Encoding]::new($false))
    Write-Host ("{0,-5} | 区间={1}..{2} | 行数={3,4} | 分红次数={4,3} | 累计分红={5:F4}" -f $sym, $firstDt, $lastDt, ($lines.Count - 1), $divCount, $divTotal)
}
