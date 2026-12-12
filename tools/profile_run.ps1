# Starts totk.exe from a game folder with the profiling aids of docs/profiling-guide.fr.md and, once the game is
# closed, prints the frame-time report and copies the log next to the CSV.
#
#   powershell -ExecutionPolicy Bypass -File tools\profile_run.ps1 -GameDir "<folder of totk.exe>" -Tag village
#
# -Tag names the run (zone or scene). -PassTimes N also times every render pass every Nth frame (0: off).
# -Labels adds VK_EXT_debug_utils labels (for Nsight Graphics / RenderDoc captures). -NoTrace leaves out TOTK_TRACE=perf
# (its log lines say per 60 frames whether the frame was bound by the GPU, the CPU or the pacing).
# The variables live only for this run: totk.ini is not changed.
param(
    [Parameter(Mandatory = $true)][string]$GameDir,
    [string]$Tag = 'run',
    [int]$PassTimes = 30,
    [switch]$Labels,
    [switch]$NoTrace
)
$ErrorActionPreference = 'Stop'
$exe = Join-Path $GameDir 'totk.exe'
if (-not (Test-Path $exe)) { throw "no totk.exe in $GameDir" }
$perf = Join-Path $GameDir 'perf'
New-Item -ItemType Directory -Force $perf | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$csv = Join-Path $perf "$Tag-$stamp.csv"

$env:TOTK_FRAME_CSV = $csv
if ($PassTimes -gt 0) { $env:TOTK_GPU_PASS_TIMES = "$PassTimes" } else { Remove-Item Env:TOTK_GPU_PASS_TIMES -ErrorAction SilentlyContinue }
if ($Labels) { $env:TOTK_GPU_LABELS = '1' } else { Remove-Item Env:TOTK_GPU_LABELS -ErrorAction SilentlyContinue }
if (-not $NoTrace) { $env:TOTK_TRACE = 'perf' }

Write-Host "Starting $exe"
Write-Host "Frame CSV: $csv"
Write-Host 'Play the scene, then quit the game normally (menu or closing the window).'
$p = Start-Process -FilePath $exe -WorkingDirectory $GameDir -PassThru
$p.WaitForExit()

$log = Join-Path $GameDir 'logs\totk.log'
if (Test-Path $log) { Copy-Item $log (Join-Path $perf "$Tag-$stamp.log") }
$report = Join-Path $PSScriptRoot 'frametime_report.py'
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
if ($py -and (Test-Path $report) -and (Test-Path $csv)) {
    & $py.Source $report $csv --passes 10
} else {
    Write-Host "Report: python tools\frametime_report.py `"$csv`" --passes 10"
}
Write-Host "Files to send back: $perf\$Tag-$stamp*"
