# Build the release pair used by the update tests:
#   A = this tree (version as in 2049.py)            -> build_v018\A\{2049.exe, 2049_Setup.exe}
#   B = the same tree stamped as a newer version      -> build_v018\B\{...}
# Nothing here is published; it only feeds tools\vm\guest_update_test.ps1.
# -OnlyThisTree -OutName X: just this tree, into X\new (a release build).
param([string]$NewVersion = "0.18.1", [string]$OutName = "build_v018", [switch]$OnlyThisTree)
$ErrorActionPreference = 'Continue'   # PyInstaller logs to stderr; 5.1 would treat it as errors
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root $OutName
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"

function Build([string]$src, [string]$dest) {
  New-Item -ItemType Directory -Force $dest | Out-Null
  $work = Join-Path $dest 'work'
  New-Item -ItemType Directory -Force $work | Out-Null
  $verfile = Join-Path $work 'version.txt'          # Properties > Details: name, version, publisher
  & python (Join-Path $root 'tools\version_file.py') (Join-Path $src '2049.py') $verfile | Out-Null
  $args = @('-m','PyInstaller','--noconfirm','--onefile','--windowed','--name','2049','--exclude-module','numpy',
            '--icon',"$src\icon.ico",'--version-file',$verfile,
            '--add-binary',"$src\engine2049.dll;.",
            '--add-data',"$src\Rubik-Bold.ttf;.",'--add-data',"$src\Rubik-Medium.ttf;.",
            '--add-data',"$src\DejaVuSans.ttf;.",'--add-data',"$src\DejaVuSans-Bold.ttf;.",
            '--add-data',"$src\icon.ico;.",'--add-data',"$src\icon_64.png;.",
            '--add-data',"$src\icon_256.png;.",'--add-data',"$src\avatar.png;.",'--add-data',"$src\pilot_icon.png;.",'--add-data',"$src\article.html;.",
            '--distpath',"$src\dist",'--workpath',$work,'--specpath',$work)
  # the standalone pilot (its own window), packed when it is here
  # Start-Process joins its arguments with spaces and quotes nothing: the space in the name needs quotes
  if (Test-Path "$src\article_en.html") { $args += @('--add-data',"$src\article_en.html;.") }   # not in older releases
  if (Test-Path "$src\2049 Pilot.exe") { $args += @('--add-binary',"`"$src\2049 Pilot.exe;.`"") }
  $args += "$src\2049.py"
  $log = Join-Path $dest 'pyinstaller.log'
  $p = Start-Process python -ArgumentList $args -NoNewWindow -Wait -PassThru -RedirectStandardError $log
  if ($p.ExitCode -ne 0) { throw "PyInstaller failed for $src (see $log)" }
  Push-Location $src
  & $iscc /Q installer.iss
  $rc = $LASTEXITCODE
  Pop-Location
  if ($rc -ne 0) { throw "Inno Setup failed for $src" }
  Copy-Item "$src\dist\2049.exe" $dest -Force
  Copy-Item "$src\Output\2049_Setup.exe" $dest -Force
}

if ($OnlyThisTree) {
  Build $root (Join-Path $out 'new')
  Get-ChildItem (Join-Path $out 'new') -Filter *.exe |
    Select-Object Name, Length, @{n='sha';e={(Get-FileHash $_.FullName).Hash.Substring(0,12)}}
  return
}

"== A (this tree)"
Build $root (Join-Path $out 'A')

"== B ($NewVersion)"
$bsrc = Join-Path $out 'B_src'
Remove-Item $bsrc -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $bsrc | Out-Null
Get-ChildItem $root -File | Where-Object { $_.Extension -in '.py','.ttf','.ico','.png','.iss','.txt','.dll' } |
  Copy-Item -Destination $bsrc
$py = Join-Path $bsrc '2049.py'
(Get-Content $py -Raw -Encoding UTF8) -replace 'APP_VERSION = "[0-9.]+"', "APP_VERSION = `"$NewVersion`"" |
  Set-Content $py -Encoding UTF8 -NoNewline
$iss = Join-Path $bsrc 'installer.iss'
(Get-Content $iss -Raw) -replace '#define MyAppVersion "[0-9.]+"', "#define MyAppVersion `"$NewVersion`"" |
  Set-Content $iss -NoNewline
Build $bsrc (Join-Path $out 'B')

Get-ChildItem (Join-Path $out 'A'), (Join-Path $out 'B') -Filter *.exe |
  Select-Object @{n='file';e={$_.Directory.Name + '\' + $_.Name}}, Length,
                @{n='sha';e={(Get-FileHash $_.FullName).Hash.Substring(0,12)}}
