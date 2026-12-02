$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir = Join-Path $BaseDir 'data\v4_scale'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }

$Universe = @(
    # 美股正股市值 Top 10 (10)
    @{ sym='NVDAUSDT';  group='us';     rank=1;  cn='英伟达';       isTopCore=$true }
    @{ sym='AAPLUSDT';  group='us';     rank=2;  cn='苹果';         isTopCore=$true }
    @{ sym='MSFTUSDT';  group='us';     rank=3;  cn='微软';         isTopCore=$true }
    @{ sym='AMZNUSDT';  group='us';     rank=4;  cn='亚马逊';       isTopCore=$true }
    @{ sym='GOOGLUSDT'; group='us';     rank=5;  cn='谷歌A';        isTopCore=$true }
    @{ sym='METAUSDT';  group='us';     rank=6;  cn='Meta平台';     isTopCore=$true }
    @{ sym='AVGOUSDT';  group='us';     rank=7;  cn='博通';         isTopCore=$true }
    @{ sym='TSLAUSDT';  group='us';     rank=8;  cn='特斯拉';       isTopCore=$true }
    @{ sym='TSMUSDT';   group='us';     rank=9;  cn='台积电';       isTopCore=$true }
    @{ sym='BRKBUSDT';  group='us';     rank=10; cn='伯克希尔B';    isTopCore=$true }

    # 美股正股市值 11-50 (40)
    @{ sym='LLYUSDT';   group='us';     rank=11; cn='礼来';         isTopCore=$false }
    @{ sym='WMTUSDT';   group='us';     rank=12; cn='沃尔玛';       isTopCore=$false }
    @{ sym='JPMUSDT';   group='us';     rank=13; cn='摩根大通';     isTopCore=$false }
    @{ sym='VUSDT';     group='us';     rank=14; cn='Visa';         isTopCore=$false }
    @{ sym='ORCLUSDT';  group='us';     rank=15; cn='甲骨文';       isTopCore=$false }
    @{ sym='COSTUSDT';  group='us';     rank=16; cn='开市客';       isTopCore=$false }
    @{ sym='NFLXUSDT';  group='us';     rank=17; cn='奈飞';         isTopCore=$false }
    @{ sym='HDUSDT';    group='us';     rank=18; cn='家得宝';       isTopCore=$false }
    @{ sym='ASMLUSDT';  group='us';     rank=19; cn='阿斯麦';       isTopCore=$false }
    @{ sym='BABAUSDT';  group='us';     rank=20; cn='阿里巴巴';     isTopCore=$false }
    @{ sym='KOUSDT';    group='us';     rank=21; cn='可口可乐';     isTopCore=$false }
    @{ sym='NVOUSDT';   group='us';     rank=22; cn='诺和诺德';     isTopCore=$false }
    @{ sym='PLTRUSDT';  group='us';     rank=23; cn='Palantir';     isTopCore=$false }
    @{ sym='CSCOUSDT';  group='us';     rank=24; cn='思科';         isTopCore=$false }
    @{ sym='IBMUSDT';   group='us';     rank=25; cn='IBM';          isTopCore=$false }
    @{ sym='CRMUSDT';   group='us';     rank=26; cn='赛富时';       isTopCore=$false }
    @{ sym='AMDUSDT';   group='us';     rank=27; cn='AMD';          isTopCore=$false }
    @{ sym='GSUSDT';    group='us';     rank=28; cn='高盛';         isTopCore=$false }
    @{ sym='NOWUSDT';   group='us';     rank=29; cn='ServiceNow';   isTopCore=$false }
    @{ sym='CATUSDT';   group='us';     rank=30; cn='卡特彼勒';     isTopCore=$false }
    @{ sym='DISUSDT';   group='us';     rank=31; cn='迪士尼';       isTopCore=$false }
    @{ sym='QCOMUSDT';  group='us';     rank=32; cn='高通';         isTopCore=$false }
    @{ sym='BXUSDT';    group='us';     rank=33; cn='黑石';         isTopCore=$false }
    @{ sym='ADBEUSDT';  group='us';     rank=34; cn='Adobe';        isTopCore=$false }
    @{ sym='UBERUSDT';  group='us';     rank=35; cn='优步';         isTopCore=$false }
    @{ sym='TXNUSDT';   group='us';     rank=36; cn='德州仪器';     isTopCore=$false }
    @{ sym='INTCUSDT';  group='us';     rank=37; cn='英特尔';       isTopCore=$false }
    @{ sym='AMATUSDT';  group='us';     rank=38; cn='应用材料';     isTopCore=$false }
    @{ sym='ARMUSDT';   group='us';     rank=39; cn='Arm控股';      isTopCore=$false }
    @{ sym='MUUSDT';    group='us';     rank=40; cn='美光科技';     isTopCore=$false }
    @{ sym='GEVUSDT';   group='us';     rank=41; cn='GE Vernova';   isTopCore=$false }
    @{ sym='PANWUSDT';  group='us';     rank=42; cn='派拓网络';     isTopCore=$false }
    @{ sym='SHOPUSDT';  group='us';     rank=43; cn='Shopify';      isTopCore=$false }
    @{ sym='KLACUSDT';  group='us';     rank=44; cn='科磊';         isTopCore=$false }
    @{ sym='LRCXUSDT';  group='us';     rank=45; cn='泛林集团';     isTopCore=$false }
    @{ sym='SONYUSDT';  group='us';     rank=46; cn='索尼';         isTopCore=$false }
    @{ sym='APPUSDT';   group='us';     rank=47; cn='AppLovin';     isTopCore=$false }
    @{ sym='CRWDUSDT';  group='us';     rank=48; cn='CrowdStrike';  isTopCore=$false }
    @{ sym='DELLUSDT';  group='us';     rank=49; cn='戴尔科技';     isTopCore=$false }
    @{ sym='MRVLUSDT';  group='us';     rank=50; cn='迈威尔科技';   isTopCore=$false }

    # 币安热门美股 ETF 补充组 (8)
    @{ sym='QQQUSDT';   group='etf';    rank=1;  cn='纳指100 ETF';  isTopCore=$false }
    @{ sym='SPYUSDT';   group='etf';    rank=2;  cn='标普500 ETF';  isTopCore=$false }
    @{ sym='IWMUSDT';   group='etf';    rank=3;  cn='罗素2000 ETF'; isTopCore=$false }
    @{ sym='SMHUSDT';   group='etf';    rank=4;  cn='半导体 ETF';   isTopCore=$false }
    @{ sym='SOXLUSDT';  group='etf';    rank=5;  cn='三倍做多芯片'; isTopCore=$false }
    @{ sym='TQQQUSDT';  group='etf';    rank=6;  cn='三倍做多纳指'; isTopCore=$false }
    @{ sym='SQQQUSDT';  group='etf';    rank=7;  cn='三倍做空纳指'; isTopCore=$false }
    @{ sym='SOXSUSDT';  group='etf';    rank=8;  cn='三倍做空芯片'; isTopCore=$false }

    # 加密主流前 10 (前 5 为核心深析)
    @{ sym='BTCUSDT';   group='crypto'; rank=1;  cn='比特币';       isTopCore=$true }
    @{ sym='ETHUSDT';   group='crypto'; rank=2;  cn='以太坊';       isTopCore=$true }
    @{ sym='SOLUSDT';   group='crypto'; rank=3;  cn='索拉纳';       isTopCore=$true }
    @{ sym='BNBUSDT';   group='crypto'; rank=4;  cn='币安币';       isTopCore=$true }
    @{ sym='XRPUSDT';   group='crypto'; rank=5;  cn='瑞波币';       isTopCore=$true }
    @{ sym='DOGEUSDT';  group='crypto'; rank=6;  cn='狗狗币';       isTopCore=$false }
    @{ sym='ADAUSDT';   group='crypto'; rank=7;  cn='艾达币';       isTopCore=$false }
    @{ sym='AVAXUSDT';  group='crypto'; rank=8;  cn='雪崩协议';     isTopCore=$false }
    @{ sym='LINKUSDT';  group='crypto'; rank=9;  cn='Chainlink';    isTopCore=$false }
    @{ sym='SUIUSDT';   group='crypto'; rank=10; cn='Sui';          isTopCore=$false }
)

function Invoke-RestWithRetry {
    param([string]$Uri, [int]$MaxRetry = 3)
    for ($attempt = 1; $attempt -le $MaxRetry; $attempt++) {
        try {
            return Invoke-RestMethod -Uri $Uri -TimeoutSec 25
        } catch {
            if ($attempt -eq $MaxRetry) { throw }
            Start-Sleep -Milliseconds (300 * $attempt)
        }
    }
}

$NowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$CryptoStartMs = [DateTimeOffset]::UtcNow.AddDays(-550).ToUnixTimeMilliseconds()
$UsStartMs = [DateTimeOffset]::Parse('2026-01-01T00:00:00Z').ToUnixTimeMilliseconds()

Write-Output 'Fetching exchangeInfo and 24hr tickers...'
$exInfo = Invoke-RestWithRetry -Uri 'https://fapi.binance.com/fapi/v1/exchangeInfo'
$tickers = Invoke-RestWithRetry -Uri 'https://fapi.binance.com/fapi/v1/ticker/24hr'

$exMap = @{}
foreach ($s in $exInfo.symbols) { $exMap[$s.symbol] = $s }
$tkMap = @{}
foreach ($t in $tickers) { $tkMap[$t.symbol] = $t }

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
        Start-Sleep -Milliseconds 80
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

$metaList = New-Object 'System.Collections.Generic.List[object]'
$idx = 0
foreach ($item in $Universe) {
    $idx++
    $sym = $item.sym
    $grp = $item.group
    $csvName = "{0}_{1}_4h.csv" -f $grp, $sym
    $outPath = Join-Path $OutDir $csvName
    $startMs = if ($grp -eq 'crypto') { $CryptoStartMs } else { $UsStartMs }
    $res = Fetch-BinanceFutures4H -Symbol $sym -StartMs $startMs -OutPath $outPath

    $ex = $exMap[$sym]
    $tk = $tkMap[$sym]
    $onboardBjt = if ($ex -and $ex.onboardDate) {
        [DateTimeOffset]::FromUnixTimeMilliseconds([long]$ex.onboardDate).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd')
    } else { '-' }
    $volM = if ($tk -and $tk.quoteVolume) { [math]::Round(([double]$tk.quoteVolume / 1e6), 2) } else { 0.0 }
    $lastPx = if ($tk -and $tk.lastPrice) { [double]$tk.lastPrice } else { 0.0 }

    $metaList.Add([pscustomobject]@{
        symbol      = $sym
        group       = $grp
        rank        = $item.rank
        cnName      = $item.cn
        isTopCore   = $item.isTopCore
        csvFile     = $csvName
        bars        = $res.count
        startBjt    = $res.startBjt
        endBjt      = $res.endBjt
        onboardDate = $onboardBjt
        vol24hM     = $volM
        lastPrice   = $lastPx
        contractType = if ($ex) { $ex.contractType } else { '' }
    })

    Write-Output ("[{0,2}/{1}] {2,-10} ({3,-6}) | bars={4,4} | vol24h={5,8}M | {6} ~ {7}" -f $idx, $Universe.Count, $sym, $grp, $res.count, $volM, $res.startBjt, $res.endBjt)
    Start-Sleep -Milliseconds 80
}

$metaPayload = [pscustomobject]@{
    fetchedAtMs  = $NowMs
    fetchedAtBjt = [DateTimeOffset]::FromUnixTimeMilliseconds($NowMs).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd HH:mm:ss')
    totalCount   = $metaList.Count
    delayedMegacaps = @(
        'XOMUSDT (2026-09-28)', 'UNHUSDT (2026-09-29)', 'MCDUSDT (2026-10-06)',
        'ABBVUSDT (2026-10-26)', 'BACUSDT (2026-10-21)', 'AMGNUSDT (2026-10-29)',
        'PFEUSDT (2026-10-29)', 'JNJUSDT (2026-11-20)', 'MRKUSDT (2026-08-28)'
    )
    items        = $metaList
}
$metaPath = Join-Path $OutDir 'universe_meta.json'
[System.IO.File]::WriteAllText($metaPath, ($metaPayload | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))

$shortBars = $metaList | Where-Object { ($_.group -eq 'crypto' -and $_.bars -lt 3000) -or ($_.group -ne 'crypto' -and $_.bars -lt 600) }
if ($shortBars.Count -gt 0) {
    Write-Output "WARNING_SHORT_BARS:"
    $shortBars | Format-Table symbol, group, bars, onboardDate -AutoSize
} else {
    Write-Output ("ALL_68_VERIFIED_OK meta={0}" -f $metaPath)
}
