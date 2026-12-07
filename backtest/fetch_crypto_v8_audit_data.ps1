# 抓取 SOP_Crypto_v8 终极认证数据集：
# 1) 核心 6 币 2021-01-01 至今真实币安 8H 历史资金费率 (/fapi/v1/fundingRate)
# 2) 10 只老币 2017-08-17 ~ 2021-08-01 真实币安现货 4H K线 (/api/v3/klines，供 2018-01~2021-07 真样本外盲测)
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\fetch_crypto_v8_audit_data.ps1

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir  = Join-Path $BaseDir 'data\crypto_v8_audit'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$NowMs       = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$FundStartMs = [DateTimeOffset]::Parse('2021-01-01T00:00:00Z').ToUnixTimeMilliseconds()
$OosStartMs  = [DateTimeOffset]::Parse('2017-08-17T00:00:00Z').ToUnixTimeMilliseconds()
$OosEndMs    = [DateTimeOffset]::Parse('2021-08-01T00:00:00Z').ToUnixTimeMilliseconds()

$Core6 = @('BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'LINKUSDT', 'SUIUSDT')
$Oos10 = @('BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'XRPUSDT', 'ADAUSDT', 'LINKUSDT', 'LTCUSDT', 'TRXUSDT', 'ETCUSDT', 'XLMUSDT')

function Invoke-RestWithRetry {
    param([string]$Uri, [int]$MaxRetry = 4)
    for ($attempt = 1; $attempt -le $MaxRetry; $attempt++) {
        try {
            return Invoke-RestMethod -Uri $Uri -TimeoutSec 30
        } catch {
            if ($attempt -eq $MaxRetry) { throw }
            Start-Sleep -Milliseconds (500 * $attempt)
        }
    }
}

function Fetch-FundingRates {
    param([string]$Symbol, [long]$StartMs, [string]$OutPath)
    if ((Test-Path -LiteralPath $OutPath) -and ((Get-Content -LiteralPath $OutPath).Count -gt 100)) {
        Write-Host "[SKIP] $Symbol funding already cached: $OutPath"
        return
    }
    $rows = New-Object 'System.Collections.Generic.List[string]'
    $rows.Add('fundingTime,fundingRate')
    $cur = $StartMs
    $count = 0
    while ($cur -lt $NowMs) {
        $url = "https://fapi.binance.com/fapi/v1/fundingRate?symbol=$Symbol&startTime=$cur&limit=1000"
        $resp = Invoke-RestWithRetry -Uri $url
        if ($null -eq $resp -or $resp.Count -eq 0) { break }
        $lastTs = 0L
        foreach ($item in $resp) {
            $ft = [long]$item.fundingTime
            $fr = [string]$item.fundingRate
            $rows.Add("$ft,$fr")
            $lastTs = $ft
            $count++
        }
        if ($resp.Count -lt 1000 -or $lastTs -le $cur) { break }
        $cur = $lastTs + 1
        Start-Sleep -Milliseconds 120
    }
    [System.IO.File]::WriteAllLines($OutPath, $rows, [System.Text.Encoding]::UTF8)
    Write-Host "[OK] Funding $Symbol : $count rows -> $OutPath"
}

function Fetch-Spot4H {
    param([string]$Symbol, [long]$StartMs, [long]$EndMs, [string]$OutPath)
    if ((Test-Path -LiteralPath $OutPath) -and ((Get-Content -LiteralPath $OutPath).Count -gt 100)) {
        Write-Host "[SKIP] $Symbol oos18 4H already cached: $OutPath"
        return
    }
    $rows = New-Object 'System.Collections.Generic.List[string]'
    $rows.Add('open_time,close_time,open,high,low,close,volume')
    $cur = $StartMs
    $count = 0
    while ($cur -lt $EndMs) {
        $url = "https://api.binance.com/api/v3/klines?symbol=$Symbol&interval=4h&startTime=$cur&endTime=$EndMs&limit=1000"
        $resp = Invoke-RestWithRetry -Uri $url
        if ($null -eq $resp -or $resp.Count -eq 0) { break }
        $lastOpen = 0L
        foreach ($k in $resp) {
            $ot = [long]$k[0]
            $ct = [long]$k[6]
            if ($ot -ge $EndMs) { continue }
            $rows.Add("$ot,$ct,$($k[1]),$($k[2]),$($k[3]),$($k[4]),$($k[5])")
            $lastOpen = $ot
            $count++
        }
        if ($resp.Count -lt 1000 -or $lastOpen -le $cur) { break }
        $cur = $lastOpen + 1
        Start-Sleep -Milliseconds 120
    }
    [System.IO.File]::WriteAllLines($OutPath, $rows, [System.Text.Encoding]::UTF8)
    Write-Host "[OK] Spot4H $Symbol : $count bars -> $OutPath"
}

Write-Host "=== 1/2 抓取核心 6 币真实 8H 历史资金费率 ==="
foreach ($s in $Core6) {
    $out = Join-Path $OutDir ("funding_" + $s + ".csv")
    Fetch-FundingRates -Symbol $s -StartMs $FundStartMs -OutPath $out
}

Write-Host "`n=== 2/2 抓取 10 老币 2017-08~2021-08 真实 4H 现货 K 线 ==="
foreach ($s in $Oos10) {
    $out = Join-Path $OutDir ("oos18_" + $s + "_4h.csv")
    Fetch-Spot4H -Symbol $s -StartMs $OosStartMs -EndMs $OosEndMs -OutPath $out
}

Write-Host "`n=== 全部抓取完成 ==="
Get-ChildItem -LiteralPath $OutDir | Select-Object Name, Length | Format-Table -AutoSize
