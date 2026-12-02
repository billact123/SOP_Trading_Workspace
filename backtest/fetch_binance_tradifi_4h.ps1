$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $BaseDir 'data'
if (-not (Test-Path -LiteralPath $DataDir)) { New-Item -ItemType Directory -Path $DataDir -Force | Out-Null }

$UsSyms = @(
    'TSLAUSDT', 'INTCUSDT', 'GOOGLUSDT', 'NVDAUSDT', 'METAUSDT', 'TSMUSDT',
    'AAPLUSDT', 'QQQUSDT', 'AVGOUSDT', 'MSFTUSDT', 'SOXLUSDT', 'ASMLUSDT'
)
$CryptoSyms = @('BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'AVAXUSDT', 'DOGEUSDT')

$NowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$CryptoStartMs = [DateTimeOffset]::UtcNow.AddDays(-550).ToUnixTimeMilliseconds()
$UsStartMs = [DateTimeOffset]::Parse('2026-01-01T00:00:00Z').ToUnixTimeMilliseconds()

function Fetch-BinanceFutures4H {
    param(
        [string]$Symbol,
        [long]$StartMs,
        [string]$OutPath
    )
    $allRows = New-Object 'System.Collections.Generic.List[string]'
    $allRows.Add('open_time,close_time,open,high,low,close,volume')
    $curStart = $StartMs
    $count = 0
    $firstTs = 0L
    $lastTs = 0L

    while ($curStart -lt $NowMs) {
        $url = "https://fapi.binance.com/fapi/v1/klines?symbol=$Symbol&interval=4h&startTime=$curStart&limit=1500"
        $resp = Invoke-RestMethod -Uri $url -TimeoutSec 20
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
        Start-Sleep -Milliseconds 120
    }

    [System.IO.File]::WriteAllLines($OutPath, $allRows, [System.Text.Encoding]::UTF8)
    $sDate = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd') } else { '-' }
    $eDate = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd') } else { '-' }
    Write-Output ("  {0,-12} | bars={1,4} | {2} ~ {3} | {4}" -f $Symbol, $count, $sDate, $eDate, [System.IO.Path]::GetFileName($OutPath))
}

Write-Output "=== FETCHING 12 BINANCE US-STOCK PERPETUALS (4H) ==="
foreach ($s in $UsSyms) {
    $out = Join-Path $DataDir ("bn_us_{0}_4h.csv" -f $s)
    Fetch-BinanceFutures4H -Symbol $s -StartMs $UsStartMs -OutPath $out
}

Write-Output "`n=== FETCHING 7 BINANCE CRYPTO PERPETUALS (4H, ~18M) ==="
foreach ($s in $CryptoSyms) {
    $out = Join-Path $DataDir ("bn_crypto_{0}_4h.csv" -f $s)
    Fetch-BinanceFutures4H -Symbol $s -StartMs $CryptoStartMs -OutPath $out
}
