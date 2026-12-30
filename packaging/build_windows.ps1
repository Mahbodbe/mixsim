# MixSim Phase 5.3: Windows Self-Contained Package Builder
# Produces build/dist/MixSim-win64/ (plus .zip, and installer .exe if Inno Setup ISCC is present).
# Usage:
#   .\packaging\build_windows.ps1
#   .\packaging\build_windows.ps1 -BundleVerilator -VerilatorDir "D:\Program-Files\verilator\oss-cad-suite"
#   .\packaging\build_windows.ps1 -SkipBuild

param(
    [string]$BuildDir = "build",
    [string]$OutDir = "build\dist\MixSim-win64",
    [string]$NgspiceBinDir = "C:\tools\msys64\mingw64\bin",
    [string]$NgspicePrefix = "C:\tools\msys64\mingw64",
    [string]$VerilatorDir = "D:\Program-Files\verilator\oss-cad-suite",
    [switch]$SkipBuild,
    [switch]$BundleVerilator,
    [switch]$BundleMinGW
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    if (-not $SkipBuild) {
        cmake -S . -B $BuildDir -G Ninja -DCMAKE_BUILD_TYPE=Release
        if ($LASTEXITCODE -ne 0) { throw "CMake configure failed" }
        cmake --build $BuildDir --target mixsim-cli mixsim
        if ($LASTEXITCODE -ne 0) { throw "CMake build failed" }
    }

    $Stage = Resolve-Path -LiteralPath (New-Item -ItemType Directory -Force -Path $OutDir)
    Get-ChildItem -Force -Path $Stage | Remove-Item -Recurse -Force

    cmake --install $BuildDir --prefix $Stage
    if ($LASTEXITCODE -ne 0) { throw "CMake install failed" }

    $BinDir = Join-Path $Stage "bin"
    New-Item -ItemType Directory -Force -Path $BinDir | Out-Null

    # Bundle libngspice + required MinGW runtime DLLs (transitive closure via objdump if available).
    $BaseDlls = @("libngspice-0.dll")
    $SearchDirs = @($NgspiceBinDir)
    $Gxx = Get-Command g++ -ErrorAction SilentlyContinue
    if ($Gxx) {
        $GxxBin = Split-Path -Parent $Gxx.Source
        if ($GxxBin -and ($SearchDirs -notcontains $GxxBin)) { $SearchDirs += $GxxBin }
    }
    $FallbackRuntime = @(
        "libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll",
        "libgomp-1.dll", "libfftw3-3.dll", "libomp.dll", "libiconv-2.dll",
        "libintl-8.dll", "zlib1.dll", "libreadline8.dll", "libtermcap-0.dll",
        "libncursesw6.dll", "libhistory8.dll"
    )
    function Find-Dll($name) {
        foreach ($dir in $SearchDirs) {
            $cand = Join-Path $dir $name
            if (Test-Path $cand) { return $cand }
        }
        return $null
    }
    if (Test-Path $NgspiceBinDir) {
        $Objdump = Get-Command objdump -ErrorAction SilentlyContinue
        $Seen = New-Object System.Collections.Generic.HashSet[string] ([StringComparer]::OrdinalIgnoreCase)
        $Queue = New-Object System.Collections.Generic.Queue[string]
        foreach ($exe in @("mixsim-cli.exe", "mixsim.exe")) {
            $p = Join-Path $BinDir $exe
            if (Test-Path $p) { $Queue.Enqueue($p) }
        }
        foreach ($d in $BaseDlls) {
            $p = Find-Dll $d
            if ($p) {
                Copy-Item $p $BinDir -Force
                $Seen.Add($d) | Out-Null
                $Queue.Enqueue((Join-Path $BinDir $d))
            }
        }
        if ($Objdump) {
            while ($Queue.Count -gt 0) {
                $cur = $Queue.Dequeue()
                $lines = & $Objdump.Source -p $cur 2>$null | Select-String "DLL Name:"
                foreach ($m in $lines) {
                    $dll = ($m.Line -split "DLL Name:")[1].Trim()
                    if ($Seen.Contains($dll)) { continue }
                    $src = Find-Dll $dll
                    if ($src) {
                        Copy-Item $src $BinDir -Force
                        $Seen.Add($dll) | Out-Null
                        $Queue.Enqueue((Join-Path $BinDir $dll))
                    }
                }
            }
        } else {
            foreach ($d in $FallbackRuntime) {
                $src = Find-Dll $d
                if ($src) { Copy-Item $src $BinDir -Force }
            }
        }
    } else {
        Write-Warning "NgspiceBinDir not found: $NgspiceBinDir (DLLs not bundled)"
    }

    # Optional: bundle minimal Verilator (only verilator_bin.exe + its DLLs + share/verilator/include).
    # Avoids copying 850+ MB of unrelated oss-cad-suite binaries (yosys, nextpnr, etc.).
    if ($BundleVerilator -and (Test-Path $VerilatorDir)) {
        $VBinSrc = Join-Path $VerilatorDir "bin"
        $VBinDst = Join-Path $Stage "verilator\bin"
        $VShareSrc = Join-Path $VerilatorDir "share\verilator"
        $VShareDst = Join-Path $Stage "verilator\share\verilator"
        New-Item -ItemType Directory -Force -Path $VBinDst, $VShareDst | Out-Null

        $VbExe = Join-Path $VBinSrc "verilator_bin.exe"
        if (Test-Path $VbExe) {
            Copy-Item $VbExe $VBinDst -Force
            $Objdump = Get-Command objdump -ErrorAction SilentlyContinue
            if ($Objdump) {
                $VSeen = New-Object System.Collections.Generic.HashSet[string] ([StringComparer]::OrdinalIgnoreCase)
                $VQueue = New-Object System.Collections.Generic.Queue[string]
                $VQueue.Enqueue((Join-Path $VBinDst "verilator_bin.exe"))
                while ($VQueue.Count -gt 0) {
                    $cur = $VQueue.Dequeue()
                    $lines = & $Objdump.Source -p $cur 2>$null | Select-String "DLL Name:"
                    foreach ($m in $lines) {
                        $dll = ($m.Line -split "DLL Name:")[1].Trim()
                        if ($VSeen.Contains($dll)) { continue }
                        $cand = Join-Path $VBinSrc $dll
                        if (-not (Test-Path $cand)) { $cand = Find-Dll $dll }
                        if ($cand -and (Test-Path $cand)) {
                            Copy-Item $cand $VBinDst -Force
                            $VSeen.Add($dll) | Out-Null
                            $VQueue.Enqueue((Join-Path $VBinDst $dll))
                        }
                    }
                }
            } else {
                $Pth = Join-Path $VBinSrc "libwinpthread-1.dll"
                if (-not (Test-Path $Pth)) { $Pth = Find-Dll "libwinpthread-1.dll" }
                if ($Pth) { Copy-Item $Pth $VBinDst -Force }
            }
        } else {
            Write-Warning "verilator_bin.exe not found in $VBinSrc"
        }

        $VIncSrc = Join-Path $VShareSrc "include"
        if (Test-Path $VIncSrc) {
            Copy-Item $VIncSrc (Join-Path $VShareDst "include") -Recurse -Force
        }
        foreach ($meta in @("verilator-config.cmake", "verilator-config-version.cmake")) {
            $mp = Join-Path $VShareSrc $meta
            if (Test-Path $mp) { Copy-Item $mp $VShareDst -Force }
        }
    }

    # Optional: bundle MinGW-w64 C++ toolchain (auto-detected from g++.exe on PATH).
    if ($BundleMinGW) {
        $MinGwSrc = $null
        if ($Gxx) {
            $GxxRoot = Split-Path -Parent (Split-Path -Parent $Gxx.Source)
            if (Test-Path (Join-Path $GxxRoot "bin\g++.exe")) { $MinGwSrc = $GxxRoot }
        }
        if (-not $MinGwSrc -and (Test-Path (Join-Path $NgspicePrefix "bin\g++.exe"))) {
            $MinGwSrc = $NgspicePrefix
        }
        if ($MinGwSrc) {
            $MOut = Join-Path $Stage "mingw64"
            Copy-Item $MinGwSrc $MOut -Recurse -Force
        } else {
            Write-Warning "No MinGW-w64 toolchain with g++.exe found to bundle."
        }
    }

    # Self-contained launcher setting PATH and SPICE_SCRIPTS cleanly.
    $Launcher = @'
@echo off
setlocal
set "MIXSIM_ROOT=%~dp0"
if "%MIXSIM_ROOT:~-1%"=="\" set "MIXSIM_ROOT=%MIXSIM_ROOT:~0,-1%"
set "PATH=%MIXSIM_ROOT%\bin;%MIXSIM_ROOT%\verilator\bin;%MIXSIM_ROOT%\mingw64\bin;%PATH%"
if exist "%MIXSIM_ROOT%\share\ngspice\scripts" set "SPICE_SCRIPTS=%MIXSIM_ROOT%\share\ngspice\scripts"
if exist "%MIXSIM_ROOT%\verilator\share\verilator" set "VERILATOR_ROOT=%MIXSIM_ROOT%\verilator\share\verilator"
python "%MIXSIM_ROOT%\gui\schematic_editor.py" %*
'@
    [System.IO.File]::WriteAllText((Join-Path $Stage "MixSim.bat"), $Launcher, (New-Object System.Text.UTF8Encoding $false))

    # Produce portable zip archive alongside staged folder.
    $ZipPath = "$($Stage.Path).zip"
    if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
    Compress-Archive -Path "$($Stage.Path)\*" -DestinationPath $ZipPath -CompressionLevel Optimal
    Write-Host "Packaged Windows portable bundle: $Stage"
    Write-Host "Created archive: $ZipPath"

    # Build installer EXE if Inno Setup ISCC is installed.
    $Iscc = Get-Command iscc -ErrorAction SilentlyContinue
    if ($Iscc) {
        & $Iscc.Source "/DSourceDir=$($Stage.Path)" "packaging\mixsim.iss"
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup build failed" }
    } else {
        Write-Host "Inno Setup (iscc) not found; skipping .exe installer (run packaging\mixsim.iss with Inno Setup to build it)."
    }
} finally {
    Pop-Location
}
