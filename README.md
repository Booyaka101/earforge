<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/banner-light.svg" />
    <img alt="earforge: local GPU learn-by-ear workbench" src=".github/assets/banner-light.svg" width="100%" />
  </picture>
</p>

<p align="center">
  <a href="#quick-start"><picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/btn-1-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/btn-1-light.svg" />
    <img alt="Install" src=".github/assets/btn-1-light.svg" height="34" />
  </picture></a>&nbsp;
  <a href="https://github.com/Booyaka101/earforge/releases/tag/v0.4.0"><picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/btn-2-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/btn-2-light.svg" />
    <img alt="Release v0.4.0" src=".github/assets/btn-2-light.svg" height="34" />
  </picture></a>&nbsp;
  <a href="https://pypi.org/project/earforge/"><picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/btn-3-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/btn-3-light.svg" />
    <img alt="PyPI Package" src=".github/assets/btn-3-light.svg" height="34" />
  </picture></a>
</p>

<p align="center">
  <a href="https://github.com/Booyaka101/earforge/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/Booyaka101/earforge?style=flat-square&label=release&labelColor=181816&color=c24d2c" /></a>
  <a href="https://github.com/Booyaka101/earforge/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/Booyaka101/earforge/ci.yml?branch=main&style=flat-square&label=ci&labelColor=181816&color=1f6f4a" /></a>
  <a href="https://pypi.org/project/earforge/"><img alt="PyPI" src="https://img.shields.io/pypi/v/earforge?style=flat-square&label=pypi&labelColor=181816&color=c24d2c" /></a>
  <a href="pyproject.toml"><img alt="Python 3.10-3.12" src="https://img.shields.io/badge/python-3.10--3.12-5c5a54?style=flat-square&labelColor=181816" /></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/license-MIT-5c5a54?style=flat-square&labelColor=181816" /></a>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a>&nbsp;&middot;&nbsp;<a href="#pipeline">Pipeline</a>&nbsp;&middot;&nbsp;<a href="#controls">Controls</a>&nbsp;&middot;&nbsp;<a href="#telemetry">Telemetry</a>&nbsp;&middot;&nbsp;<a href="#reference">Reference</a>
</p>

A local, GPU-accelerated learn-by-ear workbench. Drop any recording in; earforge turns it into multi-instrument MIDI, a live piano roll, and a play-along practice mixer where every instrument can be soloed, muted, slowed, and looped while you learn the part. It runs [MuScriptor](https://github.com/muscriptor/muscriptor), the open-source music transcription model from Kyutai and Mirelo, on your own machine.

The point is the practice loop, not just the transcription: see the bass lane, solo it, drop the speed to 70%, loop the chorus, and play along. Everything is offline after the one-time model download. Nothing is uploaded anywhere; there is no account and no bill.

<p align="center">
  <img alt="earforge: a real transcription playing back with soloed bass" src="docs/demo.gif" width="100%" />
</p>

<table>
  <tr>
    <td width="50%">
      <img alt="Upload view with expected instrument masking chips" src="docs/01-upload.png" width="100%" />
      <br /><sub><strong>Upload &amp; mask.</strong> Drop any audio file ffmpeg reads and lock expected instruments to block phantom stems.</sub>
    </td>
    <td width="50%">
      <img alt="Real transcription workspace with electric bass soloed" src="docs/11-real-solo.png" width="100%" />
      <br /><sub><strong>Solo &amp; play along.</strong> Electric bass soloed on the live piano roll alongside synthesized fluidsynth stems.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img alt="Three-minute real track mid-playback" src="docs/12-real-3min.png" width="100%" />
      <br /><sub><strong>Full-track scale.</strong> 3:20 MP3 (1,573 notes) transcribed in 65 s on an RTX 4090, playing smoothly with bar lines.</sub>
    </td>
    <td width="50%">
      <img alt="Saved musical grid panel showing BPM, meter, and downbeat" src="docs/14-saved-grid.png" width="100%" />
      <br /><sub><strong>Saved musical grid.</strong> Edit BPM, meter, and first downbeat to regenerate MIDI without reloading a model.</sub>
    </td>
  </tr>
</table>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/demo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/demo-light.svg" />
    <img alt="earforge terminal replay" src=".github/assets/demo-light.svg" width="100%" />
  </picture>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset=".github/assets/divider-light.svg" />
  <img alt="" src=".github/assets/divider-light.svg" width="100%" />
</picture>

## Quick Start

Python 3.10 to 3.12:

```bash
pip install earforge
earforge
```

`earforge` starts a local server on `127.0.0.1:8417` and opens your browser. Drop a file in, optionally tick the instruments you expect (masking a rock track down to guitars, bass and drums kills phantom harps), and watch the lanes fill in.

For optional pre-separation (sequential BS-RoFormer / Band-Split RoFormer and `htdemucs_ft` cascade), install the extra:

```bash
pip install 'earforge[separate]'
```

### System programs

Three system programs are optional (except `ffmpeg`), and each unlocks a feature. earforge tells you in the UI which are missing:

| Program | Needed for | Notes |
| --- | --- | --- |
| [ffmpeg](https://ffmpeg.org/download.html) | decoding audio (required) | must be on PATH |
| [fluidsynth](https://github.com/FluidSynth/fluidsynth/releases) | synthesized instrument stems | without it the roll still plays against the original audio |
| [MuseScore 4+](https://musescore.org/en/download) | the sheets export | the button is disabled with an install hint without it |

### One-time model setup (free)

The MuScriptor weights are gated behind their CC BY-NC 4.0 license. Access is free and granted automatically:

1. Accept the license on the model page, e.g. [muscriptor-medium](https://huggingface.co/MuScriptor/muscriptor-medium).
2. Create a read token at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) and set it:

```bash
setx HF_TOKEN hf_...        # Windows (then reopen the terminal)
export HF_TOKEN=hf_...      # macOS / Linux
```

Weights download on first transcription (medium is about 1.2 GB) and are cached. The soundfont (~215 MB, MIT licensed) also downloads once. After that, unplug the network and everything still works.

<details>
<summary><strong>GPU setup on Windows, Linux, and Apple Silicon</strong></summary>

PyPI's torch wheels for Windows are CPU-only. For CUDA (substantially faster than CPU for the medium and large models), install the CUDA build after earforge:

```bash
pip install earforge
pip install torch --force-reinstall --index-url https://download.pytorch.org/whl/cu128
```

On Linux the default torch wheel already includes CUDA; on Apple Silicon the model uses MPS automatically.

</details>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset=".github/assets/divider-light.svg" />
  <img alt="" src=".github/assets/divider-light.svg" width="100%" />
</picture>

## Pipeline

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/pipeline-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/pipeline-light.svg" />
    <img alt="earforge architecture pipeline" src=".github/assets/pipeline-light.svg" width="100%" />
  </picture>
</p>

- **Decode:** Drag in any audio file ffmpeg can read (mp3, wav, flac, ogg, m4a, ...). It is converted to 32 kHz mono WAV before the model ever sees it, so container and codec problems cannot reach the model.
- **Pre-Separate (optional in 0.3.0, UI toggle in 0.4.0):** Tick **Pre-separate stems (BS-RoFormer + Demucs)** in the upload view (disabled with an install hint when `earforge[separate]` is absent) or pass `pre_separate=True` on `POST /api/jobs` to run sequential BS-RoFormer (`model_bs_roformer_ep_317_sdr_12.9755.ckpt`) and `htdemucs_ft` separation with exact 32-bit float vocal subtraction and residual recovery into `other`. Separation settings and summary metrics (`stages_run`, `bleed_metric_db`, `residual_energy_db`) persist in SQLite and appear in a workspace badge when used; beat-grid detection stays anchored on the original mix and missing optional packages fall back cleanly with a `separation_fallback` banner.
- **Transcribe:** Notes stream out of `model.transcribe` over SSE into a canvas piano roll live, one colored lane per instrument, with bar lines when a tempo is detected. "Expected instruments" chips mask the model's vocabulary, so phantom instruments cannot be decoded at all.
- **Velocity & Grid (0.2.0 to 0.4.0):** Pure-NumPy attack-RMS MIDI velocity recovery (`recover_note_velocities`) runs using isolated stems when available or source audio fallback, emitting a `velocities` SSE event before `job_complete`. The piano roll shades note opacity from recovered velocity (0.30 to 0.98; legacy notes stay at 0.66) live and on library reopen, and `midibridge` assigns MIDI velocities using Track 0's full tempo map so non-120-BPM and wandering-tempo exports stay aligned. Saved BPM, meter, and first-downbeat edits regenerate MIDI from stored notes without loading a model.
- **Practice & Exports:** Playback mixes the original audio with per-instrument stems synthesized through fluidsynth (MuseScore_General soundfont). Exports include performance MIDI, raw JSONL event stream, one MIDI per instrument, and the engraved sheets tree (`score.mid`, `score.musicxml`, `full_score.pdf`, per-instrument PDFs, tab PDFs for fretted instruments) as a zip. Every transcription is kept in a local SQLite library with one-click reopen.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset=".github/assets/divider-light.svg" />
  <img alt="" src=".github/assets/divider-light.svg" width="100%" />
</picture>

## Controls

Practice shortcuts active inside the workspace view (ignored while typing in inputs):

| Action | Input |
| --- | --- |
| Play / pause | <kbd>Space</kbd> |
| Seek back / forward (2 s) | <kbd>&larr;</kbd> / <kbd>&rarr;</kbd> |
| Seek back / forward (10 s) | <kbd>Shift</kbd> + <kbd>&larr;</kbd> / <kbd>&rarr;</kbd> |
| Set A/B loop region | Drag on the timeline ruler |
| Jump to timestamp | Click anywhere on the piano roll |
| Solo / mute instrument | Click **S** / **M** on any mixer row |
| Speed (50% to 100%, pitch kept) | Drag the speed slider (`atempo` + re-rendered stems) |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset=".github/assets/divider-light.svg" />
  <img alt="" src=".github/assets/divider-light.svg" width="100%" />
</picture>

## Telemetry

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/metrics-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/metrics-light.svg" />
    <img alt="earforge measured telemetry on RTX 4090" src=".github/assets/metrics-light.svg" width="100%" />
  </picture>
</p>

Historical real-browser run on Windows 11 + RTX 4090 (default medium model): a 24 s 320 kbps MP3 of a multi-instrument demo track transcribed in about 11 s (~2x realtime, 161 notes, 100.04 BPM on a 100 BPM score), and a 3:20 320 kbps MP3 (199 s) transcribed in **65 s wall time** (3x realtime, 1,573 notes, 100 BPM detected).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset=".github/assets/divider-light.svg" />
  <img alt="" src=".github/assets/divider-light.svg" width="100%" />
</picture>

## Reference

<details>
<summary><strong>CLI flags &amp; commands</strong></summary>

```bash
earforge                      # start server on 127.0.0.1:8417 and open browser
earforge --model large        # most accurate, wants a GPU (-m small|medium|large)
earforge --model small        # CPU-friendly
earforge --host 127.0.0.1 --port 8417 --no-browser
earforge --version            # print version and exit
earforge library              # list past transcriptions in the terminal
```

</details>

<details>
<summary><strong>Correct a saved musical grid (0.2.0)</strong></summary>

Open a completed job from Library. Set **BPM**, **Beats per bar (/4)** and **First downbeat (s)**, then **Save grid**. Blank fields keep detection; **Auto** clears the fields for the next save. **Reload saved** discards unsaved fields and fetches the latest saved grid, including after a two-tab conflict, without restarting playback. **Reset to detected** immediately restores the original detection. A typed BPM always selects constant tempo; Auto follows tracked beats when the detected tempo wanders. Unknown meter shows beat lines without invented bar numbers or a MIDI time signature.

For 120 BPM, 4 beats per bar and first downbeat 2.0 s, bar lines are at 2.0, 4.0, 6.0 s; beats are at 2.0, 2.5, 3.0, 3.5 s. With zero onset delay, a note at 3.25 s still auditions at 3.25 s. MIDI timing is separate: MuScriptor subtracts the measured onset delay and may add whole-bar pickup headroom, recorded in `muscriptor:bar_offset=`. Grid edits never move audio, practice notes or loops.

Corrections persist across reopen and restart. MIDI and per-instrument downloads use the saved grid; sheets must be engraved again for each revision. Two tabs cannot silently overwrite one another: a stale save returns 409 and asks you to reopen the job. A failed regeneration preserves the last successful exports. Only completed jobs can be corrected. Old 0.1.0 libraries migrate additively; their summary/downbeat is retained, but missing tracked beat maps cannot be reconstructed without running detection again. Reset on such jobs restores that legacy summary, not an invented map.

API: `PUT /api/jobs/{id}/grid` accepts `expected_revision` plus nullable `bpm` (20-400), `beats_per_bar` (integer 1-32), and `first_downbeat` (0 to recording duration, at most 86400 seconds). `POST /api/jobs/{id}/grid/reset` accepts only `expected_revision`. Unknown fields, non-finite values and invalid types return 422. Read the current revision and resolved/detected grids from `GET /api/jobs/{id}`.

</details>

<details>
<summary><strong>Historical transcription example, API endpoints, sheets tree &amp; auth output (0.1.0)</strong></summary>

A real run, driven in a real browser on Windows 11 + RTX 4090 (default medium model, 24 s 320 kbps MP3 of a multi-instrument demo track):

```text
transcribing: chunk 2/5 · eta 6s          <- notes stream in as they decode
REAL TRANSCRIPTION: {"lanes":["electric_bass","drums","acoustic_guitar"],
                     "notes":161, "bpm":100.04}
```

Soloing `electric_bass` plays only the synthesized bass in sync, playback starts while stems are still rendering (the original joins instantly, instruments drop in as they finish), and every export answers:

```text
GET /api/jobs/<id>/export/midi                 -> 200 (MThd)
GET /api/jobs/<id>/export/jsonl                -> 200
GET /api/jobs/<id>/export/stem/electric_bass.mid -> 200
GET /api/jobs/<id>/audio?rate=0.75             -> 200 (atempo, pitch kept)
```

Screenshots in `docs/`: `docs/10-real-transcription.png` (the workspace as the lanes settled), `docs/11-real-solo.png` (bass soloed), `docs/12-real-3min.png` (the 3:20 job mid-playback), `docs/13-real-rubato.png` (a rubato take with the fallback banner up). On input with no steady tempo the transcription still completes and a banner says so.

Without `HF_TOKEN` the first transcription stops at the model download with the exact setup steps instead of a stack trace:

```text
cannot download 'MuScriptor/muscriptor-medium' from HuggingFace: the MuScriptor model
weights are gated and require a (free) HuggingFace account.

  1. Accept the model license at https://huggingface.co/MuScriptor/muscriptor-medium
     (access is granted automatically).
  2. Authenticate on this machine, either:
       - run: uvx hf auth login
       - or set the HF_TOKEN environment variable to a read token
```

With MuseScore 4 installed, the sheets export produces the full upstream tree as a zip:

```text
sheets.zip
├── score.mid
├── score.musicxml
├── full_score.pdf
├── 01_electric_guitar.pdf
├── 01_electric_guitar_tab.pdf      tablature for fretted instruments
├── 02_electric_bass.pdf
├── 02_electric_bass_tab.pdf
└── 03_drum_kit.pdf
```

Without MuseScore the button is disabled with an install hint, and the server refuses the export with 503 and the same hint.

</details>

<details>
<summary><strong>How it works &amp; configuration</strong></summary>

- Events stream out of `model.transcribe` as decoded. Initial and corrected MIDI share a model-free adapter to MuScriptor 0.4.0 `ExportOptions` and `notes_to_midi`, with GM programs from the existing synth mapping and drum sentinel 128.
- Stems are rendered per instrument by fluidsynth from a small per-instrument MIDI file, and each mixer row has a `.mid` button to download that instrument's notes on their own.
- Speed changes re-render every playback source at the chosen tempo: stems from scaled note times, the original recording through ffmpeg's `atempo` filter. Nothing is pitch-shifted, and all sources stay sample-aligned because they share the stretched timeline. Re-rendered audio is cached per speed, so scrubbing the slider back and forth is instant after the first pass.
- Detection failure shows a banner and transcription still completes. Without detected or manual tempo, MIDI uses the upstream placeholder 120 BPM with no time signature, not a claimed detection. Detected wandering tempo is retained as a tempo map.
- The library is SQLite plus artifacts under `%LOCALAPPDATA%\earforge` (`~/.local/state/earforge` on Linux): one directory per job holding the converted WAV, the event log, both MIDI files, rendered stems, and engraved sheets.
- The original measured BeatGrid is stored separately from nullable manual options. Each successful save selects a complete immutable `exports/r<revision>-<key>/` bundle in a single SQLite compare-and-swap update. Prior bundles remain available to in-flight readers; audio and stem caches are independent.

**Configuration:** Everything lives under `%LOCALAPPDATA%\earforge` (override with `EARFORGE_HOME`). Model default is `medium`; the header dropdown switches it for the next job (the first job with a new size pays a load). `MUSCRIPTOR_MUSESCORE` points at a MuseScore binary in an unusual location.

</details>

<details>
<summary><strong>Limitations &amp; examples</strong></summary>

**Limitations**

- Transcription quality tracks MuScriptor itself: occasional wrong instruments on dense mixes (use the chips), and notably worse results on rubato playing. Velocity recovery is computed via attack-RMS (`earforge.transcribe`, 0.3.0) rather than directly by the MuScriptor model.
- Slowdown uses ffmpeg's `atempo` for the original recording: a high-quality time-stretch, but still a DSP re-render, so a purist A/B at 50% may hear a difference against the untouched file.
- One GPU transcription at a time; a second upload queues behind the first.
- Only what ffmpeg reads; DRM-protected files are not supported.
- The MuScriptor weights are CC BY-NC 4.0: this tool is for personal, non-commercial use, and you need the rights to the music you transcribe. earforge's own code is MIT.

**Examples**

Two small scripts under `examples/` (labelled example data, not part of the package) exist so you can try the workspace before the weight download finishes:

- `python examples/make_demo_audio.py demo.mp3` renders a 24 s four-instrument demo track (synthesized with numpy) you can drop into earforge.
- `python examples/seed_demo_job.py` seeds the library with a finished "[example]" job (the same score, as events plus audio), which reopens from the Library tab like any real transcription. Delete it from the Library tab when done.

</details>

<details>
<summary><strong>Development &amp; testing</strong></summary>

```bash
git clone https://github.com/Booyaka101/earforge
cd earforge
pip install -e . pytest httpx soundfile
pytest -q                    # unit + server integration (skips what is missing)
pytest -m gpu                # real model, needs CUDA + HF_TOKEN + EARFORGE_GPU=1
```

The gpu test generates a 10 s click-and-scale WAV with numpy, transcribes it with the real model, and asserts at least one instrument, monotonic note times, and a valid MIDI header. Bundling ffmpeg/fluidsynth binaries under `tools/` (gitignored) puts them on PATH for the tests; the fluidsynth test also downloads the real `MuseScore_General.sf2` (about 215 MB, once).

Earforge 0.2.0+ pins the verified published `muscriptor==0.4.0`, corresponding to upstream commit `8a1ef88672cc23c26619adaff37ec48d82c0b906`. The 0.3 compatibility probe, event-time quantizer and vendored sheets implementation have been removed. Saving corrections requires no model weights, authentication or network access. The JS regression suites run through pytest using Node 22; GPU tests are opt-in.

</details>

<details>
<summary><strong>License &amp; distribution notes</strong></summary>

MIT for earforge's code. It depends on muscriptor (MIT code) and downloads the MuScriptor model weights (CC BY-NC 4.0, gated, free) and the MuseScore General soundfont (MIT). Respect the weights' license and the music you transcribe.

**First distribution step:** Post earforge to r/musicproduction or r/WeAreTheMusicMakers as a "learn parts by ear without a subscription" tool with a short screen recording of the solo-and-slowdown loop. That community is exactly the target user, and the incumbent (Mirelo's hosted transcription) bills per second of audio, which is the pain this answers.

</details>
