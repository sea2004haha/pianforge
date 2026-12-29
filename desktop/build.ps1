param(
    [string]$OutputPath = (Join-Path (Split-Path -Parent $PSScriptRoot) 'dist\PianForge-Setup-v0.3.5-final.exe'),
    [string]$WebView2Package = (Join-Path $env:USERPROFILE '.nuget\packages\microsoft.web.webview2\1.0.4314.35'),
    [string]$TestedShellPath, [string]$TestedShellSha256,
    [string]$OCRBundlePath = (Join-Path $PSScriptRoot 'obj\ocr-offline-resources')
)
$ErrorActionPreference='Stop'
$project=(Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$csc=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if(!(Test-Path -LiteralPath $csc)){throw 'Missing .NET Framework x64 csc.exe'}
$fullOut=[IO.Path]::GetFullPath($OutputPath)
$dist=[IO.Path]::GetFullPath((Join-Path $project 'dist'))+[IO.Path]::DirectorySeparatorChar
if(!$fullOut.StartsWith($dist,[StringComparison]::OrdinalIgnoreCase)){throw 'Output path must be under the project dist directory.'}
if(Test-Path -LiteralPath $fullOut){throw "Installer already exists: $fullOut. Choose a new -OutputPath under dist; old artifacts remain."}
$stage=Join-Path $PSScriptRoot ('obj\build-'+[Guid]::NewGuid().ToString('N'))
$stageRoot=[IO.Path]::GetFullPath($stage)
$parent=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'obj'))+[IO.Path]::DirectorySeparatorChar
if(!$stageRoot.StartsWith($parent,[StringComparison]::OrdinalIgnoreCase)){throw 'Invalid staging directory'}
$app=Join-Path $stage 'app'
New-Item -ItemType Directory -Path $app,$(Join-Path $app 'licenses'),$(Join-Path $app 'models'),$dist -Force | Out-Null
$lib=Join-Path $WebView2Package 'lib\net462'
$wvCore=Join-Path $lib 'Microsoft.Web.WebView2.Core.dll'
$wvForms=Join-Path $lib 'Microsoft.Web.WebView2.WinForms.dll'
$wvLoader=Join-Path $WebView2Package 'runtimes\win-x64\native\WebView2Loader.dll'
foreach($p in @($wvCore,$wvForms,$wvLoader,(Join-Path $WebView2Package 'LICENSE.txt'),(Join-Path $WebView2Package 'NOTICE.txt'))){if(!(Test-Path -LiteralPath $p)){throw "Cached WebView2 SDK file absent: $p"}}
$main=Join-Path $PSScriptRoot 'Main.cs'
$contract=Join-Path $PSScriptRoot 'DesktopContract.cs'
$mcpSession=Join-Path $PSScriptRoot 'McpSession.cs'
$prepare=Join-Path $project 'scripts\desktop_prepare.py'
foreach($p in @($main,$contract,$mcpSession,$prepare)){if(!(Test-Path -LiteralPath $p)){throw "Implementation is not ready: $p"}}
$shell=Join-Path $app 'PianForge.exe'
$icon=Join-Path $PSScriptRoot 'PianForge.ico'
if(!(Test-Path -LiteralPath $icon)){throw 'Missing application icon'}
& $csc /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 "/win32icon:$icon" "/out:$shell" /r:System.Net.Http.dll /r:System.Web.Extensions.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll "/r:$wvCore" "/r:$wvForms" $main $contract $mcpSession
if($LASTEXITCODE -ne 0){throw 'Desktop compile failed'}
if($TestedShellPath) {
    # Release may reuse the exact prior tested shell; compilation above still proves current source builds.
    $tested=[IO.Path]::GetFullPath($TestedShellPath)
    if(!$tested.StartsWith($parent,[StringComparison]::OrdinalIgnoreCase) -or [IO.Path]::GetFileName($tested) -ne 'PianForge.exe' -or $TestedShellSha256 -notmatch '^[a-fA-F0-9]{64}$'){throw 'Invalid tested shell provenance'}
    if((Get-FileHash -LiteralPath $tested -Algorithm SHA256).Hash -ne $TestedShellSha256){throw 'Tested shell hash mismatch'}
    Copy-Item -LiteralPath $tested -Destination $shell -Force
    "Reused exact tested desktop shell SHA256 $TestedShellSha256"
}
Copy-Item -LiteralPath $wvCore,$wvForms,$wvLoader -Destination $app
Copy-Item -LiteralPath (Join-Path $WebView2Package 'LICENSE.txt') -Destination (Join-Path $app 'licenses\WebView2-LICENSE.txt')
Copy-Item -LiteralPath (Join-Path $WebView2Package 'NOTICE.txt') -Destination (Join-Path $app 'licenses\WebView2-NOTICE.txt')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'INSTALLATION.md') -Destination (Join-Path $app 'licenses\INSTALLATION.md')
# Only approved official Apache-2.0 PP-OCRv5 mobile pair. Maintainers use the offline-resource helper to acquire and verify the publisher files.
$ocrManifest=Join-Path $PSScriptRoot 'OCRBundleManifest.json'
$ocrManifestSha='4833fdefc614293d8e6b241a67076bab61d343c0a592094616e4513a515e0922'
if(!(Test-Path -LiteralPath $ocrManifest) -or (Get-FileHash -LiteralPath $ocrManifest -Algorithm SHA256).Hash -ne $ocrManifestSha){throw 'OCR official manifest missing or differs from approved release'}
$ocrSpec=Get-Content -LiteralPath $ocrManifest -Raw -Encoding UTF8 | ConvertFrom-Json
if($ocrSpec.schema -ne 1 -or $ocrSpec.license -ne 'Apache-2.0'){throw 'Unexpected OCR release manifest or license'}
$ocrModels=@('PP-OCRv5_mobile_det','PP-OCRv5_mobile_rec')
$ocrModelFiles=@(foreach($name in $ocrModels){foreach($file in @('inference.json','inference.pdiparams','inference.yml')){"$name/$file"}})
$ocrLicenseFiles=@('OCR-models-LICENSE.txt','OCR-models-NOTICE.md')
$ocrAll=@($ocrModelFiles)+@($ocrLicenseFiles)
$manifestNames=@($ocrSpec.files.PSObject.Properties.Name | Sort-Object)
if(($manifestNames -join '|') -cne (@($ocrAll|Sort-Object) -join '|')){throw 'OCR manifest must list exactly six canonical model files and two license/notice files'}
if(!(Test-Path -LiteralPath $OCRBundlePath)){
    # Fresh checkout: fetch only fixed official OCR files and verify all eight hashes.
    & python (Join-Path $PSScriptRoot 'prepare_ocr_bundle.py') --output $OCRBundlePath
    if($LASTEXITCODE -ne 0){throw 'Official OCR resource preparation failed'}
}
$ocrRoot=(Resolve-Path -LiteralPath $OCRBundlePath).Path
$actualNames=@(Get-ChildItem -LiteralPath $ocrRoot -File -Recurse | ForEach-Object {$_.FullName.Substring($ocrRoot.Length+1).Replace('\','/')} | Sort-Object)
if(($actualNames -join '|') -cne (@($ocrAll|Sort-Object) -join '|')){throw 'OCR offline resource directory contains missing/extra files'}
foreach($rel in $ocrAll){
    $source=Join-Path $ocrRoot $rel.Replace('/','\')
    $spec=$ocrSpec.files.PSObject.Properties[$rel].Value
    if((Get-Item -LiteralPath $source).Length -ne $spec.size -or (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne $spec.sha256){throw "Official OCR resource hash/size mismatch: $rel"}
}
foreach($file in $ocrLicenseFiles){Copy-Item -LiteralPath (Join-Path $ocrRoot $file) -Destination (Join-Path $app "licenses\$file")}
# Explicit runtime allow-list. No git metadata/private state/models/samples are staged.
foreach($f in @('server.py','pianforge_env.py','requirements.txt','README.md')){Copy-Item -LiteralPath (Join-Path $project $f) -Destination (Join-Path $app $f)}
Copy-Item -LiteralPath (Join-Path $project 'models\README.md') -Destination (Join-Path $app 'models\README.md')
foreach($dir in @('engine','static','scripts')){New-Item -ItemType Directory -Path (Join-Path $app $dir) -Force|Out-Null}
foreach($f in @('__init__.py','analyze.py','composite.py','mcp_api.py','output_export.py','render.py','storage.py','template_pack.py','template.py','tts.py','workshop_api.py','workshop_paths.py','workshop_worker.py')){Copy-Item -LiteralPath (Join-Path $project "engine\$f") -Destination (Join-Path $app "engine\$f")}
foreach($f in @('bootstrap.py','desktop_prepare.py','fetch_models.py','mcp_server.py','ocr_resources.py')){Copy-Item -LiteralPath (Join-Path $project "scripts\$f") -Destination (Join-Path $app "scripts\$f")}
foreach($f in @('app.js','env.css','env.js','index.html','style.css','workshop.css','workshop.js')){Copy-Item -LiteralPath (Join-Path $project "static\$f") -Destination (Join-Path $app "static\$f")}
# Only add any newly authored desktop frontend file explicitly.
foreach($f in @('desktop.js','desktop.css')){if(Test-Path -LiteralPath (Join-Path $project "static\$f")){Copy-Item -LiteralPath (Join-Path $project "static\$f") -Destination (Join-Path $app "static\$f")}}
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip=Join-Path $stage 'payload.zip'
$stream=[IO.File]::Open($zip,[IO.FileMode]::CreateNew)
try{
    $archive=New-Object IO.Compression.ZipArchive($stream,[IO.Compression.ZipArchiveMode]::Create,$false)
    try{
        foreach($file in @(Get-ChildItem -LiteralPath $app -File -Recurse | Sort-Object FullName)){
            $rel=$file.FullName.Substring($stage.Length+1).Replace('\','/')
            if($rel -notlike 'app/*' -or $rel -match '(^|/)(data|samples|template_library|\.git|\.env|__pycache__)(/|$)' -or $rel -match '\.(onnx|pt|pth|mp4|mov|wav|mp3|safetensors)$'){throw "Privacy/redistribution exclusion violated: $rel"}
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,$file.FullName,$rel,[IO.Compression.CompressionLevel]::Optimal)|Out-Null
        }
    }finally{$archive.Dispose()}
}finally{$stream.Dispose()}
# Keep the six weights out of the main app ZIP; they are released only after discovery identifies a missing detector or recognizer.
$ocrZip=Join-Path $stage 'ocr-offline.zip'
$ocrStream=[IO.File]::Open($ocrZip,[IO.FileMode]::CreateNew)
try{
    $ocrArchive=New-Object IO.Compression.ZipArchive($ocrStream,[IO.Compression.ZipArchiveMode]::Create,$false)
    try{foreach($rel in $ocrModelFiles){
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($ocrArchive,(Join-Path $ocrRoot $rel.Replace('/','\')),$rel,[IO.Compression.CompressionLevel]::Optimal)|Out-Null
    }}finally{$ocrArchive.Dispose()}
}finally{$ocrStream.Dispose()}
$setup=Join-Path $stage 'PianForge-Setup.exe'
& $csc /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 "/win32icon:$icon" "/out:$setup" "/resource:$zip,PianForge.Payload.zip" "/resource:$ocrZip,PianForge.Ocr.zip" "/resource:$ocrManifest,PianForge.OcrManifest.json" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll /r:System.Security.dll /r:System.Web.Extensions.dll /r:Microsoft.CSharp.dll (Join-Path $PSScriptRoot 'Setup.cs')
if($LASTEXITCODE -ne 0){throw 'Installer compile failed'}
$list=Join-Path $stage 'payload-verified.txt'
# WinExe returns asynchronously in PowerShell; wait for the verifier's actual manifest, not a GUI process tree.
& $setup --verify-payload --result $list
$deadline=(Get-Date).AddSeconds(30)
while(!(Test-Path -LiteralPath $list) -and (Get-Date) -lt $deadline){Start-Sleep -Milliseconds 200}
if(!(Test-Path -LiteralPath $list)){throw 'Installer self-verification timed out'}
$entries=@(Get-Content -LiteralPath $list -Encoding UTF8)
$expected=@(Get-ChildItem -LiteralPath $app -File -Recurse | Sort-Object FullName | ForEach-Object {$_.FullName.Substring($stage.Length+1).Replace('\','/')})
if($entries.Count -lt 20 -or $entries.Count -ne $expected.Count -or (($entries -join "|") -cne ($expected -join "|")) -or ($entries -match '(^|/)(data|samples|template_library|\.git|\.env)(/|$)')){throw 'Payload verification list mismatch'}
Copy-Item -LiteralPath $setup -Destination $fullOut
$hash=(Get-FileHash -LiteralPath $fullOut -Algorithm SHA256).Hash.ToLowerInvariant()
$hashFile=$fullOut+'.sha256.txt'
[IO.File]::WriteAllText($hashFile,$hash+'  '+[IO.Path]::GetFileName($fullOut)+[Environment]::NewLine,[Text.UTF8Encoding]::new($false))
[ordered]@{installer=$fullOut;sha256=$hash;bytes=(Get-Item -LiteralPath $fullOut).Length;payload_files=$entries.Count;ocr_backup_files=$ocrModelFiles.Count;ocr_manifest_sha256=$ocrManifestSha;stage=$stage;payload_list=$list}|ConvertTo-Json -Compress
