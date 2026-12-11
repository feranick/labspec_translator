' ---------------------------------------------------------------------------------------------------------------
' bridge_main.vbs - the ls6t bridge loop (protocol 1). Version: @@VERSION@@
'
' Watches LS6T_BRIDGE_DIR\inbox for <seq>.cmd files written by ls6t, runs the lowest one, writes LS6T_BRIDGE_DIR\outbox\
' <seq>.res, and rewrites LS6T_BRIDGE_DIR\heartbeat.txt about once a second. Only the verbs below exist: the bridge never
' runs code it receives.
'
' The operator stays in charge:
'   - a small window says ls6t is in control; closing it stops the acquisition or move in progress and HALTS the
'     bridge (it refuses commands until ls6t asks to resume and the operator answers Yes);
'   - LabSpec's own stop button for scripts, where LabSpec has one, ends the bridge (this XploRA's LabSpec shows
'     none: ls6t ends it with its 'quit' command, `instrument end_bridge`);
'   - cancelling an acquisition in LabSpec counts as an operator stop.
' ---------------------------------------------------------------------------------------------------------------

Const POLL_MS = 100
Dim gNoId                 ' Empty: GetMotorStatus by the motor's name (HORIBA's scripts pass an unset MoveID)
Dim gHaltPopup            ' the window open is the halted one (closing it ends the bridge)
Dim gCmdT0                ' when the bridge took up the current command (Timer)
gHaltPopup = False
Dim gBlocking             ' the motor while a blocking MoveMotor runs (written in the heartbeat beforehand)
Dim gBlockingS            ' the longest it may take, s (0: the default for a blocking move)
Dim gAccountVersion       ' the ls6t version installed for the account running the bridge, when it differs
Dim gLastAcqEnd           ' when the last acquisition's spectrum was written (Timer; -1: none yet)
gLastAcqEnd = -1
Dim gTplTest              ' LabSpec's Template TEST_TEMPLATE at start: is the template plugin there (AutoExposure)
Dim gLabSpecStarted, gLabSpecPid, gBridgeStarted   ' LabSpec's process start and id (WMI), the bridge's own start
gLabSpecStarted = ""
gLabSpecPid = ""
gBridgeStarted = Year(Now) & "-" & Right("0" & Month(Now), 2) & "-" & Right("0" & Day(Now), 2) & " " & _
                 Right("0" & Hour(Now), 2) & ":" & Right("0" & Minute(Now), 2) & ":" & Right("0" & Second(Now), 2)
Dim gMoveN                ' MoveMotor calls since this bridge started (1: its first; TESTING T3.16, a slow first move)
gMoveN = 0
gBlocking = ""

Dim gInbox, gOutbox, gHb, gStopFlag, gHalted, gQuit, gLastBeat, gLastPopup, gPopupOpen, gViews, gStoppedBy
Dim gAnswerBy
Dim gVerb, gSeq, gLastSeq, gChunk
Dim gLaserOpen, gLaserT0, gLaserS, gLaserMotor, gLaserOldMode, gLaserOffLabel, gLaserBy
Dim gHoldOn, gHoldMotor, gHoldOldMode, gHoldOldIdx, gHoldT0, gHoldMaxS   ' the shutter held open across spectra
Dim gHoldIdleS, gLastCmdEnd   ' released by the bridge itself when no command came for gHoldIdleS (a lost release)
Dim gHoldLabel, gHoldLastWhy   ' the shutter's label while held; why the last hold ended
gHoldIdleS = 60
gLastCmdEnd = Timer
' the commands that keep it held (runner.HOLD_VERBS lists the same): spectra, LabSpec's own map and the guided loop,
' stage and motor moves, the live view, saving data, quick reads
' The live view keeps it: its crash (2026-11-24) was MapEx's axes passed as a Variant, with the shutter automatic too;
' releasing the hold at each view made the 637.75 nm laser hop at every point (.24.3). If LabSpec froze in a view with
' the shutter held, the heartbeat's shutter_held makes ls6t say the laser may still reach the sample
Const HOLD_VERBS = ",ping,status,acquire,map_native,guide,move_xy,move,view,remove,save,labels,last_error,message,shutter_hold,paint,cursors,"
gHoldOn = False
gHoldLabel = ""
gHoldLastWhy = ""
Dim gShutterWatch, gShutterOff, gShutterSeen   ' a laser_off acquisition: the shutter read back while it runs
Dim gShutterReads, gShutterT0, gShutterFirstS  ' how many reads, and when (s after Acq was called)
gShutterWatch = ""
gShutterReads = 0
gShutterSeen = ""
gLaserOffLabel = "Off"
gLaserBy = "label"
gInbox = LS6T_BRIDGE_DIR & "\inbox"
gOutbox = LS6T_BRIDGE_DIR & "\outbox"
gHb = LS6T_BRIDGE_DIR & "\heartbeat.txt"
gStopFlag = LS6T_BRIDGE_DIR & "\stop.flag"
gHalted = False
gQuit = False
gPopupOpen = False
gLastBeat = Timer - 100
gLastPopup = Timer - 100
gVerb = ""
gSeq = ""
gLastSeq = ""
gLaserOpen = False
gLaserS = 0
gLaserMotor = ""
gLaserOldMode = ""
gChunk = 0
Set gViews = CreateObject("Scripting.Dictionary")

' ---------------------------------------------------------------- heartbeat and operator
Sub Beat(state, force)
    Dim tmp, ts
    If Not force And Elapsed(gLastBeat) < 0.8 Then Exit Sub
    gLastBeat = Timer
    On Error Resume Next
    tmp = gHb & ".tmp"
    Set ts = fso.CreateTextFile(tmp, True, True)
    ts.WriteLine "state=" & state
    ts.WriteLine "verb=" & gVerb
    ts.WriteLine "blocking=" & gBlocking        ' the motor of a blocking LabSpec move in progress: no beats meanwhile
    ' the longest LabSpec may hold the script now (the request's timeout for it), not the time elapsed
    If gBlockingS > 0 Then ts.WriteLine "blocking_allowance_s=" & gBlockingS
    ts.WriteLine "seq=" & gSeq
    ts.WriteLine "protocol=" & LS6T_PROTOCOL
    ts.WriteLine "version=" & LS6T_VERSION
    ts.WriteLine "account=" & LS6T_ACCOUNT
    If gAccountVersion <> "" Then ts.WriteLine "account_version=" & gAccountVersion
    If LS6T_DIR_NOTE <> "" Then ts.WriteLine "note=" & LS6T_DIR_NOTE
    ' the laser shutter held open by ls6t (manual ShutterMode): if the bridge then stops answering, ls6t says the
    ' laser may still reach the sample (2026-11-24: LabSpec froze and crashed during a held map)
    ts.WriteLine "shutter_held=" & Bit(gHoldOn)
    ' LabSpec's own start (WMI, read from inside its session) and the bridge's: ls6t processes in another Windows
    ' session (an MCP server over SSH) cannot list LabSpec's windows and read them here (Nicola, 2026-12-01)
    If gLabSpecStarted <> "" Then ts.WriteLine "labspec_started=" & gLabSpecStarted
    If CStr(gLabSpecPid) <> "" Then ts.WriteLine "labspec_pid=" & gLabSpecPid
    If gBridgeStarted <> "" Then ts.WriteLine "bridge_started=" & gBridgeStarted
    ts.Close
    ' written whole, then put in place (2026.12.10.11); if the move does not land (a reader holding the file so it
    ' cannot be deleted, or an antivirus scanning the new file), the heartbeat is overwritten instead: never left
    ' missing until the next beat, which a running command would take for a bridge that is gone (2026.12.10.12)
    Err.Clear
    If fso.FileExists(gHb) Then fso.DeleteFile gHb, True
    Err.Clear
    fso.MoveFile tmp, gHb
    If Err.Number <> 0 Or Not fso.FileExists(gHb) Then
        Err.Clear
        fso.CopyFile tmp, gHb, True
    End If
    Err.Clear
    On Error GoTo 0
End Sub

' LabSpec's process (the one this script runs in): its start time and id from WMI, once at the bridge's start
Sub ReadLabSpecProcess()
    Dim wmi, procs, p, cd
    On Error Resume Next
    Set wmi = GetObject("winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")
    If Err.Number = 0 Then
        Set procs = wmi.ExecQuery("SELECT ProcessId, CreationDate FROM Win32_Process WHERE Name LIKE 'LabSpec%.exe'")
        If Err.Number = 0 Then
            For Each p In procs
                cd = CStr(p.CreationDate)          ' yyyymmddHHMMSS.ffffff+UUU, local time
                If Len(cd) >= 14 Then
                    gLabSpecStarted = Mid(cd, 1, 4) & "-" & Mid(cd, 5, 2) & "-" & Mid(cd, 7, 2) & " " & _
                                      Mid(cd, 9, 2) & ":" & Mid(cd, 11, 2) & ":" & Mid(cd, 13, 2)
                    gLabSpecPid = p.ProcessId
                    Exit For
                End If
            Next
        End If
    End If
    Err.Clear
    On Error GoTo 0
End Sub

Sub BeatNow()
    If gHalted Then
        Beat "halted", False
    ElseIf gVerb <> "" Then
        Beat "busy", False
    Else
        Beat "idle", False
    End If
End Sub

' The ls6t windows (LabSpec's non-blocking message). Text, then "#<title>#<button>", as HORIBA's own scripts
' title theirs ("...#Standard Mapping: ...#OK"): LabSpec's generic title was "Non blocking" (2026-11-20). No "#"
' in the text itself.
Sub OpenPopup()
    OpenMainPopup False
End Sub

Sub OpenMainPopup(resumed)
    Dim head
    head = "ls6t (labspec-translator) is controlling the instrument."
    If resumed Then head = "ls6t RESUMED: you allowed it, it controls the instrument again (nothing else to answer)."
    On Error Resume Next
    LabSpec.Message head & vbCrLf & vbCrLf & _
                    "Halt = the acquisition or move in progress stops and the bridge waits (it keeps running; " & _
                    "ls6t asks you before going on). It takes effect when LabSpec's current call ends (usually " & _
                    "a second or two); a HALTED window then lets you end the bridge." & vbCrLf & vbCrLf & _
                    "Before using LabSpec's live video buttons, end the bridge (ls6t instrument end-bridge): " & _
                    "LabSpec ends a running script when its video is started or stopped." & _
                    "#ls6t: in control#Halt", LS_MB_NON_BLOCKING
    gPopupOpen = (Err.Number = 0)
    gHaltPopup = False
    Err.Clear
    On Error GoTo 0
End Sub

' Halted (or halting): a window that ends the bridge when closed (2026-11-20: Cancel halted the bridge, its window
' went away, and starting ls6t_bridge.vbs again did nothing: LabSpec runs one script at a time). Opened as soon as
' the closed main window is seen, also during a command, so the operator sees at once that Halt was taken.
Sub OpenHaltedPopup()
    On Error Resume Next
    LabSpec.Message "ls6t is HALTED (or halting: a move or acquisition in progress stops when LabSpec's current " & _
                    "call ends). Nothing new moves or is measured. The bridge still runs." & vbCrLf & vbCrLf & _
                    "End bridge = ends it (then start ls6t_bridge.vbs again when you want ls6t back)." & vbCrLf & _
                    "To go on instead: ls6t instrument resume (LabSpec then asks you)." & _
                    "#ls6t: HALTED#End bridge", LS_MB_NON_BLOCKING
    gPopupOpen = (Err.Number = 0)
    gHaltPopup = gPopupOpen
    Err.Clear
    On Error GoTo 0
End Sub

Sub ClosePopup()
    On Error Resume Next
    If gPopupOpen Then LabSpec.Message "#", LS_MB_NON_BLOCKING
    gPopupOpen = False
    Err.Clear
    On Error GoTo 0
End Sub

' "" if nothing; "operator" (popup closed: halt) or "quit" (LabSpec's stop button)
Function OperatorStop()
    Dim r
    OperatorStop = ""
    If Elapsed(gLastPopup) < 0.4 Then Exit Function
    gLastPopup = Timer
    On Error Resume Next
    r = LabSpec.MessageEx("", LS_MB_STOP)
    If Err.Number = 0 Then
        If CStr(r) = "1" Then
            OperatorStop = "quit"
            Exit Function
        End If
    End If
    Err.Clear
    If gPopupOpen Then
        r = LabSpec.Message("", LS_MB_NON_BLOCKING)
        If Err.Number = 0 Then
            If r = 0 Then
                gPopupOpen = False
                If gHaltPopup Then
                    gHaltPopup = False
                    OperatorStop = "quit"           ' the halted window closed: end the bridge
                Else
                    OperatorStop = "operator"
                End If
            End If
        End If
    End If
    Err.Clear
    On Error GoTo 0
End Function

' "" if the command may go on; "request" (ls6t asked) or "operator". A stop.flag counts only for the command it
' names (seq=...): a flag left from an earlier command is removed.
Function StopRequested()
    Dim o, fl
    StopRequested = ""
    If fso.FileExists(gStopFlag) Then
        On Error Resume Next
        Set fl = ReadKV(gStopFlag)
        fso.DeleteFile gStopFlag, True
        If Err.Number = 0 Then
            If gSeq <> "" And GetP(fl, "seq", "") = gSeq Then StopRequested = "request"
        End If
        Err.Clear
        On Error GoTo 0
        If StopRequested <> "" Then Exit Function
    End If
    o = OperatorStop()
    If o <> "" Then
        gHalted = True
        If o = "quit" Then gQuit = True
        LabSpec.Message "ls6t halted by the operator", LS_MB_STATUS_BAR
        If o = "operator" And Not gPopupOpen Then OpenHaltedPopup     ' at once: Halt was taken
        StopRequested = "operator"
    End If
End Function

Sub Fail(res, msg)
    res("ok") = 0
    If res("error") = "" Then res("error") = msg
End Sub

Function ErrText(what)
    Dim t
    If Err.Number <> 0 Then
        t = what & ": " & Err.Description & " (" & Err.Number & ")"
    Else
        t = what
    End If
    ErrText = t & LabSpecErrorInfo()
End Function

' LabSpec's own last error (GetLastErrorInfo: in the ActiveX type library, not in the 2018 manual), if it has one
Function LabSpecErrorInfo()
    Dim s
    s = LabSpecError()
    LabSpecErrorInfo = ""
    If s <> "" Then LabSpecErrorInfo = " [LabSpec: " & s & "]"
End Function

' The same, bare ("" when LabSpec reports none)
Function LabSpecError()
    Dim v, i, s
    LabSpecError = ""
    On Error Resume Next
    v = LabSpec.GetLastErrorInfo()
    If Err.Number <> 0 Then
        Err.Clear
        Exit Function
    End If
    s = ""
    If IsArray(v) Then
        For i = LBound(v) To UBound(v)
            s = s & " " & CStr(v(i))
        Next
    Else
        s = CStr(v)
    End If
    Err.Clear
    If Trim(s) <> "0" Then LabSpecError = Trim(s)
End Function

' ---------------------------------------------------------------- waiting for motors
' Shared blocking MoveMotor helper: announces the blocking motor in the heartbeat before LabSpec holds the script,
' then clears it on return so ls6t never mistakes a long blocking move for a stuck bridge.
Function BlockingMove(motor, posVal, posName, flags)
    gBlocking = motor
    Beat "busy", True
    BlockingMove = LabSpec.MoveMotor(motor, posVal, posName, flags)
    gBlocking = ""
    Beat "busy", True
End Function

' Shared GetAcqID flush helper: drains earlier results until LabSpec reports -1 (none) or repeats the same id
' three times in a row (2026-11-23). Sets staleId to any persistent positive id so it is never mistaken for the
' new acquisition; when record=True, writes flush_tries and flush_last_id into res.
Sub FlushAcqID(res, ByRef staleId, record)
    Dim r, id, prevId, same
    prevId = "x"
    same = 0
    id = -1
    For r = 1 To 50
        id = LabSpec.GetAcqID()
        If Err.Number <> 0 Then Exit For
        If id = -1 Then Exit For
        If CStr(id) = CStr(prevId) Then
            same = same + 1
            If same >= 2 Then Exit For
        Else
            same = 0
        End If
        prevId = id
        LabSpec.Pause 20
    Next
    If record Then
        res("flush_tries") = r
        res("flush_last_id") = id
    End If
    staleId = -99
    If IsNumeric(id) Then
        If id > 0 Then staleId = id
    End If
End Sub

Function WaitMotor(motor, moveId, tmo, res)
    Dim t0, st, who
    WaitMotor = True
    t0 = Timer
    On Error Resume Next
    Do
        st = LabSpec.GetMotorStatus(motor, moveId)
        If Err.Number <> 0 Then
            Fail res, ErrText("GetMotorStatus " & motor)
            Err.Clear
            WaitMotor = False
            Exit Do
        End If
        If st = 0 Then Exit Do
        VidKeep
        who = StopRequested()
        If who <> "" Then
            If motor <> "" Then LabSpec.MoveMotor motor, 0, "", LS_MOTOR_STOP
            gStoppedBy = who
            WaitMotor = False
            Exit Do
        End If
        If Elapsed(t0) > tmo Then
            If motor <> "" Then LabSpec.MoveMotor motor, 0, "", LS_MOTOR_STOP
            If motor = "" Then
                Fail res, "the motors were still moving after " & tmo & " s"
            Else
                Fail res, "motor " & motor & ": not there after " & tmo & " s"
            End If
            WaitMotor = False
            Exit Do
        End If
        BeatNow
        LabSpec.Pause 50
    Loop
    Err.Clear
    On Error GoTo 0
End Function

' ---------------------------------------------------------------- the laser shutter
' Moved by its position's label (OLConfig: Off / On on the XploRA), then read back. Until 2026-11-23 it was moved by
' value 0 and not checked: a laser_off 'shutter' background then kept 86 % of the Si signal (the beam was not
' blocked). shutter_by 'value' moves it by value 0 / 1 instead (the diagnostic compares both).
Function ShutterTo(shutter, wantOn, cmd, res, tag)
    Dim lab, by, st, t0, v
    ShutterTo = False
    by = GetP(cmd, "shutter_by", "label")
    If wantOn Then
        lab = GetP(cmd, "shutter_on", "On")
    Else
        lab = GetP(cmd, "shutter_off", "Off")
    End If
    If LCase(Replace(shutter, " ", "")) = "laserswitch" Then
        res(tag & "_error") = "ls6t never moves " & shutter
        Exit Function
    End If
    On Error Resume Next
    If by = "value" Then
        If wantOn Then
            LabSpec.MoveMotor shutter, 1, "", LS_MOTOR_VALUE
        Else
            LabSpec.MoveMotor shutter, 0, "", LS_MOTOR_VALUE
        End If
    Else
        LabSpec.MoveMotor shutter, 0, lab, LS_MOTOR_STRING
    End If
    If Err.Number <> 0 Then
        res(tag & "_error") = ErrText("MoveMotor " & shutter)
        Err.Clear
    End If
    t0 = Timer
    Do
        st = LabSpec.GetMotorStatus(shutter, gNoId)
        If Err.Number <> 0 Then
            Err.Clear
            Exit Do
        End If
        If st = 0 Or Elapsed(t0) > 5 Then Exit Do
        LabSpec.Pause 50
    Loop
    Err.Clear
    On Error GoTo 0
    res(tag & "_label") = MotorLabel(shutter)
    v = MotorValue(shutter)
    res(tag & "_value") = v
    res(tag & "_mode") = LSValue(0, "ShutterMode")
    res(tag & "_by") = by
    ShutterTo = (LCase(CStr(res(tag & "_label"))) = LCase(lab))
    If by = "value" And CStr(res(tag & "_label")) = "" And IsNumeric(v) And CStr(v) <> "" Then
        If wantOn Then
            ShutterTo = (CDbl(v) = 1)
        Else
            ShutterTo = (CDbl(v) = 0)
        End If
    End If
End Function

' During a laser_off acquisition: True when the shutter reads back anything but Off (LabSpec opened it)
Function ShutterOpened()
    Dim lab
    ShutterOpened = False
    If gShutterWatch = "" Then Exit Function
    lab = MotorLabel(gShutterWatch)
    ' LabSpec's Acq can hold the script until the spectrum is taken: then these reads only start afterwards (ls6t
    ' compares their times with the acquisition's, TESTING T1.2)
    gShutterReads = gShutterReads + 1
    If gShutterReads = 1 Then gShutterFirstS = Elapsed(gShutterT0)
    If InStr("," & gShutterSeen & ",", "," & lab & ",") = 0 Then
        If gShutterSeen = "" Then
            gShutterSeen = lab
        Else
            gShutterSeen = gShutterSeen & "," & lab
        End If
    End If
    If lab <> "" And LCase(lab) <> LCase(gShutterOff) Then ShutterOpened = True
End Function

Sub RestoreShutterMode(oldMode)
    Dim m
    If CStr(oldMode) = "" Then Exit Sub
    m = oldMode
    On Error Resume Next
    LabSpec.PutValue 0, "ShutterMode", m
    Err.Clear
    On Error GoTo 0
End Sub

' The diagnostic (ls6t instrument shutter-test): read, set (by label or value, in manual mode or not), or set
' LabSpec's ShutterMode, with every read-back
Sub VShutter(cmd, res)
    Dim shutter, action, m
    shutter = GetP(cmd, "motor", "")
    If shutter = "" Then
        Fail res, "shutter: give the motor"
        Exit Sub
    End If
    If MotorSize(shutter) = -1 Then
        Fail res, "motor " & shutter & " is not present"
        Exit Sub
    End If
    action = GetP(cmd, "action", "read")
    res("mode_before") = LSValue(0, "ShutterMode")
    res("label_before") = MotorLabel(shutter)
    res("value_before") = MotorValue(shutter)
    If action = "set" Then
        If GetP(cmd, "manual", "1") = "1" Then
            m = LS_SHUTTER_MANUAL
            On Error Resume Next
            LabSpec.PutValue 0, "ShutterMode", m
            Err.Clear
            On Error GoTo 0
        End If
        res("matches") = Bit(ShutterTo(shutter, GetP(cmd, "state", "off") = "on", cmd, res, "after"))
    ElseIf action = "mode" Then
        m = CLng(ParseNum(GetP(cmd, "mode", "0")))
        On Error Resume Next
        LabSpec.PutValue 0, "ShutterMode", m
        If Err.Number <> 0 Then
            Fail res, ErrText("PutValue ShutterMode")
            Err.Clear
        End If
        On Error GoTo 0
    ElseIf action <> "read" Then
        Fail res, "shutter action: read, set or mode"
        Exit Sub
    End If
    res("mode_after") = LSValue(0, "ShutterMode")
    res("label_after") = MotorLabel(shutter)
    res("value_after") = MotorValue(shutter)
End Sub

' ---------------------------------------------------------------- verbs
Sub VPing(cmd, res)
    res("protocol") = LS6T_PROTOCOL
    res("version") = LS6T_VERSION
    res("account") = LS6T_ACCOUNT
    If gAccountVersion <> "" Then res("account_version") = gAccountVersion
    If LS6T_DIR_NOTE <> "" Then res("dir_note") = LS6T_DIR_NOTE
    res("warmup") = gWarm                     ' each motor's first status at start (s): TESTING T3.16
    res("template_test") = gTplTest
    res("system") = LSValue(0, "SystemName")
End Sub

Sub VStatus(cmd, res)
    Dim v
    res("system") = LSValue(0, "SystemName")
    res("detector_temp_c") = DetectorTemp()
    res("laser_nm") = MotorValue(GetP(cmd, "m_laser", "Laser"))
    res("grating") = MotorValue(GetP(cmd, "m_grating", "Grating"))
    res("filter") = MotorLabel(GetP(cmd, "m_filter", "Filter"))
    res("objective") = MotorLabel(GetP(cmd, "m_objective", "Objective"))
    ' the interlock's shutter, when the profile names one (OLConfig lists 'SafetyShutter'): its label, read only
    If GetP(cmd, "m_safety_shutter", "") <> "" Then res("safety_shutter") = MotorLabel(GetP(cmd, "m_safety_shutter", ""))
    res("hole_um") = MotorValue(GetP(cmd, "m_hole", "Hole"))
    res("slit_um") = MotorValue(GetP(cmd, "m_slit", "Slit"))
    res("x_um") = MotorValue(GetP(cmd, "m_x", "X"))
    res("y_um") = MotorValue(GetP(cmd, "m_y", "Y"))
    res("z_um") = MotorValue(GetP(cmd, "m_z", "Z"))
    ' the stage's absolute position (LabSpec's motor table lists Xabs / Yabs), whatever its "XY coordinates: Relative /
    ' Absolute" setting makes X / Y show (2026-11-30: -809.4, 84.0 in the morning, -16.8, 5.5 after a restart, Relative)
    res("x_abs_um") = MotorValue(GetP(cmd, "m_x_abs", "Xabs"))
    res("y_abs_um") = MotorValue(GetP(cmd, "m_y_abs", "Yabs"))
    res("xy_coordinates_raw") = LSValue(0, "XYAbsRel")
    res("exposure_s") = LSValue(0, "LabSpecExposureTime")
    res("accumulations") = LSValue(0, "LabSpecAccumulation")
    res("auto_exposure") = TplGet("AutoExposure", res, "ae_status")
    If GetP(cmd, "m_laser_shutter", "") <> "" Then res("laser_shutter_label") = MotorLabel(GetP(cmd, "m_laser_shutter", ""))
    res("shutter_mode") = LSValue(0, "ShutterMode")
    res("last_error") = LabSpecError()
    If GetP(cmd, "m_laser_pol", "") <> "" Then res("laser_pol") = MotorLabel(GetP(cmd, "m_laser_pol", ""))
    If GetP(cmd, "m_illumination", "") <> "" Then res("illumination") = MotorLabel(GetP(cmd, "m_illumination", ""))
    If GetP(cmd, "m_illumination_light", "") <> "" Then res("illumination_light") = MotorLabel(GetP(cmd, "m_illumination_light", ""))
    If GetP(cmd, "m_raman_pol", "") <> "" Then res("raman_pol") = MotorLabel(GetP(cmd, "m_raman_pol", ""))
    res("laser_open") = Bit(gLaserOpen)
    res("shutter_held") = Bit(gHoldOn)
    If gLaserOpen Then res("laser_left_s") = Fmt(gLaserS - Elapsed(gLaserT0))
    On Error Resume Next
    v = VidId()
    res("live_video") = Bit(v > 0)
    res("camera") = VidCam()
    res("video_known_off") = Bit(gVidOff)       ' after the bridge's own stop: not asked of LabSpec
    Err.Clear
    On Error GoTo 0
End Sub

' LabSpec's spectrometer calibration per grating, read with OperVar under the names HORIBA's own service scripts
' use (ACT_INSTRUMENT[<name>][<grating index>]): AF, BF, Diode, Focal, Angle, Gamma, SpMin, SpMax. Read only.
Sub VCalibParams(cmd, res)
    Dim names, n, i, j, v, g
    names = Array("AF", "BF", "Diode", "Focal", "Angle", "Gamma", "SpMin", "SpMax")
    g = GetP(cmd, "m_grating", "Grating")
    n = MotorSize(g)
    If n < 1 Then n = 1
    If n > 10 Then n = 10
    res("gratings") = n
    On Error Resume Next
    res("grating_index") = LabSpec.GetMotorPosition(g, LS_MOTOR_INDEX)
    Err.Clear
    For i = 0 To n - 1
        For j = 0 To UBound(names)
            v = Empty
            LabSpec.OperVar 0, "ACT_INSTRUMENT[" & names(j) & "][" & i & "]", v, 0
            If Err.Number = 0 Then
                If IsNumeric(v) And Not IsEmpty(v) Then
                    res("g" & i & "." & names(j)) = Fmt(v)
                Else
                    res("g" & i & "." & names(j)) = CStr(v)
                End If
            Else
                res("g" & i & "." & names(j) & ".error") = Err.Description
            End If
            Err.Clear
        Next
    Next
    On Error GoTo 0
End Sub

' One of LabSpec's own scripts (its AutoCalibration), run inside the bridge the way HORIBA's scripts include each
' other (ExecuteGlobal). Experimental: only for a .vbs in LabSpec's folder, which ls6t asks for when the profile
' allows it (calibration.autocal) and the operator said Yes. The heartbeat stops while it runs.
Sub VRunVbs(cmd, res)
    Dim path, code, t0, lsPath
    path = GetP(cmd, "path", "")
    lsPath = LCase(LSValue(0, "LabSpecPath"))
    If path = "" Or Not fso.FileExists(path) Then
        Fail res, "run_vbs: no such script: " & path
        Exit Sub
    End If
    If LCase(Right(path, 4)) <> ".vbs" Or lsPath = "" Or InStr(LCase(path), lsPath) <> 1 Then
        Fail res, "run_vbs: only a .vbs inside LabSpec's folder (" & lsPath & ")"
        Exit Sub
    End If
    LabSpec.Message "ls6t: running LabSpec's script " & path, LS_MB_STATUS_BAR
    t0 = Timer
    On Error Resume Next
    code = fso.OpenTextFile(path, 1).ReadAll
    If Err.Number <> 0 Then
        Fail res, ErrText("reading " & path)
        Err.Clear
        Exit Sub
    End If
    ExecuteGlobal code
    If Err.Number <> 0 Then
        Fail res, ErrText("running " & path)
        Err.Clear
    End If
    On Error GoTo 0
    res("seconds") = Secs(Elapsed(t0))
    res("path") = path
    BeatNow
End Sub

' LabSpec's AutoCalibration status, read only (its help: GET_AUTOCALIB_STATUS = 1, without AUTOCALIB_MESSAGE): the
' code and LabSpec's status text (Nicola, 2026-11-30: last run 23 Nov, EXPIRED, offset shift 44). Nothing runs: the
' mode is the literal 1 (no value from the command reaches it), the one VAutoCal polls with during a run; starting
' (0, 2) is VAutoCal's alone, behind the profile and the operator's Yes
Sub VAutoCalStatus(cmd, res)
    Dim st, ret
    st = ""
    On Error Resume Next
    ret = LabSpec.AutoCalibration(1, st)
    If Err.Number <> 0 Then
        Fail res, ErrText("AutoCalibration (status)")
        Err.Clear
        Exit Sub
    End If
    On Error GoTo 0
    res("code") = ret
    res("status") = CStr(st)
End Sub

'' LabSpec's own AutoCalibration routine, called directly (LabSpec's help, VBS: AutoCalibration(Mode, Status):
' START_AUTOCALIB = 0 (zero order, then the Si 520.7 band: Si in focus, the laser fires), START_AUTOCALIB_OFFSET_ONLY = 2
' (zero order only, no sample), GET_AUTOCALIB_STATUS = 1 polled until >= 0: 0 done and saved, 1 Koeff too far, 2
' Offset too far, 3 both). The help says it is meant for HORIBA's own script: ls6t uses it only when the profile says
' so (calibration.autocal.method 'call'), after the operator's Yes. The operator's stop ends the polling.
Sub VAutoCal(cmd, res)
    Dim mode, st, r, t0, tmo, who, lastS
    mode = CLng(ParseNum(GetP(cmd, "mode", "0")))
    If mode <> 0 And mode <> 2 Then
        Fail res, "autocal: mode 0 (offset and Si band) or 2 (offset only)"
        Exit Sub
    End If
    tmo = ParseNum(GetP(cmd, "timeout_s", "900"))
    st = ""
    On Error Resume Next
    r = LabSpec.AutoCalibration(mode, st)
    If Err.Number <> 0 Then
        Fail res, ErrText("AutoCalibration (this LabSpec may not offer it to scripts)")
        Err.Clear
        Exit Sub
    End If
    t0 = Timer
    Do
        LabSpec.Pause 500
        BeatNow
        st = ""
        r = LabSpec.AutoCalibration(1, st)
        If Err.Number <> 0 Then
            Fail res, ErrText("AutoCalibration status")
            Err.Clear
            Exit Sub
        End If
        If st <> "" Then lastS = st
        If r >= 0 Then Exit Do
        who = StopRequested()
        If who <> "" Then
            gStoppedBy = who
            res("stopped_during") = r
            Exit Do
        End If
        If Elapsed(t0) > tmo Then
            Fail res, "AutoCalibration: not done after " & tmo & " s (last state " & r & ")"
            Exit Sub
        End If
    Loop
    On Error GoTo 0
    res("code") = r
    res("status") = lastS
    res("seconds") = Secs(Elapsed(t0))
    If r > 0 Then Fail res, "LabSpec's AutoCalibration failed (" & r & "): " & lastS
End Sub

' A motor's named positions (labels and values, up to 60) and the current one
Sub VLabels(cmd, res)
    Dim motor, n, i
    motor = GetP(cmd, "motor", "")
    n = MotorSize(motor)
    If n = -1 Then
        Fail res, "motor " & motor & " is not present"
        Exit Sub
    End If
    res("size") = n
    If n > 60 Then n = 60
    On Error Resume Next
    For i = 0 To n - 1
        If res("size") <= 10 Then
            res("label." & i) = LabSpec.GetMotorPosition(motor, LS_MOTOR_INDEXTOSTRING + i)
            res("value." & i) = LabSpec.GetMotorPosition(motor, LS_MOTOR_INDEXTOVALUE + i)
        Else
            res("label." & i) = LabSpec.GetMotorPosition(motor, LS_MOTOR_INDEXTOSTRING200 + i)
            res("value." & i) = LabSpec.GetMotorPosition(motor, LS_MOTOR_INDEXTOVALUE100 + i)
        End If
        Err.Clear
    Next
    res("current") = MotorLabel(motor)
    Err.Clear
    On Error GoTo 0
End Sub

Const LS6T_INVENTORY_DAYS = 7

Function InventoryNeeded()
    Dim f, flag
    InventoryNeeded = True
    On Error Resume Next
    flag = LS6T_BRIDGE_DIR & "\inventory.flag"
    If fso.FileExists(flag) Then
        fso.DeleteFile flag, True
        Exit Function
    End If
    f = LS6T_HOME_DIR & "\discovery_latest.txt"
    If Not fso.FileExists(f) Then Exit Function
    If DateDiff("d", fso.GetFile(f).DateLastModified, Now) >= LS6T_INVENTORY_DAYS Then Exit Function
    InventoryNeeded = False
    Err.Clear
End Function

' The illumination (IlluminatorV) across a video start: LabSpec has put it in dark field when the video started
' (2026-11-23: bright field set, snapshot and video_scale frames dark, LabSpec then reporting dark field). Read before
' the start, set back after it when it changed (only with m_illumination: the profile's illumination motor).
Function IllumBefore(cmd)
    IllumBefore = ""
    If GetP(cmd, "m_illumination", "") <> "" Then IllumBefore = MotorLabel(GetP(cmd, "m_illumination", ""))
End Function

Sub IllumRestore(cmd, before, res)
    Dim m, now, w
    m = GetP(cmd, "m_illumination", "")
    If m = "" Or before = "" Then Exit Sub
    On Error Resume Next
    now = MotorLabel(m)
    If now <> "" And now <> before Then
        LabSpec.MoveMotor m, 0, before, LS_MOTOR_STRING
        w = WaitMotor(m, gNoId, 30, res)
        res("illumination_restored") = before & " (was " & now & " after the video start)"
    End If
    Err.Clear
End Sub

' The camera's live view in LabSpec: on, off, or its state (camera: the active camera's number, optional)
' The camera. On this XploRA (2026-11-20) ls6t cannot switch cameras reliably: what LabSpec reports
' (Video(GET_ACTIVE_CAMERA)) is the camera selected, not the one shown; a switch to camera 0 was ignored; a switch to
' camera 1 showed only from the next video start; a script's Video(STOP_VIDEO) hung the bridge (twice); and stopping
' or starting the video in LabSpec's interface ends the bridge script. So the bridge never stops the video, and
' switches cameras only where the profile allows it (video.switch_camera, for another instrument, with the video
' stopped); otherwise a camera other than the active one is refused with what the operator does.
Const LS6T_VIDEO_BY_HAND = "end the bridge from ls6t first (instrument end_bridge: LabSpec ends a running script when its video is stopped or started in its interface), then in LabSpec stop the video, choose the camera and start the video, then start ls6t_bridge.vbs again"

' Video(10 + id) with the video stopped, then the selection read back (polled up to 2 s). True when it is `want`.
' Selects camera `want` with the video stopped: after the settle time, Video(10 + want), and nothing read back
' (a video query right after a stop hung LabSpec, T3.12). The caller then starts the video and checks the camera
' while it runs (CameraCheck): the selection only shows from a video start.
Sub SelectCamera(want, res)
    Dim r
    VidSettle
    On Error Resume Next
    r = LabSpec.Video(LS_SET_ACTIVE_CAMERA + CLng(want))
    res("camera_set_returned") = r
    res("camera_set_error") = Err.Description
    Err.Clear
    On Error GoTo 0
    res("camera_asked") = want
    gVidCam = want                          ' for status while the video stays off (until it starts)
End Sub

' After the video was started following SelectCamera: "" when LabSpec runs on the camera asked, else the error
' (camera 0 was ignored on the XploRA before: TESTING Q44).
Function CameraCheck(res)
    Dim now
    CameraCheck = ""
    If Not res.Exists("camera_asked") Then Exit Function    ' (reading a missing key would add it, empty)
    now = VidCam()
    res("camera_after") = now
    If CStr(now) <> CStr(res("camera_asked")) Then
        CameraCheck = "LabSpec ignored the switch: asked camera " & res("camera_asked") & " (Video(" & _
                      (LS_SET_ACTIVE_CAMERA + CLng(res("camera_asked"))) & ") returned " & res("camera_set_returned") & _
                      "), the video restarted on camera " & now & ". To use camera " & res("camera_asked") & ": " & _
                      LS6T_VIDEO_BY_HAND
    Else
        ' GET_ACTIVE_CAMERA is LabSpec's selection, not the view: on the XploRA the view stayed on camera 0 after a
        ' clean stop, Video(11) returning 0 and a restart (2026-11-22, T3.14)
        res("camera_note") = "camera_after is LabSpec's selection (GET_ACTIVE_CAMERA), not a check of the view: " & _
                             "look at LabSpec's live video (on the XploRA the view did not follow, TESTING T3.14)"
    End If
End Function

' The checks before a camera is used: "" when ok, else the error. With switching allowed (video.switch_camera) it
' stops a running video HORIBA's way (when video.stop_from_script allows it; res("camera_restart") = 1), selects the
' camera, and leaves the start (and CameraCheck) to the caller.
Function CameraFor(cam, live, allowSwitch, canStop, res)
    Dim cur
    CameraFor = ""
    If cam = "" Then Exit Function
    On Error Resume Next
    cur = VidCam()
    Err.Clear
    On Error GoTo 0
    res("camera_before") = cur
    If CStr(cur) = CStr(CLng(ParseNum(cam))) Then Exit Function
    If Not allowSwitch Then
        CameraFor = "LabSpec's camera is " & cur & ", not " & cam & ", and ls6t does not switch cameras on this " & _
                    "instrument unless the profile allows it (video.switch_camera). To use camera " & cam & ": " & _
                    LS6T_VIDEO_BY_HAND
        Exit Function
    End If
    If live Then
        If Not canStop Then
            CameraFor = "the live video runs on camera " & cur & ": LabSpec switches cameras only when the video " & _
                        "starts, and ls6t may not stop it (video.stop_from_script). To use camera " & cam & ": " & _
                        LS6T_VIDEO_BY_HAND
            Exit Function
        End If
        If Not StopVideoHoriba(res) Then
            CameraFor = "LabSpec's video did not report stopped within 15 s (GetMotorStatus Video = " & _
                        res("video_stop_status") & "): camera not switched"
            Exit Function
        End If
        res("camera_restart") = 1
    End If
    SelectCamera CLng(ParseNum(cam)), res
End Function

' Stopping the live video the way HORIBA's own service scripts do (StandardMapping / SWIFTMapping XploRA.vbs):
' Video STOP_VIDEO as a statement, then GetMotorStatus("Video", id) polled until 0, and no other Video() call in
' between. ls6t's earlier stop (then Pause and Video(GET_VIDEO_ID)) hung twice on the XploRA (2026-11-20); this one
' runs only when the profile allows it (video.stop_from_script), for a test with the maintainer (TESTING T3.12).
Function StopVideoHoriba(res)
    Dim st, mid, t0
    StopVideoHoriba = False
    On Error Resume Next
    gVidCam = LabSpec.Video(LS_GET_ACTIVE_CAMERA)      ' while it runs (as status always did); not asked again after
    Err.Clear
    LabSpec.Video LS_STOP_VIDEO
    If Err.Number <> 0 Then
        res("video_stop_error") = Err.Description
        Err.Clear
        Exit Function
    End If
    t0 = Timer
    Do
        st = LabSpec.GetMotorStatus("Video", mid)
        If Err.Number <> 0 Then
            res("video_stop_status_error") = Err.Description
            Err.Clear
            Exit Do
        End If
        BeatNow
        If st = 0 Or Elapsed(t0) > 15 Then Exit Do
    Loop
    res("video_stop_status") = st
    res("video_stop_s") = Secs(Elapsed(t0))
    On Error GoTo 0
    StopVideoHoriba = (CStr(st) = "0")
    If StopVideoHoriba Then
        gVidOff = True
        gVidOwn = False
        gVidStopT = Timer
    End If
End Function

Sub VCamera(cmd, res)
    Dim action, cam, vid, t0, live0, e, illum0
    action = GetP(cmd, "action", "status")
    cam = GetP(cmd, "camera", "")
    If action <> "on" And action <> "off" And action <> "status" Then
        Fail res, "camera action: on, off or status"
        Exit Sub
    End If
    On Error Resume Next
    vid = VidId()
    live0 = (vid > 0)
    res("live") = Bit(live0)
    If action = "off" And live0 Then
        If GetP(cmd, "stop_video", "0") = "1" Then
            If StopVideoHoriba(res) Then
                res("live") = 0
                res("video_id") = 0
            Else
                Fail res, "LabSpec's video did not report stopped within 15 s (GetMotorStatus Video = " & _
                          res("video_stop_status") & ")"
            End If
            Exit Sub
        End If
        res("camera") = VidCam()
        Err.Clear
        Fail res, "ls6t does not stop LabSpec's live video (a script's Video(STOP_VIDEO) hung the bridge on this " & _
                  "instrument): end the bridge from ls6t first (instrument end_bridge), then stop the video in LabSpec"
        Exit Sub
    End If
    If action = "on" Then
        e = CameraFor(cam, live0, GetP(cmd, "switch_camera", "0") = "1", GetP(cmd, "stop_video", "0") = "1", res)
        If e <> "" Then
            res("camera") = VidCam()
            Err.Clear
            Fail res, e
            Exit Sub
        End If
        If res.Exists("camera_restart") Then live0 = False      ' stopped for the switch: started below
    ElseIf action = "status" And cam <> "" Then
        If CStr(VidCam()) <> CStr(CLng(ParseNum(cam))) Then
            Fail res, "LabSpec's camera is " & VidCam() & ", not " & cam
            Exit Sub
        End If
    End If
    If action = "on" And Not live0 Then
        illum0 = IllumBefore(cmd)
        VidSettle
        LabSpec.Video LS_START_VIDEO
        If Err.Number <> 0 Then
            Fail res, ErrText("Video start")
            Err.Clear
            Exit Sub
        End If
        gVidOff = False                 ' started by the bridge: LabSpec is asked again (GET_VIDEO_ID, as HORIBA)
        gVidOwn = True                  ' and kept alive by VidKeep
        t0 = Timer
        Do
            LabSpec.Pause 100
            vid = LabSpec.Video(LS_GET_VIDEO_ID)
            If Err.Number <> 0 Then
                vid = 0
                Err.Clear
            End If
            If vid > 0 Or Elapsed(t0) > 5 Then Exit Do
        Loop
        IllumRestore cmd, illum0, res
        e = CameraCheck(res)
        If e <> "" Then
            res("live") = Bit(vid > 0)
            res("camera") = res("camera_after")
            Fail res, e
            Exit Sub
        End If
    End If
    res("live") = Bit(vid > 0)
    res("video_id") = vid
    res("camera") = VidCam()     ' the selection; the view follows it from a video start
    res("video_started") = Bit(action = "on" And Not live0)
    Err.Clear
    On Error GoTo 0
End Sub

' LabSpec's configuration as a file: SaveConfig / LoadConfig (in the type library, not in the 2018 manual)
Sub VConfig(cmd, res)
    Dim action, path, show, r
    action = GetP(cmd, "action", "")
    path = GetP(cmd, "path", "")
    show = CLng(ParseNum(GetP(cmd, "show", "0")))
    If path = "" Then
        Fail res, "config needs 'path'"
        Exit Sub
    End If
    On Error Resume Next
    If action = "save" Then
        r = LabSpec.SaveConfig(path, show)
    ElseIf action = "load" Then
        r = LabSpec.LoadConfig(path, show)
    Else
        Fail res, "config action: save or load"
        Exit Sub
    End If
    If Err.Number <> 0 Then
        Fail res, ErrText(action & "Config")
        Err.Clear
        Exit Sub
    End If
    On Error GoTo 0
    res("returned") = r
    res("path") = path
    res("exists") = Bit(fso.FileExists(path))
End Sub

Sub VMove(cmd, res)
    Dim motor, mode, v, posVal, posName, mc, moveId, tmo, waited, t0, t1, tSt, lastR, curR, postSettle
    motor = GetP(cmd, "motor", "")
    mode = GetP(cmd, "mode", "value")
    v = GetP(cmd, "value", "")
    tmo = ParseNum(GetP(cmd, "timeout_s", "600"))
    posVal = 0
    posName = ""
    If mode = "label" Then
        mc = LS_MOTOR_STRING
        posName = v
    ElseIf mode = "index" Then
        mc = LS_MOTOR_INDEX
        posVal = ParseNum(v)
    Else
        mc = LS_MOTOR_VALUE
        posVal = ParseNum(v)
    End If
    ' LaserSwitch turns a laser on or off: never from a script (2026-11-23, the maintainer)
    If LCase(Replace(motor, " ", "")) = "laserswitch" Then
        Fail res, "ls6t never moves " & motor & " (it switches a laser on or off): do it in LabSpec"
        Exit Sub
    End If
    If MotorSize(motor) = -1 Then
        Fail res, "motor " & motor & " is not present"
        Exit Sub
    End If
    ' no_message=1: ls6t has asked the operator already (a manual objective turret): MOTOR_NO_MESSAGE keeps LabSpec
    ' from asking a second time (2026-11-22, T3.2: LabSpec asked again during the move). Refused: the plain move.
    If GetP(cmd, "no_message", "0") = "1" Then
        mc = mc + LS_MOTOR_NO_MESSAGE
        res("no_message") = 1
    End If
    On Error Resume Next
    t0 = Timer
    ' blocking=1: MoveMotor without NO_WAIT, as HORIBA's scripts move the grating (MoveMotor("Grating", g, "",
    ' MOTOR_VALUE), then GetMotorStatus with the id it returns): with NO_WAIT the XploRA's grating reported idle at
    ' once, and once stopped at 1800 on its way from 1200 to 2400 (2026-11-20). No stop request while it runs.
    If GetP(cmd, "blocking", "0") = "1" Then
        moveId = BlockingMove(motor, posVal, posName, mc)
        res("blocking") = 1
    Else
        moveId = LabSpec.MoveMotor(motor, posVal, posName, mc + LS_MOTOR_NO_WAIT)
    End If
    If res("no_message") = 1 And (Err.Number <> 0 Or moveId = -1) Then
        Err.Clear
        res("no_message") = 0
        res("no_message_refused") = 1                ' this LabSpec does not take it: it may ask the operator again
        mc = mc - LS_MOTOR_NO_MESSAGE
        If GetP(cmd, "blocking", "0") = "1" Then
            moveId = LabSpec.MoveMotor(motor, posVal, posName, mc)
        Else
            moveId = LabSpec.MoveMotor(motor, posVal, posName, mc + LS_MOTOR_NO_WAIT)
        End If
    End If
    res("move_call_s") = Secs(Elapsed(t0))           ' how long MoveMotor itself took to return
    gMoveN = gMoveN + 1
    res("bridge_move_n") = gMoveN
    If Err.Number <> 0 Then
        Fail res, ErrText("MoveMotor " & motor)
        Err.Clear
        Exit Sub
    End If
    On Error GoTo 0
    If moveId = -1 Then
        Fail res, "LabSpec refused to move " & motor & " to " & v
        Exit Sub
    End If
    res("move_id") = moveId
    ' wait for the motor whatever MoveMotor returned: on the XploRA it gave no move id, so the read-back came before
    ' the motor had moved (2026-11-20). Without an id, GetMotorStatus by the motor's name, as HORIBA's scripts do.
    t1 = Timer
    If moveId > 0 Then
        waited = WaitMotor(motor, moveId, tmo, res)
    Else
        waited = WaitMotor(motor, gNoId, tmo, res)
    End If
    res("wait_s") = Secs(Elapsed(t1))
    ' and every motor (the manual's WaitForAllMotors: GetMotorStatus("", 0)): a grating change also moves the turret
    ' and the spectrometer; on the XploRA the grating reported idle and its new value 0.2 s after the command while it
    ' was still visibly moving (2026-11-20, T3.15)
    If waited Then
        t1 = Timer
        waited = WaitMotor("", 0, tmo, res)
        res("all_wait_s") = Secs(Elapsed(t1))
    End If
    ' then the position, read until it is the one asked: a motor passing through other positions (the pinhole read
    ' 100 on its way from 500 to 300) or reporting idle early (the slit is the slowest) is not taken as arrived
    If waited And mode <> "index" Then SettleReadback motor, mode, v, tmo, res
    ' until_target (the grating): 2026-11-23, a move 1200 -> 2400 read 1800 for 1.5 s (taken as settled), the next
    ' commands (the shutter hold) went to LabSpec and the turret stayed at 1800. Read until it is the position asked,
    ' however long a passing position reads still, then every motor idle again
    If waited And mode <> "index" And GetP(cmd, "until_target", "0") = "1" And res.Exists("settle_stable") Then
        res.Remove "settle_stable"
        t1 = Timer
        tSt = Timer
        lastR = Chr(0)
        Do
            If mode = "label" Then
                curR = MotorLabel(motor)
                If NormLabel(curR) = NormLabel(v) Then Exit Do
            Else
                curR = MotorValue(motor)
                If CStr(curR) <> "" Then
                    If Abs(ParseNum(curR) - ParseNum(v)) <= 0.5 Then Exit Do
                End If
            End If
            ' a wrong reading that stays the same this long is a refusal, not a slow turret (LabSpec took 1800 for
            ' 2400 and stayed there, 2026-11-23): the caller retries or stops sooner than the limit
            If CStr(curR) <> CStr(lastR) Then
                lastR = curR
                tSt = Timer
            ElseIf Elapsed(tSt) >= ParseNum(GetP(cmd, "until_target_stable_s", "10")) Then
                res("until_target_stable") = 1
                Exit Do
            End If
            If Elapsed(t1) > ParseNum(GetP(cmd, "until_target_s", "120")) Then
                res("until_target_timeout") = 1
                Exit Do
            End If
            If StopRequested() <> "" Then Exit Do
            BeatNow
            LabSpec.Pause 250
        Loop
        res("until_target_s") = Secs(Elapsed(t1))
        waited = WaitMotor("", 0, tmo, res)
    End If
    postSettle = ParseNum(GetP(cmd, "post_settle_s", "0"))
    If waited And postSettle > 0 Then
        t1 = Timer
        Do While Elapsed(t1) < postSettle
            If StopRequested() <> "" Then Exit Do
            BeatNow
            LabSpec.Pause 200
        Loop
        res("post_settle_s") = Secs(Elapsed(t1))
        waited = WaitMotor("", 0, tmo, res)
    End If
    res("motor") = motor
    res("value") = MotorValue(motor)
    res("label") = MotorLabel(motor)
End Sub

' A label as compared: no spaces, lower case ("10 %" = "10%", "X100_VIS" = "x100_vis")
Function NormLabel(x)
    NormLabel = LCase(Replace(Replace(Trim(CStr(x)), " ", ""), vbTab, ""))
End Function

' Reads the motor until it shows the position asked: a value within 0.5 (637.8 = 637.75; numbers, not their text),
' or the same label as NormLabel compares them, or a label whose number matches. It stops waiting at most 30 s (or
' tmo) after the motor reported idle, or as soon as the reading has not changed for 1.5 s (settle_stable): a
' position written differently is then reported at once, and Python decides whether it matches.
Sub SettleReadback(motor, mode, v, tmo, res)
    Dim t0, got, lim, who, last, tSame, hit
    t0 = Timer
    lim = 30
    If tmo < lim Then lim = tmo
    last = Chr(0)
    tSame = Timer
    Do
        hit = False
        If mode = "label" Then
            got = MotorLabel(motor)
            If NormLabel(got) = NormLabel(v) Then hit = True
        Else
            got = MotorValue(motor)
            If CStr(got) <> "" Then
                If Abs(ParseNum(got) - ParseNum(v)) <= 0.5 Then hit = True
            End If
        End If
        If hit Then Exit Do
        If CStr(got) <> CStr(last) Then
            last = got
            tSame = Timer
        ElseIf Elapsed(tSame) >= 1.5 Then
            res("settle_stable") = 1        ' not the position asked, but no longer moving
            Exit Do
        End If
        who = StopRequested()
        If who <> "" Then
            gStoppedBy = who
            Exit Do
        End If
        If Elapsed(t0) > lim Then
            res("settle_timeout") = 1
            Exit Do
        End If
        BeatNow
        LabSpec.Pause 200
    Loop
    res("settle_s") = Secs(Elapsed(t0))
End Sub

Sub VMoveXY(cmd, res)
    Dim x, y, r, mx, my
    x = ParseNum(GetP(cmd, "x_um", ""))
    y = ParseNum(GetP(cmd, "y_um", ""))
    mx = GetP(cmd, "m_x", "X")
    my = GetP(cmd, "m_y", "Y")
    On Error Resume Next
    r = LabSpec.MoveXY(x, y, LS_STAGE_REL)
    If Err.Number <> 0 Then
        Fail res, ErrText("MoveXY")
        Err.Clear
        Exit Sub
    End If
    On Error GoTo 0
    If WaitMotor("", 0, ParseNum(GetP(cmd, "timeout_s", "120")), res) = False Then
        On Error Resume Next
        LabSpec.MoveMotor mx, 0, "", LS_MOTOR_STOP
        LabSpec.MoveMotor my, 0, "", LS_MOTOR_STOP
        Err.Clear
        On Error GoTo 0
    End If
    res("x_um") = MotorValue(mx)
    res("y_um") = MotorValue(my)
End Sub

' LabSpec's autofocus, polled until done. LabSpec's own search range applies (its ActiveX interface neither sets nor
' reports it), so with z_bound (and z_sign: +1 when a larger Z approaches the objective) the bridge reads Z at every
' poll and stops the autofocus (STOP_AUTOFOCUS restores the previous settings) and the Z motor as soon as Z passes
' the bound toward the sample; z_seen_min / z_seen_max record how far the search went (LabSpec's range, measured).
Sub VAutofocus(cmd, res)
    Dim how, mc, t0, st, who, tmo, zb, zs, zm, z, zmin, zmax, zPrev, tPrev, vmax, dtmax, tTrip, zTrip, zA, zB2
    how = GetP(cmd, "how", "laser")
    tmo = ParseNum(GetP(cmd, "timeout_s", "180"))
    mc = LS_LASER_AUTOFOCUS
    If how = "raman" Then mc = LS_RAMAN_AUTOFOCUS
    If how = "video" Then mc = LS_VIDEO_AUTOFOCUS
    If how = "video" And gVidOff Then
        Fail res, "the bridge stopped the live video: start it first (instrument camera_on), then autofocus on video"
        Exit Sub
    End If
    On Error Resume Next
    LabSpec.Autofocus mc
    If Err.Number <> 0 Then
        Fail res, ErrText("Autofocus (choosing " & how & ")")
        Err.Clear
        Exit Sub
    End If
    LabSpec.Autofocus LS_START_AUTOFOCUS
    If Err.Number <> 0 Then
        Fail res, ErrText("Autofocus")
        Err.Clear
        Exit Sub
    End If
    t0 = Timer
    zm = GetP(cmd, "m_z", "Z")
    zb = GetP(cmd, "z_bound", "")
    zs = CLng(ParseNum(GetP(cmd, "z_sign", "0")))
    zmin = ""
    zmax = ""
    zPrev = ""
    vmax = 0
    dtmax = 0
    Do
        st = LabSpec.Autofocus(LS_GET_AUTOFOCUS_STATUS)
        If Err.Number <> 0 Then
            Fail res, ErrText("Autofocus status")
            Err.Clear
            Exit Do
        End If
        z = MotorValue(zm)
        If CStr(z) <> "" Then
            ' Z's speed and the poll interval, measured (TESTING T6.8: the trip point is set earlier by them)
            If CStr(zPrev) <> "" Then
                If Elapsed(tPrev) > 0 Then
                    If Abs(ParseNum(z) - ParseNum(zPrev)) / Elapsed(tPrev) > vmax Then vmax = Abs(ParseNum(z) - ParseNum(zPrev)) / Elapsed(tPrev)
                    If Elapsed(tPrev) > dtmax Then dtmax = Elapsed(tPrev)
                End If
            End If
            zPrev = z
            tPrev = Timer
            If CStr(zmin) = "" Then
                zmin = z
                zmax = z
            End If
            If ParseNum(z) < ParseNum(zmin) Then zmin = z
            If ParseNum(z) > ParseNum(zmax) Then zmax = z
            If zb <> "" And zs <> 0 Then
                If (ParseNum(z) - ParseNum(zb)) * zs > 0 Then
                    tTrip = Timer
                    zTrip = z
                    LabSpec.Autofocus 2               ' STOP_AUTOFOCUS
                    LabSpec.MoveMotor zm, 0, "", LS_MOTOR_STOP
                    Err.Clear
                    ' how long until Z is still, and how far it went past the trip point
                    zA = MotorValue(zm)
                    Do
                        LabSpec.Pause 50
                        zB2 = MotorValue(zm)
                        If CStr(zB2) = CStr(zA) Or Elapsed(tTrip) > 5 Then Exit Do
                        zA = zB2
                    Loop
                    res("stop_s") = Secs(Elapsed(tTrip))
                    res("z_stopped_at") = zB2
                    res("overshoot_um") = Secs(Abs(ParseNum(zB2) - ParseNum(zTrip)))
                    res("z_bound_hit") = Fmt(z)
                    Fail res, "autofocus stopped: Z " & Fmt(z) & " passed the safe bound " & zb & " toward the sample"
                    Exit Do
                End If
            End If
        End If
        If st = 0 Then Exit Do
        who = StopRequested()
        If who <> "" Then
            LabSpec.Autofocus 2       ' STOP_AUTOFOCUS: restores the previous settings
            gStoppedBy = who
            Exit Do
        End If
        If Elapsed(t0) > tmo Then
            LabSpec.Autofocus 2
            Fail res, "autofocus: not done after " & tmo & " s"
            Exit Do
        End If
        BeatNow
        LabSpec.Pause 100
    Loop
    Err.Clear
    On Error GoTo 0
    res("how") = how
    res("z_um") = MotorValue(zm)
    res("z_seen_min") = zmin
    res("z_seen_max") = zmax
    res("z_speed_um_s") = Secs(vmax)
    res("poll_s") = Secs(dtmax)
End Sub

' Writes spectrum `id` as '# key=value' lines and x<TAB>y rows; fills points, max_counts, x_unit, y_unit
Function WriteSpectrum(id, outPath, res)
    Dim xy, at, au, info, i, xu, yu, ts, tmp, mx, nc, nr, r, nm, unit, lines, ln, npts
    WriteSpectrum = False
    xu = "nm"
    yu = "cnt"
    On Error Resume Next
    LabSpec.GetValue id, "XYData", xy
    If Err.Number <> 0 Or Not IsArray(xy) Then
        Fail res, ErrText("GetValue XYData")
        Err.Clear
        Exit Function
    End If
    LabSpec.GetValue id, "AxisType", at
    LabSpec.GetValue id, "AxisUnits", au
    If IsArray(at) And IsArray(au) Then
        For i = 0 To UBound(at)
            If CStr(at(i)) = "Spectr" Then xu = CStr(au(i))
            If CStr(at(i)) = "Intens" Then yu = CStr(au(i))
        Next
    End If
    Err.Clear
    LabSpec.GetValue id, "AcqInfo", info
    Err.Clear
    tmp = outPath & ".tmp"
    Set ts = fso.CreateTextFile(tmp, True, True)
    If Err.Number <> 0 Then
        Fail res, ErrText("cannot write " & outPath)
        Err.Clear
        Exit Function
    End If
    ts.WriteLine "# id=" & id
    ts.WriteLine "# x_unit=" & xu
    ts.WriteLine "# y_unit=" & yu
    If IsArray(info) Then
        nc = UBound(info, 1)
        nr = UBound(info, 2)
        If Err.Number = 0 Then
            For r = 0 To nr
                nm = ""
                nm = Replace(Replace(CStr(info(0, r)), "=", "-"), vbCrLf, " ")
                unit = ""
                If nc >= 2 Then unit = " " & CStr(info(2, r))
                ts.WriteLine "# acq." & nm & "=" & Fmt(info(1, r)) & unit
            Next
        End If
        Err.Clear
    End If
    mx = -1E+300
    npts = UBound(xy, 2)
    If npts >= 0 Then
        ReDim lines(npts)
        For i = 0 To npts
            lines(i) = CStr(xy(0, i)) & vbTab & CStr(xy(1, i))
            If xy(1, i) > mx Then mx = xy(1, i)
        Next
        ln = Join(lines, vbCrLf)
        If gSep <> "." Then ln = Replace(ln, gSep, ".")
        ts.WriteLine ln
    End If
    ts.Close
    If fso.FileExists(outPath) Then fso.DeleteFile outPath, True
    fso.MoveFile tmp, outPath
    If Err.Number <> 0 Then
        Fail res, ErrText("cannot write " & outPath)
        Err.Clear
        Exit Function
    End If
    On Error GoTo 0
    res("points") = UBound(xy, 2) + 1
    res("max_counts") = mx
    res("x_unit") = xu
    res("y_unit") = yu
    res("out") = outPath
    WriteSpectrum = True
End Function

' With laser_off=1 the acquisition runs with the laser shutter (m_laser_shutter) closed in manual shutter mode, for
' a white-light background; the shutter mode is restored afterwards on every path.
' LabSpec's AutoExposure (status bar 'AE') replaces the exposure asked (2026-11-23: 2 s asked, 15 s used, the
' results said 2 s). For a fixed exposure the bridge switches it off for the acquisition and puts it back after;
' ls6t checks the exposure LabSpec reports in the spectrum's acquisition info either way.
' LabSpec's AutoExposure (status bar 'AE') is a template value, reached with Template (LabSpec 6.8.1's help,
' Template.html: TEMPLATE_SET_VALUE 3, TEMPLATE_GET_VALUE 4, value "AutoExposure"), not GetValue / PutValue: six
' GetValue names read nothing (2026-11-23). TplGet returns what LabSpec gives back (the third argument, or the
' call's result) and records both, since the help does not say which carries the value.
Function TplGet(name, res, tag)
    Dim v, r
    TplGet = ""
    v = ""
    On Error Resume Next
    r = LabSpec.Template(LS_TEMPLATE_GET_VALUE, name, v)
    If Err.Number <> 0 Then
        res(tag & "_error") = ErrText("Template GET_VALUE " & name)
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0
    res(tag & "_param") = v
    res(tag & "_return") = r
    If CStr(v) <> "" Then
        TplGet = v
    Else
        TplGet = r
    End If
End Function

Function TplSet(name, value, res, tag)
    Dim r
    TplSet = False
    On Error Resume Next
    r = LabSpec.Template(LS_TEMPLATE_SET_VALUE, name, value)
    If Err.Number <> 0 Then
        res(tag & "_error") = ErrText("Template SET_VALUE " & name)
        Err.Clear
    Else
        res(tag & "_return") = r
        TplSet = True
    End If
    On Error GoTo 0
End Function

' TEST_TEMPLATE (8): "test if the template plugin is loaded and if the specified template is available" (6.8.1
' help; no return values documented): called once at start with no template name, its answer and the AutoExposure
' read are recorded, so ls6t can tell a missing plugin from AE being off (TESTING T3.19)
Function TplTest()
    Dim r, v
    v = ""
    On Error Resume Next
    r = LabSpec.Template(LS_TEMPLATE_TEST, "", v)
    If Err.Number <> 0 Then
        TplTest = "error: " & Err.Description
        Err.Clear
    Else
        TplTest = "return=" & r & ", value=" & v
    End If
    v = ""
    r = LabSpec.Template(LS_TEMPLATE_GET_VALUE, "AutoExposure", v)
    If Err.Number <> 0 Then
        TplTest = TplTest & ", autoexposure=error"
        Err.Clear
    Else
        TplTest = TplTest & ", autoexposure=" & v
    End If
    On Error GoTo 0
End Function

Function AeIsOn(v)
    Dim x
    x = LCase(Trim(CStr(v)))
    AeIsOn = (x <> "" And x <> "0" And x <> "off" And x <> "false")
End Function

' LabSpec's AutoExposure replaces the exposure given to Acq (2026-11-23: Acq was given 2 s, LabSpec exposed 15 s):
' for a fixed exposure the bridge switches it off through the template for the acquisition and puts it back after;
' ls6t checks the exposure in the spectrum's acquisition info either way.
Sub VAcquire(cmd, res)
    Dim aeBefore, aeOff
    aeBefore = ""
    If ParseNum(GetP(cmd, "exposure_s", "1")) > 0 Then
        aeBefore = TplGet("AutoExposure", res, "ae_get")
        res("auto_exposure_before") = aeBefore
        ' written only when the profile allows it (autoexposure.switch_off): until LabSpec's help says whether
        ' SET_VALUE changes the live settings or a stored template, the bridge only reads it
        If AeIsOn(aeBefore) And GetP(cmd, "ae_off", "0") = "1" Then
            aeOff = 0
            If TplSet("AutoExposure", aeOff, res, "ae_set") Then
                res("auto_exposure_set") = TplGet("AutoExposure", res, "ae_check")
            End If
        Else
            aeBefore = ""                     ' off already (or not readable): nothing to put back
        End If
    End If
    VAcquireLaser cmd, res
    If CStr(aeBefore) <> "" Then
        If TplSet("AutoExposure", aeBefore, res, "ae_restore") Then res("auto_exposure_after") = TplGet("AutoExposure", res, "ae_after")
    End If
End Sub

Sub VAcquireLaser(cmd, res)
    Dim shutter, oldMode, newMode
    If GetP(cmd, "laser_off", "0") <> "1" Then
        VAcquireInner cmd, res
        Exit Sub
    End If
    shutter = GetP(cmd, "m_laser_shutter", "")
    If shutter = "" Then
        Fail res, "laser_off needs the laser shutter's motor name"
        Exit Sub
    End If
    HoldRelease "before a laser_off acquisition"
    oldMode = LSValue(0, "ShutterMode")
    res("shutter_mode_before") = oldMode
    res("shutter_label_before") = MotorLabel(shutter)
    On Error Resume Next
    newMode = LS_SHUTTER_MANUAL
    LabSpec.PutValue 0, "ShutterMode", newMode
    Err.Clear
    On Error GoTo 0
    ' closed, and read back as closed, before anything is acquired
    If Not ShutterTo(shutter, False, cmd, res, "shutter_closed") Then
        RestoreShutterMode oldMode
        Fail res, "the laser shutter " & shutter & " did not read back '" & GetP(cmd, "shutter_off", "Off") & _
                  "' after closing it (read: '" & res("shutter_closed_label") & "', value " & _
                  res("shutter_closed_value") & "): nothing acquired with the laser supposedly off"
        Exit Sub
    End If
    gShutterWatch = shutter
    gShutterOff = GetP(cmd, "shutter_off", "Off")
    gShutterSeen = ""
    gShutterReads = 0
    gShutterFirstS = -1
    gShutterT0 = Timer
    VAcquireInner cmd, res
    gShutterWatch = ""
    res("shutter_during") = gShutterSeen
    res("shutter_reads") = gShutterReads
    If gShutterReads > 0 Then res("shutter_first_read_s") = Secs(gShutterFirstS)
    res("shutter_label_after") = MotorLabel(shutter)
    RestoreShutterMode oldMode
    res("laser_off") = 1
End Sub

Sub VAcquireInner(cmd, res)
    Dim mode, ex, acc, f, t, outPath, native, sample, id, t0, started, who, tmo, r, spm, waitedS, tp, tAll, cur
    Dim prevId, same, staleId, gap, settle, mspec, mgr, apJog, apVal
    mode = CLng(ParseNum(GetP(cmd, "mode", "10")))
    ex = ParseNum(GetP(cmd, "exposure_s", "1"))
    acc = CLng(ParseNum(GetP(cmd, "accumulations", "1")))
    f = ParseNum(GetP(cmd, "from_nm", "0"))
    t = ParseNum(GetP(cmd, "to_nm", "0"))
    outPath = GetP(cmd, "out", "")
    native = GetP(cmd, "native", "")
    sample = GetP(cmd, "sample", "")
    tmo = ParseNum(GetP(cmd, "timeout_s", "3600"))
    If outPath = "" Then
        Fail res, "acquire needs 'out'"
        Exit Sub
    End If
    If (mode Mod 10) <> LS_ACQ_SPECTRUM And (mode Mod 10) <> 2 Then
        Fail res, "acquire: only spectrum modes (0 or 2 plus options)"
        Exit Sub
    End If
    ' where the time goes (2026-11-23: 42-64 s for 4 s of exposure): t_*_s in the result, one per phase
    tAll = Timer
    tp = Timer
    On Error Resume Next
    If ex = 0 Then
        LabSpec.SetAutoExposure ParseNum(GetP(cmd, "ae_test_s", "0.1")), ParseNum(GetP(cmd, "ae_min_s", "0.1")), _
                                ParseNum(GetP(cmd, "ae_max_s", "10")), ParseNum(GetP(cmd, "ae_target", "30000"))
        If Err.Number <> 0 Then
            Fail res, ErrText("SetAutoExposure")
            Err.Clear
            Exit Sub
        End If
    End If
    ' One window (From = To): every motor still (the grating first), then the spectrometer to its centre, as HORIBA's
    ' scripts do (MoveMotor "Spectro", MOTOR_VALUE, then the acquisition). LabSpec's Acq does not move it: on
    ' 2026-11-23 a study centred at 1500 cm-1 kept the previous study's window, and after a grating change the centre
    ' was lost (687 instead of 659.66 nm) or garbled (Spectro = -996.66 nm).
    If f > 0 And f = t And GetP(cmd, "center_move", "1") = "1" Then
        spm = GetP(cmd, "m_spectro", "Spectro")
        waitedS = WaitMotor("", 0, 120, res)
        res("t_motors_before_s") = Secs(Elapsed(tp))       ' e.g. a grating turret still turning
        tp = Timer
        cur = MotorValue(spm)
        res("spectro_before_nm") = cur
        res("t_spectro_readback_s") = Secs(Elapsed(tp))
        tp = Timer
        Err.Clear
        If ParseNum(GetP(cmd, "spectro_jog_nm", "0")) <> 0 Then
            ' Skip the jog when the spectrometer is already far from f (e.g. repeat 0 arriving from another
            ' window or laser, not forced after a grating change): cur -> f+approach -> f already lands like a
            ' fresh spectrum without an extra blocking move.
            apVal = ParseNum(GetP(cmd, "spectro_approach_nm", "0"))
            If GetP(cmd, "spectro_force", "0") = "1" Or Not IsNumeric(cur) Or cur = "" Or Abs(CDbl(cur) - f) <= Abs(apVal) + 0.5 Then
                ' a calibration repeat: the spectrometer sent away and back, so each repeat lands on the pixels afresh
                ' (2026-11-24, 600 gr/mm: Si spans ~2 pixels and the same window gave +9.2 ... +9.9 cm-1)
                r = BlockingMove(spm, f + ParseNum(GetP(cmd, "spectro_jog_nm", "0")), "", LS_MOTOR_VALUE)
                res("t_spectro_jog_call_s") = Secs(Elapsed(tp))
                tp = Timer
                waitedS = WaitMotor(spm, gNoId, 120, res)
                res("t_spectro_jog_wait_s") = Secs(Elapsed(tp))
                res("spectro_jogged") = 1
                res("t_spectro_jog_s") = Secs(CDbl(res("t_spectro_jog_call_s")) + CDbl(res("t_spectro_jog_wait_s")))
                tp = Timer
                cur = MotorValue(spm)
                res("t_spectro_readback_s") = Secs(CDbl(res("t_spectro_readback_s")) + Elapsed(tp))
                tp = Timer
                Err.Clear
            Else
                res("spectro_jog_skipped") = 1
                res("t_spectro_jog_call_s") = 0
                res("t_spectro_jog_wait_s") = 0
                res("t_spectro_jog_s") = 0
            End If
        End If
    End If
    ' a double landing is never skipped: after a grating return the read-back shows the target while LabSpec's own
    ' repositioning left backlash it cannot show (Nicola, 2026-11-30: +1.08 / +0.92 cm-1 with spectro_before_nm on target)
    If f > 0 And f = t And GetP(cmd, "center_move", "1") = "1" And IsNumeric(cur) And cur <> "" And GetP(cmd, "spectro_force", "0") <> "1" And GetP(cmd, "spectro_double_land", "0") <> "1" Then
        If Abs(CDbl(cur) - f) <= ParseNum(GetP(cmd, "spectro_tol_nm", "0.01")) Then
            res("spectro_nm") = cur
            res("spectro_asked_nm") = f
            res("spectro_skipped") = 1                         ' already there: no move, no wait
            f = -f
        End If
    End If
    If f > 0 And f = t And GetP(cmd, "center_move", "1") = "1" Then
        If ParseNum(GetP(cmd, "spectro_approach_nm", "0")) <> 0 Then
            ' always from the same side (profile spectrometer.approach_nm): it takes the backlash out (2026-11-25,
            ' 600 gr/mm: the repositioning spread 0.15 cm-1 with -2 nm against ~0.5 without)
            apJog = ParseNum(GetP(cmd, "spectro_jog_nm", "0"))
            If Not res.Exists("spectro_jogged") Or apJog <> ParseNum(GetP(cmd, "spectro_approach_nm", "0")) Then
                ' announced: after a grating change this move took ~25 s with no heartbeat, and ls6t called the
                ' bridge stuck (2026-11-25)
                r = BlockingMove(spm, f + ParseNum(GetP(cmd, "spectro_approach_nm", "0")), "", LS_MOTOR_VALUE)
                res("t_spectro_approach_call_s") = Secs(Elapsed(tp))
                tp = Timer
                waitedS = WaitMotor(spm, gNoId, 120, res)
                res("t_spectro_approach_wait_s") = Secs(Elapsed(tp))
                res("t_spectro_approach_s") = Secs(CDbl(res("t_spectro_approach_call_s")) + CDbl(res("t_spectro_approach_wait_s")))
            Else
                res("t_spectro_approach_call_s") = 0
                res("t_spectro_approach_wait_s") = 0
                res("t_spectro_approach_s") = 0
            End If
            res("spectro_approached_from") = f + ParseNum(GetP(cmd, "spectro_approach_nm", "0"))
            tp = Timer
            Err.Clear
        End If
        r = BlockingMove(spm, f, "", LS_MOTOR_VALUE)
        If Err.Number <> 0 Then
            Fail res, ErrText("MoveMotor " & spm)
            Err.Clear
            Exit Sub
        End If
        res("t_spectro_call_s") = Secs(Elapsed(tp))
        tp = Timer
        waitedS = WaitMotor(spm, gNoId, 120, res)
        res("t_spectro_wait_s") = Secs(Elapsed(tp))
        tp = Timer
        waitedS = WaitMotor("", 0, 120, res)
        res("t_motors_after_s") = Secs(Elapsed(tp))
        If GetP(cmd, "spectro_double_land", "0") = "1" Then
            tp = Timer
            apJog = ParseNum(GetP(cmd, "spectro_jog_nm", "3"))
            If apJog = 0 Then apJog = 3
            r = BlockingMove(spm, f + apJog, "", LS_MOTOR_VALUE)
            res("t_reland_jog_call_s") = Secs(Elapsed(tp))
            waitedS = WaitMotor(spm, gNoId, 120, res)
            res("t_reland_jog_s") = Secs(Elapsed(tp))
            apVal = ParseNum(GetP(cmd, "spectro_approach_nm", "0"))
            If apVal <> 0 And apJog <> apVal Then
                r = BlockingMove(spm, f + apVal, "", LS_MOTOR_VALUE)
                waitedS = WaitMotor(spm, gNoId, 120, res)
            End If
            r = BlockingMove(spm, f, "", LS_MOTOR_VALUE)
            waitedS = WaitMotor(spm, gNoId, 120, res)
            waitedS = WaitMotor("", 0, 120, res)
            res("spectro_double_landed") = 1
            res("t_spectro_reland_s") = Secs(Elapsed(tp))
            Err.Clear
        End If
        res("spectro_asked_nm") = f
        res("spectro_nm") = MotorValue(spm)
        ' sent once more when it did not arrive (2026-11-24: 805.59 nm read after 803.97 was sent, right after a
        ' change to the 785 nm laser), as the grating is
        If IsNumeric(res("spectro_nm")) And res("spectro_nm") <> "" Then
            If Abs(CDbl(res("spectro_nm")) - f) > 1 Then
                res("spectro_first_nm") = res("spectro_nm")
                r = BlockingMove(spm, f, "", LS_MOTOR_VALUE)
                Err.Clear
                waitedS = WaitMotor(spm, gNoId, 120, res)
                waitedS = WaitMotor("", 0, 120, res)
                res("spectro_nm") = MotorValue(spm)
                res("spectro_retried") = 1
            End If
        End If
        Err.Clear
    End If
    If f < 0 Then f = -f
    tp = Timer
    FlushAcqID res, staleId, True
    Err.Clear
    res("t_flush_s") = Secs(Elapsed(tp))
    tp = Timer
    ' LabSpec's Acq can hold the script until the spectrum is taken (an extended range: 2026-11-23, 532 nm 100-1000
    ' cm-1, 5 s: ls6t called the bridge stuck after 20 s while the detector was still collecting): the heartbeat says so
    ' first, with how long it may take
    ' 2026-11-23: in a request, only the first spectrum was right; the next ones at the same spot had Si 8 cm-1 low and
    ' 2.5 x broader (area kept, LabSpec's axis and acq.* unchanged): something moving during them. Recorded around
    ' each Acq: the time since the previous spectrum, the spectrometer and grating read before, right after Acq
    ' returns and after the data, and whether any motor is busy then; settle_s waits after the previous spectrum
    mspec = GetP(cmd, "m_spectro", "Spectro")
    mgr = GetP(cmd, "m_grating", "Grating")
    If gLastAcqEnd >= 0 Then
        gap = Elapsed(gLastAcqEnd)
        res("since_last_acq_s") = Secs(gap)
        settle = ParseNum(GetP(cmd, "settle_s", "0"))
        If settle > gap Then
            res("settled_s") = Secs(settle - gap)
            If Not WaitStoppable(settle - gap) Then
                Fail res, "stopped while settling"
                Exit Sub
            End If
        End If
    End If
    res("t_settle_s") = Secs(Elapsed(tp))                ' pause between spectra (settle_s, when not held)
    ' held: the shutter really open before the exposure (2026-11-30: a hold carried into the next study read the
    ' shutter 'Off' with shutter_held 1; the fine focus scan read <= 4 counts at every step)
    If gHoldOn Then
        If Not HoldEnsure(cmd, res, "hold_before_acq") Then
            Fail res, "the held laser shutter reads '" & res("hold_before_acq_label") & "' and could not be opened again"
            Exit Sub
        End If
    End If
    res("spectro_before_acq") = MotorValue(mspec)
    res("grating_before_acq") = MotorValue(mgr)
    res("motors_busy_before_acq") = LabSpec.GetMotorStatus("", 0)
    Err.Clear
    gBlocking = "acquire"
    gBlockingS = tmo
    Beat "busy", True
    gShutterT0 = Timer
    ' from the command's start to LabSpec's Acq (the spectrometer move, the flush, the settle): the spectrum's own
    ' clock starts here (2026-11-24: a 26 s spectrometer move counted as point 0's in a series' first gap)
    tp = Timer
    res("t_to_acq_s") = Secs(Elapsed(tAll))
    LabSpec.Acq mode, ex, acc, f, t
    res("t_acq_call_s") = Secs(Elapsed(tp))              ' Acq itself (it can hold the script)
    res("spectro_after_acq_call") = MotorValue(mspec)
    res("motors_busy_after_acq_call") = LabSpec.GetMotorStatus("", 0)
    Err.Clear
    tp = Timer
    gBlocking = ""
    gBlockingS = 0
    Beat "busy", True
    If Err.Number <> 0 Then
        Fail res, ErrText("Acq")
        Err.Clear
        Exit Sub
    End If
    If ShutterOpened() Then
        LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
        res("shutter_opened") = 1
        Fail res, "the laser shutter read back '" & MotorLabel(gShutterWatch) & "' during the acquisition (LabSpec " & _
                  "opened it): cancelled; laser_off 'shutter' does not block the laser on this instrument"
        Err.Clear
        Exit Sub
    End If
    t0 = Timer
    started = False
    Do
        id = LabSpec.GetAcqID()
        If Err.Number <> 0 Then
            Fail res, ErrText("GetAcqID")
            Err.Clear
            Exit Sub
        End If
        If id > 0 And CStr(id) <> CStr(staleId) Then Exit Do
        If CStr(id) = CStr(staleId) And Elapsed(t0) > ex * acc + 60 Then
            Fail res, "LabSpec still reports the earlier result " & staleId & " instead of this acquisition's"
            Exit Sub
        End If
        If id = -2 And (started Or Elapsed(t0) > 1) Then      ' cancelled in LabSpec: the operator intervened
            gHalted = True
            gStoppedBy = "operator"
            ClosePopup
            Exit Sub
        End If
        If id = 0 Then started = True
        If id = -1 And Not started And Elapsed(t0) > 15 Then
            Fail res, "the acquisition did not start (LabSpec reports none in progress)"
            Exit Sub
        End If
        If id = -1 And started Then
            Fail res, "the acquisition ended without data"
            Exit Sub
        End If
        who = StopRequested()
        If who <> "" Then
            LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
            gStoppedBy = who
            res("cancelled") = 1
            Exit Sub
        End If
        If Elapsed(t0) > tmo Then
            LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
            Fail res, "acquisition: no data after " & tmo & " s (cancelled)"
            Exit Sub
        End If
        If ShutterOpened() Then
            LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
            res("shutter_opened") = 1
            Fail res, "the laser shutter read back '" & MotorLabel(gShutterWatch) & "' during the acquisition " & _
                      "(LabSpec opened it): cancelled; laser_off 'shutter' does not block the laser on this instrument"
            Err.Clear
            Exit Sub
        End If
        BeatNow
        LabSpec.Pause 50
    Loop
    Err.Clear
    On Error GoTo 0
    res("t_until_data_s") = Secs(Elapsed(tp))            ' after Acq returned, until LabSpec had the spectrum
    res("spectro_after_data") = MotorValue(mspec)
    res("grating_after_data") = MotorValue(mgr)
    ' with the shutter held: ShutterMode and the shutter's label read back after every spectrum (2026-11-24: the
    ' light went off 53 s into a held series and nothing said whether the shutter closed or the laser dropped)
    If gHoldOn Or GetP(cmd, "held_expected", "0") = "1" Then HoldCheck res, "hold_after_acq"
    gLastAcqEnd = Timer
    tp = Timer
    res("id") = id
    If Not WriteSpectrum(id, outPath, res) Then Exit Sub
    res("t_write_s") = Secs(Elapsed(tp))
    tp = Timer
    On Error Resume Next
    If sample <> "" Then LabSpec.PutDataInfo id, "Custom", "Sample", sample
    ' traceable from LabSpec (2026-11-23: Title, Project and Site kept LabSpec's placeholders A, C, D): the study's
    ' name, the ls6t request, and Site cleared unless given
    If GetP(cmd, "title", "") <> "" Then LabSpec.PutDataInfo id, "Custom", "Title", GetP(cmd, "title", "")
    If GetP(cmd, "project", "") <> "" Then LabSpec.PutDataInfo id, "Custom", "Project", GetP(cmd, "project", "")
    If cmd.Exists("site") Then LabSpec.PutDataInfo id, "Custom", "Site", GetP(cmd, "site", "")
    Err.Clear
    If GetP(cmd, "remark", "") <> "" Then
        LabSpec.PutDataInfo id, "Custom", "Remark", "ls6t " & gSeq & ": " & GetP(cmd, "remark", "")
    Else
        LabSpec.PutDataInfo id, "Custom", "Remark", "ls6t " & gSeq
    End If
    Err.Clear
    If native <> "" Then
        r = LabSpec.Save(id, native, "")
        res("native_ok") = 0
        If Err.Number = 0 And r = 0 Then res("native_ok") = 1
        Err.Clear
    End If
    On Error GoTo 0
    res("t_save_s") = Secs(Elapsed(tp))                  ' sample, remark and the .l6s
    If ex > 0 Then res("exposure_s") = ex       ' auto exposure: the time used is in the file's acq.* lines
    res("accumulations") = acc
    res("detector_temp_c") = DetectorTemp()
    res("t_acquire_total_s") = Secs(Elapsed(tAll))
End Sub

Function NumList(s)
    ' "0,2,4" -> an array of doubles (MapEx's axes)
    Dim parts, i, a()
    parts = Split(s, ",")
    ReDim a(UBound(parts))
    For i = 0 To UBound(parts)
        a(i) = CDbl(ParseNum(parts(i)))
    Next
    NumList = a
End Function

'' The spectral band a map shows (Nicola, 2026-11-25: "during mapping show me the map with the silicon peak"):
' LabSpec's red cursors, PutValue id, "PointerLimits", switched on with "ActiveCursors" (index 0: ACTIVATE_CURSOR 1,
' + ACTIVATE_BASELINE 2). The help lists red 1 X, red 1 Y, red 2 X, ... but HORIBA's own script sets indexes 0 and
' 1 as the two limits, and with 0 and 2 LabSpec drew one red limit and a green cursor (T9.11, 2026-11-25): 0 and
' 1 here, the whole array reported before and after. HORIBA's
' "Axial Resolution.vbs" sets DisplayUnit 1/cm, then the limits in cm-1 (280 / 320 around a 300 cm-1 window):
' the values are in the display unit; with nm displayed they are given in nm, other units are set to 1/cm first.
Function JoinArr(v)
    Dim k, s
    s = ""
    If IsArray(v) Then
        For k = LBound(v) To UBound(v)
            If k > LBound(v) Then s = s & ";"
            s = s & v(k)
        Next
    End If
    JoinArr = s
End Function

Sub SetBand(id, cmd, res, tag)
    Dim u, arr, ac, f, t, las, a, b, rb, want, cur
    f = ParseNum(GetP(cmd, "band_from_cm1", "0"))
    t = ParseNum(GetP(cmd, "band_to_cm1", "0"))
    las = ParseNum(GetP(cmd, "band_laser_nm", "0"))
    On Error Resume Next
    u = ""
    LabSpec.GetValue 0, "DisplayUnit", u
    Err.Clear
    res(tag & "_unit_before") = u
    If InStr(LCase(u), "cm") > 0 Then
        a = f
        b = t
    ElseIf LCase(Trim(u)) = "nm" And las > 0 Then
        a = 1E7 / (1E7 / las - f)
        b = 1E7 / (1E7 / las - t)
    Else
        LabSpec.PutValue 0, "DisplayUnit", "1/cm"
        res(tag & "_unit_set") = "1/cm"
        a = f
        b = t
    End If
    LabSpec.GetValue id, "PointerLimits", arr
    If Err.Number <> 0 Or Not IsArray(arr) Then
        res(tag & "_set") = 0
        res(tag & "_error") = "GetValue PointerLimits: " & ErrText("PointerLimits")
        Err.Clear
        Exit Sub
    End If
    res(tag & "_array_before") = JoinArr(arr)
    arr(0) = a
    arr(1) = b
    LabSpec.PutValue id, "PointerLimits", arr
    If Err.Number <> 0 Then
        res(tag & "_set") = 0
        res(tag & "_error") = "PutValue PointerLimits: " & ErrText("PointerLimits")
        Err.Clear
        Exit Sub
    End If
    ' the red cursor switched on (and its baseline when asked) only if it is not already: on a live map that
    ' read 1;1;1, writing it read back 0;0;0 (T9.13, 2026-11-25), the cursors still drawn
    LabSpec.GetValue id, "ActiveCursors", ac
    If Err.Number = 0 And IsArray(ac) Then
        res(tag & "_active_before") = JoinArr(ac)
        want = 1
        If GetP(cmd, "band_baseline", "0") = "1" Then want = 3
        cur = CLng(ParseNum(CStr(ac(0))))
        If (cur And want) <> want Then
            ac(0) = cur Or want
            LabSpec.PutValue id, "ActiveCursors", ac
            res(tag & "_active_written") = JoinArr(ac)
            ac = Empty
            LabSpec.GetValue id, "ActiveCursors", ac
        End If
        If IsArray(ac) Then res(tag & "_active_after") = JoinArr(ac)
    End If
    Err.Clear
    LabSpec.GetValue id, "PointerLimits", rb
    If Err.Number = 0 And IsArray(rb) Then
        res(tag & "_readback") = rb(0) & ";" & rb(1)
        res(tag & "_array_after") = JoinArr(rb)
    End If
    Err.Clear
    res(tag & "_set") = 1
    res(tag & "_sent") = a & ";" & b
    res(tag & "_on") = id
End Sub

' A maintainer's look at (and repair of) a data object's cursors: `ls6t bridge call cursors id=0`, and
' set="2:<value>;..." / active="0:1;..." to write single indexes (2026-11-25: .16-.18 wrote 535.7 into index 2 of
' LabSpec's default cursors, and new maps inherit it)
Sub VCursors(cmd, res)
    Dim id, arr, ac, parts, k, kv
    id = CLng(ParseNum(GetP(cmd, "id", "0")))
    On Error Resume Next
    LabSpec.GetValue id, "PointerLimits", arr
    If Err.Number <> 0 Or Not IsArray(arr) Then
        Fail res, "GetValue PointerLimits: " & ErrText("PointerLimits")
        Err.Clear
        Exit Sub
    End If
    res("limits_before") = JoinArr(arr)
    LabSpec.GetValue id, "ActiveCursors", ac
    If IsArray(ac) Then res("active_before") = JoinArr(ac)
    Err.Clear
    If GetP(cmd, "set", "") <> "" Then
        parts = Split(GetP(cmd, "set", ""), ";")
        For k = 0 To UBound(parts)
            kv = Split(parts(k), ":")
            If UBound(kv) = 1 Then arr(CLng(kv(0))) = ParseNum(kv(1))
        Next
        LabSpec.PutValue id, "PointerLimits", arr
        res("limits_written") = JoinArr(arr)
    End If
    If GetP(cmd, "active", "") <> "" And IsArray(ac) Then
        parts = Split(GetP(cmd, "active", ""), ";")
        For k = 0 To UBound(parts)
            kv = Split(parts(k), ":")
            If UBound(kv) = 1 Then ac(CLng(kv(0))) = CLng(ParseNum(kv(1)))
        Next
        LabSpec.PutValue id, "ActiveCursors", ac
        res("active_written") = JoinArr(ac)
    End If
    If Err.Number <> 0 Then
        Fail res, ErrText("PutValue")
        Err.Clear
        Exit Sub
    End If
    arr = Empty
    LabSpec.GetValue id, "PointerLimits", arr
    If IsArray(arr) Then res("limits_after") = JoinArr(arr)
    ac = Empty
    LabSpec.GetValue id, "ActiveCursors", ac
    If IsArray(ac) Then res("active_after") = JoinArr(ac)
    Err.Clear
End Sub

' A data object's display exported as a picture with its cursors (map.live_band: where LabSpec put the red
' cursors, without looking at the screen). As HORIBA's "Cut-Off.vbs" does: Paint EXPORT_WMF (2), the data's ID,
' SHOW_SINGLE + SHOW_CURSORS (10), a .wmf path whose folder exists.
Sub VPaint(cmd, res)
    Dim id, path, r, u, xf, xt, las, p
    id = CLng(ParseNum(GetP(cmd, "id", "0")))
    path = GetP(cmd, "path", "")
    If path = "" Then
        Fail res, "paint needs 'path'"
        Exit Sub
    End If
    On Error Resume Next
    ' the data's window brought to the front first: SetScaleEx sets the active window's scale, and Paint drew the
    ' stored view (T9.13: picture_scale 305.7-735.7 sent, the picture 100-2250 cm-1, 0-5800 counts)
    LabSpec.Exec id, LS_SHOW_DATA, p
    Err.Clear
    LabSpec.Pause 300
    ' the display zoomed on the band first (SetScaleEx: the view's own units; nm converted with the laser)
    If GetP(cmd, "x_from_cm1", "") <> "" Then
        xf = ParseNum(GetP(cmd, "x_from_cm1", "0"))
        xt = ParseNum(GetP(cmd, "x_to_cm1", "0"))
        las = ParseNum(GetP(cmd, "laser_nm", "0"))
        u = ""
        LabSpec.GetValue 0, "DisplayUnit", u
        Err.Clear
        If LCase(Trim(u)) = "nm" And las > 0 Then
            xf = 1E7 / (1E7 / las - xf)
            xt = 1E7 / (1E7 / las - xt)
        End If
        LabSpec.SetScaleEx id, xf, xt, ParseNum(GetP(cmd, "y_from", "0")), ParseNum(GetP(cmd, "y_to", "0"))
        If Err.Number <> 0 Then
            res("scale_error") = ErrText("SetScaleEx")
            Err.Clear
        Else
            res("scale_set") = xf & ";" & xt & ";" & GetP(cmd, "y_from", "0") & ";" & GetP(cmd, "y_to", "0")
            LabSpec.SetScale xf, xt, ParseNum(GetP(cmd, "y_from", "0")), ParseNum(GetP(cmd, "y_to", "0"))
            Err.Clear
            LabSpec.Pause 300
        End If
    End If
    r = LabSpec.Paint(2, id, CLng(ParseNum(GetP(cmd, "flags", "10"))), 0, 0, 0, 0, path)
    If Err.Number <> 0 Then
        Fail res, ErrText("Paint")
        Err.Clear
        Exit Sub
    End If
    res("paint_return") = r
    res("exists") = Bit(fso.FileExists(path))
    If Not fso.FileExists(path) Then Fail res, "LabSpec wrote no picture (Paint returned " & r & ")"
End Sub

Sub VView(cmd, res)
    Dim name, action, kind, id, arr, dataId, mapId, pid, r, p, fv, tv, ax, ay, axA(), ayA(), k
    Dim vals(1), labels(1), units(1), disp(1)
    name = GetP(cmd, "name", "view")
    action = GetP(cmd, "action", "")
    kind = GetP(cmd, "kind", "map")
    id = CLng(ParseNum(GetP(cmd, "id", "0")))
    vals(0) = ParseNum(GetP(cmd, "x", "0"))
    vals(1) = ParseNum(GetP(cmd, "y", "0"))
    labels(0) = "X"
    labels(1) = "Y"
    units(0) = "um"       ' mkm was shown literally on LabSpec's map axes (2026-11-24)
    units(1) = "um"
    disp(0) = 1
    disp(1) = 0
    fv = ParseNum(GetP(cmd, "vfrom", "0"))
    tv = ParseNum(GetP(cmd, "vto", "0"))
    On Error Resume Next
    If action = "create" Then
        If kind = "mapex" Then
            ' a map of known size: MapEx, as HORIBA's own map macro does (macros\horiba.vbm: MapEx(CREATE_MAP, 0,
            ' SpectrumID, index, AxisX, AxisY, Labels, Units), then ADD_TO_MAP with index = iy * SizeX + ix).
            ' 2026-11-23: Map() returned E_FAIL with the range 0 - 0 (its From / To average the intensity)
            ax = NumList(GetP(cmd, "axis_x", "0"))
            ay = NumList(GetP(cmd, "axis_y", "0"))
            ' MapEx takes its axes as declared arrays: a Variant holding an array (what NumList returns, or what a
            ' dictionary keeps) crashed LabSpec in MapEx CREATE (2026-11-24, reproduced offline by Nicola). Copied
            ' into arrays declared here, before every call
            ReDim axA(UBound(ax))
            For k = 0 To UBound(ax)
                axA(k) = CDbl(ax(k))
            Next
            ReDim ayA(UBound(ay))
            For k = 0 To UBound(ay)
                ayA(k) = CDbl(ay(k))
            Next
            mapId = LabSpec.MapEx(LS_CREATE_MAP, 0, id, CLng(ParseNum(GetP(cmd, "index", "0"))), axA, ayA, labels, units)
            res("mapex_return") = mapId
            If Err.Number = 0 And mapId > 0 Then
                LabSpec.Exec mapId, LS_SHOW_DATA, p
                gViews(name) = Array("mapex", 0, mapId, ax, ay)
                If GetP(cmd, "band_from_cm1", "") <> "" Then SetBand mapId, cmd, res, "band"
            ElseIf Err.Number = 0 Then
                Fail res, "LabSpec could not create the map (MapEx returned " & mapId & "; LabSpec's last error: " & _
                          LabSpecError() & ")"
            End If
        ElseIf kind = "map" Then
            r = LabSpec.Map(LS_CREATE_MAP, dataId, mapId, id, vals, labels, units, disp, fv, tv)
            res("map_create_return") = r
            ' 2026-11-23: a 3 x 3 map with one window (637.75 nm, 1200) got r < 0: once more without the spectral
            ' range given (LabSpec's own then), and LabSpec's last error said
            res("map_create_range") = fv & "-" & tv
            If Err.Number = 0 And r < 0 And (fv <> 0 Or tv <> 0) Then
                fv = 0
                tv = 0
                r = LabSpec.Map(LS_CREATE_MAP, dataId, mapId, id, vals, labels, units, disp, fv, tv)
                res("map_create_return_2") = r
            End If
            If Err.Number = 0 And r < 0 Then Fail res, "LabSpec could not create the map (Map returned " & r & _
                                                       ", spectral range " & res("map_create_range") & _
                                                       "; LabSpec's last error: " & LabSpecError() & ")"
            If Err.Number = 0 And r >= 0 Then
                LabSpec.Exec mapId, LS_SHOW_DATA, p
                gViews(name) = Array("map", dataId, mapId)
            End If
        Else
            pid = LabSpec.Profile(LS_CREATE_PROFILE, 0, id, ParseNum(GetP(cmd, "value", "0")), _
                                  GetP(cmd, "unit", "s"), GetP(cmd, "label", "time"))
            If Err.Number = 0 And pid > 0 Then
                LabSpec.Exec pid, LS_SHOW_DATA, p
                gViews(name) = Array("profile", 0, pid)
            ElseIf Err.Number = 0 Then
                Fail res, "LabSpec could not create the profile"
            End If
        End If
    ElseIf Not gViews.Exists(name) Then
        Fail res, "no view " & name
    ElseIf action = "add" Then
        arr = gViews(name)
        If arr(0) = "mapex" Then
            ax = arr(3)
            ay = arr(4)
            ReDim axA(UBound(ax))
            For k = 0 To UBound(ax)
                axA(k) = CDbl(ax(k))
            Next
            ReDim ayA(UBound(ay))
            For k = 0 To UBound(ay)
                ayA(k) = CDbl(ay(k))
            Next
            mapId = LabSpec.MapEx(LS_ADD_TO_MAP, arr(2), id, CLng(ParseNum(GetP(cmd, "index", "0"))), axA, ayA, _
                                  labels, units)
            If Err.Number = 0 And mapId > 0 Then
                gViews(name) = Array("mapex", 0, mapId, arr(3), arr(4))
            Else
                mapId = arr(2)
            End If
            LabSpec.Exec mapId, LS_SHOW_DATA, p
        ElseIf arr(0) = "map" Then
            dataId = arr(1)
            mapId = arr(2)
            r = LabSpec.Map(LS_ADD_TO_MAP, dataId, mapId, id, vals, labels, units, disp, fv, tv)
            gViews(name) = Array("map", dataId, mapId)
            LabSpec.Exec mapId, LS_SHOW_DATA, p
        Else
            LabSpec.Profile LS_ADD_TO_PROFILE, arr(2), id, ParseNum(GetP(cmd, "value", "0")), "", ""
            LabSpec.Exec arr(2), LS_SHOW_DATA, p
        End If
    ElseIf action = "save" Then
        arr = gViews(name)
        r = LabSpec.Save(arr(2), GetP(cmd, "path", ""), "")
        If Err.Number = 0 And r <> 0 Then Fail res, "LabSpec could not save the view"
        res("path") = GetP(cmd, "path", "")
    Else
        Fail res, "view action " & action
    End If
    If Err.Number <> 0 Then Fail res, ErrText("view " & action)
    Err.Clear
    On Error GoTo 0
    res("view") = name
End Sub

' Joins an array of formatted numeric strings with commas, normalising locale decimal separators once per line.
Function JoinNums(arr)
    If gSep = "." Then
        JoinNums = Join(arr, ",")
    Else
        JoinNums = Replace(Replace(Join(arr, vbTab), gSep, "."), vbTab, ",")
    End If
End Function

' Writes image `id` (a video frame) as '# key=value' header lines (axis types, sizes, units and values), then its
' pixel values, comma-separated, 256 per line, in LabSpec's order. Python decodes and draws it.
Function WriteImage(id, outPath, res)
    WriteImage = WriteData(id, outPath, res, "video")
End Function

' Writes data object `id` (a video frame, a map...) as '# key=value' header lines (axis types, sizes, units, values)
' and its values in LabSpec's order, comma-separated, 256 per line.
Function WriteData(id, outPath, res, kind)
    Dim data, at, sz, au, ax, ts, tmp, i, j, n, buf, d2, n1, n2
    Dim total, chunk, start, part, cnt, k, via
    WriteData = False
    On Error Resume Next
    GetArr id, "AxisType", LS_VT_BSTR, at
    GetArr id, "AxisSize", LS_VT_R8, sz
    GetArr id, "AxisUnits", LS_VT_BSTR, au
    GetArr id, "Axis", LS_VT_R8, ax
    Err.Clear
    ' maps: the values in chunks (GetValueSimplePart, in the type library), so a large map is never one array
    chunk = 0
    If kind = "map" Then chunk = CLng(gChunk)
    total = 0
    If chunk > 0 And IsArray(sz) Then
        total = 1
        For i = 0 To UBound(sz)
            If CLng(sz(i)) > 0 Then total = total * CLng(sz(i))
        Next
        ' two values asked must give two values, else the call counts something else (bytes?): read it whole
        part = LabSpec.GetValueSimplePart(id, "Data", 0, LS_VT_R4, 0, 2)
        If Err.Number <> 0 Or Not IsArray(part) Then
            chunk = 0
            Err.Clear
        ElseIf UBound(part) - LBound(part) + 1 <> 2 Then
            chunk = 0
            res("chunk_note") = "GetValueSimplePart gave " & (UBound(part) - LBound(part) + 1) & " values for 2"
        End If
    End If
    If chunk = 0 Then
        via = GetArr(id, "Data", LS_VT_R4, data)
        If via = "" Then
            Fail res, ErrText("GetValue Data (" & kind & ")")
            Err.Clear
            Exit Function
        End If
        res("data_via") = via
    Else
        res("data_via") = "GetValueSimplePart"
    End If
    tmp = outPath & ".tmp"
    Set ts = fso.CreateTextFile(tmp, True, True)
    If Err.Number <> 0 Then
        Fail res, ErrText("cannot write " & outPath)
        Err.Clear
        Exit Function
    End If
    ts.WriteLine "# kind=" & kind
    ts.WriteLine "# id=" & id
    If IsArray(at) Then
        ReDim buf(UBound(at))
        For i = 0 To UBound(at)
            buf(i) = CStr(at(i))
        Next
        ts.WriteLine "# axis_types=" & Join(buf, ",")
    End If
    If IsArray(sz) Then
        ReDim buf(UBound(sz))
        For i = 0 To UBound(sz)
            buf(i) = CStr(sz(i))
        Next
        ts.WriteLine "# axis_sizes=" & JoinNums(buf)
    End If
    If IsArray(au) Then
        ReDim buf(UBound(au))
        For i = 0 To UBound(au)
            buf(i) = CStr(au(i))
        Next
        ts.WriteLine "# axis_units=" & Join(buf, ",")
    End If
    If IsArray(ax) Then
        ReDim buf(UBound(ax))
        For i = 0 To UBound(ax)
            buf(i) = CStr(ax(i))
        Next
        ts.WriteLine "# axis_values=" & JoinNums(buf)
    End If
    If chunk > 0 Then
        ts.WriteLine "# data_dims=" & total
        ReDim buf(255)
        start = 0
        Do While start < total
            cnt = chunk
            If start + cnt > total Then cnt = total - start
            part = LabSpec.GetValueSimplePart(id, "Data", 0, LS_VT_R4, start, cnt)
            If Err.Number <> 0 Or Not IsArray(part) Then
                Fail res, ErrText("GetValueSimplePart at " & start)
                Err.Clear
                ts.Close
                Exit Function
            End If
            If UBound(part) - LBound(part) + 1 <> cnt Then
                Fail res, "GetValueSimplePart gave " & (UBound(part) - LBound(part) + 1) & " values for " & cnt & _
                          " at " & start & ": set mapping.export_chunk to 0"
                ts.Close
                Exit Function
            End If
            k = 0
            For j = LBound(part) To UBound(part)
                buf(k) = CStr(part(j))
                k = k + 1
                If k = 256 Then
                    ts.WriteLine JoinNums(buf)
                    k = 0
                End If
            Next
            If k > 0 Then
                ReDim Preserve buf(k - 1)
                ts.WriteLine JoinNums(buf)
                ReDim buf(255)
            End If
            start = start + cnt
            BeatNow
        Loop
        ts.Close
        If fso.FileExists(outPath) Then fso.DeleteFile outPath, True
        fso.MoveFile tmp, outPath
        Err.Clear
        On Error GoTo 0
        res("pixels") = total
        WriteData = True
        Exit Function
    End If
    ' the pixel values: one or two dimensions
    n2 = -1
    n1 = UBound(data, 1)
    n2 = UBound(data, 2)
    If Err.Number <> 0 Then
        Err.Clear
        n2 = -1
    End If
    If n2 >= 0 Then
        ts.WriteLine "# data_dims=" & (n1 + 1) & "," & (n2 + 1)
        ReDim buf(n1)
        For j = 0 To n2
            For i = 0 To n1
                buf(i) = CStr(data(i, j))
            Next
            ts.WriteLine JoinNums(buf)
        Next
        n = (n1 + 1) * (n2 + 1)
    Else
        ts.WriteLine "# data_dims=" & (n1 + 1)
        ReDim buf(255)
        k = 0
        For i = 0 To n1
            buf(k) = CStr(data(i))
            k = k + 1
            If k = 256 Then
                ts.WriteLine JoinNums(buf)
                k = 0
                BeatNow
            End If
        Next
        If k > 0 Then
            ReDim Preserve buf(k - 1)
            ts.WriteLine JoinNums(buf)
        End If
        n = n1 + 1
    End If
    ts.Close
    If fso.FileExists(outPath) Then fso.DeleteFile outPath, True
    fso.MoveFile tmp, outPath
    If Err.Number <> 0 Then
        Fail res, ErrText("cannot write " & outPath)
        Err.Clear
        Exit Function
    End If
    On Error GoTo 0
    res("pixels") = n
    WriteData = True
End Function

' Waits `seconds`, answering stop requests and writing the heartbeat; False when stopped (gStoppedBy says who)
Function WaitStoppable(seconds)
    Dim t0, who
    WaitStoppable = True
    t0 = Timer
    Do While Elapsed(t0) < seconds
        who = StopRequested()
        If who <> "" Then
            gStoppedBy = who
            WaitStoppable = False
            Exit Function
        End If
        BeatNow
        VidKeep
        LabSpec.Pause 50
    Loop
End Function

' A copy of the current video frame (the live view goes on), or 0
Function GrabFrame(res)
    Dim vid, clone, p
    GrabFrame = 0
    On Error Resume Next
    vid = LabSpec.Video(LS_GET_VIDEO_ID)
    If Err.Number <> 0 Or vid <= 0 Then
        Err.Clear
        vid = LabSpec.GetActiveData("Video")
    End If
    clone = 0
    If vid > 0 Then clone = LabSpec.Exec(vid, LS_CLONE_DATA, p)
    If Err.Number <> 0 Or clone <= 0 Then
        Fail res, ErrText("no video frame (video id " & vid & ")")
        Err.Clear
        clone = 0
    End If
    On Error GoTo 0
    GrabFrame = clone
End Function

' A frame of the video camera. The live frame is cloned (the live view goes on), written for Python (out &
' ".video.txt") and saved by LabSpec in each image format it accepts (out & "." & format). With laser_s > 0 a frame
' is first taken without the laser (out & ".nolaser.video.txt"), then the laser shutter (motor m_laser_shutter) is
' opened in manual shutter mode for laser_s, the frame is taken while it is open, and the shutter is closed and the
' shutter mode restored on every path out (frames are written to disk only after it is closed).
Sub VVideo(cmd, res)
    Dim outBase, cam, vid, wasOn, clone, clone0, p, shutter, laserS, oldMode, newMode, fmts, i, r, settle
    Dim opened, ok, acqS, aid, tA, keepOn, t0v, illum0
    outBase = GetP(cmd, "out", "")
    acqS = ParseNum(GetP(cmd, "during_acq_s", "0"))
    cam = GetP(cmd, "camera", "")
    settle = ParseNum(GetP(cmd, "settle_s", "1.5"))
    laserS = ParseNum(GetP(cmd, "laser_s", "0"))
    shutter = GetP(cmd, "m_laser_shutter", "")
    fmts = Split(GetP(cmd, "formats", "png,jpg,bmp,tif"), ",")
    If outBase = "" Then
        Fail res, "video needs 'out'"
        Exit Sub
    End If
    If laserS > 0 And shutter = "" Then
        Fail res, "video with the laser needs the laser shutter's motor name (profile motors.laser_shutter)"
        Exit Sub
    End If
    opened = False
    ok = True
    On Error Resume Next
    wasOn = False
    vid = VidId()
    If vid > 0 Then wasOn = True
    Err.Clear
    r = CameraFor(cam, wasOn, GetP(cmd, "switch_camera", "0") = "1", GetP(cmd, "stop_video", "0") = "1", res)
    If r <> "" Then                         ' no frame from another camera than the one asked
        Fail res, r
        Exit Sub
    End If
    keepOn = res.Exists("camera_restart")       ' it ran before the switch: it stays on afterwards
    If keepOn Then wasOn = False
    clone = 0
    If GetP(cmd, "extended", "0") = "1" Then
        ' LabSpec's extended video: a still image stitched over the area and settings made in LabSpec's interface
        ' (SetExtendedVideo, which would set them, is in the manual but not in this build). The stage moves.
        If laserS > 0 Or acqS > 0 Then
            Fail res, "extended video takes no laser (laser_s, during_acq_s)"
            Exit Sub
        End If
        If gVidOff Then
            Fail res, "the bridge stopped the live video: start it first (instrument camera_on), then the extended video"
            Exit Sub
        End If
        tA = Timer
        r = LabSpec.Video(LS_START_EXTENDED_VIDEO)
        If Err.Number <> 0 Or r = -1 Then
            Fail res, ErrText("extended video (returned " & r & ")")
            Err.Clear
            Exit Sub
        End If
        res("extended") = 1
        res("extended_returned") = r
        res("extended_s") = Secs(Elapsed(tA))
        ' a returned id > 0 is the image; otherwise the active video image
        If r > 0 Then clone = LabSpec.Exec(r, LS_CLONE_DATA, p)
        If Err.Number <> 0 Then
            clone = 0
            Err.Clear
        End If
        wasOn = True
    ElseIf Not wasOn Then
        illum0 = IllumBefore(cmd)
        VidSettle
        LabSpec.Video LS_START_VIDEO
        If Err.Number <> 0 Then
            Fail res, ErrText("Video start")
            Err.Clear
            Exit Sub
        End If
        gVidOff = False
        gVidOwn = True                      ' started here: VidKeep keeps the live image going
        t0v = Timer
        Do                                  ' as HORIBA: GET_VIDEO_ID polled after the start until > 0
            LabSpec.Pause 100
            vid = LabSpec.Video(LS_GET_VIDEO_ID)
            If Err.Number <> 0 Then
                vid = 0
                Err.Clear
            End If
            If vid > 0 Or Elapsed(t0v) > 5 Then Exit Do
        Loop
        IllumRestore cmd, illum0, res
        r = CameraCheck(res)
        If r <> "" Then
            Fail res, r
            Exit Sub
        End If
    End If
    ' let the camera settle (exposure, live image)
    ok = WaitStoppable(settle)
    clone0 = 0
    If ok And laserS > 0 Then
        ' a frame without the laser first: the difference with the lit frame shows the spot alone
        clone0 = GrabFrame(res)
        oldMode = LSValue(0, "ShutterMode")
        newMode = LS_SHUTTER_MANUAL
        LabSpec.PutValue 0, "ShutterMode", newMode
        Err.Clear
        opened = True                     ' close it below, even if opening reported an error
        If Not ShutterTo(shutter, True, cmd, res, "shutter_open") Then
            Fail res, "opening the laser shutter (" & shutter & "): it reads back '" & res("shutter_open_label") & "'"
            ok = False
        End If
        If ok Then ok = WaitStoppable(laserS)
    End If
    If ok And acqS > 0 Then
        ' the beam during a Raman acquisition (LabSpec opens the shutter itself): a frame before, one half-way
        clone0 = GrabFrame(res)
        aid = LabSpec.GetAcqID()
        LabSpec.Acq LS_ACQ_SPECTRUM + LS_ACQ_NO_SPIKE_REMOVING, acqS, 1, ParseNum(GetP(cmd, "acq_from_nm", "0")), _
                    ParseNum(GetP(cmd, "acq_to_nm", "0"))
        If Err.Number <> 0 Then
            Fail res, ErrText("Acq (for the frame during an acquisition)")
            Err.Clear
            ok = False
        End If
        If ok Then ok = WaitStoppable(acqS / 2)
        If ok Then clone = GrabFrame(res)
        tA = Timer
        Do
            aid = LabSpec.GetAcqID()
            If Err.Number <> 0 Or aid > 0 Or aid = -2 Then Exit Do
            If Not ok Or Elapsed(tA) > acqS + 30 Then
                LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
                Exit Do
            End If
            BeatNow
            LabSpec.Pause 50
        Loop
        If aid > 0 Then LabSpec.Exec aid, LS_REMOVE_DATA, p
        Err.Clear
        res("during_acq_s") = acqS
    End If
    If ok And clone = 0 Then clone = GrabFrame(res)
    ' the laser off first, whatever happened
    If opened Then
        res("shutter_closed") = Bit(ShutterTo(shutter, False, cmd, res, "shutter_close"))
        RestoreShutterMode oldMode
        Err.Clear
    End If
    res("laser_s") = laserS
    If Not wasOn And Not keepOn Then
        If GetP(cmd, "stop_video", "0") = "1" Then
            res("video_stopped") = Bit(StopVideoHoriba(res))
        Else
            res("video_left_on") = 1         ' not stopped from a script unless allowed: Video(STOP_VIDEO) hung
        End If
    End If
    Err.Clear
    On Error GoTo 0
    If clone0 > 0 Then
        If WriteImage(clone0, outBase & ".nolaser.video.txt", res) Then res("out_nolaser") = outBase & ".nolaser.video.txt"
        On Error Resume Next
        LabSpec.Exec clone0, LS_REMOVE_DATA, p
        Err.Clear
        On Error GoTo 0
    End If
    If clone > 0 Then
        res("id") = clone
        If WriteImage(clone, outBase & ".video.txt", res) Then res("out") = outBase & ".video.txt"
        On Error Resume Next
        For i = 0 To UBound(fmts)
            If Trim(fmts(i)) <> "" Then         ' formats "" (the camera focus): the frame for Python only
                r = LabSpec.Save(clone, outBase & "." & fmts(i), fmts(i))
                res("saved_" & fmts(i)) = Bit(Err.Number = 0 And r = 0)
                Err.Clear
            End If
        Next
        LabSpec.Exec clone, LS_REMOVE_DATA, p
        Err.Clear
        On Error GoTo 0
    End If
    res("x_um") = MotorValue(GetP(cmd, "m_x", "X"))
    res("y_um") = MotorValue(GetP(cmd, "m_y", "Y"))
    res("objective") = MotorLabel(GetP(cmd, "m_objective", "Objective"))
    res("camera") = VidCam()                     ' the orientation found is remembered per camera
    ' the illumination as LabSpec shows it: IlluminatorV and uLight (two controls; they may disagree, 2026-11-23)
    If GetP(cmd, "m_illumination", "") <> "" Then res("illumination") = MotorLabel(GetP(cmd, "m_illumination", ""))
    If GetP(cmd, "m_illumination_light", "") <> "" Then res("illumination_light") = MotorLabel(GetP(cmd, "m_illumination_light", ""))
End Sub

' ---------------------------------------------------------------- guided adjustment
' The signal of a line in spectrum `id`: (highest point in the window - the window's edge level) / exposure, after a
' 3-point median so a cosmic ray (one or two pixels; the loop runs without spike removal) does not count.
' The window is given in nm and in 1/cm; the one matching the spectrum's x unit is used. ymax: the spectrum's top.
Function GuideMetric(id, loNm, hiNm, loCm, hiCm, ex, ByRef ymax)
    Dim xy, at, au, i, n, xu, lo, hi, peak, edge, ne, xs(), ys(), md(), m, k, w, e, a, b, c
    GuideMetric = -1
    ymax = 0
    On Error Resume Next
    LabSpec.GetValue id, "XYData", xy
    If Err.Number <> 0 Or Not IsArray(xy) Then
        Err.Clear
        Exit Function
    End If
    xu = "nm"
    LabSpec.GetValue id, "AxisType", at
    LabSpec.GetValue id, "AxisUnits", au
    If IsArray(at) And IsArray(au) Then
        For i = 0 To UBound(at)
            If CStr(at(i)) = "Spectr" Then xu = LCase(CStr(au(i)))
        Next
    End If
    Err.Clear
    On Error GoTo 0
    lo = loNm
    hi = hiNm
    If InStr(xu, "cm") > 0 Then
        lo = loCm
        hi = hiCm
    End If
    n = UBound(xy, 2)
    ReDim xs(n)
    ReDim ys(n)
    m = -1
    For i = 0 To n
        If xy(1, i) > ymax Then ymax = xy(1, i)
        If xy(0, i) >= lo And xy(0, i) <= hi Then
            m = m + 1
            xs(m) = xy(0, i)
            ys(m) = xy(1, i)
        End If
    Next
    If m < 4 Then Exit Function
    ReDim md(m)
    For i = 0 To m
        a = ys(i)
        b = ys(i)
        c = ys(i)
        If i > 0 Then a = ys(i - 1)
        If i < m Then c = ys(i + 1)
        ' the median of three
        If (a - b) * (c - a) >= 0 Then
            md(i) = a
        ElseIf (b - a) * (c - b) >= 0 Then
            md(i) = b
        Else
            md(i) = c
        End If
    Next
    peak = md(0)
    For i = 0 To m
        If md(i) > peak Then peak = md(i)
    Next
    ' the edge level: the mean of the outer sixth of the window on each side
    w = Int((m + 1) / 6)
    If w < 1 Then w = 1
    edge = 0
    ne = 0
    For k = 0 To w - 1
        edge = edge + md(k) + md(m - k)
        ne = ne + 2
    Next
    edge = edge / ne
    e = ex
    If e <= 0 Then e = 1
    GuideMetric = (peak - edge) / e
End Function

Function NumText(v)
    If Abs(v) >= 100 Then
        NumText = Fmt(Round(v, 0))
    Else
        NumText = Fmt(Round(v, 2))
    End If
End Function

' A fast closed loop for a manual adjustment: short acquisitions, the line's signal after each, shown live to the
' operator (a LabSpec dialog, or the status bar), until the goal is met; then STOP is shown. Modes: reach (signal
' >= target), drop (signal <= target), maximize (the signal rose and has just fallen drop_frac below its best:
' the best position was passed). A spectrum near saturation stops at once. The operator ends it with Done or
' Abort; ls6t with stop.flag; max_s limits it.
Sub VGuide(cmd, res)
    Dim txt, mode, target, f, t, loNm, hiNm, loCm, hiCm, ex, maxS, stableN, dropF, sat, outPath, ui, unitL
    Dim useDlg, st, t0, n, nOk, nDrop, maxv, tmax, reason, id, prev, v, ymax, ts, tmp, tt, who, tA, show
    Dim stopMsg, tgtText, dlgClosed, p, t1, rose
    txt = GetP(cmd, "text", "Adjust slowly")
    mode = GetP(cmd, "mode", "reach")
    target = ParseNum(GetP(cmd, "target", "0"))
    f = ParseNum(GetP(cmd, "from_nm", "0"))
    t = ParseNum(GetP(cmd, "to_nm", "0"))
    loNm = ParseNum(GetP(cmd, "lo_nm", "0"))
    hiNm = ParseNum(GetP(cmd, "hi_nm", "0"))
    loCm = ParseNum(GetP(cmd, "lo_cm1", "0"))
    hiCm = ParseNum(GetP(cmd, "hi_cm1", "0"))
    ex = ParseNum(GetP(cmd, "exposure_s", "0.2"))
    maxS = ParseNum(GetP(cmd, "max_s", "120"))
    stableN = CLng(ParseNum(GetP(cmd, "stable_n", "2")))
    dropF = ParseNum(GetP(cmd, "drop_frac", "0.1"))
    sat = ParseNum(GetP(cmd, "sat", "60000"))
    outPath = GetP(cmd, "out", "")
    ui = GetP(cmd, "ui", "dialog")
    unitL = GetP(cmd, "unit", "counts/s")
    If outPath = "" Then
        Fail res, "guide needs 'out'"
        Exit Sub
    End If
    If mode = "maximize" Then
        tgtText = "the best (ls6t says STOP just after it)"
    ElseIf mode = "drop" Then
        tgtText = "<= " & NumText(target) & " " & unitL
    Else
        tgtText = ">= " & NumText(target) & " " & unitL
    End If
    ' the operator's panel
    useDlg = (ui = "dialog")
    dlgClosed = False
    If useDlg Then
        On Error Resume Next
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Dialog", "ls6t guide", "", "Width:60"
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Label", "instr", "ls6t: " & txt, ""
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "BeginTable", "", "", "Cols:2"
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Label", "l1", "Signal now:", ""
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Edit", "value", "-", "Disable:1;Width:40"
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Label", "l2", "Goal:", ""
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Edit", "goal", tgtText, "Disable:1;Width:40"
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Label", "l3", "Status:", ""
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Edit", "state", "measuring - keep adjusting slowly", "Disable:1;Width:40"
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "EndTable", "", "", ""
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Button", "Done", "Done", "CloseDialog:Yes;ReturnValue:1"
        LabSpec.Dialog LS_DIALOG_ADD_ITEM, "Button", "Abort", "Abort", "CloseDialog:Yes;ReturnValue:2"
        st = LabSpec.Dialog(LS_DIALOG_SHOW, "", "", "", "Dynamic:Yes")
        If Err.Number <> 0 Then
            useDlg = False
            res("ui_fallback") = ErrText("Dialog")
            Err.Clear
        End If
        On Error GoTo 0
    End If
    If Not useDlg Then LabSpec.Message "ls6t: " & txt & " | goal " & tgtText, LS_MB_STATUS_BAR
    tmp = outPath & ".tmp"
    Set ts = fso.CreateTextFile(tmp, True, True)
    ts.WriteLine "# t_s,value,ymax"
    t0 = Timer
    n = 0
    nOk = 0
    nDrop = 0
    maxv = -1E+300
    tmax = 0
    rose = False
    reason = ""
    prev = 0
    On Error Resume Next
    Do
        who = StopRequested()
        If who <> "" Then
            gStoppedBy = who
            reason = "stopped"
            Exit Do
        End If
        If useDlg Then
            st = LabSpec.Dialog(LS_DIALOG_GET_STATUS, "", "", "", "")
            If Err.Number = 0 And st >= 0 Then
                dlgClosed = True
                If st = 1 Then
                    reason = "operator_done"
                Else
                    reason = "operator_abort"
                End If
                Exit Do
            End If
            Err.Clear
        End If
        If Elapsed(t0) > maxS Then
            reason = "timeout"
            Exit Do
        End If
        ' one short acquisition (no spike removal: speed)
        id = LabSpec.GetAcqID()
        LabSpec.Acq LS_ACQ_SPECTRUM + LS_ACQ_AUTO_SHOW + LS_ACQ_NO_SPIKE_REMOVING, ex, 1, f, t
        If Err.Number <> 0 Then
            Fail res, ErrText("Acq")
            Err.Clear
            reason = "error"
            Exit Do
        End If
        tA = Timer
        Do
            id = LabSpec.GetAcqID()
            If id > 0 Then Exit Do
            who = StopRequested()
            If who <> "" Or Elapsed(tA) > ex + 30 Then
                LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
                If who <> "" Then gStoppedBy = who
                id = -9
                Exit Do
            End If
            BeatNow
            LabSpec.Pause 20
        Loop
        If id <= 0 Then
            If gStoppedBy <> "" Then
                reason = "stopped"
            Else
                reason = "error"
                Fail res, "an acquisition gave no data"
            End If
            Exit Do
        End If
        v = GuideMetric(id, loNm, hiNm, loCm, hiCm, ex, ymax)
        If prev > 0 Then LabSpec.Exec prev, LS_REMOVE_DATA, p
        prev = id
        Err.Clear
        n = n + 1
        tt = Elapsed(t0)
        ts.WriteLine Fmt(Round(tt, 3)) & "," & Fmt(v) & "," & Fmt(ymax)
        If v > maxv Then
            maxv = v
            tmax = tt
        End If
        ' the decision
        If ymax >= sat Then
            reason = "saturation"
        ElseIf mode = "maximize" Then
            If n >= 3 And v > 0.5 * maxv Then rose = True
            If rose And maxv > 0 And v < (1 - dropF) * maxv Then
                nDrop = nDrop + 1
            Else
                nDrop = 0
            End If
            If nDrop >= 2 Then reason = "past_max"
        Else
            If (mode = "drop" And v <= target) Or (mode <> "drop" And v >= target) Then
                nOk = nOk + 1
            Else
                nOk = 0
            End If
            If nOk >= stableN Then reason = "target"
        End If
        show = NumText(v) & " " & unitL & "   (best " & NumText(maxv) & ")"
        If useDlg Then
            LabSpec.Dialog LS_DIALOG_UPDATE_VAR, "", "value", show, ""
        Else
            LabSpec.Message "ls6t: " & show & " | goal " & tgtText, LS_MB_STATUS_BAR
        End If
        Err.Clear
        If reason <> "" Then Exit Do
        BeatNow
    Loop
    ts.Close
    If fso.FileExists(outPath) Then fso.DeleteFile outPath, True
    fso.MoveFile tmp, outPath
    Err.Clear
    ' STOP
    stopMsg = ""
    If reason = "target" Then stopMsg = "STOP - goal reached (" & NumText(v) & " " & unitL & ")"
    If reason = "past_max" Then stopMsg = "STOP - you just passed the best (" & NumText(maxv) & "): go back slightly"
    If reason = "saturation" Then stopMsg = "STOP - the detector is near saturation: reduce the power"
    If reason = "timeout" Then stopMsg = "Time is up - stop adjusting"
    If stopMsg <> "" Then
        LabSpec.Message stopMsg, LS_MB_STATUS_BAR
        If useDlg And Not dlgClosed Then
            LabSpec.Dialog LS_DIALOG_UPDATE_VAR, "", "state", stopMsg, ""
            ' wait (at most 2 minutes) for the operator to close the panel
            t1 = Timer
            Do
                st = LabSpec.Dialog(LS_DIALOG_GET_STATUS, "", "", "", "")
                If Err.Number <> 0 Or st >= 0 Then Exit Do
                If Elapsed(t1) > 120 Then Exit Do
                BeatNow
                LabSpec.Pause 100
            Loop
            Err.Clear
        Else
            LabSpec.Message stopMsg, LS_MB_OK + LS_MB_ICONWARNING
        End If
    End If
    Err.Clear
    On Error GoTo 0
    res("reason") = reason
    res("value") = v
    If n > 0 Then
        res("max_value") = maxv
        res("t_max_s") = tmax
    End If
    res("iterations") = n
    If n > 0 Then res("period_s") = Elapsed(t0) / n
    res("out") = outPath
    res("message") = stopMsg
End Sub

' A message the operator acknowledges (OK or Cancel), e.g. a checklist before a step only they can do
Sub VNotice(cmd, res)
    Dim b
    If GetP(cmd, "remote", "0") = "1" Then
        VAskRemote cmd, res, "ok", "cancel"
        Exit Sub
    End If
    On Error Resume Next
    b = LabSpec.Message(GetP(cmd, "text", ""), LS_MB_OKCANCEL + LS_MB_ICONINFORMATION)
    If Err.Number <> 0 Then
        Fail res, ErrText("Message")
        Err.Clear
        Exit Sub
    End If
    On Error GoTo 0
    If b = 0 Then
        res("answer") = "ok"
    Else
        res("answer") = "cancel"
    End If
End Sub

' A map run by LabSpec's own engine. Axes: x/y/z (from, to, step in LabSpec's stage units, as ls6t computed them),
' each on its motor (m_x, m_y, m_z); the spectrometer centred at center_nm (one window); exposure and accumulations
' set in LabSpec's interface; SWIFT on or off; then ACQ_SPECTRAL_IMAGE and a wait (stop checks, heartbeat). The
' map is written for ls6t (out & ".map.txt": axes and values) and saved as .l6s (and LabSpec's text export).
Sub VMapNative(cmd, res)
    Dim ax, i, mname, f, t, st, n, ex, acc, sw, swOk, id, t0, started, who, tmo, outBase, r, mode, tval, axes
    Dim gf, gt, gs, gm, gu, tMap, tAll, tp
    outBase = GetP(cmd, "out", "")
    gChunk = CLng(ParseNum(GetP(cmd, "chunk", "65536")))
    ex = ParseNum(GetP(cmd, "exposure_s", "1"))
    acc = CLng(ParseNum(GetP(cmd, "accumulations", "1")))
    tmo = ParseNum(GetP(cmd, "timeout_s", "36000"))
    If outBase = "" Then
        Fail res, "map_native needs 'out'"
        Exit Sub
    End If
    tAll = Timer
    On Error Resume Next
    ' the spectrometer centre (one window)
    If GetP(cmd, "center_nm", "") <> "" Then
        If ParseNum(GetP(cmd, "spectro_approach_nm", "0")) <> 0 Then
            ' from the same side as ls6t's other moves (spectrometer.approach_nm: the backlash out)
            tp = Timer
            r = BlockingMove("Spectro", ParseNum(GetP(cmd, "center_nm", "0")) + ParseNum(GetP(cmd, "spectro_approach_nm", "0")), "", LS_MOTOR_VALUE)
            WaitMotor "Spectro", gNoId, 120, res
            res("spectro_approached_from") = ParseNum(GetP(cmd, "center_nm", "0")) + ParseNum(GetP(cmd, "spectro_approach_nm", "0"))
            res("t_spectro_approach_s") = Secs(Elapsed(tp))
            Err.Clear
        End If
        tp = Timer
        r = LabSpec.MoveMotor("Spectro", ParseNum(GetP(cmd, "center_nm", "0")), "", LS_MOTOR_VALUE + LS_MOTOR_NO_WAIT)
        If Err.Number <> 0 Then
            Fail res, ErrText("Spectro")
            Err.Clear
            Exit Sub
        End If
        res("t_spectro_call_s") = Secs(Elapsed(tp))
        tp = Timer
        ' wait for this last move whatever MoveMotor returned (2026-11-25: 'before' read the approach point)
        If r > 0 Then
            WaitMotor "Spectro", r, 120, res
        Else
            WaitMotor "Spectro", gNoId, 120, res
        End If
        res("t_spectro_wait_s") = Secs(Elapsed(tp))
        res("spectro_before_map") = MotorValue("Spectro")
    End If
    ' the axes: all off, then the ones asked for
    LabSpec.SetMappingParams "", 0, 0, 0, LS_DISABLE_ALL_MOTORS, 0
    axes = ""
    For Each ax In Array("x", "y", "z")
        If GetP(cmd, ax & "_from", "") <> "" Then
            mname = GetP(cmd, "m_" & ax, UCase(ax))
            f = ParseNum(GetP(cmd, ax & "_from", "0"))
            t = ParseNum(GetP(cmd, ax & "_to", "0"))
            st = ParseNum(GetP(cmd, ax & "_step", "1"))
            LabSpec.SetMappingParams mname, f, t, st, LS_INCREMENT_STEP, LS_ENABLE_AXIS
            axes = axes & mname & " "
            ' what LabSpec took (2026-11-24: its map came out as "Pixel" axes 0-30 x 0-1, the stage never moved)
            LabSpec.GetMappingParams mname, gf, gt, gs, gm, gu
            res(ax & "_readback") = gf & " / " & gt & " / " & gs & " / mode " & gm & " / use " & gu
            Err.Clear
        End If
    Next
    If Err.Number <> 0 Then
        Fail res, ErrText("SetMappingParams")
        Err.Clear
        Exit Sub
    End If
    res("axes") = Trim(axes)
    ' exposure and accumulations in the interface; SWIFT
    LabSpec.PutValue 0, "LabSpecExposureTime", ex
    LabSpec.PutValue 0, "LabSpecAccumulation", acc
    sw = GetP(cmd, "swift", "0")
    LabSpec.GetValue 0, "SWIFT", swOk
    Err.Clear
    If sw = "1" Then
        If CStr(swOk) = "-1" Then
            Fail res, "SWIFT is not available with this configuration"
            Exit Sub
        End If
        n = 1
        LabSpec.PutValue 0, "SWIFT", n
    Else
        n = 0
        LabSpec.PutValue 0, "SWIFT", n
    End If
    Err.Clear
    ' start
    ' started as HORIBA's mapping scripts start it (StandardMapping XploRA.vbs: Acq ACQ_AUTO_SHOW +
    ' ACQ_SPECTRAL_IMAGE, -1, 0, 0, 0): time, accumulations and range from LabSpec's interface (set above), the
    ' spectrometer already at the centre. Until 2026.11.24.10 the bridge added its own flags, accumulations and
    ' From = To, and LabSpec made an empty "Pixel" map without measuring
    ' the band the live map shows (map.live_band): set on the default data (0) before the map, as HORIBA's
    ' "Axial Resolution.vbs" does: LabSpec's Acq holds the script for the whole map
    If GetP(cmd, "band_from_cm1", "") <> "" Then SetBand 0, cmd, res, "band"
    mode = LS_ACQ_SPECTRAL_IMAGE + LS_ACQ_AUTO_SHOW
    If GetP(cmd, "horiba_start", "1") <> "1" Then mode = LS_ACQ_SPECTRAL_IMAGE + CLng(ParseNum(GetP(cmd, "mode_flags", "0")))
    res("acq_mode") = mode
    tval = -1
    If GetP(cmd, "acq_time", "interface") = "exposure" Then tval = ex
    tp = Timer
    FlushAcqID res, n, False
    Err.Clear
    res("t_flush_s") = Secs(Elapsed(tp))
    ' LabSpec's map holds the script for the whole map: the heartbeat says so first, with how long it may take
    ' (2026-11-24: ls6t called the bridge gone after 20 s of a 1-minute native map)
    gBlocking = "map_native"
    gBlockingS = tmo
    Beat "busy", True
    tMap = Timer                ' LabSpec's Acq may hold the bridge for the whole map (2026-11-24: 0.0 s reported)
    tp = Timer
    If GetP(cmd, "horiba_start", "1") = "1" Then
        LabSpec.Acq mode, tval, 0, 0, 0
    Else
        LabSpec.Acq mode, tval, acc, ParseNum(GetP(cmd, "from_nm", "0")), ParseNum(GetP(cmd, "to_nm", "0"))
    End If
    res("t_acq_call_s") = Secs(Elapsed(tp))
    gBlocking = ""
    gBlockingS = 0
    Beat "busy", True
    If Err.Number <> 0 Then
        Fail res, ErrText("Acq (spectral image)")
        Err.Clear
        Exit Sub
    End If
    t0 = Timer
    started = False
    Do
        id = LabSpec.GetAcqID()
        If Err.Number <> 0 Then
            Fail res, ErrText("GetAcqID")
            Err.Clear
            Exit Sub
        End If
        If id > 0 Then Exit Do
        If id = -2 And (started Or Elapsed(t0) > 1) Then
            gHalted = True
            gStoppedBy = "operator"
            ClosePopup
            Exit Sub
        End If
        If id = 0 And Not started Then res("spectro_map_started") = MotorValue("Spectro")    ' did LabSpec re-place it?
        If id = 0 Then started = True
        If id = -1 And Not started And Elapsed(t0) > 30 Then
            Fail res, "the map did not start (LabSpec reports no acquisition in progress)"
            Exit Sub
        End If
        who = StopRequested()
        If who <> "" Then
            LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
            gStoppedBy = who
            res("cancelled") = 1
            HoldCheck res, "hold_after_map"
            Exit Sub
        End If
        If Elapsed(t0) > tmo Then
            LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
            Fail res, "the map did not finish in " & tmo & " s (cancelled)"
            HoldCheck res, "hold_after_map"
            Exit Sub
        End If
        BeatNow
        LabSpec.Pause 200
    Loop
    Err.Clear
    On Error GoTo 0
    res("t_until_data_s") = Secs(Elapsed(t0))
    HoldCheck res, "hold_after_map"
    res("spectro_after_map") = MotorValue("Spectro")
    res("id") = id
    res("seconds_map") = Elapsed(tMap)
    ' and on the map LabSpec made (the default's values may not all carry over: T9.13, the baseline did not)
    If GetP(cmd, "band_from_cm1", "") <> "" Then SetBand id, cmd, res, "band_map"
    tp = Timer
    If WriteData(id, outBase & ".map.txt", res, "map") Then res("out") = outBase & ".map.txt"
    res("t_write_s") = Secs(Elapsed(tp))
    tp = Timer
    On Error Resume Next
    r = LabSpec.Save(id, outBase & ".l6s", "")
    res("native_ok") = Bit(Err.Number = 0 And r = 0)
    Err.Clear
    r = LabSpec.Save(id, outBase & ".labspec.txt", "txt")
    res("text_ok") = Bit(Err.Number = 0 And r = 0)
    Err.Clear
    LabSpec.Exec id, LS_SHOW_DATA, r
    Err.Clear
    On Error GoTo 0
    res("t_save_s") = Secs(Elapsed(tp))
    res("detector_temp_c") = DetectorTemp()
    res("t_acquire_total_s") = Secs(Elapsed(tAll))
End Sub

' The operator's answer from ls6t's panel (operator.panel_answers in the profile, a person's setting): LabSpec shows the
' question in a non-blocking window (closing it answers No), and the bridge waits for the window, the panel's answer
' (answer.txt naming this command's seq), ls6t's STOP or the timeout (Nicola, 2026-12-01: the browser panel on the PC
' or on another computer over SSH)
Function ReadPanelAnswer()
    Dim f, kv
    ReadPanelAnswer = ""
    gAnswerBy = ""
    f = LS6T_BRIDGE_DIR & "\answer.txt"
    If Not fso.FileExists(f) Then Exit Function
    On Error Resume Next
    Set kv = ReadKV(f)
    fso.DeleteFile f, True
    If Err.Number = 0 Then
        If GetP(kv, "seq", "") = gSeq Then
            ReadPanelAnswer = LCase(GetP(kv, "answer", ""))
            gAnswerBy = LCase(GetP(kv, "by", "panel"))
        End If
    End If
    Err.Clear
    On Error GoTo 0
End Function

Sub VAskRemote(cmd, res, yesWord, noWord)
    Dim t0, a, who, tmo, r, txt, where
    tmo = ParseNum(GetP(cmd, "timeout_s", "3600"))
    where = GetP(cmd, "answer_where", "the ls6t panel")
    txt = Replace(GetP(cmd, "text", "ls6t: continue?"), "#", " ")
    On Error Resume Next
    If gPopupOpen Then LabSpec.Message "#", LS_MB_NON_BLOCKING
    gPopupOpen = False
    Err.Clear
    LabSpec.Message txt & vbCrLf & vbCrLf & "Answer Yes or No in " & where & ". Here: No (or closing this window) answers No." & _
                    "#ls6t: a question#No", LS_MB_NON_BLOCKING
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Fail res, "the question window could not be shown"
        Exit Sub
    End If
    t0 = Timer
    Do
        BeatNow
        a = ReadPanelAnswer()
        If a <> "" Then
            If a = "yes" Or a = "ok" Then res("answer") = yesWord Else res("answer") = noWord
            If gAnswerBy = "chat" Then
                res("answered_in") = "the chat"
            ElseIf gAnswerBy = "session" Then
                res("answered_in") = "the ls6t session window"
            ElseIf gAnswerBy = "ui" Then
                res("answered_in") = "the ls6t status window"
            Else
                res("answered_in") = "the ls6t panel"
            End If
            Exit Do
        End If
        r = LabSpec.Message("", LS_MB_NON_BLOCKING)
        If Err.Number = 0 And r = 0 Then
            res("answer") = noWord
            res("answered_in") = "LabSpec (No, or the window closed)"
            Exit Do
        End If
        Err.Clear
        who = StopRequested()
        If who <> "" Then
            res("answer") = noWord
            res("stopped_by") = who
            Exit Do
        End If
        If Elapsed(t0) > tmo Then
            res("answer") = noWord
            res("answered_in") = "nobody (timed out)"
            Exit Do
        End If
        LabSpec.Pause 200
    Loop
    res("answer_after_s") = Secs(Elapsed(t0))
    LabSpec.Message "#", LS_MB_NON_BLOCKING
    Err.Clear
    On Error GoTo 0
    OpenPopup
End Sub

Sub VConfirm(cmd, res)
    Dim b
    If GetP(cmd, "remote", "0") = "1" Then
        VAskRemote cmd, res, "yes", "no"
        Exit Sub
    End If
    On Error Resume Next
    b = LabSpec.Message(GetP(cmd, "text", "ls6t: continue?"), LS_MB_YESNO + LS_MB_ICONQUESTION)
    If Err.Number <> 0 Then
        Fail res, ErrText("Message")
        Err.Clear
        Exit Sub
    End If
    On Error GoTo 0
    If b = LS_IDYES Then
        res("answer") = "yes"
    Else
        res("answer") = "no"
    End If
End Sub

' The laser left on for viewing (verb laser): the shutter in manual mode, open for at most `seconds`. The bridge
' closes it when the time is up, when the operator halts or stops the bridge, and before any other command but
' a few quick reads (LaserGuard), so nothing else ever runs with it open.
Sub LaserClose(why)
    Dim m
    If Not gLaserOpen Then Exit Sub
    On Error Resume Next
    If gLaserBy = "value" Then
        LabSpec.MoveMotor gLaserMotor, 0, "", LS_MOTOR_VALUE
    Else
        LabSpec.MoveMotor gLaserMotor, 0, gLaserOffLabel, LS_MOTOR_STRING
    End If
    If CStr(gLaserOldMode) <> "" Then
        m = gLaserOldMode
        LabSpec.PutValue 0, "ShutterMode", m
    End If
    Err.Clear
    On Error GoTo 0
    gLaserOpen = False
    LabSpec.Message "ls6t: laser shutter closed (" & why & "; reads '" & MotorLabel(gLaserMotor) & "')", LS_MB_STATUS_BAR
End Sub

Sub LaserGuard(verb)
    If gLaserOpen And InStr(",ping,status,camera,labels,last_error,message,laser,", "," & verb & ",") = 0 Then
        LaserClose "before " & verb
    End If
    ' the shutter held open for a study's spectra: only the spectra, the stage moves between them and quick reads
    If gHoldOn And InStr(HOLD_VERBS, "," & verb & ",") = 0 Then
        HoldRelease "before " & verb
    End If
End Sub

' The laser shutter held open across a study's spectra, as HORIBA's mapping scripts do (StandardMapping /
' SWIFTMapping XploRA.vbs, since 2018: ShutterMode manual, LaserShutter to index 1 for the whole map, both put back
' after). In automatic mode LabSpec opens and closes the shutter around every acquisition, and the XploRA's 637.75 nm
' laser then changed mode after the first spectrum unless it had about 5 s between acquisitions (2026-11-23).
' Released (mode and shutter as they were) on 'off', before any other command than the spectra, stage moves and
' quick reads, at a halt, when the bridge stops, and after max_s.
Sub VShutterHold(cmd, res)
    Dim m, idx, w
    If GetP(cmd, "state", "") = "off" Then
        res("was_held") = Bit(gHoldOn)
        HoldRelease "asked"
        Exit Sub
    End If
    m = GetP(cmd, "m_laser_shutter", "")
    If m = "" Or MotorSize(m) = -1 Then
        Fail res, "shutter_hold needs the laser shutter's motor (m_laser_shutter)"
        Exit Sub
    End If
    If gLaserOpen Then LaserClose "before shutter_hold"
    ' every motor idle first: a turret still turning must not be interrupted (2026-11-23: it stayed at 1800)
    res("motors_waited") = Bit(WaitMotor("", 0, 120, res))
    If Not gHoldOn Then
        gHoldOldMode = LSValue(0, "ShutterMode")
        On Error Resume Next
        gHoldOldIdx = LabSpec.GetMotorPosition(m, LS_MOTOR_INDEX)
        idx = LS_SHUTTER_MANUAL
        LabSpec.PutValue 0, "ShutterMode", idx
        Err.Clear
        On Error GoTo 0
        gHoldMotor = m
        gHoldOn = True                      ' released on every path from here
        If Not ShutterTo(m, True, cmd, res, "hold") Then
            Fail res, "holding the laser shutter open: it reads back '" & res("hold_label") & "'"
            HoldRelease "error"
            Exit Sub
        End If
        gHoldLabel = res("hold_label")
        res("renewed") = 0
        res("previous_release") = gHoldLastWhy
        ' the laser settles in its mode after the shutter opens (2026-11-24: the 637.75 nm laser's first held spectrum
        ' had its laser line 9.9 cm-1 wide, then about 6): a wait here, before the first spectrum
        w = ParseNum(GetP(cmd, "open_wait_s", "0"))
        If w > 0 Then
            gBlocking = "shutter_hold" : gBlockingS = w + 5 : Beat "busy", True
            If Not WaitStoppable(w) Then
                gBlocking = "" : gBlockingS = 0
                HoldRelease "stopped"
                res("cancelled") = 1
                Exit Sub
            End If
            gBlocking = "" : gBlockingS = 0
            res("open_wait_s") = w
        End If
    Else
        res("renewed") = 1                  ' still held: the shutter did not move ...
        ' ... unless something closed it in between (2026-11-30: carried into the next study, it read 'Off')
        If Not HoldEnsure(cmd, res, "hold_renew") Then
            Fail res, "the held laser shutter reads '" & res("hold_renew_label") & "' and could not be opened again"
            HoldRelease "error"
            Exit Sub
        End If
    End If
    gHoldT0 = Timer
    gHoldMaxS = ParseNum(GetP(cmd, "max_s", "600"))
    gHoldIdleS = ParseNum(GetP(cmd, "idle_s", "60"))
    Beat "busy", True
    res("held") = 1
    res("old_mode") = gHoldOldMode
    res("old_index") = gHoldOldIdx
    LabSpec.Message "ls6t: laser shutter held open for the spectra (close the ls6t window to stop)", LS_MB_STATUS_BAR
End Sub

' Whether the hold is still in place as LabSpec reads it: ShutterMode manual and the shutter at its label when held
' (HORIBA's mapping engine may set the shutter mode itself during a native map)
Sub HoldCheck(res, tag)
    Dim md, lab
    If Not gHoldOn Then
        res(tag & "_held") = "not held"
        res(tag & "_last_release") = gHoldLastWhy       ' why the bridge let it go (asked, operator, idle, time up...)
        Exit Sub
    End If
    md = LSValue(0, "ShutterMode")
    lab = MotorLabel(gHoldMotor)
    res(tag & "_shutter_mode") = md
    res(tag & "_shutter_label") = lab
    If CStr(md) = CStr(LS_SHUTTER_MANUAL) And CStr(lab) = CStr(gHoldLabel) Then
        res(tag & "_held") = "yes"
    Else
        res(tag & "_held") = "no"
    End If
End Sub

' The hold as asked: ShutterMode manual and the shutter at its hold label; opened again when not, then the laser's
' settle wait (hold_reopen_wait_s) before the next spectrum. False when it cannot be opened (2026-11-30)
Function HoldEnsure(cmd, res, tag)
    Dim md, lab, idx, w
    HoldEnsure = True
    If Not gHoldOn Then Exit Function
    md = LSValue(0, "ShutterMode")
    lab = MotorLabel(gHoldMotor)
    If CStr(md) = CStr(LS_SHUTTER_MANUAL) And CStr(lab) = CStr(gHoldLabel) Then Exit Function
    res(tag & "_was_mode") = md
    res(tag & "_was_label") = lab
    ' how long the hold had been in place and how long nothing had come (Nicola, 2026-11-30: closures at ~11:20 with
    ' nobody at the instrument, and at 14:49 after a door test): logged with every one found
    res(tag & "_hold_age_s") = Secs(Elapsed(gHoldT0))
    res(tag & "_since_last_cmd_s") = Secs(Elapsed(gLastCmdEnd))
    If gLastAcqEnd >= 0 Then res(tag & "_since_last_acq_s") = Secs(Elapsed(gLastAcqEnd))
    On Error Resume Next
    idx = LS_SHUTTER_MANUAL
    LabSpec.PutValue 0, "ShutterMode", idx
    Err.Clear
    On Error GoTo 0
    HoldEnsure = ShutterTo(gHoldMotor, True, cmd, res, tag)
    res(tag & "_reopened") = 1
    w = ParseNum(GetP(cmd, "hold_reopen_wait_s", "0"))
    If HoldEnsure And w > 0 Then
        gBlocking = "shutter_hold" : gBlockingS = w + 5 : Beat "busy", True
        If Not WaitStoppable(w) Then
            gBlocking = "" : gBlockingS = 0
            HoldEnsure = False
            res(tag & "_label") = "stopped while settling"
            Exit Function
        End If
        gBlocking = "" : gBlockingS = 0
        res(tag & "_wait_s") = w
    End If
End Function

Sub HoldRelease(why)
    Dim m, i
    If Not gHoldOn Then Exit Sub
    On Error Resume Next
    i = gHoldOldIdx
    If CStr(i) = "" Then i = 0
    LabSpec.MoveMotor gHoldMotor, i, "", LS_MOTOR_INDEX            ' as it was (HORIBA's mapping scripts do this)
    If CStr(gHoldOldMode) <> "" Then
        m = gHoldOldMode
        LabSpec.PutValue 0, "ShutterMode", m
    End If
    Err.Clear
    On Error GoTo 0
    gHoldOn = False
    gHoldLastWhy = why
    Beat "busy", True                       ' the heartbeat says it at once
    LabSpec.Message "ls6t: laser shutter released (" & why & "; reads '" & MotorLabel(gHoldMotor) & "')", LS_MB_STATUS_BAR
End Sub

Sub VLaser(cmd, res)
    Dim state, secs, shutter, newMode
    state = GetP(cmd, "state", "")
    If state = "off" Then
        res("was_open") = Bit(gLaserOpen)
        LaserClose "asked"
        res("open") = 0
        Exit Sub
    End If
    If state <> "on" Then
        Fail res, "laser state: on or off"
        Exit Sub
    End If
    shutter = GetP(cmd, "m_laser_shutter", "")
    secs = ParseNum(GetP(cmd, "seconds", "0"))
    If shutter = "" Or secs <= 0 Then
        Fail res, "laser on needs m_laser_shutter and seconds"
        Exit Sub
    End If
    On Error Resume Next
    If Not gLaserOpen Then
        gLaserOldMode = LSValue(0, "ShutterMode")
        newMode = LS_SHUTTER_MANUAL
        LabSpec.PutValue 0, "ShutterMode", newMode
        gLaserMotor = shutter
        gLaserOffLabel = GetP(cmd, "shutter_off", "Off")
        gLaserBy = GetP(cmd, "shutter_by", "label")
        gLaserOpen = True                     ' closed by LaserClose on every path, even if opening failed
        Err.Clear
        On Error GoTo 0
        If Not ShutterTo(shutter, True, cmd, res, "shutter") Then
            Fail res, "opening the laser shutter (" & shutter & "): it reads back '" & res("shutter_label") & "'"
            LaserClose "error"
            Exit Sub
        End If
        On Error Resume Next
    End If
    Err.Clear
    On Error GoTo 0
    gLaserT0 = Timer
    gLaserS = secs
    res("open") = 1
    res("seconds") = Fmt(secs)
    LabSpec.Message "ls6t: laser shutter OPEN for " & Fmt(secs) & " s (close the ls6t window to stop)", LS_MB_STATUS_BAR
End Sub

Sub VSafe(cmd, res)
    Dim st
    LaserClose "safe"
    HoldRelease "safe"
    On Error Resume Next
    st = LabSpec.GetMotorStatus("", 0)
    If st <> 0 Then
        LabSpec.MoveMotor GetP(cmd, "m_x", "X"), 0, "", LS_MOTOR_STOP
        LabSpec.MoveMotor GetP(cmd, "m_y", "Y"), 0, "", LS_MOTOR_STOP
        LabSpec.MoveMotor GetP(cmd, "m_z", "Z"), 0, "", LS_MOTOR_STOP
    End If
    If LabSpec.GetAcqID() = 0 Then LabSpec.Acq LS_ACQ_CANCEL, 0, 0, 0, 0
    Err.Clear
    On Error GoTo 0
    res("shutter_mode") = LSValue(0, "ShutterMode")
End Sub

' The operator's Yes to go on. Timed: prompt_shown_after_s (from the command's arrival to the question being put to
' LabSpec) and answer_after_s (the question on screen until answered). On .42/.43 a resume took 58.8 and 99.6 s with
' the bridge idle and halted; the HALTED window was still open over it: it is now closed while the question is
' asked (and opened again on No), so the two do not overlap.
Sub VResume(cmd, res)
    Dim b, t0, t1
    t0 = gCmdT0
    If Not gHalted Then
        res("halted") = 0
        Exit Sub
    End If
    ClosePopup                              ' the HALTED window: not over the question
    On Error Resume Next
    t1 = Timer
    res("prompt_shown_after_s") = Secs(Elapsed(t0))
    b = LabSpec.Message("ls6t asks to control the instrument again. Allow it?", LS_MB_YESNO + LS_MB_ICONQUESTION)
    res("answer_after_s") = Secs(Elapsed(t1))
    Err.Clear
    On Error GoTo 0
    If b = LS_IDYES Then
        gHalted = False
        OpenMainPopup True                  ' says it resumed: not a new request
        res("answer") = "yes"
    Else
        OpenHaltedPopup
        res("answer") = "no"
    End If
End Sub

' ---------------------------------------------------------------- one command
Function NextCommand()
    Dim f, best
    best = ""
    On Error Resume Next
    For Each f In fso.GetFolder(gInbox).Files
        If LCase(Right(f.Name, 4)) = ".cmd" Then
            If best = "" Or f.Name < best Then best = f.Name
        End If
    Next
    Err.Clear
    On Error GoTo 0
    If best = "" Then
        NextCommand = ""
    Else
        NextCommand = gInbox & "\" & best
    End If
End Function

Sub HandleFile(path)
    Dim cmd, res, verb, pp
    On Error Resume Next
    Set cmd = ReadKV(path)
    If Err.Number <> 0 Then
        Err.Clear
        Exit Sub
    End If
    fso.DeleteFile path, True
    Err.Clear
    On Error GoTo 0
    verb = GetP(cmd, "verb", "")
    If GetP(cmd, "seq", "0") = gLastSeq Then Exit Sub      ' the .cmd could not be deleted: never run it twice
    gVerb = verb
    gSeq = GetP(cmd, "seq", "0")
    gLastSeq = gSeq
    gCmdT0 = Timer
    Set res = CreateObject("Scripting.Dictionary")
    res("seq") = gSeq
    res("ok") = 1
    res("error") = ""
    gStoppedBy = ""
    Beat "busy", True
    LaserGuard verb
    If gHalted And InStr(",ping,status,resume,quit,safe,message,", "," & verb & ",") = 0 Then
        Fail res, "halted by the operator: resume with ls6t instrument resume (LabSpec then asks the operator to confirm)"
    Else
        Select Case verb
            Case "laser": VLaser cmd, res
            Case "shutter": VShutter cmd, res
            Case "shutter_hold": VShutterHold cmd, res
            Case "ping": VPing cmd, res
            Case "status": VStatus cmd, res
            Case "discover"
                On Error Resume Next
                res("out") = DiscoverTo(GetP(cmd, "out", LS6T_BRIDGE_DIR & "\discovery.txt"), False)
                If Err.Number <> 0 Then Fail res, ErrText("discover")
                Err.Clear
                On Error GoTo 0
            Case "move": VMove cmd, res
            Case "move_xy": VMoveXY cmd, res
            Case "autofocus": VAutofocus cmd, res
            Case "acquire": VAcquire cmd, res
            Case "view": VView cmd, res
            Case "paint": VPaint cmd, res
            Case "cursors": VCursors cmd, res
            Case "remove"
                On Error Resume Next
                LabSpec.Exec CLng(ParseNum(GetP(cmd, "id", "0"))), 2, pp     ' REMOVE_DATA
                Err.Clear
                On Error GoTo 0
            Case "save"
                On Error Resume Next
                If LabSpec.Save(CLng(ParseNum(GetP(cmd, "id", "0"))), GetP(cmd, "path", ""), "") <> 0 Then
                    Fail res, "LabSpec could not save"
                End If
                If Err.Number <> 0 Then Fail res, ErrText("Save")
                Err.Clear
                On Error GoTo 0
            Case "confirm": VConfirm cmd, res
            Case "message"
                On Error Resume Next
                LabSpec.Message GetP(cmd, "text", ""), LS_MB_STATUS_BAR
                Err.Clear
                On Error GoTo 0
            Case "safe": VSafe cmd, res
            Case "video": VVideo cmd, res
            Case "camera": VCamera cmd, res
            Case "labels": VLabels cmd, res
            Case "calib_params": VCalibParams cmd, res
            Case "run_vbs": VRunVbs cmd, res
            Case "autocal": VAutoCal cmd, res
            Case "autocal_status": VAutoCalStatus cmd, res
            Case "map_native": VMapNative cmd, res
            Case "config": VConfig cmd, res
            Case "last_error": res("info") = LabSpecError()
            Case "guide": VGuide cmd, res
            Case "notice": VNotice cmd, res
            Case "resume": VResume cmd, res
            Case "quit": gQuit = True
            Case Else: Fail res, "unknown verb " & verb
        End Select
    End If
    If gStoppedBy <> "" Then
        res("ok") = 0
        res("stopped_by") = gStoppedBy
        If gStoppedBy = "operator" Then
            res("error") = "stopped by the operator"
        Else
            res("error") = "stopped (stop request)"
        End If
    End If
    If gHalted Then
        res("halted") = 1
    Else
        res("halted") = 0
    End If
    On Error Resume Next
    WriteKV gOutbox & "\" & gSeq & ".res", res
    Err.Clear
    On Error GoTo 0
    gVerb = ""
    gLastCmdEnd = Timer
    BeatNow
End Sub

' The first motor command after a start was slow three times (2026-11-20: 36.6 s filter, 24.1 s and 31.7 s grating),
' the time spent in GetMotorStatus, not in MoveMotor. At start the bridge asks each motor's status once (nothing
' moves), waiting while LabSpec says busy (at most 120 s each: the grating took 36.0 and 50.9 s), so any first-call delay is spent here rather than
' in the first request. The times go to ping (warmup) and LS6T_HOME\warmup.txt. TESTING T3.16.
Dim gWarm
gWarm = ""
Sub WarmUp()
    Dim names, i, t0, st, nm, o
    gVerb = "warmup"
    Beat "busy", True
    names = Array("Grating", "Filter", "Laser", "Hole", "Slit", "Spectro")
    gWarm = "started=" & Year(Now) & "-" & Right("0" & Month(Now), 2) & "-" & Right("0" & Day(Now), 2) & "T" & _
            Right("0" & Hour(Now), 2) & ":" & Right("0" & Minute(Now), 2) & ":" & Right("0" & Second(Now), 2) & ";"
    On Error Resume Next
    gWarm = gWarm & "grating_at=" & MotorValue("Grating") & ";"     ' where the grating was left
    For i = 0 To UBound(names)
        nm = names(i)
        If MotorSize(nm) <> -1 Then
            t0 = Timer
            Do
                st = LabSpec.GetMotorStatus(nm, gNoId)
                If Err.Number <> 0 Then
                    Err.Clear
                    Exit Do
                End If
                If st = 0 Or Elapsed(t0) > 120 Then Exit Do
                BeatNow
                o = OperatorStop()          ' Halt or the stop button: the warm-up ends there
                If o <> "" Then
                    gHalted = True
                    If o = "quit" Then gQuit = True
                    If o = "operator" Then OpenHaltedPopup
                    Exit Do
                End If
                LabSpec.Pause 100
            Loop
            gWarm = gWarm & nm & "=" & Secs(Elapsed(t0)) & ";"
            If gHalted Or gQuit Then Exit For
        End If
    Next
    Err.Clear
    DiscAppend LS6T_HOME_DIR & "\warmup.txt", Now & " " & LS6T_VERSION & " " & gWarm
    On Error GoTo 0
End Sub

' ---------------------------------------------------------------- main loop
Function IIfHalted(st)
    If st = "halted" Then
        IIfHalted = "It is HALTED: to go on, ls6t instrument resume; to end it, close its 'HALTED' window (Cancel) " & _
                    "or run ls6t instrument end-bridge, then start ls6t_bridge.vbs again." & vbCrLf & vbCrLf
    Else
        IIfHalted = "To restart it: ls6t instrument end-bridge, then start ls6t_bridge.vbs again." & vbCrLf & vbCrLf
    End If
End Function

' Another bridge already running in this LabSpec (its heartbeat fresh, not stopped): this one says so and ends
Function OtherBridge()
    Dim f, st, age, d
    OtherBridge = ""
    On Error Resume Next
    If fso.FileExists(gHb) Then
        Set f = fso.GetFile(gHb)
        age = DateDiff("s", f.DateLastModified, Now)
        Set d = ReadKV(gHb)
        st = d("state")
        If Err.Number = 0 And age <= 5 And st <> "stopped" And st <> "" Then OtherBridge = st
    End If
    Err.Clear
    On Error GoTo 0
End Function

Sub BridgeMain()
    Dim p, o, other
    other = OtherBridge()
    If other <> "" Then
        LabSpec.Message "An ls6t bridge is already running in LabSpec (" & other & ")." & vbCrLf & vbCrLf & _
                        IIfHalted(other) & "This second start does nothing.", LS_MB_OK
        Exit Sub
    End If
    EnsureFolder LS6T_BRIDGE_DIR
    EnsureFolder gInbox
    EnsureFolder gOutbox
    If fso.FileExists(gStopFlag) Then fso.DeleteFile gStopFlag, True
    ' the version installed for the account running it: another account's copy may be older or newer
    gAccountVersion = ""
    On Error Resume Next
    If fso.FileExists(LS6T_HOME_DIR & "\installed_version.txt") Then
        gAccountVersion = Trim(fso.OpenTextFile(LS6T_HOME_DIR & "\installed_version.txt", 1).ReadAll)
        If gAccountVersion = LS6T_VERSION Then gAccountVersion = ""
    End If
    Err.Clear
    On Error GoTo 0
    gTplTest = TplTest()
    OpenPopup
    LabSpec.Message "ls6t bridge " & LS6T_VERSION & " running (" & LS6T_BRIDGE_DIR & ")", LS_MB_STATUS_BAR
    If gAccountVersion <> "" Then
        LabSpec.Message "ls6t bridge " & LS6T_VERSION & " started, but this Windows account's ls6t is " & _
            gAccountVersion & ": start this account's own ls6t_bridge.vbs (" & LS6T_HOME_DIR & "\vbs) instead " & _
            "(" & LS6T_DIR_NOTE & ")", LS_MB_STATUS_BAR
    End If
    ' the instrument's inventory (motors, positions, detector; no probes, nothing moves): ls6t builds or checks its
    ' machine profile from it
    On Error Resume Next
    gVerb = "inventory"                 ' in the heartbeat: a bridge stuck here is told apart from one in a command
    Beat "busy", True
    ' Only when needed: none yet, older than LS6T_INVENTORY_DAYS, or asked for (inventory.flag in the bridge folder,
    ' written by `ls6t instrument discover`). Twice a start-up inventory hung inside LabSpec right after work done by
    ' hand (a grating changed, AutoCalibration run: 2026-11-23), and LabSpec had to be restarted.
    If InventoryNeeded() Then
        DiscoverTo LS6T_HOME_DIR & "\discovery_latest.txt", False
    Else
        LabSpec.Message "ls6t: the instrument's inventory from " & _
            fso.GetFile(LS6T_HOME_DIR & "\discovery_latest.txt").DateLastModified & " is used", LS_MB_STATUS_BAR
    End If
    Err.Clear
    On Error GoTo 0
    ReadLabSpecProcess
    WarmUp
    gVerb = ""
    Beat "idle", True
    Do While Not gQuit
        BeatNow
        If fso.FileExists(gStopFlag) Then StopRequested       ' between commands a stop.flag is stale: drop it
        If gHalted And Not gPopupOpen Then OpenHaltedPopup
        o = OperatorStop()      ' between commands: the window closed (halt; when halted: end) or LabSpec's stop button
        If o = "quit" Then gQuit = True
        If o = "operator" Then
            gHalted = True
            LabSpec.Message "ls6t halted by the operator: it waits for a resume", LS_MB_STATUS_BAR
            OpenHaltedPopup
        End If
        If gLaserOpen Then
            If gHalted Or gQuit Then
                LaserClose "operator"
            ElseIf Elapsed(gLaserT0) >= gLaserS Then
                LaserClose "time up"
            End If
        End If
        If gHoldOn Then
            If gHalted Or gQuit Then
                HoldRelease "operator"
            ElseIf Elapsed(gHoldT0) >= gHoldMaxS Then
                HoldRelease "time up"
            ElseIf Elapsed(gLastCmdEnd) >= gHoldIdleS Then
                ' gLastCmdEnd is set when a command's result has been written (HandleFile's end): the clock runs only
                ' while the bridge is idle, never during a long exposure or a native map, and only this loop (between
                ' commands) checks it. Elapsed() is midnight-safe.
                ' no command for this long while held: ls6t has gone or lost its release (2026-11-24: the release
                ' sent while LabSpec's map held the bridge was dropped; the shutter stayed open until a hand
                ' laser_off)
                HoldRelease "no command for " & gHoldIdleS & " s"
            End If
        End If
        If gQuit Then Exit Do
        VidKeep
        p = NextCommand()
        If p <> "" Then
            HandleFile p
        Else
            LabSpec.Pause POLL_MS
        End If
    Loop
    LaserClose "bridge stopped"
    HoldRelease "bridge stopped"
    ClosePopup
    gVerb = ""
    Beat "stopped", True
    LabSpec.Message "ls6t bridge stopped", LS_MB_STATUS_BAR
End Sub

BridgeMain
