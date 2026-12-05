@echo off
setlocal
pushd "%~dp0"
title Build VODShrink.exe

echo ============================================
echo   VOD Shrink - build the Windows program
echo ============================================
echo.

set PY=python
where python >nul 2>&1
if errorlevel 1 set PY=py
%PY% --version >nul 2>&1
if errorlevel 1 goto nopython

if not exist vodshrink_gui.py goto nosource

echo Step 1 of 3: installing PyInstaller (needs internet)...
%PY% -m pip install --upgrade pyinstaller
if errorlevel 1 goto nopip

set HAVEFF=0
if exist ffmpeg.exe if exist ffprobe.exe set HAVEFF=1
set BUNDLE=0
if "%HAVEFF%"=="0" goto build

echo.
echo ffmpeg.exe and ffprobe.exe were found next to this file. How should they be packaged?
echo   [S] Side by side - small VODShrink.exe that starts fast, ffmpeg files copied next to it. Recommended.
echo   [B] Bundled - ONE single file of about 200 MB, but it starts slower every time.
choice /c SB /n /m "Press S or B: "
if errorlevel 2 set BUNDLE=1

:build
echo.
echo Step 2 of 3: building VODShrink.exe (this takes a minute or two)...
set OPTS=--noconsole --onefile --clean --noconfirm --name VODShrink --hidden-import winreg --hidden-import ctypes.wintypes
if "%BUNDLE%"=="1" set OPTS=%OPTS% --add-binary "ffmpeg.exe;." --add-binary "ffprobe.exe;."
%PY% -m PyInstaller %OPTS% vodshrink_gui.py
if errorlevel 1 goto failed

echo.
echo Step 3 of 3: finishing up...
if "%HAVEFF%"=="1" if "%BUNDLE%"=="0" copy /y ffmpeg.exe dist\ >nul
if "%HAVEFF%"=="1" if "%BUNDLE%"=="0" copy /y ffprobe.exe dist\ >nul

echo.
echo ============================================
echo   DONE.  Your program is here:
echo   %CD%\dist\VODShrink.exe
echo ============================================
if "%HAVEFF%"=="0" echo.
if "%HAVEFF%"=="0" echo NOTE: ffmpeg.exe and ffprobe.exe were not next to this file. Put them in the same folder
if "%HAVEFF%"=="0" echo as VODShrink.exe before running it, or install ffmpeg so it is on your PATH.
if "%HAVEFF%"=="1" if "%BUNDLE%"=="0" echo Keep ffmpeg.exe and ffprobe.exe in the same folder as VODShrink.exe.
echo.
pause
exit /b 0

:nopython
echo Python was not found. Install it from python.org and tick "Add python.exe to PATH", then run this again.
goto end
:nosource
echo vodshrink_gui.py must be in the same folder as this file.
goto end
:nopip
echo Could not install PyInstaller. Check your internet connection and try again.
goto end
:failed
echo The build failed. Scroll up to see the error message.
:end
echo.
pause
exit /b 1
