$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw '找不到 Windows .NET Framework x64 编译器。'
}

$bin = Join-Path $PSScriptRoot 'bin'
New-Item -ItemType Directory -Path $bin -Force | Out-Null
$target = Join-Path $bin 'UpdateHandoff.exe'
$source = Join-Path $PSScriptRoot 'UpdateHandoff.cs'
& $compiler '/nologo' '/target:winexe' '/platform:x64' '/optimize+' '/codepage:65001' `
    "/out:$target" '/reference:System.Web.Extensions.dll' $source
if ($LASTEXITCODE -ne 0) {
    throw "更新助手编译失败。编译器退出码 $LASTEXITCODE"
}
Write-Host "[update helper] Built $target"
