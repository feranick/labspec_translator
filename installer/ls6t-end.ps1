# ls6t-end.ps1 - ends ls6t's own processes before the installer (or the uninstaller) replaces its files.
# Shipped inside the installer and run from $PLUGINSDIR with nsExec, so it works even when updating from an old
# version whose Python lacks this logic (Nicola, 2026-12-01: the setup stopped at "ls6t is running from ..." until
# every app that had started ls6t was found and quit: the Claude app on another computer over SSH, local LLM apps,
# a server left by a dropped SSH connection).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File ls6t-end.ps1 -InstDir <install folder> [-FacilityDir <dir>]
#                [-RunnerWaitS 30] [-SessionWaitS 15]
#
# 0a. The request to end, which needs no access to the processes: `python\ls6t-exit` (lifecycle.py, labt step 8,
#    2026.12.10.2). Every ls6t process started before it ends by itself within a second or two: the MCP servers (also
#    those Windows' SSH server started elevated, which this account may not see), the session (its end in the usage
#    log), the status window, the panels, the admin page. A runner takes it as STOP and puts the instrument back.
#    Versions before 2026.12.10.2 do not read it: steps 0-2 below end them as before.
# 0. A facility session (FacilityDir\session.json, any account's: the per-machine installer runs elevated) is asked to
#    end the way the admin page ends it (session_end.json; 'end_requested' in session.json too, for older sessions): it revokes its token and records its end in
#    the usage log (the brief's U7: a reinstall over running sessions ends them cleanly). Its request is not stopped by
#    that; step 1 stops it.
# 1. A request still running is stopped the way the operator's STOP / `ls6t cancel` does: its request folder gets a
#    'cancel' file; the runner ends the current command, closes what it opened (the laser shutter, a hold) and
#    releases the instrument lock. The script waits up to RunnerWaitS s for the request to end (its state final, or
#    its runner process gone). A runner is never ended before it was asked to stop.
# 2. Then every process whose executable is THIS installation's Python ($InstDir\python\python.exe or pythonw.exe)
#    is ended: MCP servers, `ls6t ui`, the browser panels (also `ls6t panel --web --network`), leftovers. Nothing else is touched: not LabSpec, not other Pythons.
# 3. Exit code 0: none left; 2: some could not be ended (the installer then shows its Retry message).
# LabSpec's bridge is not touched here: the setup step ends a running bridge cleanly, as before.

param(
    [Parameter(Mandatory = $true)][string]$InstDir,
    [string]$FacilityDir = $(Join-Path $env:ProgramData 'ls6t'),
    [int]$RunnerWaitS = 30,
    [int]$SessionWaitS = 15
)

$ErrorActionPreference = 'Continue'
function Say([string]$m) { Write-Output "ls6t: $m" }

$FINAL = @('done', 'cancelled', 'failed', 'interrupted')
$pyExes = @('python\python.exe', 'python\pythonw.exe') | ForEach-Object {
    try { [IO.Path]::GetFullPath((Join-Path $InstDir $_)).ToLowerInvariant() } catch { $null }
} | Where-Object { $_ }

function Get-Ls6tProcesses {
    # this installation's Python only (its full path); processes whose path cannot be read are not ours to end
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and ($pyExes -contains $_.ExecutablePath.ToLowerInvariant()) }
}

function Read-Json([string]$path) {
    try { if (Test-Path -LiteralPath $path) { return (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json) } } catch { }
    return $null
}

function Get-State([string]$folder) {
    $s = Read-Json (Join-Path $folder 'state.json')
    if ($s) { return [string]$s.state } else { return '' }
}

function Get-RunnerPid([string]$folder) {
    foreach ($f in @('runner.json', 'state.json')) {
        $j = Read-Json (Join-Path $folder $f)
        if ($j -and $j.pid) { return [int]$j.pid }
    }
    return $null
}

# ---- 0a. the request to end, read by ls6t's processes themselves
if (Test-Path -LiteralPath (Join-Path $InstDir 'python')) {
    $exitFile = Join-Path $InstDir 'python\ls6t-exit'
    try {
        Set-Content -LiteralPath $exitFile -Value ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) -Encoding ascii
        Say "asked ls6t's processes to end ($exitFile)"
        Start-Sleep -Seconds 3                  # they look every second: a session records its end before step 0
    } catch { Say "could not write $exitFile : $_" }
}

# ---- 0. a facility session: asked to end, as the admin page does
# labt keeps it in live\ (2026.12.09.6); older versions in the folder itself
$sessFile = Join-Path (Join-Path $FacilityDir 'live') 'session.json'
if (-not (Test-Path -LiteralPath $sessFile)) { $sessFile = Join-Path $FacilityDir 'session.json' }
$sess = Read-Json $sessFile
if ($sess -and $sess.pid -and (Get-Process -Id ([int]$sess.pid) -ErrorAction SilentlyContinue)) {
    Say "ending the session of $($sess.user) (pid $($sess.pid)) as the admin page does: its end is recorded in the usage log"
    try {
        # session_end.json, a file of its own (2026.12.03.13; session.json is rewritten by the session itself), and
        # end_requested in session.json for a session of an older version
        $req = [pscustomobject]@{ by = '(the ls6t installer, for an update)'; time = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds();
                                   stop_request = $false; pid = [int]$sess.pid; id = [string]$sess.id }
        $endFile = Join-Path $FacilityDir 'session_end.json'
        # UTF-8 without a BOM (Windows PowerShell's -Encoding UTF8 writes one, which Python's JSON reader refuses)
        [IO.File]::WriteAllText("$endFile.tmp", ($req | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding $false))
        Move-Item -LiteralPath "$endFile.tmp" -Destination $endFile -Force
        $sess | Add-Member -NotePropertyName end_requested -NotePropertyValue $req -Force
        $tmp = "$sessFile.tmp"
        [IO.File]::WriteAllText($tmp, ($sess | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding $false))
        Move-Item -LiteralPath $tmp -Destination $sessFile -Force
        $t0 = Get-Date
        do {
            Start-Sleep -Milliseconds 500
            if (-not (Test-Path -LiteralPath $sessFile)) { break }
            $s2 = Read-Json $sessFile
            if (-not $s2 -or [int]$s2.pid -ne [int]$sess.pid -or $s2.ended) { break }   # labt marks it ended
        } while (((Get-Date) - $t0).TotalSeconds -lt $SessionWaitS)
        $s3 = Read-Json $sessFile
        if ($s3 -and [int]$s3.pid -eq [int]$sess.pid -and -not $s3.ended) { Say "the session did not end within $SessionWaitS s: its process is ended next" }
        else { Say "the session ended (recorded in the usage log)" }
    } catch { Say "could not ask the session to end: $_" }
}

# ---- 1. requests still running: asked to stop first
$homeDir = if ($env:LS6T_HOME) { $env:LS6T_HOME } else { Join-Path $env:USERPROFILE 'ls6t' }
$outDir = if ($env:LS6T_OUT) { $env:LS6T_OUT } else { Join-Path $env:USERPROFILE 'ls6t_runs' }
$folders = New-Object System.Collections.Generic.List[string]

# the facility folder's lock: the request holding the instrument, whichever account started it
foreach ($lock in @((Join-Path $FacilityDir 'instrument.lock'), (Join-Path $homeDir 'instrument.lock'),
                    (Join-Path $outDir 'sim_instrument.lock'))) {
    $l = Read-Json $lock
    if ($l -and $l.request -and (Test-Path -LiteralPath (Join-Path ([string]$l.request) 'request.json'))) {
        $folders.Add([string]$l.request)
    }
}
# runners started by this installation's Python, wherever their LS6T_HOME / LS6T_OUT point (an app's MCP settings)
foreach ($p in Get-Ls6tProcesses) {
    $cl = [string]$p.CommandLine
    if ($cl -match 'run-request\s+"?([^"]+?)"?\s*$') {
        $f = $Matches[1].Trim()
        if (Test-Path -LiteralPath (Join-Path $f 'request.json')) { $folders.Add($f) }
    }
}
# and the latest requests not finished (queued ones too)
if (Test-Path -LiteralPath $outDir) {
    Get-ChildItem -LiteralPath $outDir -Directory -Filter 'run_*' -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 30 | ForEach-Object {
            $st = Get-State $_.FullName
            if ($st -and ($FINAL -notcontains $st)) { $folders.Add($_.FullName) }
        }
}
$folders = @($folders | Select-Object -Unique | Where-Object { $FINAL -notcontains (Get-State $_) })

if ($folders.Count -gt 0) {
    foreach ($f in $folders) {
        Say "stopping the request $(Split-Path $f -Leaf) (state $(Get-State $f)) as ls6t cancel does"
        try { Set-Content -LiteralPath (Join-Path $f 'cancel') -Value ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) } catch {
            Say "could not ask it to stop: $_"
        }
    }
    $t0 = Get-Date
    do {
        $left = @($folders | Where-Object {
            $st = Get-State $_
            $rp = Get-RunnerPid $_
            ($FINAL -notcontains $st) -and $rp -and (Get-Process -Id $rp -ErrorAction SilentlyContinue)
        })
        if ($left.Count -eq 0) { break }
        Start-Sleep -Milliseconds 500
    } while (((Get-Date) - $t0).TotalSeconds -lt $RunnerWaitS)
    foreach ($f in $folders) {
        $st = Get-State $f
        if ($FINAL -contains $st) { Say "request $(Split-Path $f -Leaf) ended ($st)" }
        else { Say "request $(Split-Path $f -Leaf) did not end within $RunnerWaitS s (state $st): its runner is ended next (asked to stop first; the bridge closes a held shutter by itself after its idle time)" }
    }
}

# ---- 2. every process of this installation's Python
$procs = @(Get-Ls6tProcesses)
if ($procs.Count -eq 0) {
    Say "no ls6t process is running from $InstDir"
    exit 0
}
foreach ($p in $procs) {
    $what = ([string]$p.CommandLine) -replace '^.*?python(w)?\.exe"?\s*', ''
    if ($what.Length -gt 90) { $what = $what.Substring(0, 90) + '...' }
    Say "ending ls6t process $($p.ProcessId) ($what)"
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
$t0 = Get-Date
do {
    $left = @(Get-Ls6tProcesses)
    if ($left.Count -eq 0) { break }
    Start-Sleep -Milliseconds 300
} while (((Get-Date) - $t0).TotalSeconds -lt 10)

if ($left.Count -gt 0) {
    foreach ($p in $left) { Say "could not end process $($p.ProcessId) (another user's or an elevated one?)" }
    exit 2
}
Say "ended $($procs.Count) ls6t process(es)"
exit 0
