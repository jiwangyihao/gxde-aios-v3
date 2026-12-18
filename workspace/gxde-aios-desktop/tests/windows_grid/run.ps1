param(
    [Parameter(Mandatory=$true)][string]$Work,
    [Parameter(Mandatory=$true)][string]$Release,
    [string]$Output,
    [switch]$ForegroundApproved
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$source = Join-Path $PSScriptRoot 'WindowsGridProbe.cs'
New-Item -ItemType Directory -Path $Work -Force | Out-Null
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$wpf = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\WPF'
$probe = Join-Path $Work 'WindowsGridProbe.exe'
& $compiler /nologo /platform:x64 /target:exe /r:System.Windows.Forms.dll /r:System.Drawing.dll "/r:$wpf\UIAutomationClient.dll" "/r:$wpf\UIAutomationTypes.dll" "/r:$wpf\WindowsBase.dll" "/out:$probe" $source
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (-not $Output) { exit 0 }
$arguments = @('--run', $Output, $Release)
if ($ForegroundApproved) { $arguments += '--foreground-approved' }
& $probe @arguments
exit $LASTEXITCODE
