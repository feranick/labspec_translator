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

**Already have the old ls6t client** (`ls6t-client`, the entry `ls6t-raman`)? It still pairs with the Raman's
sessions in this release, and is removed in the next. Install labt-client when you can: it reads the old client's
saved fingerprints (`~/.ls6t-client`) once, so a PC you trusted stays trusted. Then remove the old entry (`ls6t-client
uninstall`, or the extension in Claude's *Settings > Extensions*).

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

   If it refuses, it says why: you're not allowed yet, someone else has the Raman (who, and until when), or the
   network panel is running (tell the admin).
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
3. **The go-ahead.** Before the laser first fires, ls6t asks: *"ls6t is about to expose '...' with laser ... filter
   .... Objective ... is that lens on the turret? Continue?"* The chat shows it to you word for word. **Check the
   objective on the turret**, then answer *yes* or *no* yourself, in the chat, in the session window, or in LabSpec.
   The chat only passes on your own answer.
4. **Read the results.** The chat reports the numbers and whether they're **reliable**. If not, it says why (for
   example, the zero needs a fresh calibration, or the signal is saturated) and what to change. Spectra and files are
   saved in your own `ls6t_runs` folder on the Raman PC.

**Stop at any time:** ask the chat to *stop* (cancel), or press STOP in the session window or LabSpec.

---

## 4. Ending

- **When you're done:** press *End session* in the session window, then log off or lock the PC as your facility
  asks.
- **A measurement still running is not stopped** when the session ends. To read its results later, start a new
  session, connect again, and ask the chat for the result (*"show me the result of my last request"*).
- Unless the admin allows unsupervised runs for you, ls6t refuses a request that would run past your session's end.

---

## 5. If something goes wrong

| The chat or the window says... | What to do |
|---|---|
| "this code was used already" / "the code has expired" | Press *New code* in the session window and give the chat the new line. |
| "too many wrong codes" | Press *New code*, and copy the line carefully. |
| "the certificate ... does not match the fingerprint ... the code was NOT sent" | Check the address and the line. If they're right, tell the admin: something else is answering at that address. |
| "cannot reach the Raman PC ... on campus or VPN?" | Connect to the campus network or VPN. If you are, the session may not be running: check the window. |
| "the session has probably ended ... pair again" | The session was ended (by you, by time, or by the admin). Start a new one and connect again. |
| "this session token is not valid any more ... pair again" | Another chat paired with your session (only one at a time). Connect again with a new code. |
| "no ls6t session runs on this PC" | The network panel is running instead of a session: tell the admin. |
| "... not allowed ... ask the instrument's admin" | That's beyond your limits (power, kind of measurement, time). Ask for less, or ask the admin. |
| The tools don't appear in the chat | Quit the chat app completely and reopen it; then see labt's user guide (troubleshooting). After pairing with the Raman from the entry for any instrument, the chat uses its tools through `instrument_tools` and `call` until the app restarts: that is expected. |
| "not reliable" results | Read the reason. Most often: calibrate the zero on Si again, refocus, or use a lower filter if saturated. |

To check the connection without using a code: ask the chat to *"check the connection to raman-pc.example.edu:8643"*.
It shows the PC's fingerprint (compare it with the window) and confirms a wrong one would be refused.
