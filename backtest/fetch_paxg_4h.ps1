# 抓取币安真实 PAXGUSDT 4H 现货 K 线 (2020-08-27 至今，用于 2021-08~2026-12 黄金核卫实盘段)
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\fetch_paxg_4h.ps1

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir  = Join-Path $BaseDir 'data\crypto_v8_audit'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$OutPath = Join-Path $OutDir 'paxg_PAXGUSDT_4h.csv'
if ((Test-Path -LiteralPath $OutPath) -and ((Get-Content -LiteralPath $OutPath).Count -gt 100)) {
    Write-Host "[SKIP] PAXGUSDT 4H already cached: $OutPath"
    exit 0
}

$NowMs   = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$StartMs = [DateTimeOffset]::Parse('2020-08-27T00:00:00Z').ToUnixTimeMilliseconds()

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

$rows = New-Object 'System.Collections.Generic.List[string]'
$rows.Add('open_time,close_time,open,high,low,close,volume')
$cur = $StartMs
$count = 0
while ($cur -lt $NowMs) {
    $url = "https://api.binance.com/api/v3/klines?symbol=PAXGUSDT&interval=4h&startTime=$cur&limit=1000"
    $resp = Invoke-RestWithRetry -Uri $url
    if ($null -eq $resp -or $resp.Count -eq 0) { break }
    $lastOpen = 0L
    foreach ($k in $resp) {
        $ot = [long]$k[0]
        $ct = [long]$k[6]
        $rows.Add("$ot,$ct,$($k[1]),$($k[2]),$($k[3]),$($k[4]),$($k[5])")
        $lastOpen = $ot
        $count++
    }
    if ($resp.Count -lt 1000 -or $lastOpen -le $cur) { break }
    $cur = $lastOpen + 1
    Start-Sleep -Milliseconds 120
}

[System.IO.File]::WriteAllLines($OutPath, $rows, [System.Text.Encoding]::UTF8)
Write-Host "[OK] PAXGUSDT 4H : $count bars -> $OutPath"
