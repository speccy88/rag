[CmdletBinding()]
param([switch] $Provisioned, [switch] $Archive, [switch] $ModelArchive, [switch] $ReuseDemo, [switch] $SkipPublish, [switch] $Locked,
      [string] $Tesseract = (Join-Path $env:ProgramFiles 'Tesseract-OCR'), [string] $VcCrt, [string] $ReleaseDirectory)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    $env:NUGET_PACKAGES = Join-Path $root '.nuget'
    $options = @()
    if ($Locked) { $options += '-p:RestoreLockedMode=true' }
    $release = if ($ReleaseDirectory) { [IO.Path]::GetFullPath($ReleaseDirectory) } else { Join-Path $root 'artifacts\TechnicalKnowledgeBase-win-x64' }
    if (!$SkipPublish) {
        dotnet publish src/KnowledgeBase.Server/KnowledgeBase.Server.csproj -c Release -r win-x64 --self-contained -o (Join-Path $release 'backend') @options
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
    }
    if (!$VcCrt) {
        $pattern = Join-Path $env:ProgramFiles 'Microsoft Visual Studio\*\*\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT'
        $vcInstall = Get-ChildItem -Path $pattern -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Parent.Name -eq 'x64' } | Sort-Object FullName -Descending | Select-Object -First 1
        if ($vcInstall) { $VcCrt = $vcInstall.FullName }
    }
    $stage = @('--release', $release)
    if (Test-Path -LiteralPath (Join-Path $Tesseract 'tessdata\fra.traineddata')) { $stage += @('--ocr',$Tesseract) }
    if ($VcCrt) { $stage += @('--vc-crt',$VcCrt) }
    if ($Provisioned) { $stage += '--provisioned' }
    if ($Archive) { $stage += '--archive' }
    if ($ModelArchive) { $stage += '--model-archive' }
    if ($ReuseDemo) { $stage += '--reuse-demo' }
    py -3.12 scripts/release.py @stage
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
} finally { Pop-Location }
