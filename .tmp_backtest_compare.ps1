param(
  [Parameter(Mandatory = $true)][string]$Ref,
  [Parameter(Mandatory = $true)][string]$DataDir
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Get-Location).Path

function Parse-Report {
  param([string]$Text)
  $lines = $Text -split "`n"

  $metrics = [ordered]@{}

  foreach ($line in $lines) {
    if ($line -match 'Period\s+:\s+(\d{4}-\d{2}-\d{2})\s+->\s+(\d{4}-\d{2}-\d{2})') {
      $metrics['period_start'] = $Matches[1]
      $metrics['period_end'] = $Matches[2]
    }
    if ($line -match 'Total Signals\s+:\s+(\d+)') { $metrics['total_signals'] = [int]$Matches[1] }
    if ($line -match 'Model A\s+:\s+(\d+)') { $metrics['model_a_signals'] = [int]$Matches[1] }
    if ($line -match 'Model B\s+:\s+(\d+)') { $metrics['model_b_signals'] = [int]$Matches[1] }
    if ($line -match 'Overall Win\s+:\s+([\d\.]+)%') { $metrics['win_rate'] = [double]$Matches[1] }
    if ($line -match 'Total PnL\s+:\s+\$\s*([\d\.-]+)') { $metrics['total_pnl'] = [double]$Matches[1] }
    if ($line -match 'Total PnL\s+:\s+\$\s*[\d\.-]+\s*\(\s*([\d\.-]+)%\)') { $metrics['total_pnl_pct'] = [double]$Matches[1] }
    if ($line -match 'Max Drawdown\s+:\s*([\d\.-]+)%') { $metrics['max_drawdown'] = [double]$Matches[1] }
    if ($line -match 'Sharpe Ratio\s+:\s*([\d\.-]+)') { $metrics['sharpe'] = [double]$Matches[1] }
  }

  return $metrics
}

$baselineDir = Join-Path $env:TEMP ("r75_baseline_" + [Guid]::NewGuid().ToString('N'))
$archivePath = Join-Path $env:TEMP ("r75_baseline_" + [Guid]::NewGuid().ToString('N') + ".tar")
New-Item -ItemType Directory -Path $baselineDir | Out-Null

try {
  git archive $Ref -o $archivePath
  tar -xf $archivePath -C $baselineDir

  $override = Join-Path $baselineDir $DataDir
  if (-not (Test-Path $override)) {
    $baseData = Join-Path $baselineDir 'data'
    if (-not (Test-Path $baseData)) {
      New-Item -ItemType Directory -Path $baseData | Out-Null
    }
    Copy-Item -Path (Join-Path $repoRoot $DataDir) -Destination $baseData -Recurse -Force
    if (-not (Test-Path $override)) {
      throw "Data directory not found for baseline: $override"
    }
  }

  $env:DATA_DIR_OVERRIDE = $DataDir
  $baselineOut = & python (Join-Path $baselineDir 'run_backtest.py') 2>&1
  $baselineReport = ($baselineOut | Out-String)
  if (-not $baselineReport -or $baselineReport -notmatch 'Total Signals') {
    $baselineReport = Get-Content (Join-Path $baselineDir 'logs\\backtest_report.txt') -Raw
  }
  $baselineMetrics = Parse-Report -Text $baselineReport

  Set-Location $repoRoot
  $env:DATA_DIR_OVERRIDE = $DataDir
  $currentOut = & python (Join-Path $repoRoot 'run_backtest.py') 2>&1
  $currentReport = ($currentOut | Out-String)
  if (-not $currentReport -or $currentReport -notmatch 'Total Signals') {
    $currentReport = Get-Content (Join-Path $repoRoot 'logs\\backtest_report.txt') -Raw
  }
  $currentMetrics = Parse-Report -Text $currentReport

  $result = [ordered]@{
    baseline = $baselineMetrics
    current  = $currentMetrics
  }

  $json = $result | ConvertTo-Json -Depth 4
  $json
} finally {
  Set-Location $repoRoot
  if (Test-Path $baselineDir) { Remove-Item -Recurse -Force $baselineDir }
  if (Test-Path $archivePath) { Remove-Item -Force $archivePath }
  $env:DATA_DIR_OVERRIDE = ""
}
