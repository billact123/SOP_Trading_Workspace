# 抓取 V5 vs V6 极限长周期对比数据集
# 1) 加密主力 6 币：从 2019-09-01 至今币安合约上市首日完整 4H K线（约 6.2~7.2 年）
# 2) 美股主力 10 只 + 美股基金 5 只：复用 backtest/data/v6_longterm/ (Yahoo 2.9年 4H + 6年 1D) 与 backtest/data/v4_scale/ (币安真实永续 4H)
# 绝不修改任何原有基线目录与文件

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BaseDir    = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir     = Join-Path $BaseDir 'data\v5_vs_v6_full'
$LongDir    = Join-Path $BaseDir 'data\v6_longterm'
$ScaleDir   = Join-Path $BaseDir 'data\v4_scale'

if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$NowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$StartMs = [DateTimeOffset]::Parse('2019-09-01T00:00:00Z').ToUnixTimeMilliseconds()

$CryptoPool = @(
    @{ sym='BTCUSDT';  cn='比特币';   v5Model='加密敏捷版(BB20)+单一1.15' }
    @{ sym='ETHUSDT';  cn='以太坊';   v5Model='严格趋势版(BB42+EMA200)+单一1.15' }
    @{ sym='SOLUSDT';  cn='索拉纳';   v5Model='加密敏捷版(BB20)+2E移动止损' }
    @{ sym='BNBUSDT';  cn='币安币';   v5Model='加密敏捷版(BB20)+单一1.15' }
    @{ sym='AVAXUSDT'; cn='雪崩协议'; v5Model='加密敏捷版(BB20)+2E移动止损' }
    @{ sym='LINKUSDT'; cn='Chainlink';v5Model='加密敏捷版(BB20)+单一1.15' }
)

$UsPool = @(
    @{ sym='NVDAUSDT'; cn='英伟达';     grp='us';  v5Model='严格趋势版(BB42+EMA200)+2D分批' }
    @{ sym='AAPLUSDT'; cn='苹果';       grp='us';  v5Model='严格趋势版(BB42+EMA200)+2D分批' }
    @{ sym='ARMUSDT';  cn='Arm控股';    grp='us';  v5Model='严格趋势版(BB42+EMA200)+2D分批' }
    @{ sym='METAUSDT'; cn='Meta平台';   grp='us';  v5Model='严格趋势版(BB42+EMA200)+2D分批' }
    @{ sym='DELLUSDT'; cn='戴尔科技';   grp='us';  v5Model='通用稳健版(BB42)+2E移动止损' }
    @{ sym='MSFTUSDT'; cn='微软';       grp='us';  v5Model='通用稳健版(BB42)+2D分批' }
    @{ sym='MRVLUSDT'; cn='迈威尔科技'; grp='us';  v5Model='通用稳健版(BB42)+2D分批' }
    @{ sym='TSMUSDT';  cn='台积电';     grp='us';  v5Model='通用稳健版(BB42)+2D分批' }
    @{ sym='AVGOUSDT'; cn='博通';       grp='us';  v5Model='通用稳健版(BB42)+2D分批' }
    @{ sym='PLTRUSDT'; cn='Palantir';   grp='us';  v5Model='通用稳健版(BB42)+2D分批' }
    @{ sym='QQQUSDT';  cn='纳指100 ETF';grp='etf'; v5Model='严格趋势版(BB42+EMA200)+2D分批' }
    @{ sym='SQQQUSDT'; cn='三倍做空纳指';grp='etf';v5Model='严格趋势版(BB42+EMA200)+2D分批' }
    @{ sym='SOXLUSDT'; cn='三倍做多芯片';grp='etf';v5Model='通用稳健版(BB42)+2D分批' }
    @{ sym='TQQQUSDT'; cn='三倍做多纳指';grp='etf';v5Model='通用稳健版(BB42)+2D分批' }
    @{ sym='SOXSUSDT'; cn='三倍做空芯片';grp='etf';v5Model='通用稳健版(BB42)+2D分批' }
)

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

function Fetch-BinanceFutures4H {
    param([string]$Symbol, [long]$BeginMs, [string]$OutPath)
    $allRows = New-Object 'System.Collections.Generic.List[string]'
    $allRows.Add('open_time,close_time,open,high,low,close,volume')
    $curStart = $BeginMs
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
        Start-Sleep -Milliseconds 100
    }

    [System.IO.File]::WriteAllLines($OutPath, $allRows, [System.Text.UTF8Encoding]::new($false))
    $years = if ($firstTs -gt 0 -and $lastTs -gt $firstTs) { [Math]::Round(($lastTs - $firstTs) / 86400000.0 / 365.25, 2) } else { 0.0 }
    return @{
        count    = $count
        firstTs  = $firstTs
        lastTs   = $lastTs
        years    = $years
        startBjt = if ($firstTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($firstTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm') } else { '-' }
        endBjt   = if ($lastTs -gt 0) { [DateTimeOffset]::FromUnixTimeMilliseconds($lastTs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm') } else { '-' }
    }
}

# 读取已有元数据
$longMeta  = Get-Content (Join-Path $LongDir 'longterm_meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$scaleMeta = Get-Content (Join-Path $ScaleDir 'universe_meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json

$longMap  = @{}
foreach ($u in $longMeta.usItems) { $longMap[$u.symbol] = $u }
$scaleMap = @{}
foreach ($s in $scaleMeta.items)  { $scaleMap[$s.symbol] = $s }

Write-Output '=== [1/2] 抓取 V5 加密主力 6 币自合约上市首日至今完整 4H K线 ==='
$cryptoOut = New-Object 'System.Collections.Generic.List[object]'
foreach ($item in $CryptoPool) {
    $sym = $item.sym
    $csv4h = "crypto_{0}_4h.csv" -f $sym
    $fullPath = Join-Path $OutDir $csv4h
    $res = Fetch-BinanceFutures4H -Symbol $sym -BeginMs $StartMs -OutPath $fullPath
    $sc = $scaleMap[$sym]
    if ($null -eq $sc) { throw "v4_scale 缺失标的: $sym" }
    $cryptoOut.Add([pscustomobject]@{
        symbol      = $sym
        cnName      = $item.cn
        group       = 'crypto'
        v5Model     = $item.v5Model
        csvFull4h   = $csv4h
        barsFull4h  = $res.count
        yearsFull   = $res.years
        startFull   = $res.startBjt
        endFull     = $res.endBjt
        scaleCsv4h  = $sc.csvFile
        scaleBars   = $sc.bars
        scaleStart  = $sc.startBjt
        scaleEnd    = $sc.endBjt
    })
    Write-Output ("  [加密] {0,-9} ({1,-6}) | 极限4H={2,5}根 ({3:F2}年: {4} ~ {5}) | 币安基准={6}根" -f $sym, $item.cn, $res.count, $res.years, $res.startBjt, $res.endBjt, $sc.bars)
}

Write-Output '=== [2/2] 校验并索引 V5 美股主力 10 只 + 美股基金 5 只三轨数据 ==='
$usOut = New-Object 'System.Collections.Generic.List[object]'
foreach ($item in $UsPool) {
    $sym = $item.sym
    $lm = $longMap[$sym]
    $sc = $scaleMap[$sym]
    if ($null -eq $lm) { throw "v6_longterm 缺失标的: $sym" }
    if ($null -eq $sc) { throw "v4_scale 缺失标的: $sym" }
    if (-not (Test-Path (Join-Path $LongDir $lm.csv4h))) { throw "缺失文件: $($lm.csv4h)" }
    if (-not (Test-Path (Join-Path $LongDir $lm.csv1d))) { throw "缺失文件: $($lm.csv1d)" }
    if (-not (Test-Path (Join-Path $ScaleDir $sc.csvFile))) { throw "缺失文件: $($sc.csvFile)" }

    $usOut.Add([pscustomobject]@{
        symbol      = $sym
        cnName      = $item.cn
        group       = $item.grp
        v5Model     = $item.v5Model
        yahooCsv4h  = $lm.csv4h
        yahooBars4h = $lm.bars4h
        yahooStart4h= $lm.start4h
        yahooEnd4h  = $lm.end4h
        yahooCsv1d  = $lm.csv1d
        yahooBars1d = $lm.bars1d
        yahooStart1d= $lm.start1d
        yahooEnd1d  = $lm.end1d
        scaleCsv4h  = $sc.csvFile
        scaleBars   = $sc.bars
        scaleStart  = $sc.startBjt
        scaleEnd    = $sc.endBjt
    })
    Write-Output ("  [{0,-3}] {1,-9} ({2,-6}) | Yahoo4H={3,4}根 ({4}~{5}) | 1D={6,4}根 ({7}~{8}) | 币安4H={9,4}根" -f $item.grp.ToUpper(), $sym, $item.cn, $lm.bars4h, $lm.start4h, $lm.end4h, $lm.bars1d, $lm.start1d, $lm.end1d, $sc.bars)
}

$payload = [pscustomobject]@{
    fetchedAtMs  = $NowMs
    fetchedAtBjt = [DateTimeOffset]::FromUnixTimeMilliseconds($NowMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm:ss')
    cryptoItems  = $cryptoOut
    usItems      = $usOut
}

$metaOut = Join-Path $OutDir 'meta.json'
[System.IO.File]::WriteAllText($metaOut, ($payload | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
Write-Output ("FETCH_V5_VS_V6_DONE -> {0}" -f $metaOut)
