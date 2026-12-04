; ls6t-client.nsi - the ls6t client for a user's Windows computer (as phnt's client setup, phnt 2026.12.03.16):
; the single executable (no Node.js needed), per user (no administrator), then its own `install`, which adds the
; 'ls6t-raman' entry to the chat apps found (ChatGPT / Codex, Gemini CLI, LM Studio and Bionic, Claude Code, Cursor).
; The Claude desktop app has its one-click extension instead (ls6t-client.mcpb).
;   makensis -DVERSION=<version> -DEXE=<ls6t-client-windows-x64.exe> -DOUTFILE=<ls6t-client-setup.exe> ls6t-client.nsi
; (-D works with makensis on every OS; /D only on Windows.) Built by installer/build_client_exe.py --setup.

Unicode true
SetCompressor /SOLID lzma
ManifestDPIAware true

!ifndef VERSION
  !error "VERSION is not defined"
!endif
!ifndef EXE
  !error "EXE (the single executable) is not defined"
!endif
!ifndef OUTFILE
  !define OUTFILE "ls6t-client-setup.exe"
!endif

!define APPNAME "ls6t client (XploRA Raman)"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\ls6t-client"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\ls6t-client"
InstallDirRegKey HKCU "Software\ls6t-client" "InstallDir"
RequestExecutionLevel user
BrandingText "${APPNAME} ${VERSION}"
ShowInstDetails show
ShowUninstDetails show

!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This installs the ls6t client, which connects your chat app to a session on the shared XploRA Raman (ls6t): the person at the Raman starts 'ls6t session' and types the line its window shows into the chat.$\r$\n$\r$\nIt is installed for your Windows account only (no administrator), with nothing else needed (no Node.js, no Python), and adds 'ls6t-raman' to the chat apps found: ChatGPT / Codex, Gemini CLI, LM Studio and LM Studio Bionic, Claude Code, Cursor. For the Claude desktop app use its one-click extension (ls6t-client.mcpb) instead.$\r$\n$\r$\nQuit those chat apps before you go on: some write their settings again when they quit."
!define MUI_FINISHPAGE_TITLE "The ls6t client is installed"
!define MUI_FINISHPAGE_TEXT "Open the chat apps again: the ls6t tools appear in a new chat.$\r$\n$\r$\nThen, at the Raman, start a session (Start > ls6t > ls6t session) and type 'Connect to the Raman:' followed by the line its window shows (USER_GUIDE.md, section 3).$\r$\n$\r$\nAn app installed later: run the setup again."

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "The ls6t client needs 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "ls6t client" SecMain
  SectionIn RO
  ; a chat app running the old client holds the file: ended first (ours only, by its name)
  nsExec::ExecToLog 'taskkill /F /IM ls6t-client.exe'
  Pop $0
  SetOutPath "$INSTDIR"
  File "/oname=ls6t-client.exe" "${EXE}"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\ls6t-client" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\ls6t-client" "Version" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "Nicola Ferralis"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegStr HKCU "${UNINSTKEY}" "URLInfoAbout" "https://github.com/feranick/labspec_translator"
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  ; the client's own install: its lines (app by app) appear in the details
  DetailPrint "Adding 'ls6t-raman' to the chat apps found"
  nsExec::ExecToLog '"$INSTDIR\ls6t-client.exe" install --no-copy'
  Pop $0
  ${If} $0 != "0"
    MessageBox MB_OK|MB_ICONEXCLAMATION "Some chat apps were not changed: see the details above (a settings file that is not plain JSON is left as it is)." /SD IDOK
  ${EndIf}
SectionEnd

Section "Uninstall"
  nsExec::ExecToLog 'taskkill /F /IM ls6t-client.exe'
  Pop $0
  ${If} ${FileExists} "$INSTDIR\ls6t-client.exe"
    DetailPrint "Removing 'ls6t-raman' from the chat apps"
    nsExec::ExecToLog '"$INSTDIR\ls6t-client.exe" uninstall'
    Pop $0
  ${EndIf}
  Delete "$INSTDIR\ls6t-client.exe"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\ls6t-client"
  DetailPrint "Kept: %USERPROFILE%\.ls6t-client (the session's token and the PCs' fingerprints)."
SectionEnd
