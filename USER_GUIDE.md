# Using the shared Raman from your chat: the user's guide

This guide is for people who use the shared Raman microscope (the XploRA with LabSpec 6) through ls6t. You start a
**session** at the Raman PC, connect your chat to it with a one-line code, and then ask for measurements in plain
words from your own computer. The admin's guide is [ADMIN_GUIDE.md](ADMIN_GUIDE.md).

**Before you start:** ask the instrument's admin to add your Windows account (as it appears on the Raman PC, e.g.
`WIN\jdoe`) and tell you what you are allowed to run. Your limits (laser power, kinds of measurement, how long) come
from the admin; ls6t refuses anything beyond them and says why.

---

## 1. One-time set-up on your own computer

You need a chat app that runs MCP tools and **labt-client**, which connects your chat to a session at the Raman PC
(labt is the facility layer the Raman, the SEM and the digital microscope share). Install it once per computer; none
of its forms needs Node.js or Python. **How to install it, for every chat app, is in labt's user guide:
<https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md>.** Choose one of two entries:

| Entry | Where | When |
|---|---|---|
| **For any instrument** (`labt-client`) | labt's releases: <https://github.com/feranick/lab_translator/releases/latest> (`labt-client.mcpb` for the Claude desktop app, `labt-client-setup.exe` on Windows, `install-labt-client.sh` on a Mac or Linux) | Most people: one entry for the Raman, the SEM and the microscope. After pairing with an instrument the app did not list, the chat reaches its tools through labt-client's `instrument_tools` and `call` until the app's next restart. |
| **The Raman's own** (`labt-client-ls6t`) | this project's releases: <https://github.com/feranick/labspec_translator/releases/latest> (`labt-client-ls6t.mcpb`, `labt-client-ls6t-setup.exe`, `install-labt-client-ls6t.sh`) | To use the Raman and another instrument at the same time, each with its own entry: the Raman's tools are listed from the start, and it pairs only with an ls6t session. |

**Had the old ls6t client** (`ls6t-client`, the entry `ls6t-raman`)? It was removed in 2026.12.10.6 and no longer
gets updates: install labt-client, which reads the old client's saved fingerprints (`~/.ls6t-client`) once, so a PC
you trusted stays trusted. Then remove the old entry (`ls6t-client uninstall`, or the extension in Claude's
*Settings > Extensions*).

Check: start a new chat; labt-client's tools (`pair`, `check_connection`, ...) are listed. labt's guide has the rest
(each app's settings, the restart, several instruments, what each message means).

---

## 2. At the Raman PC: start a session

1. **Log in to the Raman PC with your own Windows account.**
2. **Start LabSpec**, then start the ls6t script in LabSpec (`ls6t_bridge.vbs`, from LabSpec's scripts) if it isn't
   already running.
3. **Put your sample under the microscope and focus on it** in LabSpec. ls6t measures where you leave the stage and
   uses your focus.
4. **Start the session:** *Start > ls6t > ls6t session*. A window opens with a **line** like:

   ```
   raman-pc.example.edu:8643 K7QM-3XRA 3AF9-C046-B2BF-E618
   ```

   That is the PC's address, a **one-time code** (valid 5 minutes, usable once; *New code* gives another) and the
   PC's **fingerprint** (16 digits that prove you're talking to this PC).

   If it refuses, it says why: you're not allowed yet, someone else has the Raman (who, and until when), your own
   session is still open in another window (use that one), or the network panel is running (tell the admin).
5. **Keep the session window open** (minimized is fine). When you step away, **lock the screen** (Win+L); don't log
   off: logging off ends the session and stops your measurements.

---

## 3. In your chat: connect and measure

1. **Connect.** In a new chat, type: *Connect to the Raman:* followed by the line from the session window, exactly
   as shown. The session window then says *Paired with a chat at ...*.
2. **Ask for what you want, in plain words.** For example:
   - *"Take a Si spectrum at 637.75 nm, 1200 gr/mm, 1 % filter, centred at 520.7, and tell me the peak position."*
   - *"Calibrate the spectral zero on the Si wafer."* (worth doing at the start of a session)
   - *"Take 10 spectra 30 s apart at this spot."*
   - *"What am I allowed to run?"* (shows your limits)
   - *"Match my last spectrum against the local Raman libraries and show me the overlay plot."* (see section 4)
3. **The go-ahead.** Before the laser first fires, ls6t asks: *"ls6t is about to expose '...' with laser ... filter
   .... Objective ... is that lens on the turret? Continue?"* The chat shows it to you word for word. **Check the
   objective on the turret**, then answer *yes* or *no* yourself, in the chat, in the session window, or in LabSpec.
   The chat only passes on your own answer.
4. **Read the results.** The chat reports the numbers and whether they're **reliable**. If not, it says why (for
   example, the zero needs a fresh calibration, or the signal is saturated) and what to change. Spectra and files are
   saved in your own `ls6t_runs` folder on the Raman PC.

**Stop at any time:** ask the chat to *stop* (cancel), or press STOP in the session window or LabSpec. A STOP acts at
once between spectra and during stage moves; a spectrum LabSpec is in the middle of acquiring ends first (LabSpec does
not let it be cut short), and the result says when your STOP came. Keep single acquisitions short (exposure ×
accumulations) if you may need to stop quickly.

---

## 4. Matching spectra against local Raman libraries

If the admin has installed ScienceScripts `.h5` libraries on the Raman PC (such as `rruff_raman_library.h5`,
`rod_raman_library.h5`, and `openspecy_raman.h5` in `C:\ProgramData\ls6t\libraries`; you can also put personal `.h5`
files in `%USERPROFILE%\ls6t\libraries`), you can search them and match your own collected spectra straight from the
chat. Library lookups are **offline and read-only** — they never fire the laser or touch LabSpec.

**What to ask in plain words:**

- **Check what is installed:** *"Which Raman spectral libraries are installed?"* (lists each library and its entry
  count).
- **Search references:** *"Search the Raman libraries for polystyrene"* or *"Search RRUFF for CaCO3 at 532 nm"*
  (matches name, ID, formula, collection, source, or laser wavelength).
- **Match a measurement and view the overlay:** *"Match the spectrum from my last request against the local Raman
  libraries and show me the interactive overlay plot."* ls6t scores candidates and writes `<study>/match.html`
  overlaying your spectrum with the top 3 references; the chat fetches and displays it.
- **Match one point in a map, depth profile, or time series:** *"Match point 4 of my map study against the Raman
  libraries."*

**Useful tweaks you can mention in your prompt:**

- **Filter libraries:** *"only RRUFF"*, *"only OpenSpecy"*, or *"only ROD"*.
- **Window & tolerance:** *"between 150 and 1800 cm⁻¹ with 6 cm⁻¹ tolerance"* (by default `< 50 cm⁻¹` is masked to
  ignore the Rayleigh line and edge filter, and peak tolerance is 8 cm⁻¹).
- **Baseline & spikes:** cosmic-ray despiking and degree-3 polynomial fluorescence subtraction run by default; ask for
  *"without baseline subtraction"* or *"with a degree-5 baseline"* for strong curved fluorescence.
- **Ranking & manual peaks:** *"rank by peak F1 instead of HQI"* (useful when relative intensities differ), or give
  peak positions directly (*"match peaks at 464, 206, 128 cm⁻¹"*).

**Reading match results:** scores (`hqi`, `hqi_deriv`, `peak_f1`, `recall`, `precision`) measure **similarity against
the installed local libraries only — never a confirmed material identification**. Check unexplained reference bands,
any reliability warning carried over from the measurement, and any laser-wavelength difference noted on a candidate
(Raman shifts in cm⁻¹ match across lasers, though relative band intensities can change).

---

## 5. Ending

- **When you're done:** press *End session* in the session window, then log off or lock the PC as your facility
  asks.
- **A measurement still running is not stopped** when the session ends. To read its results later, start a new
  session, connect again, and ask the chat for the result (*"show me the result of my last request"*).
- Unless the admin allows unsupervised runs for you, ls6t refuses a request that would run past your session's end.

---

## 6. If something goes wrong

Messages about pairing and the connection (codes, the fingerprint, "cannot reach", "pair again", the restart, several
instruments) come from labt-client: labt's user guide explains each one
(<https://github.com/feranick/lab_translator/blob/main/USER_GUIDE.md>). What is the Raman's own:

| The chat or the window says... | What to do |
|---|---|
| "... not allowed ... ask the instrument's admin" | That's beyond your limits (power, kind of measurement, time). Ask for less, or ask the admin. |
| "the request takes about ... min and the session ends in ..." | Without unsupervised runs a request must end within your session: shorten it, or ask the admin. |
| "instrument 'set' is not available ... in a facility session (status only)" | Change the set-up through a measurement (a study) instead: ask the chat for the spectrum with the laser, grating or filter you want. |
| "no ls6t session runs on this PC" | The network panel is running instead of a session: tell the admin. |
| "the LabSpec bridge ..." (not running, stopped) | Start `ls6t_bridge.vbs` in LabSpec (*Processing > Scripts*), then ask again. |
| "LabSpec was restarted ... find the focus again" | Focus on your sample again in LabSpec before relying on Z positions kept from earlier. |
| "not reliable" results | Read the reason. Most often: calibrate the zero on Si again, refocus, or use a lower filter if saturated. |
| A STOP "came while LabSpec was busy with ... (an acquisition)" | The spectrum in progress finished first; nothing ran after your STOP. |
