param([string]$OutputDirectory = (Join-Path $PSScriptRoot 'obj\tests'))
$ErrorActionPreference = 'Stop'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $csc)) { throw 'C# compiler unavailable' }
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$exe = Join-Path $OutputDirectory 'SetupTests.exe'
& $csc /nologo /target:exe /platform:x64 /main:SetupTests "/out:$exe" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll /r:System.Security.dll /r:System.Web.Extensions.dll /r:Microsoft.CSharp.dll (Join-Path $PSScriptRoot 'SetupTests.cs') (Join-Path $PSScriptRoot 'Setup.cs')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$oldTemp=$env:TEMP; $oldTmp=$env:TMP
try { $env:TEMP=$OutputDirectory; $env:TMP=$OutputDirectory; & $exe; $code=$LASTEXITCODE } finally { $env:TEMP=$oldTemp; $env:TMP=$oldTmp }
exit $code
