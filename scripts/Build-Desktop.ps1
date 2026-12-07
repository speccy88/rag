param([Parameter(Mandatory=$true)][string] $Destination)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$framework = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
$reference = [Management.Automation.PowerShell].Assembly.Location
$compiler = Join-Path $framework 'csc.exe'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/reference:$reference" /reference:System.Windows.Forms.dll "/out:$Destination" (Join-Path $root 'desktop\DesktopHost.cs')
if ($LASTEXITCODE) { exit $LASTEXITCODE }
