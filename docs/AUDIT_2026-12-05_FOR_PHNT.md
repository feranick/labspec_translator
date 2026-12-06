# Porting Guide for `phnt`: Efficiency, Reliability & Static-Hygiene Audit (`ls6t` `2026.12.05.1`–`2026.12.05.6`)

For the developer of **`phnt`** (`phenom-translator`, Thermo Phenom XL SEM) — or any sister translator sharing `labspec_translator`'s (`ls6t`) initial codebase. This document turns the five-phase audit completed in `ls6t` (`fd3e3bf`–`335ded4`) into a self-contained implementation blueprint, mapping each change to `phnt` equivalents, noting what ports directly vs. what needs domain adaptation, and documenting the gotchas caught during testing.

All changes are **strictly behavior-preserving and backward-compatible**. Large module splits (`analysis.py`, `api.py`, `studies.py`) were intentionally deferred and are outside this guide's scope.

## 1. Portability Map (`ls6t` → `phnt`)

| Audit Item | `ls6t` Module(s) | Portability | `phnt` Target / Equivalent |
|---|---|---|---|
| Stat-keyed JSON store cache | `store.py` | **Direct port** | `store.py` (calibrations, holder maps, references, perf stores) |
| Stat-keyed facility policy cache | `facility.py` | **Direct port** | `facility.py` (`policy.json`, `access()`, `load_policy()`, `save_policy()`) |
| Bounded backward-seek JSONL tailing | `io_util.py` + log readers | **Direct port** | `io_util.py` + `policy_log.jsonl`, `rejected_log.jsonl`, `status_ui`, `api`, `usage` |
| Deduplicated 1 s panel refresh reads | `status_ui.py`, `panel.py` | **Direct port** | `status_ui.py`, `panel.py` (reuse lock/heartbeat/active-request reads) |
| `AnalysisContext` for in-process `reanalyse` | `store.py`, `reanalysis.py`, `api.py` | **Direct port** (if `phnt` has `reanalyse`) | Replace global monkey-patching / child-subprocess sandboxing with `ContextVar` + copy-on-write `store_overlay` |
| Throttled heartbeat polling in blocking loops | `bridge.py` | **Adapt if file-polled** | Only needed where `phnt` polls a file-based heartbeat at `0.1` s (skip for direct PyPhenom calls) |
| Cropped local median filter & shift fast-accept | `video.py` | **Domain-adapt** | NavCam / SEM feature refinement, montage/drift registration, single-pass luminance |
| Vectorized 2-col spectrum I/O, analytic `jac=`, `median_filter`, BLAS-free baseline, render curve reuse | `spectra.py`, `render.py`, `analysis.py` | **Domain-adapt** | EDS spectrum I/O, peak fitting (`curve_fit(..., jac=...)`), median filtering, and PNG rendering |
| Cached `discovery_latest.txt` dump | `profile.py` | **Adapt or skip** | Apply only if `phnt` re-reads an external instrument dump file on every `profile.load()` |
| Leaf cleanup & `pyflakes` hygiene | `io_util.py`, `analysis.py`, `runner_core.py`, `typelib.py`, etc. | **Direct port** | Direct `_f = to_float` aliases, zero `pyflakes` warnings across touched modules |

## 2. Implementation Blueprints

### Pattern A: Stat-Keyed Thread-Safe Caching (`store.py`, `facility.py`, `profile.py`)

**Problem:** Shared JSON stores (`xcal`, `perf`, `spot`, `policy.json`, etc.) are read repeatedly inside analysis loops, validation calls, and 1 s panel refreshes, causing redundant disk opens and JSON parses.

**Pattern to implement:**
1. Guard a module-level dict cache with a `threading.Lock`:
   ```python
   _CACHE_LOCK = threading.Lock()
   _CACHE: dict[str, tuple[tuple[int, int, int], Any]] = {}
   ```
2. Key every entry by `(path_str, (st.st_ino, st.st_mtime_ns, st.st_size))` from `os.stat(path)`.
   - Including `st_ino` catches atomic `os.replace()` writes even within the same filesystem timestamp tick.
   - Including `st_size` catches same-inode in-place overwrites of different length.
3. **Isolation rule:** Return `copy.deepcopy(cached)` on read (and store `copy.deepcopy(data)` on write) so callers that mutate returned dicts cannot corrupt the cache for other threads.
4. **Invalidation:**
   - In `store.write()` / `facility.save_policy()`, invalidate or update the cache entry inside the lock right after the atomic replace.
   - Expose `clear_cache()` / `clear_policy_cache()` for unit tests.
5. **Apply to:**
   - `store.py`: `read()`, `write()`, `clear_cache()`.
   - `facility.py`: `_read_policy_cached(path)`, `clear_policy_cache()`, called from `access()` and `load_policy()`, invalidated in `save_policy()`.
   - `profile.py`: if `phnt` caches a discovery/hardware dump alongside `profile.json`, use the exact same `(path, st_ino, st_mtime_ns, st_size)` pattern (`_DUMP_LOCK`, `clear_dump_cache()`).

### Pattern B: Bounded Backward-Seek JSONL Tailing (`io_util.py`)

**Problem:** Append-only `.jsonl` logs (`policy_log.jsonl`, `rejected_log.jsonl`, `action_log.jsonl`, `status_ui` tails, calibration/session logs) grow indefinitely over months of instrument use. Reading the entire file with `read_text().splitlines()[-n:]` turns every status poll or check into an $O(\text{file size})$ read.

**Pattern to implement in `io_util.py`:**
1. **`tail_lines(path, n: int, *, chunk_size: int = 16384, skip_blank: bool = True) -> list[str]`**
   - Return `[]` if `n <= 0` or file does not exist / is empty.
   - Open in binary mode (`"rb"`), seek to EOF (`pos = fh.seek(0, os.SEEK_END)`), and step backwards in `chunk_size` blocks (`read_size = min(chunk_size, pos)`).
   - Accumulate raw bytes in a list of chunks (reversed at the end) until you have enough newline-delimited non-blank lines (if `skip_blank=True`) or reach byte offset `0`.
   - Decode the assembled byte tail once as UTF-8 (`errors="replace"`), stripping a leading UTF-8 BOM (`\ufeff`) if offset `0` was reached. Decoding the assembled tail (rather than each raw chunk separately) guarantees that multi-byte UTF-8 characters straddling a `chunk_size` boundary are never corrupted.
   - Split lines, optionally drop blank lines, and return the last `n` lines in **oldest-first** order.
2. **`tail_jsonl(path, n: int, *, chunk_size: int = 16384) -> list[dict]`**
   - Call `tail_lines(path, n, chunk_size=chunk_size, skip_blank=True)`.
   - Parse each line with `json.loads()`, silently skipping malformed lines and non-dict JSON values.
   - Return oldest-first `list[dict]`.
   - **Ordering invariant:** Callers that previously iterated `reversed(lines[-n:])` keep `reversed(tail_jsonl(path, n))`; callers that returned oldest-first iterate `tail_jsonl(path, n)` directly.
   - *Note on malformed lines:* If you need *at least* `n` valid JSON objects even when some trailing lines are corrupt, read a small margin or loop with an expanded limit; for standard logs, `tail_lines(..., n)` with malformed-line skipping matches `lines[-n:]` behavior.

### Pattern C: Deduplicated Panel Refresh (`status_ui.py`, `panel.py`)

**Problem:** In `ls6t`, every 1 s refresh of the web/network/session panel called `status_ui.collect()`, and then `panel.state()` re-read `heartbeat.txt`, `instrument.lock`, and re-scanned `run_*` folders to build the panel payload.

**Pattern to implement:**
1. Have `status_ui.collect()` attach the already-read raw objects under internal keys (e.g., `_hb`, `_lock`, `_active_req`), and strip underscore-prefixed keys only when serializing external output if needed.
2. Have `panel.state()` pull those objects directly from `collect()`'s return dict (falling back to disk reads only if absent), and reuse the already-collected operator `question` payload.
3. Verify with a spy/monkeypatch test that a single `panel.state()` call reads the lock file and heartbeat file at most once.

### Pattern D: Throttled Liveness Polling (`bridge.py` / worker loop)

**Applicability:** Only if `phnt` has a file-protocol bridge or worker loop polling a heartbeat file at ~`0.1` s.
- Track `last_hb_t = time.monotonic()` inside the poll loop.
- Keep `.res` / completion checks, `should_stop()`, and `on_wait()` running every `poll_s` (`0.1` s), but call `heartbeat()` only when `time.monotonic() - last_hb_t >= 0.5` (and always once immediately on timeout or missing response).

### Pattern E: Thread-Safe In-Process `AnalysisContext` (`store.py`, `reanalysis.py`, `api.py`)

**Problem:** If `phnt` has a `reanalyse()` tool (or offline re-processing of saved runs) that temporarily swaps module globals (timestamps, calibration overrides, home directories) or spawns a child Python subprocess over a copied `PHNT_HOME` to isolate concurrent threads (like the 1 s panel poller), it pays subprocess startup + directory-copy overhead and risks cross-thread state leakage.

**Pattern to implement:**
1. In `store.py`, define a `contextvars.ContextVar("analysis_context", default=None)` and a dataclass:
   ```python
   @dataclass
   class AnalysisContext:
       store_overlay: dict[str, Any] | None = None
       now_ts: float | None = None
       # add phnt-specific overrides (e.g., cal_override, session_started)
   ```
2. Provide `current_context() -> AnalysisContext | None` and `@contextlib.contextmanager def analysis_context(**kwargs)` that sets/resets the `ContextVar` token in a `try/finally`.
3. In `store.read(name)`:
   - If `ctx := current_context()` has `ctx.store_overlay is not None` and `name in ctx.store_overlay`, return `copy.deepcopy(ctx.store_overlay[name])`.
   - Otherwise fall through to the normal cached disk read.
4. In `store.write(name, data)`:
   - If `ctx := current_context()` has `ctx.store_overlay is not None`, store `ctx.store_overlay[name] = copy.deepcopy(data)` in memory and return without touching disk.
5. In time-sensitive calibration/session helpers, check `ctx.now_ts` (via a tiny `_now()` helper) and any override fields before reading live state.
6. Run `reanalyse()` directly in-process inside `with analysis_context(store_overlay={}, ...):`. Keep `reanalyse_isolated()` as a thin in-process wrapper so existing callers/tests remain compatible.
7. Verify with a concurrent multi-threaded test (`threading.Thread`) that two simultaneous contexts with different `now_ts` / `store_overlay` values never interfere with each other or with disk state.

### Pattern F: Imaging & Spectral / EDS Hot Paths (Domain-Adapted for `phnt`)

#### 1. Imaging (`video.py` / NavCam / SEM frame processing)
- **Cropped local median filter:** When refining a single feature at `(x, y)` within radius `r_um`, crop the 2D luminance array to `[y0 - pad : y1 + pad, x0 - pad : x1 + pad]` (where `pad = filter_size // 2` or the neighborhood radius) before calling `scipy.ndimage.median_filter()`. This gives bit-for-bit identical background values inside `r_um` at a fraction of the cost on megapixel SEM/NavCam frames.
- **Single-pass luminance:** Compute `_lum(img)` once in `snapshot()` and pass `lum=` as an optional parameter to downstream checks (`brightness_check(..., lum=lum)`, `frame_too_dark(..., lum=lum)`, `features(..., lum=lum)`).
- **Phase-correlation fast-accept:** In `image_shift(a, b)`, convert both frames to grayscale once before `_phase_shift()`. If the phase-correlation shift produces a normalized residual `mismatch <= 0.02 * frame_variance` (clean match), accept it directly and skip the coarse brute-force 2D search fallback.

#### 2. Spectra / EDS & Rendering (`spectra.py` / `eds.py`, `render.py`)
- **Vectorized 2-column ASCII read/write:** Try `np.fromstring(body, sep=" ")` reshaped to `(-1, 2)` after skipping header/comment lines, falling back automatically to the line-by-line parser if the count is odd, empty, or contains mid-file comments. For writes, convert arrays with `.tolist()` and emit a single joined string.
- **Analytic peak-fit Jacobians:** Provide `profile_jac(shape)` returning the exact Jacobian matrix for Gaussian, Lorentzian, and pseudo-Voigt profiles, and pass `jac=profile_jac(shape)` to `scipy.optimize.curve_fit()`. Verify with finite-difference checks in unit tests (`max |J_analytic - J_fd| < 1e-6`).
- **Faster median filters:** Replace `scipy.signal.medfilt(arr, k)` with `scipy.ndimage.median_filter(arr, size=k, mode="nearest")` (faster C implementation and avoids zero-padding edge artifacts).
- **BLAS-free tight loops (macOS Apple Accelerate):** Avoid `A @ B` (`matmul`) on small/degenerate matrices in iterative polynomial fits or luminance helpers; use `np.einsum` or elementwise reductions (`np.sum(A * B, axis=...)`) so macOS Accelerate never emits spurious `RuntimeWarning`s.
- **Precomputed render curves:** If analysis already read the spectrum and computed its baseline, pass `(x, y, baseline)` in an internal `_render_curves` map to the PNG renderer so plotting does not re-read files or re-fit baselines.

### Pattern G: Static Hygiene & Leaf Cleanup
- Replace trivial `def _f(v): return to_float(v)` wrappers with `_f = to_float`.
- Remove redundant local `import re` / `import json` inside hot functions when already imported at module top level.
- Run `python -m pyflakes` on every touched module and clear all unused imports and unused locals (including pre-existing ones in touched files).

## 3. Pitfalls Caught in `ls6t` (Avoid Repeating These)

1. **Test numerical accuracy, not just finiteness:** When rewriting `spectra.baseline()` to use `np.einsum`, an initial index contraction produced a valid-looking finite array that was off by ~28 counts at the spectrum edge. Always include a quantitative regression test (e.g., synthetic polynomial fluorescence + Gaussian peak asserting off-peak error `< 2.0` counts).
2. **Preserve internal context-manager names used by tests:** Removing `reanalysis._as_of_run()` broke an existing regression test in `tests/test_procedures.py` that imported it directly. Keep a thin compatibility wrapper delegating to `store.analysis_context()`.
3. **Pre-existing `pyflakes` warnings short-circuit chained commands:** Running `pyflakes <all touched files> && <cli> bench` fails if any touched module has pre-existing unused imports. Clean them up in the same phase so `pyflakes` exits `0`.
4. **Don't drop `copy.deepcopy()` on cached dicts:** Several callers pop internal keys or enrich dicts returned from `store.read()` and `facility.load_policy()`. Deep-copying on read is cheap for small JSON configs and prevents subtle cross-call corruption.
5. **Preserve JSONL ordering contracts:** Some callers expect newest-first (`reversed(tail_jsonl(...))`) and others expect oldest-first (`tail_jsonl(...)`). Audit each call site individually when migrating from `splitlines()[-n:]`.

## 4. Recommended Rollout Order for `phnt`

Apply one phase per `YYYY.MM.DD.N` release, running `pytest`, `pyflakes`, and `phnt bench` after each:

- [ ] **Phase 1 — Caching & Polling:** Add stat-keyed cache to `store.py`; deduplicate `status_ui.collect()` / `panel.state()`; throttle file-based heartbeat polling (if applicable); replace trivial `_f` wrappers. Add `tests/test_store_and_polling.py`.
- [ ] **Phase 2 — Spectral / EDS & Render Hot Paths:** Vectorize 2-column spectrum I/O; add analytic `profile_jac()` to `curve_fit()`; switch `medfilt` → `ndimage.median_filter(..., mode="nearest")`; keep baselines BLAS-free; pass precomputed curves to PNG rendering. Add `tests/test_spectra_perf.py` (including Jacobian FD check and baseline accuracy check).
- [ ] **Phase 3 — Thread-Safe `AnalysisContext`:** Add `AnalysisContext` + `store_overlay` in `store.py`; migrate `reanalyse()` (if present) off global monkey-patching / subprocesses. Add `tests/test_reanalysis_context.py` (including concurrent thread isolation test).
- [ ] **Phase 4 — Imaging & Policy Caching:** Crop local bounding box before `median_filter` in feature refinement; single-pass luminance in `snapshot()`; phase-correlation fast-accept in `image_shift()`; stat-keyed `policy.json` cache in `facility.py`. Add `tests/test_video_and_policy_perf.py`.
- [ ] **Phase 5 — Bounded JSONL Tailing & Static Hygiene:** Add `tail_lines()` / `tail_jsonl()` in `io_util.py` and migrate all growing `.jsonl` readers; cache any repeated hardware dump file in `profile.py`; clear all `pyflakes` warnings across touched modules. Add `tests/test_io_and_profile_perf.py` (including multi-byte UTF-8 boundary, BOM, and malformed-line tests).
