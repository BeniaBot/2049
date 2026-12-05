@echo off
REM ============================================================
REM  Build 2049 into a single standalone offline .exe (Windows)
REM ============================================================
REM  One-time: install Python 3.9+ from python.org (tick "Add to PATH")
REM  Then just double-click this file. The exe appears in  dist\
REM ============================================================

echo Installing dependencies (if needed)...
python -m pip install --upgrade pygame python-bidi pyinstaller

echo.
echo Building 2049.exe ...
REM  numpy is excluded on purpose: the game no longer needs it, and it
REM  made the one-file exe ~3x bigger and much slower to start.
python tools\version_file.py 2049.py version_info.txt
REM  The standalone pilot (its own window), packed when it is here
set "PILOT="
if exist "2049 Pilot.exe" set PILOT=--add-binary "2049 Pilot.exe;."
pyinstaller --onefile --windowed --name "2049" --exclude-module numpy ^
  --icon "icon.ico" --version-file version_info.txt ^
  --add-binary "engine2049.dll;." ^
  %PILOT% ^
  --add-data "Rubik-Bold.ttf;." ^
  --add-data "Rubik-Medium.ttf;." ^
  --add-data "DejaVuSans.ttf;." ^
  --add-data "DejaVuSans-Bold.ttf;." ^
  --add-data "icon.ico;." ^
  --add-data "icon_64.png;." ^
  --add-data "icon_256.png;." ^
  --add-data "avatar.png;." ^
  --add-data "article.html;." ^
  2049.py

echo.
echo ============================================================
echo  DONE!  Your standalone game is here:
echo         dist\2049.exe
echo.
echo  The custom 2049 icon shows on the exe and in the taskbar.
echo  Fully offline, needs nothing else installed.
echo  Settings + high score are saved under
echo         %%APPDATA%%\2049\
echo  so they survive even if you move or delete the exe.
echo ============================================================
pause
