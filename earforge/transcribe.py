"""ffmpeg conversion and the per-job transcription pipeline.

The worker mirrors muscriptor's own server: stream NoteStart/NoteEnd/Progress
events out of ``model.transcribe`` while collecting them, then build the MIDI
with MuScriptor's model-free notes writer, also used by saved-grid corrections.
"""

import math
import os
import shutil
import subprocess
import tempfile
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np
from muscriptor.events import NoteEndEvent, NoteStartEvent, ProgressEvent
from muscriptor.tokenizer.mt3 import MT3_FULL_PLUS_GROUP_NAMES
from muscriptor.utils.beats import BeatDetectionError

from earforge import midibridge, separate
from earforge.separate import (
    AudioSeparatorStage,
    DemucsStage,
    SEPARATION_SAMPLE_RATE,
    STEMS,
    SeparationResult,
    SeparationStage,
    SeparationUnavailable,
    SequentialPreSeparator,
    recover_residual_float32,
    separate_for_transcription,
)
from earforge.synth import DEFAULT_VELOCITY, clamp_velocity

__all__ = [
    "AudioSeparatorStage",
    "DemucsStage",
    "SAMPLE_RATE",
    "SEPARATION_SAMPLE_RATE",
    "STEMS",
    "SeparationResult",
    "SeparationStage",
    "SeparationUnavailable",
    "SequentialPreSeparator",
    "TranscriptionError",
    "atomic_render",
    "convert_audio",
    "event_to_dict",
    "ffmpeg_path",
    "instruments_in",
    "pair_events",
    "recover_note_velocities",
    "recover_residual_float32",
    "render_audio_at_rate",
    "run_transcription",
    "separate_for_transcription",
]

SAMPLE_RATE = 32000

# subprocess.CREATE_NO_WINDOW, spelled for non-Windows too
_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


class TranscriptionError(RuntimeError):
    """A job failed for a reason the user can act on; message is UI-ready."""


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def convert_audio(src: Path, dst: Path) -> float:
    """Convert any audio file to 32 kHz mono 16-bit WAV, return its duration.

    The conversion exists so the model never sees a container it cannot parse
    (the failure mode behind muscriptor issues #109/#110): ffmpeg handles every
    input format and hands the model a plain PCM wav.
    """
    ffmpeg = ffmpeg_path()
    if ffmpeg is None:
        raise TranscriptionError(
            "ffmpeg was not found on PATH. earforge uses it to decode audio."
            " Install it from https://ffmpeg.org/download.html and reopen earforge."
        )
    if not Path(src).exists():
        raise TranscriptionError(f"uploaded file not found: {src}")
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(src),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(SAMPLE_RATE),
                "-c:a",
                "pcm_s16le",
                str(dst),
            ],
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=_NO_WINDOW,
            timeout=300,
        )
    except subprocess.TimeoutExpired as e:
        raise TranscriptionError(
            f"ffmpeg timed out converting '{Path(src).name}'"
        ) from e
    if proc.returncode != 0 or not dst.exists():
        detail = (proc.stderr or "").strip().splitlines()
        hint = detail[-1] if detail else "no ffmpeg diagnostic output"
        raise TranscriptionError(
            f"ffmpeg could not decode '{Path(src).name}': {hint}"
        )
    with wave.open(str(dst), "rb") as w:
        return w.getnframes() / w.getframerate()


def render_audio_at_rate(src: Path, rate: float, dst: Path) -> Path:
    """Time-stretch a wav to 1/rate speed with pitch preserved (ffmpeg atempo).

    This is what lets the original recording slow down with the synth stems
    without dropping in pitch: every playback source is pre-rendered on the
    stretched timeline. atempo's single-filter range covers our 0.5-1.0.
    """
    ffmpeg = ffmpeg_path()
    if ffmpeg is None:
        raise TranscriptionError(
            "ffmpeg was not found on PATH, so speed control on the original"
            " audio is unavailable. Install it from https://ffmpeg.org/download.html"
        )
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(src),
                "-filter:a",
                f"atempo={rate:.6f}",
                "-ac",
                "1",
                "-ar",
                str(SAMPLE_RATE),
                "-c:a",
                "pcm_s16le",
                str(dst),
            ],
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=_NO_WINDOW,
            timeout=300,
        )
    except subprocess.TimeoutExpired as e:
        raise TranscriptionError(
            f"ffmpeg timed out stretching '{Path(src).name}' to {rate:.0%}"
        ) from e
    if proc.returncode != 0 or not dst.exists():
        detail = (proc.stderr or "").strip().splitlines()
        hint = detail[-1] if detail else "no ffmpeg diagnostic output"
        raise TranscriptionError(
            f"ffmpeg could not slow '{Path(src).name}' to {rate:.0%}: {hint}"
        )
    return dst


def atomic_render(render: Callable[[Path], None], dst: Path) -> Path:
    """Run a blocking render into `dst` so concurrent requests can't corrupt it.

    Two tabs asking for the same stem (or the same slowed original) would
    otherwise run two synth processes writing one file. Rendering into a
    per-process temp name and renaming is atomic on the same volume, so a
    loser's output is simply replaced by a winner's.
    """
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return dst
    fd, tmp_name = tempfile.mkstemp(
        dir=str(dst.parent), prefix=dst.stem + "-", suffix=dst.suffix
    )
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        render(tmp)
        if not tmp.exists() or tmp.stat().st_size == 0:
            raise TranscriptionError(f"render produced no audio for '{dst.name}'")
        try:
            os.replace(tmp, dst)
        except PermissionError:
            # Windows: a concurrent request is streaming the destination we
            # are replacing. If their file is installed, ours is redundant;
            # only a missing destination is a real failure.
            if not dst.exists():
                raise
    finally:
        tmp.unlink(missing_ok=True)
    return dst


def event_to_dict(ev: NoteStartEvent | NoteEndEvent | ProgressEvent) -> dict:
    """The SSE/JSONL wire shape, matching muscriptor's own server."""
    if isinstance(ev, ProgressEvent):
        return {"type": "progress", "completed": ev.completed, "total": ev.total}
    if isinstance(ev, NoteStartEvent):
        return {
            "type": "start",
            "pitch": ev.pitch,
            "start_time": ev.start_time,
            "index": ev.index,
            "instrument": ev.instrument,
        }
    return {
        "type": "end",
        "end_time": ev.end_time,
        "start_event_index": ev.start_event_index,
    }


def pair_events(event_dicts: list[dict]) -> list[dict]:
    """Fold a start/end event stream into complete notes.

    Tolerates a stream that was cut off (cancel, crash): a start that never
    got its end is closed 0.1 s later, matching how a truncated take is more
    useful than a dropped one. Notes are returned sorted by start time.
    """
    notes: dict[int, dict] = {}
    order: list[int] = []
    velocities: dict[int, int] = {}
    for ev in event_dicts:
        kind = ev.get("type")
        if kind == "start":
            index = ev["index"]
            if index not in notes:
                order.append(index)
            note = {**ev, "end_time": ev["start_time"] + 0.1}
            if ev.get("velocity") is not None:
                note["velocity"] = clamp_velocity(ev["velocity"])
            notes[index] = note
        elif kind == "end":
            note = notes.get(ev["start_event_index"])
            if note is not None:
                note["end_time"] = ev["end_time"]
        elif kind == "velocities":
            values = ev.get("values")
            if isinstance(values, dict):
                for raw_idx, raw_vel in values.items():
                    try:
                        idx = int(raw_idx)
                    except (TypeError, ValueError):
                        continue
                    if raw_vel is not None:
                        velocities[idx] = clamp_velocity(raw_vel)
    for idx, vel in velocities.items():
        note = notes.get(idx)
        if note is not None:
            note["velocity"] = vel
    return sorted((notes[i] for i in order), key=lambda n: n["start_time"])


def _load_velocity_audio(
    audio_or_path: Path | str | np.ndarray | None,
    sample_rate: int | None,
) -> tuple[np.ndarray | None, int | None]:
    if audio_or_path is None:
        return None, int(sample_rate) if sample_rate is not None else None
    if isinstance(audio_or_path, (Path, str)):
        try:
            arr, sr = separate.read_audio_float32(audio_or_path)
            return arr, sr
        except (OSError, ValueError):
            return None, int(sample_rate) if sample_rate is not None else None
    if sample_rate is None:
        raise ValueError("sample_rate is required when passing an audio array")
    return separate.as_float32_2d(audio_or_path), int(sample_rate)


def recover_note_velocities(
    notes: list[dict],
    audio_or_path: Path | str | np.ndarray | None,
    sample_rate: int | None = None,
    *,
    stem_audio: dict[str, np.ndarray] | None = None,
    stem_sample_rate: int | None = None,
    attack_ms: float = 40.0,
    min_velocity: int = 20,
    max_velocity: int = 127,
    default_velocity: int = DEFAULT_VELOCITY,
    dynamic_range_db: float = 45.0,
) -> list[dict]:
    """Estimate expressive MIDI velocities from per-note attack-window RMS.

    Uses isolated ``stem_audio`` when available for a note's instrument or stem,
    falling back to ``audio_or_path``. Silent or missing audio falls back to
    ``default_velocity`` (100). Returns new note dicts with ``"velocity"`` set.
    """
    if not notes:
        return []

    min_v = clamp_velocity(min_velocity, default=20)
    max_v = max(min_v, clamp_velocity(max_velocity, default=127))
    default_v = clamp_velocity(default_velocity, default=DEFAULT_VELOCITY)

    base_audio, base_sr = _load_velocity_audio(audio_or_path, sample_rate)
    stems_2d = (
        {k: separate.as_float32_2d(v) for k, v in stem_audio.items()}
        if stem_audio
        else {}
    )
    eff_stem_sr = (
        int(stem_sample_rate)
        if stem_sample_rate is not None
        else (int(sample_rate) if sample_rate is not None else base_sr)
    )

    measurements: list[float | None] = []
    for note in notes:
        wav, sr = base_audio, base_sr
        if stems_2d and eff_stem_sr:
            inst = str(note.get("instrument", ""))
            if inst in stems_2d:
                wav, sr = stems_2d[inst], eff_stem_sr
            else:
                stem_key = separate.stem_for_instrument(inst)
                if stem_key in stems_2d:
                    wav, sr = stems_2d[stem_key], eff_stem_sr

        if wav is None or not sr or wav.shape[0] == 0:
            measurements.append(None)
            continue

        start = max(0.0, float(note["start_time"]))
        end = max(start, float(note.get("end_time", start + 0.1)))
        i0 = int(round(start * sr))
        if i0 >= wav.shape[0]:
            measurements.append(None)
            continue
        win_s = max(0.005, min(attack_ms / 1000.0, max(end - start, 0.015)))
        i1 = min(wav.shape[0], max(i0 + 1, int(round((start + win_s) * sr))))
        measurements.append(separate.rms_energy(wav[i0:i1]))

    audible_dbs = [
        20.0 * math.log10(r) for r in measurements if r is not None and r > 1e-6
    ]
    if not audible_dbs:
        return [{**note, "velocity": default_v} for note in notes]

    ref_db = max(max(audible_dbs), -12.0)
    span_db = max(6.0, float(dynamic_range_db))
    floor_db = ref_db - span_db

    recovered: list[dict] = []
    for note, rms in zip(notes, measurements):
        if rms is None:
            vel = default_v
        elif rms <= 1e-6:
            vel = min_v
        else:
            db = 20.0 * math.log10(rms)
            norm = max(0.0, min(1.0, (db - floor_db) / span_db))
            vel = max(min_v, min(max_v, int(round(min_v + norm * (max_v - min_v)))))
        recovered.append({**note, "velocity": vel})
    return recovered


def instruments_in(notes_or_events) -> list[str]:
    """Instrument names in first-seen order (used for lane ordering).

    Accepts event objects or wire dicts, whichever the caller happens to hold.
    """
    seen: dict[str, None] = {}
    for ev in notes_or_events:
        name = getattr(ev, "instrument", None)
        if name is None and isinstance(ev, dict):
            name = ev.get("instrument")
        if name:
            seen.setdefault(name, None)
    return list(seen)


def _transcribe_stream(
    model,
    wav_path: Path,
    instruments: list[str] | None,
    emit,
    cancel,
    *,
    remap: bool = False,
    next_index: int = 0,
    progress_mapper: Callable[[ProgressEvent], ProgressEvent] | None = None,
) -> tuple[list[NoteStartEvent | NoteEndEvent], int, bool]:
    """Consume ``model.transcribe`` for one audio file, optionally remapping indices."""
    events: list[NoteStartEvent | NoteEndEvent] = []
    local_starts: dict[int, NoteStartEvent] = {}
    for ev in model.transcribe(
        wav_path,
        instruments=instruments,
        batch_size=1,
        no_eos_is_ok=True,
    ):
        if cancel is not None and cancel.is_set():
            return [], next_index, True
        if isinstance(ev, ProgressEvent):
            mapped = progress_mapper(ev) if progress_mapper is not None else ev
            emit(event_to_dict(mapped))
            continue
        if remap:
            if isinstance(ev, NoteStartEvent):
                remapped = NoteStartEvent(
                    pitch=ev.pitch,
                    start_time=ev.start_time,
                    index=next_index,
                    instrument=ev.instrument,
                )
                local_starts[ev.index] = remapped
                next_index += 1
                ev = remapped
            elif isinstance(ev, NoteEndEvent):
                start_ev = local_starts.get(ev.start_event_index)
                if start_ev is None:
                    continue
                ev = NoteEndEvent(end_time=ev.end_time, start_event=start_ev)
        events.append(ev)
        emit(event_to_dict(ev))
    return events, next_index, False


def _run_pre_separated(
    model,
    sep_result: SeparationResult,
    instruments: list[str] | None,
    emit,
    cancel,
) -> tuple[list[NoteStartEvent | NoteEndEvent], bool]:
    routed = separate.route_instruments_to_stems(
        instruments, list(MT3_FULL_PLUS_GROUP_NAMES.keys())
    )
    active_stems: list[tuple[str, list[str]]] = [
        (stem_name, routed[stem_name])
        for stem_name in STEMS
        if routed[stem_name]
        and stem_name in sep_result.stems
        and not separate.is_stem_silent(sep_result.stems[stem_name])
    ]
    if not active_stems:
        return [], False

    all_events: list[NoteStartEvent | NoteEndEvent] = []
    next_index = 0
    total_stems = len(active_stems)

    with tempfile.TemporaryDirectory(prefix="earforge-stems-") as tmp:
        tmp_dir = Path(tmp)
        for stem_idx, (stem_name, stem_insts) in enumerate(active_stems):
            if cancel is not None and cancel.is_set():
                return [], True
            stem_wav = separate.write_audio_wav(
                tmp_dir / f"{stem_name}.wav",
                sep_result.stems[stem_name],
                sep_result.sample_rate,
            )

            def map_progress(ev: ProgressEvent, idx: int = stem_idx) -> ProgressEvent:
                frac = (ev.completed / ev.total) if ev.total > 0 else 1.0
                completed = idx * 100 + int(round(frac * 100))
                return ProgressEvent(completed=completed, total=total_stems * 100)

            stem_events, next_index, cancelled = _transcribe_stream(
                model,
                stem_wav,
                stem_insts,
                emit,
                cancel,
                remap=True,
                next_index=next_index,
                progress_mapper=map_progress,
            )
            if cancelled:
                return [], True
            all_events.extend(stem_events)
    return all_events, False


def separation_fallback_banner(error: Exception) -> dict:
    """Wire dict for graceful fallback when optional separation deps are missing."""
    return {
        "type": "banner",
        "kind": "separation_fallback",
        "message": (
            f"Pre-separation is unavailable ({error}); transcription "
            "continued on the full mix."
        ),
    }


def run_transcription(
    model,
    wav_path: Path,
    emit,
    cancel,
    instruments: list[str] | None = None,
    *,
    pre_separator=None,
    pre_separate: bool = False,
    recover_velocity: bool = True,
    strict_separation: bool = False,
) -> dict:
    """Run the model over a converted wav, emitting events via ``emit``.

    ``emit`` is called with each wire dict (progress/start/end plus earforge's
    own banner/velocities/job_* events). Returns the final job meta. Raises
    TranscriptionError on failures that should end the job.
    """
    sep_result: SeparationResult | None = None
    if pre_separator is not None or pre_separate:
        if cancel is not None and cancel.is_set():
            return {"cancelled": True}
        try:
            sep_result = separate_for_transcription(
                wav_path, pre_separator=pre_separator
            )
        except SeparationUnavailable as e:
            if strict_separation:
                raise
            emit(separation_fallback_banner(e))

    if sep_result is not None:
        events, cancelled = _run_pre_separated(
            model, sep_result, instruments, emit, cancel
        )
    else:
        events, _, cancelled = _transcribe_stream(
            model, wav_path, instruments, emit, cancel
        )
    if cancelled:
        return {"cancelled": True}

    # Tempo detection with a visible fallback: muscriptor's "best-effort" mode
    # swallows the failure into a stderr warning, but the point of a practice
    # tool is that you are told when the grid could not be found.
    # Always anchor the beat grid on the original full-mix wav_path.
    grid = None
    try:
        grid = model.detect_beat_grid_for(wav_path, True)
    except BeatDetectionError as e:
        emit(
            {
                "type": "banner",
                "kind": "tempo_fallback",
                "message": (
                    f"No steady tempo detected ({e}); transcription continued"
                    " without a detected beat grid. MIDI uses placeholder"
                    " 120 BPM with no time signature until you set a grid."
                    " Rubato recordings transcribe notably worse."
                ),
            }
        )

    starts = [ev.start_time for ev in events if isinstance(ev, NoteStartEvent)]
    grid, _ = midibridge.measure_grid(grid, starts)

    notes = pair_events([event_to_dict(ev) for ev in events])
    if recover_velocity and notes:
        notes = recover_note_velocities(
            notes,
            wav_path,
            stem_audio=sep_result.stems if sep_result is not None else None,
            stem_sample_rate=sep_result.sample_rate if sep_result is not None else None,
        )
        vel_map = {
            str(n["index"]): int(n["velocity"])
            for n in notes
            if "index" in n and "velocity" in n
        }
        if vel_map:
            emit({"type": "velocities", "values": vel_map})

    midi_bytes_ = midibridge.midi_bytes(notes, grid)
    quantized = midibridge.midi_bytes(notes, grid, quantize=True)

    found = instruments_in(
        [ev for ev in events if isinstance(ev, NoteStartEvent)]
    )

    return {
        "cancelled": False,
        "events": events,
        "notes": notes,
        "separation": sep_result,
        "midi_bytes": midi_bytes_,
        "quantized_midi_bytes": quantized,
        "instruments": found,
        "bpm": grid.bpm if grid else None,
        "beats_per_bar": grid.beats_per_bar if grid else None,
        "first_downbeat": grid.first_downbeat if grid else None,
        "onset_delay": grid.onset_delay if grid else None,
        "note_count": len(starts),
        "detected_grid": midibridge.grid_dict(grid),
        **midibridge.metadata(grid, {}, notes),
    }
