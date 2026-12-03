$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$sdkVersion = '1.0.4370.26'
$sdkSha256 = '1C0DACAC84B70109B3FD42F90C53A0BA942ABC3A87590D7A4E0CCD86E4A06CF4'
$projectRoot = Split-Path -Parent $PSScriptRoot
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$source = Join-Path $PSScriptRoot 'WindowHost.cs'
$asset = Join-Path $projectRoot 'assets\app.ico'

try {
    if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
        throw 'Microsoft .NET Framework x64 compiler was not found.'
    }

    $cache = Join-Path $projectRoot '.wheelcache'
    $bin = Join-Path $PSScriptRoot 'bin'
    New-Item -ItemType Directory -Path $cache, $bin -Force | Out-Null
    $packageName = "microsoft.web.webview2.$sdkVersion.nupkg"
    $package = Join-Path $cache $packageName
    if (-not (Test-Path -LiteralPath $package -PathType Leaf)) {
        $download = "$package.$([Guid]::NewGuid().ToString('N')).tmp"
        try {
            $uri = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$sdkVersion/$packageName"
            & curl.exe --fail --location --silent --show-error --retry 2 --connect-timeout 10 --max-time 90 --output $download $uri
            if ($LASTEXITCODE -ne 0) {
                throw "WebView2 SDK download failed (curl exit code $LASTEXITCODE)."
            }
            if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ne $sdkSha256) {
                throw 'The downloaded WebView2 SDK checksum does not match.'
            }
            Move-Item -LiteralPath $download -Destination $package
        } finally {
            if (Test-Path -LiteralPath $download) {
                Remove-Item -LiteralPath $download -Force
            }
        }
    }
    if ((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash -ne $sdkSha256) {
        throw "The cached WebView2 SDK checksum does not match. Remove the invalid package and retry: $package"
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $files = [ordered]@{
        'lib/net462/Microsoft.Web.WebView2.Core.dll' = 'Microsoft.Web.WebView2.Core.dll'
        'lib/net462/Microsoft.Web.WebView2.WinForms.dll' = 'Microsoft.Web.WebView2.WinForms.dll'
        'runtimes/win-x64/native/WebView2Loader.dll' = 'WebView2Loader.dll'
        'LICENSE.txt' = 'WebView2-LICENSE.txt'
        'NOTICE.txt' = 'WebView2-NOTICE.txt'
    }
    $archive = [System.IO.Compression.ZipFile]::OpenRead($package)
    try {
        foreach ($entryName in $files.Keys) {
            $entry = $archive.GetEntry($entryName)
            if ($null -eq $entry) {
                throw "The WebView2 SDK package is missing $entryName."
            }
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $bin $files[$entryName]), $true)
        }
    } finally {
        $archive.Dispose()
    }

    $hostPath = Join-Path $bin 'WindowHost.exe'
    $core = Join-Path $bin 'Microsoft.Web.WebView2.Core.dll'
    $winforms = Join-Path $bin 'Microsoft.Web.WebView2.WinForms.dll'
    & $compiler '/nologo' '/target:winexe' '/platform:x64' '/optimize+' '/codepage:65001' `
        "/out:$hostPath" "/win32icon:$asset" '/reference:System.Drawing.dll' '/reference:System.Windows.Forms.dll' `
        '/reference:System.Web.Extensions.dll' "/reference:$core" "/reference:$winforms" $source
    if ($LASTEXITCODE -ne 0) {
        throw "WindowHost compilation failed (csc exit code $LASTEXITCODE)."
    }

    Write-Host "[native] Built $hostPath using Microsoft.Web.WebView2 $sdkVersion."
} catch {
    throw "[native] $($_.Exception.Message)"
}
