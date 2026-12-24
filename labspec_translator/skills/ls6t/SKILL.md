---
name: ls6t
description: Take Raman spectra and Si calibrations on the HORIBA XploRA Plus. Use whenever the user asks to scan, measure, take a spectrum, find a peak or calibrate on the Raman microscope.
---

# Measuring on the XploRA Plus

Act at once. Do not ask the user for settings: every argument has a default.

## To measure: call `measure_spectrum`

Pass only what the user said; leave everything else out.

| User says | Argument |
|---|---|
| "638 laser", "532", "785" | `laser_nm=638` (ls6t picks the nearest laser) |
| "0 to 1000 cm-1" | `from_cm1=0, to_cm1=1000` |
| "around 520" / one number | `center_cm1=520` |
| "1 sec" | `exposure_s=1` |
| "1 run", "2 runs" | `accumulations=1`, `accumulations=2` |
| "grating 600" | `grating=600` |
| "silicon", "Si" | `sample="Si wafer"`, `peak_cm1=520.7` |

Example. User: "Take a scan on a Silicon sample to get the peak position using the 638 laser (0-1000 cm-1, 1 sec 1 run)"

```
measure_spectrum(laser_nm=638, from_cm1=0, to_cm1=1000, exposure_s=1, accumulations=1,
                 sample="Si wafer", peak_cm1=520.7)
```

## To calibrate: call `calibrate_si`

User: "calibrate", "check the zero", "calibrate the 600 grating"

```
calibrate_si(laser_nm=638, grating=600)
```

## At 600 gr/mm: calibrate first

If the user asks for grating 600 (or a wide range at 600) and the sample is the silicon wafer, first call
`calibrate_si(laser_nm=..., grating=600, center_cm1=<the same centre>)`, then measure with
`measure_spectrum`. At 600 ls6t cannot correct the spectrometer's landing by itself.

## The laser's health

`laser_check(laser_nm=..., grating=...)` (the silicon wafer under the beam) answers healthy, mode_change,
multimode or low_signal. Run it when the user asks whether the laser is OK, or before a calibration when
results looked off. If it says multimode or low_signal, or a calibration comes back unreliable because the
laser changed mode or runs multimode, tell the user to wait a few minutes or power-cycle the laser. Do not
retry at once. For two calibrations meant to measure drift, wait at least 30 minutes between them.

## After the call

- The tool waits for the result. If the answer says it is not finished, call
  `study_status(request=<the request it gave>, wait_s=50)` until it is done.
- Report the numbers from the answer: peak position, FWHM, SNR, and `expected_uncertainty_cm1` as
  "± that" on the position (calibration: the offset and how it was stored). Say if it is not
  reliable, and why. List the warnings in one line each.
- Never invent a number.
- Follow `reporting`: causes and next steps only as ls6t's answer gives them, quoted; a ratio or
  comparison you work out yourself, say it is yours.
- A result with `plot_file` has an interactive page of its spectra: offer it; to show it, call
  `get_file(path=<plot_file>, request=<the request>)` and show the page exactly as returned.
- A list longer than 30 items (a map's spectra, a series) comes as 30 evenly spaced ones, named in
  `compacted`: say so, and never treat it as every value.

## Offline Raman spectral libraries

- `spectral_libraries()` lists installed local ScienceScripts `.h5` Raman libraries; pass `query="..."`
  (and optional `library="..."`) to search by mineral/compound name, ID, formula, collection, source, or `laser_nm`.
- `match_spectrum(request=..., study=...)` matches a collected study's spectrum (optional `point=N` for maps,
  depth profiles, or multi-point/series studies) against the installed local libraries (offline, read-only).
  It writes an interactive overlay page (`match_plot_file`): offer it, and show it verbatim with
  `get_file(path=<match_plot_file>, request=<the request>)`.
- Scores (`hqi`, `hqi_deriv`, `peak_f1`, `recall`, `precision`) measure similarity against the installed local
  libraries only — never state a confirmed material identification. Report scores, matched/unexplained bands,
  excitation laser differences (`laser_nm`, `laser_note`), and any reliability warnings as returned.

## A question waiting

- If `study_status` shows `awaiting_confirmation`, show its question to the user word for word and
  ask for their answer. Call `confirm(request, answer, question_id)` only with the answer they gave,
  never on your own. They may answer in LabSpec or the panel instead: then call `study_status` again.

## The panel on the person's own computer

- Only when the person asks to open the ls6t panel in their own browser: call `panel_access`. Give
  them the link and the fingerprint exactly as they are (the link works once, within 5 minutes; they
  accept the certificate the first time only if its SHA-256 fingerprint matches). Never open the link
  yourself. If it says the panel is not running, tell them how to start it, as it says.

## Do not

- Do not call `instrument` to measure or change settings.
- Do not ask for parameters the user did not give.
- If the answer says the LabSpec bridge is not running, tell the user to start `ls6t_bridge.vbs` in
  LabSpec (Processing > Scripts) and stop.
