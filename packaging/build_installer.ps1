param(
    [string] $AppExe,
    [string] $VersionFile,
    [string] $OutputDirectory,
    [string] $Python,
    [switch] $SmokeTest
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$project = Split-Path -Parent $PSScriptRoot
if (-not $AppExe) { $AppExe = Join-Path $project 'dist\OriginPlotStudio.exe' }
if (-not $VersionFile) { $VersionFile = Join-Path $project 'version.json' }
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $project 'release-dist' }
if (-not $Python) {
    $localPython = Join-Path $project '.venv\Scripts\python.exe'
    $Python = if (Test-Path -LiteralPath $localPython -PathType Leaf) { $localPython } else { 'python' }
}

$payload = (Resolve-Path -LiteralPath $AppExe).Path
$version = (Get-Content -LiteralPath $VersionFile -Encoding UTF8 -Raw | ConvertFrom-Json).version
if ($version -cnotmatch '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?$') {
    throw 'version.json must contain a valid release version, such as 1.0.0 or 1.0.1-rc.1.'
}
$fileVersion = "$($Matches[1]).$($Matches[2]).$($Matches[3]).0"
if (-not $SmokeTest) {
    $verify = @'
import json, sys
from PyInstaller.archive.readers import CArchiveReader

actual = json.loads(CArchiveReader(sys.argv[1]).extract("version.json"))["version"]
if actual != sys.argv[2]:
    raise SystemExit(f"Application embeds {actual}; expected {sys.argv[2]}. Rebuild the EXE first.")
'@
    & $Python -c $verify $payload $version
    if ($LASTEXITCODE -ne 0) { throw 'The application EXE version could not be verified.' }
}

$compilerVersion = '6.7.4'
$compilerHash = 'A549929319F9120716677C685535CA4671E4B937B5FDC87E2585F32D8EB30E8C'
$cache = Join-Path $project '.wheelcache'
$compilerHome = Join-Path $cache "inno-$compilerVersion"
$compiler = Join-Path $compilerHome 'ISCC.exe'
New-Item -ItemType Directory -Path $cache, $OutputDirectory -Force | Out-Null
$out = (Resolve-Path -LiteralPath $OutputDirectory).Path
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    $toolSetup = Join-Path $cache "innosetup-$compilerVersion.exe"
    if (-not (Test-Path -LiteralPath $toolSetup -PathType Leaf)) {
        $download = "$toolSetup.$([Guid]::NewGuid().ToString('N')).tmp"
        try {
            $url = 'https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe'
            & curl.exe --fail --location --silent --show-error --retry 2 --connect-timeout 10 --max-time 90 --output $download $url
            if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ne $compilerHash) {
                throw 'Inno Setup compiler download failed checksum verification.'
            }
            Move-Item -LiteralPath $download -Destination $toolSetup
        } finally {
            if (Test-Path -LiteralPath $download) { Remove-Item -LiteralPath $download -Force }
        }
    }
    if ((Get-FileHash -LiteralPath $toolSetup -Algorithm SHA256).Hash -ne $compilerHash) {
        throw 'The cached Inno Setup installer checksum does not match.'
    }
    $toolTemp = Join-Path $cache 'inno-tool-temp'
    New-Item -ItemType Directory -Path $toolTemp -Force | Out-Null
    $originalTemp, $originalTmp = $env:TEMP, $env:TMP
    try {
        $env:TEMP = $env:TMP = $toolTemp
        $toolArgs = @('/PORTABLE=1', '/SP-', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
                      ('/DIR="{0}"' -f $compilerHome))
        $process = Start-Process -FilePath $toolSetup -ArgumentList $toolArgs -WorkingDirectory $cache -WindowStyle Hidden -Wait -PassThru
        if ($process.ExitCode -ne 0) {
            throw "Portable Inno Setup did not start successfully. Exit code: $($process.ExitCode)"
        }
    } finally {
        $env:TEMP, $env:TMP = $originalTemp, $originalTmp
    }
}

$marker = Join-Path $cache "installed-$([Guid]::NewGuid().ToString('N')).json"
try {
    $markerJson = @{version = $version} | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($marker, $markerJson, [Text.UTF8Encoding]::new($false))
    $options = @("/DAppVersion=$version", "/DAppFileVersion=$fileVersion", "/DPayload=$payload",
                 "/DInstallMarker=$marker", "/DOutputFolder=$out")
    if ($SmokeTest) { $options += '/DSmokeTest=1' }
    & $compiler @options (Join-Path $PSScriptRoot 'OriginPlotStudio.iss')
    if ($LASTEXITCODE -ne 0) { throw "Installer compilation failed. Exit code: $LASTEXITCODE" }
} finally {
    if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $marker -Force }
}
