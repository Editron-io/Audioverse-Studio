Unicode True
!define ROOT "${__FILEDIR__}\.."
Name "AudioVerse"
OutFile "${ROOT}\installer\AudioVerse_Setup.exe"
InstallDir "$PROGRAMFILES64\AudioVerse"
RequestExecutionLevel admin

Page directory
Page instfiles

Section "Install"
  SetOutPath "$INSTDIR"
  File /r "${ROOT}\dist\AudioVerse\*"
  CreateDirectory "$SMPROGRAMS\AudioVerse"
  CreateShortcut "$SMPROGRAMS\AudioVerse\AudioVerse.lnk" "$INSTDIR\AudioVerse.exe"
  CreateShortcut "$DESKTOP\AudioVerse.lnk" "$INSTDIR\AudioVerse.exe"
SectionEnd

Section "Uninstall"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
SectionEnd
