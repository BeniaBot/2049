# Build an interim version (not a release) from a clean copy of HEAD, with the
# standalone pilot packed in. The version is stamped in the copy only.
#   powershell -File tools\build_interim.ps1 -Version 1.8.9 -OutName build_v189i
param([string]$Version = "1.8.9", [string]$OutName = "build_interim",
      [string]$Pilot = "")
$ErrorActionPreference = 'Continue'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root $OutName
$src = Join-Path $out 'src'
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
Remove-Item $out -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $src | Out-Null
Push-Location $root
git archive --format=zip -o "$out\src.zip" HEAD          # a pipe would mangle the bytes in PowerShell 5
Pop-Location
Expand-Archive "$out\src.zip" -DestinationPath $src -Force
if (-not $Pilot) { $Pilot = Join-Path $root '2049 Pilot.exe' }
if (Test-Path $Pilot) { Copy-Item $Pilot (Join-Path $src '2049 Pilot.exe') -Force } else { Write-Warning "no pilot: $Pilot" }
$py = Join-Path $src '2049.py'
$t = [IO.File]::ReadAllText($py)
$t = $t -replace 'APP_VERSION = "[0-9.]+"', "APP_VERSION = `"$Version`""
[IO.File]::WriteAllText($py, $t)
$iss = Join-Path $src 'installer.iss'
$t = [IO.File]::ReadAllText($iss)
$t = $t -replace '#define MyAppVersion "[0-9.]+"', "#define MyAppVersion `"$Version`""
[IO.File]::WriteAllText($iss, $t)
$work = Join-Path $out 'work'
New-Item -ItemType Directory -Force $work | Out-Null
$verfile = Join-Path $work 'version.txt'
& python (Join-Path $root 'tools\version_file.py') $py $verfile | Out-Null
$a = @('-m','PyInstaller','--noconfirm','--onefile','--windowed','--name','2049','--exclude-module','numpy',
       '--icon',"$src\icon.ico",'--version-file',$verfile,
       '--add-binary',"$src\engine2049.dll;.",
       '--add-data',"$src\Rubik-Bold.ttf;.",'--add-data',"$src\Rubik-Medium.ttf;.",
       '--add-data',"$src\DejaVuSans.ttf;.",'--add-data',"$src\DejaVuSans-Bold.ttf;.",
       '--add-data',"$src\icon.ico;.",'--add-data',"$src\icon_64.png;.",
       '--add-data',"$src\icon_256.png;.",'--add-data',"$src\avatar.png;.",'--add-data',"$src\pilot_icon.png;.",'--add-data',"$src\article.html;.",
       '--distpath',"$src\dist",'--workpath',$work,'--specpath',$work)
# Start-Process joins its arguments with spaces and quotes nothing: the space in the name needs quotes
if (Test-Path "$src\article_en.html") { $a += @('--add-data',"$src\article_en.html;.") }   # not in older releases
if (Test-Path "$src\2049 Pilot.exe") { $a += @('--add-binary',"`"$src\2049 Pilot.exe;.`"") }
$a += $py
$log = Join-Path $out 'pyinstaller.log'
$p = Start-Process python -ArgumentList $a -NoNewWindow -Wait -PassThru -RedirectStandardError $log
if ($p.ExitCode -ne 0) { throw "PyInstaller failed (see $log)" }
Push-Location $src
& $iscc /Q installer.iss
$rc = $LASTEXITCODE
Pop-Location
if ($rc -ne 0) { throw "Inno Setup failed" }
Copy-Item "$src\dist\2049.exe" $out -Force
Copy-Item "$src\Output\2049_Setup.exe" $out -Force
Get-ChildItem $out -Filter *.exe | Select-Object Name, Length, @{n='sha';e={(Get-FileHash $_.FullName).Hash.Substring(0,12)}}
