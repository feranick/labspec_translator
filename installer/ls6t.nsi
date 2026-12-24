; ls6t.nsi - the Windows installer of labspec-translator (ls6t). Built by installer/build_installer.py:
;   makensis /DVERSION=<version> /DSTAGE=<staged files> /DOUTFILE=<setup exe> ls6t.nsi
; STAGE holds python\ (the embeddable Python with every package in Lib\site-packages), bin\ (launchers), docs\,
; examples\. Per-machine install (an administrator; user-mode brief, step 4): C:\Program Files\ls6t, the facility folder
; C:\ProgramData\ls6t with its permissions, the Start menu for every account, the firewall rule for sessions. A
; per-user install of an older version (%LOCALAPPDATA%\Programs\ls6t) is removed first (its data kept).
; Python does the rest (labspec_translator.winsetup --machine): checks, the facility folder, its permissions, the
; admins, LabSpec scripts, PATH, the installing account's LLM apps.

Unicode true
SetCompressor /SOLID lzma
ManifestDPIAware true

!ifndef VERSION
  !error "VERSION is not defined: build with installer/build_installer.py"
!endif
!ifndef STAGE
  !error "STAGE is not defined: build with installer/build_installer.py"
!endif
!ifndef OUTFILE
  !define OUTFILE "ls6t-setup-${VERSION}.exe"
!endif
; the staged files, with the separator of the computer that builds (makensis for Windows wants backslashes)
!ifdef NSIS_WIN32_MAKENSIS
  !define STAGEFILES "${STAGE}\*"
!else
  !define STAGEFILES "${STAGE}/*"
!endif

!define APP "ls6t"
!define APPNAME "labspec-translator (ls6t)"
!define PUBLISHER "Nicola Ferralis"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\ls6t"
!define PY "$INSTDIR\python\python.exe"
!define SESSION_PORT 8643
!define FWRULE "ls6t session"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$PROGRAMFILES64\ls6t"
InstallDirRegKey HKLM "Software\ls6t" "InstallDir"
RequestExecutionLevel admin
BrandingText "${APPNAME} ${VERSION}"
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
!include "x64.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"
!include "Sections.nsh"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This installs ls6t, which lets an LLM app (the Claude desktop app or Claude Code, ChatGPT / Codex, Gemini CLI, Cursor, GitHub Copilot, Windsurf or LM Studio) run Raman measurements on a HORIBA instrument through LabSpec 6, while the operator watches and can stop it at any time.$\r$\n$\r$\nIt is installed for every Windows account on this PC (an administrator installs it): a private Python and the ls6t commands in Program Files, and the shared facility folder C:\ProgramData\ls6t (the instrument's profile, learned data, the LabSpec scripts, the policy and the usage log). Each person starts a session at the PC (Start > ls6t > ls6t session) and pairs their own chat with it; the admin page (ls6t admin) says who may do what. A per-user ls6t from an older version is replaced (its data are kept and copied into the facility folder).$\r$\n$\r$\nThe update ends ls6t's own processes itself: a measurement in progress is stopped first (as ls6t cancel does), then the ls6t servers the LLM apps started (here or over SSH) are ended; nothing else is touched. Reopen the LLM apps afterwards (Claude: right-click its tray icon, Quit, then start it again) so they use the new version. LabSpec can stay open: a running ls6t bridge is ended cleanly, and you start ls6t_bridge.vbs again in LabSpec yourself after the installation (the installer cannot start it). LabSpec need not be restarted."
!define MUI_COMPONENTSPAGE_SMALLDESC
!define MUI_FINISHPAGE_TITLE "ls6t is installed"
!define MUI_FINISHPAGE_TEXT "Next steps (ADMIN_GUIDE.md):$\r$\n$\r$\n1. In LabSpec 6: Processing > Scripts, start ls6t_bridge.vbs from C:\ProgramData\ls6t\vbs (add it first if it is not listed; every account uses the same one). If an ls6t bridge was running, the installer has ended it: start it again now.$\r$\n2. Open the admin page (Start > ls6t > ls6t admin) to allow accounts and set the limits: nobody but the admins can use the Raman until then.$\r$\n3. Users connect from their own computers: USER_GUIDE.md (the Claude desktop extension from the release)."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open the LabSpec scripts folder"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenScripts
!define MUI_FINISHPAGE_SHOWREADME ""
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Show the installation guide"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION OpenGuide
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
Page custom AdminsPage AdminsLeave
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
; the finish page's third option (FinishShow / FinishLeave below): prompts to try
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE FinishLeave
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; ------------------------------------------------------------------------------------------------ helpers

; The finish page has room for MUI's two options only: a third checkbox goes under them at the same spacing, with
; their font and background ("Show prompts to try"), checked. Its state is kept in $PromptsWanted (on every click and
; when the page is left), and docs\PROMPTS.html opens in .onGUIEnd, after the window has closed: 2026-11-23 it did not
; open from the page's leave function. When MUI's checkboxes cannot be measured, it goes at a fixed place.
Var PromptsBox
Var PromptsWanted
Var InstallDone
Var AdminsList
Var AdminsBox

; the admins (every tool, e.g. their SSH logins from their own computers: the brief's "admin access over SSH for
; named accounts"): the installing account always; more here, or /ADMINS=DOMAIN\a;DOMAIN\b for silent installs
Function AdminsPage
  !insertmacro MUI_HEADER_TEXT "Admins" "Who gets every ls6t tool (the people who run this PC)"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ReadEnvStr $1 USERNAME
  ReadEnvStr $2 USERDOMAIN
  ${NSD_CreateLabel} 0 0 100% 52u "Your account ($2\$1) is an admin. Add other accounts that should have every tool, for example over SSH from their own computers, separated by ';' (DOMAIN\user, as whoami prints it). Everyone else is a user: what they may run is set on the admin page.$\r$\n$\r$\nAdmins already in the policy are kept."
  Pop $0
  ${NSD_CreateText} 0 60u 100% 12u "$AdminsList"
  Pop $AdminsBox
  nsDialogs::Show
FunctionEnd

Function AdminsLeave
  ${NSD_GetText} $AdminsBox $AdminsList
FunctionEnd

Function FinishShow
  StrCpy $PromptsWanted "1"
  System::Call '*(i 0, i 0, i 0, i 0) p .r1'
  System::Call '*(i 0, i 0, i 0, i 0) p .r2'
  System::Call 'user32::GetWindowRect(p $mui.FinishPage.Run, p r1)'
  System::Call 'user32::GetWindowRect(p $mui.FinishPage.ShowReadme, p r2)'
  System::Call 'user32::MapWindowPoints(p 0, p $mui.FinishPage, p r1, i 2)'
  System::Call 'user32::MapWindowPoints(p 0, p $mui.FinishPage, p r2, i 2)'
  System::Call '*$1(i .r3, i .r4, i, i)'
  System::Call '*$2(i .r5, i .r6, i .r7, i .r8)'
  System::Free $1
  System::Free $2
  IntOp $9 $6 - $4                ; the spacing between MUI's two checkboxes
  IntOp $9 $6 + $9                ; the top of the third
  IntOp $7 $7 - $5                ; its width
  IntOp $8 $8 - $6                ; its height
  ${If} $8 > 4
  ${AndIf} $7 > 40
  ${AndIf} $9 > $6
    ${NSD_CreateCheckbox} $5 $9 $7 $8 "Show prompts to try (first steps and advanced)"
  ${Else}
    ${NSD_CreateCheckbox} 120u 170u 195u 10u "Show prompts to try (first steps and advanced)"
  ${EndIf}
  Pop $PromptsBox
  ${If} $PromptsBox == "error"
    StrCpy $PromptsWanted "0"
    Return
  ${EndIf}
  SetCtlColors $PromptsBox "" "${MUI_BGCOLOR}"
  SendMessage $mui.FinishPage.ShowReadme ${WM_GETFONT} 0 0 $0
  ${If} $0 <> 0
    SendMessage $PromptsBox ${WM_SETFONT} $0 1
  ${EndIf}
  ${NSD_Check} $PromptsBox
  ${NSD_OnClick} $PromptsBox PromptsClick
FunctionEnd

Function PromptsClick
  Pop $0                          ; the control
  ${NSD_GetState} $PromptsBox $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $PromptsWanted "1"
  ${Else}
    StrCpy $PromptsWanted "0"
  ${EndIf}
FunctionEnd

Function FinishLeave
  ${If} $PromptsBox != ""
  ${AndIf} $PromptsBox != "error"
    ${NSD_GetState} $PromptsBox $0
    ${If} $0 == ${BST_CHECKED}
      StrCpy $PromptsWanted "1"
    ${Else}
      StrCpy $PromptsWanted "0"
    ${EndIf}
  ${EndIf}
FunctionEnd

; Opens a file with its default program through Explorer, a process of its own: ExecShell from the installer, which
; exits right after, showed nothing (2026-11-23: the prompts page "tried to open" and no browser appeared)
!macro OpenWithExplorer path
  ${If} ${FileExists} "${path}"
    Exec '"$WINDIR\explorer.exe" "${path}"'
  ${EndIf}
!macroend

Function OpenGuide
  !insertmacro OpenWithExplorer "$INSTDIR\docs\INSTALL.html"
FunctionEnd

Function .onGUIEnd
  ${If} $InstallDone == "1"
  ${AndIf} $PromptsWanted == "1"
    !insertmacro OpenWithExplorer "$INSTDIR\docs\PROMPTS.html"
  ${EndIf}
FunctionEnd

; ls6t's own processes ended before the files are replaced (Nicola, 2026-12-01: the setup waited until every app
; that had started ls6t was found and quit, over SSH too): a running request is stopped first as `ls6t cancel` does,
; then every process of THIS installation's Python is ended (installer\ls6t-end.ps1, shipped here so it works when
; updating from a version without it). Nothing else is touched.
!macro EndLs6tIn dir
  InitPluginsDir
  File "/oname=$PLUGINSDIR\ls6t-end.ps1" "ls6t-end.ps1"
  ${If} ${FileExists} "${dir}\python\python.exe"
    DetailPrint "Ending ls6t's processes from ${dir}, every account's (a session is ended and recorded first, a running request stopped as ls6t cancel does)"
    nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\ls6t-end.ps1" -InstDir "${dir}" -FacilityDir "$APPDATA\ls6t"'
    Pop $0
    DetailPrint "ls6t-end.ps1: exit code $0 (0: none left)"
  ${EndIf}
!macroend
!define EndLs6t "!insertmacro EndLs6tIn $INSTDIR"

; Python (or a measurement started by ls6t) still running from this folder: its files cannot be replaced
!macro WaitUnlocked
  ${Do}
    ${IfNot} ${FileExists} "$INSTDIR\python\python.exe"
      ${ExitDo}
    ${EndIf}
    ClearErrors
    FileOpen $0 "$INSTDIR\python\python.exe" a
    ${IfNot} ${Errors}
      FileClose $0
      ${ExitDo}
    ${EndIf}
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "An ls6t process from $INSTDIR could not be ended by the installer.$\r$\n$\r$\nEnd it (Task Manager: python.exe from $INSTDIR\python), or quit the app that started it, then press Retry." /SD IDCANCEL IDRETRY +2
    Abort "ls6t is still running: nothing was changed."
  ${Loop}
!macroend

Function OpenScripts
  Exec '"$WINDIR\explorer.exe" "$APPDATA\ls6t\vbs"'     ; a folder; $APPDATA is ProgramData (SetShellVarContext all)
FunctionEnd

; a per-user install of an older version (%LOCALAPPDATA%\Programs\ls6t, HKCU): its processes ended, then removed
; with its own uninstaller (its LLM app entries and PATH entry go with it; this install adds them back with its own
; Python). Its data (%USERPROFILE%\ls6t, the results) are kept; the facility step copies them into ProgramData.
Function RemovePerUser
  ReadRegStr $R5 HKCU "Software\ls6t" "InstallDir"
  ${If} $R5 == ""
  ${OrIf} $R5 == $INSTDIR
    Return
  ${EndIf}
  ${If} ${FileExists} "$R5\uninstall.exe"
    DetailPrint "Removing the per-user ls6t in $R5 (its profile and results are kept)"
    !insertmacro EndLs6tIn $R5
    ExecWait '"$R5\uninstall.exe" /S _?=$R5' $0
    DetailPrint "its uninstaller: exit code $0"
    Delete "$R5\uninstall.exe"
    RMDir /r "$R5\python"
    RMDir /r "$R5\bin"
    RMDir "$R5"
  ${EndIf}
  DeleteRegKey HKCU "Software\ls6t"
  DeleteRegKey HKCU "${UNINSTKEY}"
  SetShellVarContext current
  Delete "$SMSTARTUP\ls6t browser panel.lnk"
  Delete "$SMSTARTUP\ls6t panel (network).lnk"
  RMDir /r "$SMPROGRAMS\ls6t"
  SetShellVarContext all
FunctionEnd

; only Administrators may open (and see) a shortcut
!macro AdminsOnly lnk
  nsExec::ExecToLog 'icacls "${lnk}" /inheritance:r /grant:r *S-1-5-32-544:F *S-1-5-18:F'
  Pop $0
!macroend

; ------------------------------------------------------------------------------------------------ sections

Section "ls6t (required)" SecCore
  SectionIn RO
  Call RemovePerUser
  ${EndLs6t}
  !insertmacro WaitUnlocked
  Delete "$SMSTARTUP\ls6t browser panel.lnk"        ; every account's Startup: not used by the per-machine install
  Delete "$SMSTARTUP\ls6t panel (network).lnk"
  SetOutPath "$INSTDIR"
  DetailPrint "Removing the previous version's program files (your profile and results are kept)"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\bin"
  RMDir /r "$INSTDIR\docs"
  RMDir /r "$INSTDIR\examples"
  File /r "${STAGEFILES}"
  ; Shared all-users folder for offline ScienceScripts .h5 Raman libraries: readable by every account,
  ; writable by Administrators/SYSTEM only; kept on upgrade and uninstall.
  CreateDirectory "$APPDATA\ls6t\libraries"
  nsExec::Exec 'icacls "$APPDATA\ls6t\libraries" /inheritance:r /grant:r *S-1-5-32-544:(OI)(CI)F *S-1-5-18:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX'
  Pop $0
  nsExec::Exec 'icacls "$APPDATA\ls6t\libraries\*" /reset /T /C /Q'
  Pop $0
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKLM "Software\ls6t" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "Software\ls6t" "Version" "${VERSION}"
  WriteRegStr HKLM "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKLM "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKLM "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINSTKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKLM "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegStr HKLM "${UNINSTKEY}" "URLInfoAbout" "https://github.com/feranick/labspec_translator"
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKLM "${UNINSTKEY}" "EstimatedSize" "$0"
SectionEnd

SectionGroup /e "Connect ls6t to the LLM apps found" SecApps
  Section /o "Claude desktop app" SecClaude
  SectionEnd
  Section /o "ChatGPT desktop app / Codex" SecCodex
  SectionEnd
  Section /o "Gemini CLI" SecGemini
  SectionEnd
  Section /o "Cursor" SecCursor
  SectionEnd
  Section /o "Claude Code" SecClaudeCode
  SectionEnd
  Section /o "GitHub Copilot (VS Code, Visual Studio, Copilot CLI)" SecCopilot
  SectionEnd
  Section /o "Windsurf" SecWindsurf
  SectionEnd
  Section /o "LM Studio (local models)" SecLMStudio
  SectionEnd
  Section /o "LM Studio Bionic (the agent app)" SecBionic
  SectionEnd
  Section /o "Also the simulator (ls6t-sim, to practise)" SecSim
  SectionEnd
SectionGroupEnd

Section "Add ls6t to PATH" SecPath
SectionEnd

Section "Start menu for every account" SecMenu
  ; every account (SetShellVarContext all in .onInit): ls6t session and the panels for all; ls6t admin and Uninstall
  ; for Administrators only (their shortcuts' permissions)
  RMDir /r "$SMPROGRAMS\ls6t"
  CreateDirectory "$SMPROGRAMS\ls6t"
  CreateShortcut "$SMPROGRAMS\ls6t\ls6t PowerShell.lnk" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" \
    '-NoExit -NoLogo -ExecutionPolicy Bypass -File "$INSTDIR\bin\ls6t-shell.ps1"' "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" 0
  ; a facility session (`ls6t session`): the window with the line to type in the chat and the panel; pythonw
  SetOutPath "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\ls6t\ls6t session.lnk" "$INSTDIR\python\pythonw.exe" \
    '-m labspec_translator.cli session' "$INSTDIR\python\pythonw.exe" 0 SW_SHOWNORMAL "" \
    "A Raman session for your Windows account: the line to type in your chat, the panel, End session"
  ; the browser panel on this PC (`ls6t panel --web`): its console window, minimized, keeps it running
  SetOutPath "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\ls6t\ls6t panel.lnk" "$INSTDIR\bin\ls6t.cmd" 'panel --web' \
    "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED "" \
    "The operator panel in a web browser: the instrument and the request live, STOP, the operator's questions"
  ; the read-only status panel (`ls6t ui`)
  SetOutPath "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\ls6t\ls6t status panel.lnk" "$INSTDIR\python\pythonw.exe" \
    '-m labspec_translator.cli ui' "$INSTDIR\python\pythonw.exe" 0 SW_SHOWNORMAL "" \
    "The Raman's state: the bridge, who holds the instrument, the set-up, the latest spectrum (read only)"
  ; the newest spectrum, live, in labt's view window (`ls6t view`: readout, zoom, marks, peaks; files only)
  SetOutPath "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\ls6t\ls6t view.lnk" "$INSTDIR\python\pythonw.exe" \
    '-m labspec_translator.cli view' "$INSTDIR\python\pythonw.exe" 0 SW_SHOWNORMAL "" \
    "The newest spectrum, live: readout, zoom, marks with their differences, peaks above a threshold"
  CreateShortcut "$SMPROGRAMS\ls6t\LabSpec scripts (ls6t).lnk" "$APPDATA\ls6t\vbs"
  CreateShortcut "$SMPROGRAMS\ls6t\ls6t guides.lnk" "$INSTDIR\docs"
  CreateShortcut "$SMPROGRAMS\ls6t\Prompts to try.lnk" "$INSTDIR\docs\PROMPTS.html"
  ; the admin page, elevated (it writes the policy): Administrators only
  CreateShortcut "$SMPROGRAMS\ls6t\ls6t admin.lnk" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" \
    `-NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath '$INSTDIR\bin\ls6t.cmd' -ArgumentList 'admin' -Verb RunAs"` \
    "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED "" \
    "The admin page: who may use the Raman and how, sessions, usage (as Administrator)"
  !insertmacro AdminsOnly "$SMPROGRAMS\ls6t\ls6t admin.lnk"
  CreateShortcut "$SMPROGRAMS\ls6t\Uninstall ls6t.lnk" "$INSTDIR\uninstall.exe"
  !insertmacro AdminsOnly "$SMPROGRAMS\ls6t\Uninstall ls6t.lnk"
SectionEnd

; ls6t session on the common desktop (Public Desktop: SetShellVarContext all in .onInit), so every account that logs
; on finds it there (labt 2026.12.15.4, as the template's installer). The uninstaller removes it.
Section "Session on every account's desktop" SecDesktop
  SetOutPath "$INSTDIR"
  CreateShortcut "$DESKTOP\ls6t session.lnk" "$INSTDIR\python\pythonw.exe" \
    '-m labspec_translator.cli session' "$INSTDIR\python\pythonw.exe" 0 SW_SHOWNORMAL "" \
    "A Raman session for your Windows account: the line to type in your chat, the panel, End session"
SectionEnd

Section "Allow sessions through the Windows firewall (port ${SESSION_PORT})" SecFirewall
  ; users' chats reach their session on this port, on every network category (labt 2026.12.18.2: a rule for domain
  ; and private networks never applied on a PC whose network Windows calls Public), tied to this setup's Python
  ; (pythonw.exe: the shortcuts; python.exe: `ls6t session` or `ls6t panel` in a console), whose earlier inbound rules
  ; go first: a Cancel on Windows' own question about it adds a block rule, which wins over an allow rule; a rule for
  ; the program keeps Windows from asking again. The same commands as the admin page's (tls.firewall_commands).
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\pythonw.exe"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\python.exe"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="${FWRULE}"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall add rule name="${FWRULE}" dir=in action=allow program="$INSTDIR\python\pythonw.exe" protocol=TCP localport=${SESSION_PORT} profile=any'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall add rule name="${FWRULE}" dir=in action=allow program="$INSTDIR\python\python.exe" protocol=TCP localport=${SESSION_PORT} profile=any'
  Pop $0
  DetailPrint "firewall rule '${FWRULE}' (TCP ${SESSION_PORT}, every network, this setup's Python): exit code $0"
SectionEnd

Section "-setup" SecSetup
  StrCpy $1 "--compile"
  ${If} ${SectionIsSelected} ${SecClaude}
    StrCpy $1 "$1 --claude"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecCodex}
    StrCpy $1 "$1 --codex"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecGemini}
    StrCpy $1 "$1 --gemini"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecCursor}
    StrCpy $1 "$1 --cursor"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecClaudeCode}
    StrCpy $1 "$1 --claudecode"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecCopilot}
    StrCpy $1 "$1 --copilot"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecWindsurf}
    StrCpy $1 "$1 --windsurf"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecLMStudio}
    StrCpy $1 "$1 --lmstudio"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecBionic}
    StrCpy $1 "$1 --bionic"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecSim}
    StrCpy $1 "$1 --sim"
  ${EndIf}
  ${If} ${SectionIsSelected} ${SecPath}
    StrCpy $1 "$1 --path"
  ${EndIf}
  StrCpy $1 '$1 --machine --admins "$AdminsList"'
  DetailPrint "Setting up (checks, precompiling, the facility folder and its permissions, LabSpec scripts, PATH, LLM apps): this takes a minute or two"
  nsExec::ExecToLog '"${PY}" -m labspec_translator.winsetup install $1'
  Pop $0
  ${If} $0 == "1"
    MessageBox MB_OK|MB_ICONSTOP "The setup check failed: see the details above and $INSTDIR\install.log." /SD IDOK
    Abort "Setup check failed"
  ${ElseIf} $0 == "2"
    MessageBox MB_OK|MB_ICONEXCLAMATION "ls6t is installed, with warnings: see the details above (also in $INSTDIR\install.log)." /SD IDOK
  ${ElseIf} $0 != "0"
    MessageBox MB_OK|MB_ICONSTOP "The setup step could not run ($0): see $INSTDIR\install.log." /SD IDOK
    Abort "Setup step failed"
  ${EndIf}
  StrCpy $InstallDone "1"         ; .onGUIEnd opens the prompts only after an installation that went through
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore} "The ls6t commands, the session server, the MCP server, a private Python with every package and the guides in Program Files; the facility folder C:\ProgramData\ls6t (profile, learned data, LabSpec scripts, libraries, policy, usage) with its permissions."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecApps} "For YOUR account (an admin's, on this PC): adds the 'ls6t' MCP server to the apps ticked (each file is backed up first). Users connect from their own computers instead (USER_GUIDE.md). Later: ls6t connect."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecClaude} "Claude desktop app: claude_desktop_config.json, where the app reads it (Microsoft Store builds: %LOCALAPPDATA%\Claude-Data\claude_...). Quit Claude (tray icon > Quit) before installing: it rewrites the file when it quits."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCodex} "ChatGPT desktop app, Codex CLI and Codex IDE extension (they share %USERPROFILE%\.codex\config.toml)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCursor} "Cursor (its agent and chat, every project): %USERPROFILE%\.cursor\mcp.json."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecClaudeCode} "Claude Code (terminal and IDE extensions), every project: %USERPROFILE%\.claude.json. End Claude Code sessions before installing: it rewrites the file while it runs."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCopilot} "GitHub Copilot's agent in VS Code and Visual Studio, and Copilot CLI: %USERPROFILE%\.copilot\mcp-config.json."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecWindsurf} "Windsurf (Cascade): %USERPROFILE%\.codeium\windsurf\mcp_config.json."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecLMStudio} "LM Studio, with models running on this PC (nothing leaves it): %USERPROFILE%\.lmstudio\mcp.json. Small local models follow long instructions less reliably."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecBionic} "LM Studio Bionic keeps its own MCP list (%USERPROFILE%\.lmstudio\apps\bionic\.internal\ng-mcp.json), not LM Studio's mcp.json. The ls6t skill (how to run studies) goes to %USERPROFILE%\.lmstudio\skills\ls6t\SKILL.md. Quit Bionic before installing; start it once first if it never ran."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecGemini} "Gemini CLI: %USERPROFILE%\.gemini\settings.json. (The Gemini app and ChatGPT on the web take only internet servers and cannot use ls6t.)"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecPath} "For every account: any new PowerShell window (and an SSH login) runs ls6t, ls6t-mcp and ls6t-typelib."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMenu} "Start menu for every account: ls6t session, ls6t panel, the ls6t status panel, ls6t view (the newest spectrum, live), ls6t PowerShell, the LabSpec scripts folder, the guides; for Administrators only: ls6t admin, Uninstall."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "ls6t session on the common desktop (Public Desktop): every account that logs on to this PC sees it. Removed by the uninstaller."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecFirewall} "The inbound rule '${FWRULE}', TCP ${SESSION_PORT} on every network (domain, private and public), for this setup's Python only; its earlier rules (a block left by a Cancel) are deleted first. Users' chats reach their session there. Removed by the uninstaller."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecSim} "Also adds 'ls6t-sim' to the apps ticked: the same tools on the built-in simulator (results in $PROFILE\ls6t_sim_runs)."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

;------------------------------------------------------------------------------------------------- choosing the apps

; ticks the apps found on this PC (the same checks as labspec_translator.clients.detect). From the command line
; (/S installs), /CLAUDE /CODEX /GEMINI /CURSOR /CLAUDECODE /COPILOT /WINDSURF /LMSTUDIO /BIONIC /SIM choose instead, and /NOAPPS connects none.
; /ADMINS=DOMAIN\a;DOMAIN\b: more admins (the installing account always is one).
!macro TickIf sec
  ${If} $R9 == "1"
    !insertmacro SelectSection ${sec}
  ${EndIf}
!macroend

!macro FoundGlob pattern
  FindFirst $R7 $R8 "${pattern}"
  ${If} $R8 != ""
    StrCpy $R9 "1"
  ${EndIf}
  FindClose $R7
!macroend

!macro FoundExe exe
  ClearErrors
  SearchPath $R7 "${exe}"
  ${IfNot} ${Errors}
    StrCpy $R9 "1"
  ${EndIf}
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "ls6t needs 64-bit Windows (10 or 11)." /SD IDOK
    Abort
  ${EndIf}
  SetShellVarContext all          ; the Start menu and ProgramData ($APPDATA) of every account
  SetRegView 64
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/ADMINS=" $AdminsList
  ${If} ${Errors}
    StrCpy $AdminsList ""
  ${EndIf}
  StrCpy $R1 "0"
  ClearErrors
  ${GetOptions} $R0 "/CLAUDE" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecClaude}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/CODEX" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecCodex}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/GEMINI" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecGemini}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/CURSOR" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecCursor}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/CLAUDECODE" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecClaudeCode}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/COPILOT" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecCopilot}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/WINDSURF" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecWindsurf}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/LMSTUDIO" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecLMStudio}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/BIONIC" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
    !insertmacro SelectSection ${SecBionic}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/NOAPPS" $R2
  ${IfNot} ${Errors}
    StrCpy $R1 "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/SIM" $R2
  ${IfNot} ${Errors}
    !insertmacro SelectSection ${SecSim}
  ${EndIf}
  ${If} $R1 == "1"
    Return
  ${EndIf}
  ; the apps of the installing account: $APPDATA and $LOCALAPPDATA are its own here (every account's after)
  SetShellVarContext current
  ; Claude desktop app
  StrCpy $R9 "0"
  ${If} ${FileExists} "$APPDATA\Claude\*.*"
  ${OrIf} ${FileExists} "$LOCALAPPDATA\AnthropicClaude\*.*"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundGlob "$LOCALAPPDATA\Packages\Claude_*"
  !insertmacro FoundGlob "$LOCALAPPDATA\Packages\AnthropicPBC.Claude_*"
  !insertmacro FoundGlob "$LOCALAPPDATA\Claude-Data\claude_*"
  !insertmacro TickIf ${SecClaude}
  ; ChatGPT desktop app / Codex
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.codex\*.*"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundGlob "$LOCALAPPDATA\Packages\OpenAI.ChatGPT*"
  !insertmacro FoundGlob "$LOCALAPPDATA\Packages\OpenAI.Codex*"
  !insertmacro FoundExe "codex.cmd"
  !insertmacro FoundExe "codex.exe"
  !insertmacro TickIf ${SecCodex}
  ; Gemini CLI
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.gemini\*.*"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundExe "gemini.cmd"
  !insertmacro FoundExe "gemini.exe"
  !insertmacro TickIf ${SecGemini}
  ; Cursor
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.cursor\*.*"
  ${OrIf} ${FileExists} "$LOCALAPPDATA\Programs\cursor\Cursor.exe"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundExe "cursor.cmd"
  !insertmacro TickIf ${SecCursor}
  ; Claude Code
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.claude.json"
  ${OrIf} ${FileExists} "$PROFILE\.claude\*.*"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundExe "claude.exe"
  !insertmacro FoundExe "claude.cmd"
  !insertmacro TickIf ${SecClaudeCode}
  ; GitHub Copilot
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.copilot\*.*"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundGlob "$PROFILE\.vscode\extensions\github.copilot*"
  !insertmacro FoundExe "copilot.cmd"
  !insertmacro FoundExe "copilot.exe"
  !insertmacro TickIf ${SecCopilot}
  ; Windsurf
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.codeium\windsurf\*.*"
  ${OrIf} ${FileExists} "$LOCALAPPDATA\Programs\Windsurf\*.*"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundExe "windsurf.cmd"
  !insertmacro TickIf ${SecWindsurf}
  ; LM Studio
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.lmstudio\*.*"
  ${OrIf} ${FileExists} "$LOCALAPPDATA\Programs\LM Studio\*.*"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro FoundExe "lms.exe"
  !insertmacro TickIf ${SecLMStudio}
  ; LM Studio Bionic (its own MCP list)
  StrCpy $R9 "0"
  ${If} ${FileExists} "$PROFILE\.lmstudio\apps\bionic\*.*"
  ${OrIf} ${FileExists} "$PROGRAMFILES64\Bionic\Bionic.exe"
  ${OrIf} ${FileExists} "$LOCALAPPDATA\Programs\Bionic\Bionic.exe"
    StrCpy $R9 "1"
  ${EndIf}
  !insertmacro TickIf ${SecBionic}
  SetShellVarContext all
FunctionEnd

; ------------------------------------------------------------------------------------------------ uninstall

Function un.onInit
  SetShellVarContext all
  SetRegView 64
FunctionEnd

Section "Uninstall"
  ${EndLs6t}
  !insertmacro WaitUnlocked
  ${If} ${FileExists} "${PY}"
    DetailPrint "Removing the PATH entries and this account's ls6t entries of the LLM apps"
    nsExec::ExecToLog '"${PY}" -m labspec_translator.winsetup uninstall --machine'
    Pop $0
  ${EndIf}
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="${FWRULE}"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\pythonw.exe"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\python.exe"'
  Pop $0
  RMDir /r "$SMPROGRAMS\ls6t"
  Delete "$DESKTOP\ls6t session.lnk"
  Delete "$SMSTARTUP\ls6t browser panel.lnk"
  Delete "$SMSTARTUP\ls6t panel (network).lnk"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\bin"
  RMDir /r "$INSTDIR\docs"
  RMDir /r "$INSTDIR\examples"
  Delete "$INSTDIR\install.log"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKLM "${UNINSTKEY}"
  DeleteRegKey HKLM "Software\ls6t"
  DetailPrint "Kept: the facility folder $APPDATA\ls6t (profile, learned data, LabSpec scripts, libraries, policy, usage) and every account's results."
SectionEnd
