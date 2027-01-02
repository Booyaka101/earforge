# Changelog

## 0.5.0 (2027-01-02)

- Restyle the web workbench (`earforge/static/index.html`) with the Booyaka v3
  design system (Pure Paper light, Crisp Obsidian dark, Signal Terracotta accent)
  using Shell B (46px top instrument bar, 390px control rail, flexible studio
  stage) with zero external CDN dependencies.
- Add `prefers-color-scheme` and explicit light/dark toggle persistence under
  `localStorage["booyaka:theme"]`, same-origin `postMessage` iframe theme sync,
  and `?embed=1` chrome suppression.
- Add custom-styled selects and toggle switches, flat neutral disabled CTAs,
  inline hairline metric ledger, library search filter, slide-over environment
  diagnostics drawer (with focus management), and keyboard shortcuts popover
  (`Ctrl+Enter`, `/`, `?`, `Escape`).
- Wire topbar tab state, environment telemetry, metric ledger updates, job
  status pill accuracy for partial errored/cancelled runs, and cached piano-roll
  theme color refresh (`Roll.prototype.refreshTheme`) across
  `earforge/static/app.js` and `earforge/static/roll.js`.

## 0.4.0 (2027-01-01)

- Fix Type-1 MIDI conductor-tempo velocity alignment in
  `earforge.midibridge._apply_note_velocities`: build a piecewise-linear
  tick-to-second mapper from Track 0's sorted `set_tempo` events (defaulting to
  500000 us/beat before the first change, with inline `set_tempo` fallback for
  Type-0 MIDI and empty Track 0) instead of resetting 120 BPM per instrument
  track. Fixes misaligned velocities on non-120-BPM and wandering-tempo tracks
  when note counts diverge (quantized/merged notes).
- Guard `earforge.synth.clamp_velocity` against booleans and non-finite floats
  (`nan`, `inf`, `-inf`).
- Expose `separation_available` on `GET /api/config` via
  `separate.separation_available()` (fast `find_spec` check, zero heavy
  imports).
- Add additive SQLite columns `pre_separate` (`INTEGER NOT NULL DEFAULT 0`) and
  `separation_meta` (`TEXT`, JSON-decoded via `_JSON_FIELDS`) in
  `earforge.library`, storing `stages_run`, `bleed_metric_db`, and
  `residual_energy_db` on completed pre-separated jobs and returning both from
  `GET /api/jobs/{id}`, `GET /api/library`, and `job_complete`.
- Add a `Pre-separate stems (BS-RoFormer + Demucs)` checkbox to the upload UI
  (disabled with `pip install 'earforge[separate]'` hint when unavailable),
  send `pre_separate` in upload `FormData`, and show a `Pre-separated` badge
  with stage and metric details in the workspace header when separation ran.
- Handle `velocities` SSE events in `earforge/static/app.js` (live and library
  replay, clamping to 1..127 and skipping invalid values, redrawing the roll
  when already mounted) and shade note opacity in `earforge/static/roll.js`
  from `0.30` to `0.98` (keeping legacy velocity-less notes at `0.66`).
- Rename `Mel-Band RoFormer` labels in `earforge/separate.py`, `README.md`, and
  this changelog to BS-RoFormer (Band-Split RoFormer) to match the actual
  `model_bs_roformer_ep_317_sdr_12.9755.ckpt` checkpoint.

## 0.3.0 (2026-12-20)

- Add optional sequential BS-RoFormer (Band-Split RoFormer) and `htdemucs_ft` pre-separation
  cascade (`earforge.separate`, re-exported from `earforge.transcribe`) with
  exact 32-bit float vocal subtraction, float32 residual recovery into `other`,
  and lazy optional backend imports (`pip install 'earforge[separate]'`).
- Route instrument groups cleanly across isolated stems (`drums`, `bass`,
  `vocals`, `other`) when `pre_separate=True` or `pre_separator` is supplied,
  skipping near-silent stems, monotonically re-indexing start/end events,
  anchoring beat-grid detection on the original mix, and falling back to
  full-mix transcription with a `separation_fallback` banner when optional
  separation packages are absent (plus strict `SeparationUnavailable` mode).
- Add optional `pre_separate` form flag on `POST /api/jobs` and optional
  `pre_separator_factory` on `create_app(...)` while keeping default behavior
  backwards compatible.
- Add pure-NumPy attack-RMS MIDI velocity recovery (`recover_note_velocities`)
  using isolated stems when available or source audio fallback, emitting a
  compact `velocities` SSE event before `job_complete` and folding velocities
  through `pair_events`, `corrections.stored_notes()`, `synth.stem_midi_bytes`,
  and `midibridge.midi_bytes` across exports, replays, stem renders, and saved
  grid corrections.

## 0.2.0 (2026-10-24)

- Saved BPM, nullable meter and first-downbeat corrections, with Auto and reset.
- Model-free MIDI regeneration from stored notes using MuScriptor 0.4.0's
  `ExportOptions` and `notes_to_midi`; remove the obsolete 0.3 bridge and sheets port.
- Additive library migration preserves detected grids, including tracked beats,
  onset delay, subdivision and steady-tempo flag. Legacy jobs retain available
  summaries without inventing beat maps.
- Revision-checked saves select immutable MIDI bundles atomically. Failed or
  stale saves preserve prior exports. Per-instrument MIDI uses the corrected
  conductor/pickup; sheets caches are revision-specific and atomically packed.
- Replay uses current saved grid metadata, not stale completion events. Piano
  roll supports tracked tempo and unknown meter without changing audition times.
- Fix solo/mute button state and wire CI to actual Python and Node tests.
- Add Reload saved for stale-grid recovery without restarting playback.
- Guard late sheet responses and failed library opens; clear old audio on job switches.
- Fix pause/resume clock jumps and premature loop cutoffs during look-ahead.
- Support Unicode download names and remove incomplete uploads from the library.

## 0.1.0 (2026-10-06)

First release.

- `earforge` command starts a local server on 127.0.0.1:8417 and opens the browser.
- Drag-drop any audio file; converted to 32 kHz mono WAV with ffmpeg before the
  model ever sees it, so container problems cannot reach the model.
- MuScriptor transcription with model medium (default) / large / small, device
  auto-picked (CUDA on this class of machine), events streamed to the browser
  over SSE exactly as decoded.
- Live canvas piano roll, one colored lane per instrument, bar lines from the
  detected grid, click-to-seek, drag-on-ruler A/B loop.
- Playback: original audio plus per-instrument stems rendered through
  fluidsynth with MuseScore_General.sf2 (downloaded once, cached). Solo, mute,
  and gain per instrument and for the original. Speed 50-100%: stems are
  re-rendered with scaled note times so they keep pitch; the original uses
  playbackRate and drops in pitch like a slowed tape.
- Tempo detection falls back with a visible banner on rubato input instead of
  failing quietly.
- Exports: performance MIDI, MusicJSONL of the event stream, and the full
  engraved sheets tree (score.mid, score.musicxml, full_score.pdf, per
  instrument PDFs, tab PDFs for fretted instruments) as a zip via MuseScore 4+.
- Library of past transcriptions in SQLite with one-click reopen, stored under
  %LOCALAPPDATA%/earforge.
- Expected-instruments chips mask the model vocabulary through muscriptor's
  resolve_instrument_names, so phantom instruments cannot be decoded at all
  (verified against the real model: the same file unmasked yields three
  lanes; masked to bass and drums it yields exactly those two).
- A second upload while the GPU is busy says it is queued instead of looking
  hung, and speed-render caches are pruned per job (full speed plus the two
  most recent speeds) so a slider sweep cannot grow storage without bound.
- Speed control keeps pitch everywhere: stems re-render from scaled note
  times, the original recording through ffmpeg's atempo. Per-speed audio is
  cached server-side, and each mixer row can download its instrument as a
  standalone MIDI file.
- Uploaded filenames are sanitized before they reach storage, the library
  page, or a Content-Disposition header.
- Survives its own failures: a worker that dies mid-run (or a server restart)
  leaves a replayable event log, and the browser finalizes the job from the
  record instead of reconnecting forever. A startup sweep re-marks jobs that
  claimed "running" across a restart, uploads stream to disk instead of RAM,
  and stem/speed renders are atomic, so concurrent requests can never
  interleave writes into one file. The soundfont prefetches in the background
  at startup so the first play is not the first network hop.
- The roll caches its static scene offscreen; the animation frame only blits
  it and draws the playhead, active notes, and loop region, so long songs
  stay smooth. Arrow keys seek (2 s, Shift for 10), Space toggles playback.
- Labelled examples (repo only, not in the wheel): a synthesized demo track
  and a seedable example job so the workspace can be tried before the model
  weights finish downloading.
- Works against muscriptor 0.3.x on PyPI, which does not yet ship the sheets
  module or MIDI quantization that exist upstream: earforge prefers the
  upstream implementations when installed and otherwise uses ports of them
  (earforge/_sheets.py, earforge/midibridge.py).
