# 抓取 SOP_US_v4 全部 28 只美股正股近 10 年官方 SEC EDGAR 历史财报日历
# 输出：backtest/data/us_earnings_10y/earnings_28.json
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\fetch_us_earnings_10y.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$MetaPath    = Join-Path $BacktestDir "data\us_v2_expand\meta_37.json"
$OutDir      = Join-Path $BacktestDir "data\us_earnings_10y"
$OutJson     = Join-Path $OutDir "earnings_28.json"

if (-not (Test-Path -LiteralPath $MetaPath)) { throw "未找到元数据: $MetaPath" }
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$UA = "SOPTradingResearch/1.0 (research@sop-workspace.local)"
$EtTz = [System.TimeZoneInfo]::FindSystemTimeZoneById("Eastern Standard Time")
$StartDate = "2016-11-01"
$EndDate   = "2026-12-06"

function Invoke-CurlJson {
    param([string]$Url, [int]$MaxRetry = 3)
    for ($attempt = 1; $attempt -le $MaxRetry; $attempt++) {
        try {
            $raw = & curl.exe -sS --fail --max-time 25 -H "User-Agent: $UA" -H "Accept: application/json" $Url 2>&1
            if ($LASTEXITCODE -ne 0) { throw "curl exit $LASTEXITCODE : $raw" }
            $txt = ($raw -join "`n")
            if ([string]::IsNullOrWhiteSpace($txt)) { throw "Empty response from $Url" }
            return ($txt | ConvertFrom-Json)
        } catch {
            if ($attempt -eq $MaxRetry) { throw "请求失败 ($Url): $($_.Exception.Message)" }
            Start-Sleep -Milliseconds (400 * $attempt)
        } finally {
            Start-Sleep -Milliseconds 150
        }
    }
}

function Convert-AcceptanceToTiming {
    param([string]$AccIso, [string]$FallbackTiming = "BMO")
    if ([string]::IsNullOrWhiteSpace($AccIso)) { return $FallbackTiming }
    try {
        $dto = [DateTimeOffset]::Parse($AccIso, [System.Globalization.CultureInfo]::InvariantCulture)
        $et  = [System.TimeZoneInfo]::ConvertTimeFromUtc($dto.UtcDateTime, $EtTz)
        if ($et.Hour -ge 16) { return "AMC" } else { return "BMO" }
    } catch {
        return $FallbackTiming
    }
}

function Get-AllSubmissionsForCik {
    param([string]$Cik)
    $sub = Invoke-CurlJson -Url "https://data.sec.gov/submissions/CIK$Cik.json"
    $blocks = New-Object System.Collections.ArrayList
    if ($null -ne $sub.filings -and $null -ne $sub.filings.recent) {
        [void]$blocks.Add($sub.filings.recent)
    }
    if ($null -ne $sub.filings -and $null -ne $sub.filings.files) {
        foreach ($f in $sub.filings.files) {
            if ($f.filingTo -ge $StartDate) {
                $arch = Invoke-CurlJson -Url ("https://data.sec.gov/submissions/" + $f.name)
                [void]$blocks.Add($arch)
            }
        }
    }
    return $blocks
}

function Get-DomesticEarnings {
    param([string[]]$Ciks)
    $rawEvents = New-Object System.Collections.ArrayList
    foreach ($cik in $Ciks) {
        $blocks = Get-AllSubmissionsForCik -Cik $cik
        foreach ($b in $blocks) {
            $n = $b.form.Count
            for ($i = 0; $i -lt $n; $i++) {
                if ($b.form[$i] -ne "8-K") { continue }
                $fd = [string]$b.filingDate[$i]
                if ($fd -lt $StartDate -or $fd -gt $EndDate) { continue }
                $itObj = $b.items[$i]
                $itStr = if ($null -eq $itObj) { "" } elseif ($itObj -is [Array]) { $itObj -join "," } else { [string]$itObj }
                if ($itStr -notmatch '(^|,)2\.02(,|$)') { continue }
                $acc = [string]$b.acceptanceDateTime[$i]
                $timing = Convert-AcceptanceToTiming -AccIso $acc -FallbackTiming "AMC"
                [void]$rawEvents.Add([PSCustomObject]@{
                    filingDate         = $fd
                    acceptanceDateTime = $acc
                    timing             = $timing
                    form               = "8-K(2.02)"
                    cik                = $cik
                })
            }
        }
    }
    return $rawEvents
}

function Get-AdrEarnings {
    param([string]$Yahoo, [string]$Cik, [string]$QueryEncoded, [string]$DefaultTiming)
    # 1) Fetch 6-K acceptanceDateTime lookup map from submissions
    $accByDate = @{}
    $blocks = Get-AllSubmissionsForCik -Cik $Cik
    foreach ($b in $blocks) {
        $n = $b.form.Count
        for ($i = 0; $i -lt $n; $i++) {
            if ($b.form[$i] -ne "6-K") { continue }
            $fd = [string]$b.filingDate[$i]
            if ($fd -lt $StartDate -or $fd -gt $EndDate) { continue }
            $acc = [string]$b.acceptanceDateTime[$i]
            if (-not $accByDate.ContainsKey($fd) -or ($acc -and $acc -lt $accByDate[$fd])) {
                $accByDate[$fd] = $acc
            }
        }
    }

    # 2) Query SEC EFTS full-text search with pagination
    $hitDates = New-Object 'System.Collections.Generic.HashSet[string]'
    $from = 0
    $size = 100
    while ($true) {
        $url = "https://efts.sec.gov/LATEST/search-index?q=$QueryEncoded&forms=6-K&ciks=$Cik&dateRange=custom&startdt=$StartDate&enddt=$EndDate&from=$from&size=$size"
        $res = Invoke-CurlJson -Url $url
        $hits = $res.hits.hits
        if ($null -eq $hits -or $hits.Count -eq 0) { break }
        foreach ($h in $hits) {
            $fd = [string]$h._source.file_date
            if ($fd -ge $StartDate -and $fd -le $EndDate) {
                [void]$hitDates.Add($fd)
            }
        }
        $total = [int]$res.hits.total.value
        $from += $size
        if ($from -ge $total -or $hits.Count -lt $size) { break }
    }

    $rawEvents = New-Object System.Collections.ArrayList
    foreach ($fd in ($hitDates | Sort-Object)) {
        $acc = if ($accByDate.ContainsKey($fd)) { $accByDate[$fd] } else { "" }
        $timing = Convert-AcceptanceToTiming -AccIso $acc -FallbackTiming $DefaultTiming
        [void]$rawEvents.Add([PSCustomObject]@{
            filingDate         = $fd
            acceptanceDateTime = $acc
            timing             = $timing
            form               = "6-K(EFTS)"
            cik                = $Cik
        })
    }
    return $rawEvents
}

function Dedupe-Events {
    param($Events, [int]$MinGapDays = 35)
    $sorted = @($Events | Sort-Object filingDate, acceptanceDateTime)
    $kept = New-Object System.Collections.ArrayList
    $lastDt = $null
    foreach ($ev in $sorted) {
        $dt = [DateTime]::ParseExact($ev.filingDate, "yyyy-MM-dd", [System.Globalization.CultureInfo]::InvariantCulture)
        if ($null -eq $lastDt -or ($dt - $lastDt).TotalDays -gt $MinGapDays) {
            [void]$kept.Add($ev)
            $lastDt = $dt
        }
    }
    return ,$kept
}

Write-Host "[1/3] 加载 meta_37.json 与 SEC 官方公司 CIK 映射表..."
$meta = Get-Content -LiteralPath $MetaPath -Raw -Encoding UTF8 | ConvertFrom-Json
$equities = @($meta.items | Where-Object { $_.cat -eq "tech_us" -or $_.cat -eq "nontech_us" })
Write-Host ("共识别正股 {0} 只" -f $equities.Count)

$tkMapRaw = Invoke-CurlJson -Url "https://www.sec.gov/files/company_tickers.json"
$cikMap = @{}
$tkMapRaw.PSObject.Properties | ForEach-Object {
    $v = $_.Value
    $t = ([string]$v.ticker).ToUpper()
    if (-not $cikMap.ContainsKey($t)) {
        $cikMap[$t] = ("{0:D10}" -f [long]$v.cik_str)
    }
}

$extraCiks = @{
    "XOM"  = @("0000034088")
    "AVGO" = @("0001649338")
    "MRVL" = @("0001058057")
}

$adrQueries = @{
    "TSM"  = @{ q = "%22Consolidated+Financial+Results%22+OR+%22Reports+First+Quarter%22+OR+%22Reports+Second+Quarter%22+OR+%22Reports+Third+Quarter%22+OR+%22Reports+Fourth+Quarter%22"; defTiming = "BMO" }
    "BABA" = @{ q = "%22Announces+March+Quarter%22+OR+%22Announces+June+Quarter%22+OR+%22Announces+September+Quarter%22+OR+%22Announces+December+Quarter%22+OR+%22Unaudited+Financial+Results%22+OR+%22Quarterly+Results%22"; defTiming = "BMO" }
    "ARM"  = @{ q = "%22Financial+Results+for+the%22+OR+%22Fourth+Quarter+and+Full+Year%22+OR+%22Quarterly+Report%22+OR+%22Fiscal+Year%22"; defTiming = "AMC" }
}

Write-Host "[2/3] 开始拉取 28 只正股 10 年 SEC EDGAR 财报日历..."
$outItems = New-Object System.Collections.ArrayList
$idx = 0
foreach ($eq in $equities) {
    $idx++
    $sym   = [string]$eq.symbol
    $yahoo = [string]$eq.yahoo
    $cn    = [string]$eq.cnName
    $start = [string]$eq.start
    $end   = [string]$eq.end

    $lookupKey = $yahoo.ToUpper()
    $primaryCik = if ($cikMap.ContainsKey($lookupKey)) { $cikMap[$lookupKey] }
                  elseif ($cikMap.ContainsKey($lookupKey.Replace("-", "."))) { $cikMap[$lookupKey.Replace("-", ".")] }
                  else { throw "未找到 $yahoo 的 SEC CIK" }

    $ciks = @($primaryCik)
    if ($extraCiks.ContainsKey($lookupKey)) {
        foreach ($ec in $extraCiks[$lookupKey]) {
            if ($ciks -notcontains $ec) { $ciks += $ec }
        }
    }

    if ($adrQueries.ContainsKey($lookupKey)) {
        $src = "SEC_EDGAR_6K_EFTS"
        $rawEv = Get-AdrEarnings -Yahoo $lookupKey -Cik $primaryCik -QueryEncoded $adrQueries[$lookupKey].q -DefaultTiming $adrQueries[$lookupKey].defTiming
    } else {
        $src = "SEC_EDGAR_8K_202"
        $rawEv = Get-DomesticEarnings -Ciks $ciks
    }

    $kept = Dedupe-Events -Events $rawEv -MinGapDays 35
    $bmoCnt = @($kept | Where-Object { $_.timing -eq "BMO" }).Count
    $amcCnt = @($kept | Where-Object { $_.timing -eq "AMC" }).Count
    $firstD = if ($kept.Count -gt 0) { $kept[0].filingDate } else { "-" }
    $lastD  = if ($kept.Count -gt 0) { $kept[$kept.Count - 1].filingDate } else { "-" }

    $dtStart = [DateTime]::ParseExact($start, "yyyy-MM-dd", [System.Globalization.CultureInfo]::InvariantCulture)
    $dtEnd   = [DateTime]::ParseExact($end,   "yyyy-MM-dd", [System.Globalization.CultureInfo]::InvariantCulture)
    $spanYrs = [Math]::Max(0.5, ($dtEnd - $dtStart).TotalDays / 365.25)
    $avgPerYr = [Math]::Round($kept.Count / $spanYrs, 2)

    Write-Host ("[{0,2}/28] {1,-6} ({2,-6}) | 条数={3,2} | {4}..{5} | 年均={6,4:F2} | BMO={7,2} AMC={8,2} | {9}" -f `
        $idx, $yahoo, $cn, $kept.Count, $firstD, $lastD, $avgPerYr, $bmoCnt, $amcCnt, $src)

    [void]$outItems.Add([PSCustomObject]@{
        symbol     = $sym
        yahoo      = $yahoo
        cnName     = $cn
        cat        = [string]$eq.cat
        priceStart = $start
        priceEnd   = $end
        ciks       = $ciks
        source     = $src
        count      = $kept.Count
        bmoCount   = $bmoCnt
        amcCount   = $amcCnt
        spanYears  = [Math]::Round($spanYrs, 2)
        avgPerYear = $avgPerYr
        events     = @($kept)
    })
}

$payload = [PSCustomObject]@{
    generatedAtBjt = [DateTime]::UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", [System.Globalization.CultureInfo]::InvariantCulture)
    startDate      = $StartDate
    endDate        = $EndDate
    totalEquities  = $outItems.Count
    totalEvents    = ($outItems | Measure-Object -Property count -Sum).Sum
    items          = @($outItems)
}

$json = $payload | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($OutJson, $json, (New-Object System.Text.UTF8Encoding($false)))
Write-Host ""
Write-Host ("[3/3] 抓取完成！共 {0} 只正股，合计 {1} 条财报事件，已写入: {2}" -f $payload.totalEquities, $payload.totalEvents, $OutJson)
