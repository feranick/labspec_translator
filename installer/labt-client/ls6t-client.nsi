; labt-client setup template 1
; The Windows installer of labt-client for a facility user's own computer: labt's entry for any instrument, or one
; instrument's entry (a translator's own setup). Built by lab_translator.build_client --setup:
;   makensis /DVERSION=<a.b.c.d> /DEXE=<built program> /DOUTFILE=<setup.exe> [/DTOOL=dsxt /DTITLE="..."]
;            [/DLABT=<labt version>] <this file>
; A translator keeps its own copy (python -m lab_translator.build_client init --tool <tool> writes
; installer/<tool>-client.nsi) and may change its texts; the first line says which template it came from, and the
; builder warns when labt's template is newer.
;
; It installs one file for this Windows account only (no administrator rights): labt-client.exe (any instrument) or
; labt-client-<tool>.exe (one instrument), each in its own folder with its own uninstaller, so instruments' setups
; never replace or remove each other's. Then it adds the entry (labt, or <tool>) to every chat app it finds (ChatGPT
; desktop / Codex, Gemini CLI, Cursor, Claude Code, Copilot, Windsurf, LM Studio, LM Studio Bionic). Claude desktop:
; the .mcpb of the same release. Not an instrument PC's installer: this one never touches an instrument.

Unicode true
SetCompressor /SOLID lzma
ManifestDPIAware true

!ifndef VERSION
  !error "VERSION is not defined"
!endif
!ifndef EXE
  !error "EXE is not defined: the built labt-client program"
!endif
!ifdef TOOL
  !define APPNAME "labt-client-${TOOL}"
  !ifndef TITLE
    !define TITLE "${TOOL}"
  !endif
  !define ENTRY "${TOOL}"
  !define FORWHAT "for ${TITLE}"
!else
  !define APPNAME "labt-client"
  !define ENTRY "labt"
  !define FORWHAT "for any facility instrument (one at a time)"
!endif
!ifndef LABT
  !define LABT "${VERSION}"
!endif
!ifndef OUTFILE
  !define OUTFILE "${APPNAME}-setup.exe"
!endif
!ifndef PUBLISHER
  !define PUBLISHER "Nicola Ferralis"
!endif

!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPNAME}"
!define EXENAME "${APPNAME}.exe"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APPNAME}"
InstallDirRegKey HKCU "Software\${APPNAME}" "InstallDir"
RequestExecutionLevel user
BrandingText "${APPNAME} ${VERSION} (labt ${LABT})"
ShowInstDetails show
ShowUninstDetails show

VIProductVersion "${VERSION}"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "${APPNAME} installer"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "LegalCopyright" "MIT license"

!include "MUI2.nsh"
!include "LogicLib.nsh"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This connects your chat apps ${FORWHAT}: you then use it from your own chat, after starting a session at its PC.$\r$\n$\r$\nIt installs one program for your Windows account (no administrator rights, nothing else needed) and adds the entry '${ENTRY}' to the chat apps it finds: ChatGPT desktop / Codex, Gemini CLI, Cursor, Claude Code, Copilot, Windsurf, LM Studio, LM Studio Bionic. For the Claude desktop app, install ${APPNAME}.mcpb instead.$\r$\n$\r$\nQuit those chat apps now: they read their settings when they start."
!define MUI_FINISHPAGE_TITLE "${APPNAME} is installed"
!define MUI_FINISHPAGE_TEXT "Open your chat app again and start a new chat.$\r$\n$\r$\nThen, at the instrument's PC, start its session and type the line its window shows in the chat, or scan its QR code.$\r$\n$\r$\nTo add it to an app installed later: run this installer again."

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Section "-program" SecProgram
  ; a chat app may be running the client: it cannot be replaced while it runs (the app starts it again when reopened)
  nsExec::Exec 'taskkill /F /IM ${EXENAME}'
  Pop $0
  Sleep 500
  SetOutPath "$INSTDIR"
  File "/oname=${EXENAME}" "${EXE}"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\${APPNAME}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
SectionEnd

Section "-entry" SecEntry
  DetailPrint "Adding the entry ${ENTRY} to your chat apps:"
  nsExec::ExecToLog '"$INSTDIR\${EXENAME}" install --no-copy'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Some apps were not changed (above, with the reason); the others are done."
  ${EndIf}
SectionEnd

Section "Uninstall"
  nsExec::ExecToLog '"$INSTDIR\${EXENAME}" uninstall'
  Pop $0
!ifndef TOOL
  ; the entries labt-client's setup added for each instrument before 2026.12.09.26, where they still run this program
  ; (an instrument's own setup's entry of the same name is left: --if-mine)
  nsExec::ExecToLog '"$INSTDIR\${EXENAME}" uninstall --name ls6t --if-mine'
  Pop $0
  nsExec::ExecToLog '"$INSTDIR\${EXENAME}" uninstall --name phnt --if-mine'
  Pop $0
  nsExec::ExecToLog '"$INSTDIR\${EXENAME}" uninstall --name dsxt --if-mine'
  Pop $0
!endif
  nsExec::Exec 'taskkill /F /IM ${EXENAME}'
  Pop $0
  Sleep 500
  Delete "$INSTDIR\${EXENAME}"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\${APPNAME}"
  ; ~\.labt-client (each entry's token and the PCs' fingerprints) is kept: it is the user's
SectionEnd
