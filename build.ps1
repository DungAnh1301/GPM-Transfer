param([string]$OutputDir = 'dist', [switch]$PortableOnly)
$ErrorActionPreference = 'Stop'

function Get-InstallerCompiler {
    $installed = Get-Command makensis.exe -ErrorAction SilentlyContinue
    if ($installed) { return $installed.Source }

    # Keep the compiler local to this build. Never run an unverified download.
    $tools = Join-Path $PSScriptRoot 'build\tools'
    $archive = Join-Path $tools 'nsis-3.11.zip'
    $hash = 'c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1'
    $null = New-Item -ItemType Directory -Force -Path $tools
    if (!(Test-Path -LiteralPath $archive) -or (Get-FileHash -LiteralPath $archive).Hash -ne $hash) {
        $url = 'https://downloads.sourceforge.net/project/nsis/NSIS%203/3.11/nsis-3.11.zip'
        Invoke-WebRequest -Uri $url -UseBasicParsing -OutFile $archive -TimeoutSec 90
        # Some mirrors serve an HTML redirect page before returning the ZIP.
        if ((Get-Item -LiteralPath $archive).Length -lt 500000) {
            $match = Select-String -LiteralPath $archive -Pattern 'url=(https://downloads\.sourceforge\.net/project/nsis/[^"<> ]+)' | Select-Object -First 1
            if ($match) {
                $redirect = [Net.WebUtility]::HtmlDecode($match.Matches[0].Groups[1].Value)
                Invoke-WebRequest -Uri $redirect -UseBasicParsing -OutFile $archive -TimeoutSec 90
            }
        }
    }
    if ((Get-FileHash -LiteralPath $archive).Hash -ne $hash) {
        throw 'NSIS checksum mismatch. Install NSIS 3.11 and add makensis.exe to PATH.'
    }
    Expand-Archive -LiteralPath $archive -DestinationPath $tools -Force
    return Join-Path $tools 'nsis-3.11\Bin\makensis.exe'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $version = python -X utf8 -c 'from app_version import VERSION; print(VERSION)'
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { throw 'Invalid app_version.py' }
    python -X utf8 make_icon.py
    if ($LASTEXITCODE -ne 0) { throw 'Could not create Windows artwork.' }

    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $csc /nologo /optimize+ /target:winexe /platform:x64 /codepage:65001 /utf8output /out:build\windows\UpdateHelper.exe UpdateHelper.cs
    if ($LASTEXITCODE -ne 0) { throw 'Could not compile UpdateHelper.cs.' }

    $framework = Split-Path -Parent $csc
    $bridgeReferences = @(
        "/reference:$framework\System.dll"
        "/reference:$framework\System.Core.dll"
        "/reference:$framework\WPF\UIAutomationClient.dll"
        "/reference:$framework\WPF\UIAutomationTypes.dll"
        "/reference:$framework\WPF\WindowsBase.dll"
    )
    & $csc /nologo /optimize+ /target:winexe /platform:x64 /codepage:65001 /utf8output @bridgeReferences /out:build\windows\GpmBridge.exe GpmBridge.cs
    if ($LASTEXITCODE -ne 0) { throw 'Could not compile GpmBridge.cs.' }
    & $csc /nologo /platform:x64 /codepage:65001 /utf8output @bridgeReferences /main:GpmBridgeTests /out:build/windows/GpmBridgeTests.exe GpmBridge.cs GpmBridgeTests.cs
    if ($LASTEXITCODE -ne 0) { throw 'Could not compile the GPM toolbar tests.' }
    & ./build/windows/GpmBridgeTests.exe
    if ($LASTEXITCODE -ne 0) { throw 'GPM toolbar tests failed.' }

    $out = (New-Item -ItemType Directory -Force -Path $OutputDir).FullName
    python -X utf8 -m PyInstaller --noconfirm --log-level WARN --distpath $out GPM-Transfer.spec
    if ($LASTEXITCODE -ne 0) { throw 'Could not package GPM Transfer.' }
    $portable = Join-Path $out 'GPM-Transfer.exe'
    if ((Get-Item -LiteralPath $portable).VersionInfo.ProductVersion -ne $version) { throw 'EXE version mismatch.' }
    $probe = Start-Process -FilePath $portable -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
    if ($probe.ExitCode -ne 0) { throw "Packaged self-test failed with exit code $($probe.ExitCode)." }
    Copy-Item -LiteralPath 'HUONG_DAN.txt','THIRD_PARTY_NOTICES.txt' -Destination $out -Force

    if (!$PortableOnly) {
        $compiler = Get-InstallerCompiler
        & $compiler /V2 /INPUTCHARSET UTF8 "/DVERSION=$version" "/DOUTPUT=$out" installer.nsi
        if ($LASTEXITCODE -ne 0) { throw 'Could not create Windows installer.' }
    }
    Get-ChildItem -LiteralPath $out | Select-Object FullName,Length
} finally {
    Pop-Location
}

