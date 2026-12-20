@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

echo [1/6] Installing Python dependencies...
py -3 -m pip install --upgrade pip
if errorlevel 1 exit /b 1
py -3 -m pip install -r requirements.txt
if errorlevel 1 exit /b 1

echo [2/6] Preparing FFmpeg...
if not exist tools mkdir tools
if not exist tools\ffmpeg.exe (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile '%TEMP%\audioverse_ffmpeg.zip'"
  if errorlevel 1 exit /b 1
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Force '%TEMP%\audioverse_ffmpeg.zip' '%TEMP%\audioverse_ffmpeg'"
  for /r "%TEMP%\audioverse_ffmpeg" %%F in (ffmpeg.exe) do if not exist tools\ffmpeg.exe copy /Y "%%F" tools\ffmpeg.exe >nul
  for /r "%TEMP%\audioverse_ffmpeg" %%F in (ffprobe.exe) do if not exist tools\ffprobe.exe copy /Y "%%F" tools\ffprobe.exe >nul
  for /r "%TEMP%\audioverse_ffmpeg" %%F in (ffplay.exe) do if not exist tools\ffplay.exe copy /Y "%%F" tools\ffplay.exe >nul
)
if not exist tools\ffmpeg.exe (
  echo ERROR: ffmpeg.exe was not found.
  exit /b 1
)
if not exist tools\ffprobe.exe (
  echo ERROR: ffprobe.exe was not found.
  exit /b 1
)
if not exist tools\ffplay.exe (
  echo ERROR: ffplay.exe was not found.
  exit /b 1
)

echo [3/6] Running tests...
py -3 tests\test_utils.py
if errorlevel 1 exit /b 1
py -3 -m compileall -q app run.py
if errorlevel 1 exit /b 1

echo [4/6] Building Windows application...
if exist dist rmdir /s /q dist
if exist build\pyinstaller rmdir /s /q build\pyinstaller
py -3 -m PyInstaller --noconfirm --clean --onedir --windowed --name AudioVerse --icon assets\audioverse.ico --add-data "assets\audioverse_icon.png;assets" run.py
if errorlevel 1 exit /b 1
copy /Y tools\ffmpeg.exe dist\AudioVerse\ffmpeg.exe >nul
copy /Y tools\ffprobe.exe dist\AudioVerse\ffprobe.exe >nul
copy /Y tools\ffplay.exe dist\AudioVerse\ffplay.exe >nul

echo [5/6] Building installer...
if not exist installer mkdir installer
if exist installer\AudioVerse_Setup.exe del /q installer\AudioVerse_Setup.exe
where makensis >nul 2>&1
if errorlevel 1 (
  echo NSIS is not installed. Portable build is still available in dist\AudioVerse.
) else (
  makensis build\installer.nsi
  if errorlevel 1 exit /b 1
)

echo [6/6] Done.
echo Portable app: %CD%\dist\AudioVerse\AudioVerse.exe
if exist installer\AudioVerse_Setup.exe echo Installer: %CD%\installer\AudioVerse_Setup.exe
exit /b 0
