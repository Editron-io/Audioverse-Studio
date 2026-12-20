# Windows build

The source is deliberately lightweight. A Windows machine is required to produce and test the final native Windows executable because PyInstaller does not cross-compile a Windows binary from Linux.

1. Install Python 3.11+ on Windows.
2. Put Windows `ffmpeg.exe`, `ffprobe.exe`, and `ffplay.exe` in `tools/`. `ffplay.exe` powers the in-app generated-audio Listen/Stop preview.
3. Run `build/build_windows.bat`.
4. The portable build appears in `dist/AudioVerse/`.
5. If NSIS is installed at `%ProgramFiles(x86)%\NSIS\makensis.exe`, `installer/AudioVerse_Setup.exe` is also generated.
6. For Edge TTS, the build installs the `edge-tts` Python package into the PyInstaller environment.

The GitHub Actions workflow in `.github/workflows/windows-build.yml` performs the same build on a Windows runner and uploads both the portable folder and installer as artifacts.
