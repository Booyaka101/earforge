"""Model-free MuScriptor 0.4 MIDI exports from original recording-time notes."""

import dataclasses
import io

import mido
import numpy as np
from muscriptor.tokenizer.notes import DRUM_PROGRAM, Note
from muscriptor.utils.beats import BeatGrid, read_bar_offset
from muscriptor.utils.midi import ExportOptions, notes_to_midi, resolve_grid

from earforge.synth import DEFAULT_VELOCITY, clamp_velocity, program_for


def grid_dict(grid: BeatGrid | None) -> dict | None:
    if grid is None:
        return None
    result = dataclasses.asdict(grid)
    result["beats"] = grid.beats.tolist() if grid.beats is not None else None
    return result


def grid_from_dict(value: dict | None) -> BeatGrid | None:
    if value is None:
        return None
    fields = dict(value)
    if fields.get("beats") is not None:
        fields["beats"] = np.asarray(fields["beats"], dtype=float)
    return BeatGrid(**fields)


def export_options(manual: dict | None = None, *, quantize=False) -> ExportOptions:
    return ExportOptions(**(manual or {}), quantize=quantize)


def measure_grid(grid, onsets):
    measured = grid.with_onset_delay(onsets) if grid is not None else None
    return measured, measured.beat_subdivision if measured else None


def to_notes(notes: list[dict]) -> tuple[list[Note], dict[int, str]]:
    converted, names = [], {}
    for note in notes:
        program, drums = program_for(note["instrument"])
        program = DRUM_PROGRAM if drums else program
        names.setdefault(program, note["instrument"])
        converted.append(Note(
            is_drum=drums, program=program, pitch=note["pitch"],
            onset=note["start_time"], offset=note["end_time"],
        ))
    return converted, names


def _track_program_key(track) -> int | None:
    for msg in track:
        if msg.type == "program_change":
            return DRUM_PROGRAM if msg.channel == 9 else msg.program
    for msg in track:
        if msg.type == "note_on":
            return DRUM_PROGRAM if msg.channel == 9 else 0
    return None


def _apply_note_velocities(midi: mido.MidiFile, notes: list[dict]) -> None:
    """Apply per-note velocities from ``notes`` onto ``midi`` note-on messages.

    Legacy note lists that carry no ``velocity`` field are left untouched at
    MuScriptor's default velocity (100).
    """
    if not any(n.get("velocity") is not None for n in notes):
        return

    buckets: dict[tuple[int, int], list[tuple[float, int]]] = {}
    for note in notes:
        program, drums = program_for(note["instrument"])
        key = DRUM_PROGRAM if drums else program
        vel = clamp_velocity(note.get("velocity"), default=DEFAULT_VELOCITY)
        buckets.setdefault((key, int(note["pitch"]) & 0x7F), []).append(
            (float(note["start_time"]), vel)
        )
    for entries in buckets.values():
        entries.sort(key=lambda item: item[0])

    bar_offset = float(read_bar_offset(midi) or 0.0)
    ticks_per_beat = midi.ticks_per_beat or 480

    for track in midi.tracks[1:]:
        program_key = _track_program_key(track)
        if program_key is None:
            continue
        tempo = 500000
        elapsed_s = 0.0
        by_pitch: dict[int, list[tuple[float, mido.Message]]] = {}
        for msg in track:
            if msg.time:
                elapsed_s += mido.tick2second(msg.time, ticks_per_beat, tempo)
            if msg.type == "set_tempo":
                tempo = msg.tempo
            elif msg.type == "note_on" and msg.velocity > 0:
                by_pitch.setdefault(msg.note, []).append((elapsed_s - bar_offset, msg))

        for pitch, msg_entries in by_pitch.items():
            bucket = buckets.get((program_key, pitch))
            if not bucket:
                continue
            if len(msg_entries) == len(bucket):
                for (_, msg), (_, vel) in zip(msg_entries, bucket):
                    msg.velocity = vel
            else:
                remaining = list(bucket)
                for msg_time, msg in msg_entries:
                    if not remaining:
                        break
                    best = min(
                        range(len(remaining)),
                        key=lambda i: abs(remaining[i][0] - msg_time),
                    )
                    _, vel = remaining.pop(best)
                    msg.velocity = vel


def midi_bytes(notes: list[dict], detected: BeatGrid | None, manual=None, *, quantize=False) -> bytes:
    converted, names = to_notes(notes)
    # notes_to_midi resolves internally. Never feed it a resolved/smoothed grid.
    midi = notes_to_midi(converted, program_names=names, beat_grid=detected,
                         options=export_options(manual, quantize=quantize))
    _apply_note_velocities(midi, notes)
    buffer = io.BytesIO()
    midi.save(file=buffer)
    return buffer.getvalue()


def metadata(detected: BeatGrid | None, manual: dict, notes: list[dict]) -> dict:
    grid = resolve_grid(detected, export_options(manual), [n["start_time"] for n in notes])
    known = detected is not None or manual.get("bpm") is not None
    resolved = grid_dict(grid) if known else None
    return {
        "resolved_grid": resolved,
        "bpm": grid.bpm if known else None,
        "beats_per_bar": grid.beats_per_bar if known else None,
        "first_downbeat": grid.first_downbeat if known else None,
        "onset_delay": grid.onset_delay if known else None,
    }
