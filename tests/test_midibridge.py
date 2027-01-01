"""Actual published MuScriptor writer, without a model or weights."""

import copy
import io

import mido
import numpy as np
import pytest
from muscriptor.utils.beats import BeatGrid, read_bar_offset

from earforge import midibridge


def note(start=3.25, instrument="electric_bass", pitch=40):
    return dict(start_time=start, end_time=start + 0.25, instrument=instrument, pitch=pitch)


def read(data):
    return mido.MidiFile(file=io.BytesIO(data))


def note_on_seconds(midi):
    time = 0
    result = []
    for msg in midi:
        time += msg.time
        if msg.type == "note_on" and msg.velocity:
            result.append(time)
    return result


def test_roundtrip_all_grid_fields():
    grid = BeatGrid(123, None, 2.0, beats=np.arange(20) * .5,
                    onset_delay=.012, beat_subdivision=2, steady=False)
    restored = midibridge.grid_from_dict(midibridge.grid_dict(grid))
    assert midibridge.grid_dict(restored) == midibridge.grid_dict(grid)
    assert isinstance(restored.beats, np.ndarray)


def test_measure_grid_finds_delay_and_subdivision():
    grid = BeatGrid(120, 4, 0, beats=np.arange(26) * .5)
    measured, subdivision = midibridge.measure_grid(grid, np.arange(48) * .25 + .012)
    assert subdivision is not None and subdivision % 2 == 0
    assert measured.onset_delay == pytest.approx(.012, abs=.005)
    assert grid.onset_delay is None


def test_measure_grid_without_beats_is_zero():
    grid, subdivision = midibridge.measure_grid(BeatGrid(120, 4, 0), [.1, .2])
    assert subdivision is None
    assert grid.onset_delay == 0


def test_worked_example_does_not_retime_raw_notes():
    notes = [note()]
    before = copy.deepcopy(notes)
    detected = BeatGrid(100, 3, .3, onset_delay=0)
    manual = dict(bpm=120, beats_per_bar=4, first_downbeat=2.0)
    metadata = midibridge.metadata(detected, manual, notes)
    midi = read(midibridge.midi_bytes(notes, detected, manual))
    assert metadata["first_downbeat"] == 2
    assert note_on_seconds(midi) == pytest.approx([3.25], abs=.001)
    assert read_bar_offset(midi) == 0
    assert notes == before
    assert detected.first_downbeat == .3


def test_onset_delay_and_pickup_headroom_are_export_only():
    notes = [note(.01), note(3.25)]
    grid = BeatGrid(120, 4, .5, onset_delay=.02)
    midi = read(midibridge.midi_bytes(notes, grid))
    offset = read_bar_offset(midi)
    assert offset == pytest.approx(1.5)
    assert note_on_seconds(midi) == pytest.approx([.01 - .02 + offset, 3.25 - .02 + offset], abs=.001)
    assert min(note_on_seconds(midi)) >= 0
    assert notes[0]["start_time"] == .01


def test_drums_have_own_sentinel_channel_and_named_track():
    notes = [note(1), note(1, "drums", 36)]
    converted, names = midibridge.to_notes(notes)
    assert [n.program for n in converted] == [33, 128]
    assert names == {33: "electric_bass", 128: "drums"}
    midi = read(midibridge.midi_bytes(notes, None))
    drum_track = next(t for t in midi.tracks if t.name == "drums")
    assert {msg.channel for msg in drum_track if msg.type == "note_on"} == {9}
    assert all(msg.channel != 9 for t in midi.tracks if t.name == "electric_bass" for msg in t if msg.type == "note_on")


@pytest.mark.parametrize("beats", [None, np.array([]), np.array([0.0])])
def test_missing_short_beat_maps_are_safe(beats):
    grid = BeatGrid(120, None, 0, beats=beats, onset_delay=0, steady=False)
    midi = read(midibridge.midi_bytes([note()], grid))
    assert note_on_seconds(midi) == pytest.approx([3.25], abs=.001)
    assert not any(m.type == "time_signature" for t in midi.tracks for m in t)


def test_auto_tempo_map_and_explicit_fixed_bpm():
    beats = np.arange(24) * .4 + np.arange(24) ** 2 * .005
    grid = BeatGrid(110, 4, 0, beats=beats, steady=False, onset_delay=0)
    notes = [note(float(t)) for t in beats]
    auto = read(midibridge.midi_bytes(notes, grid))
    fixed = read(midibridge.midi_bytes(notes, grid, {"bpm": 120}))
    assert sum(m.type == "set_tempo" for m in auto.tracks[0]) > 1
    assert sum(m.type == "set_tempo" for m in fixed.tracks[0]) == 1
    assert midibridge.metadata(grid, {}, notes)["resolved_grid"]["steady"] is False
    assert midibridge.metadata(grid, {"bpm": 120}, notes)["resolved_grid"]["steady"] is True
    assert np.array_equal(grid.beats, beats)


def test_quantize_short_note_minimum_and_no_subdivision_noop():
    notes = [dict(note(.24), end_time=.26)]
    grid = BeatGrid(120, 4, 0, onset_delay=0, beat_subdivision=2)
    midi = read(midibridge.midi_bytes(notes, grid, quantize=True))
    assert note_on_seconds(midi) == pytest.approx([.25])
    assert midi.length == pytest.approx(.5)
    grid.beat_subdivision = None
    assert midibridge.midi_bytes(notes, grid, quantize=True) == midibridge.midi_bytes(notes, grid)


def test_no_detection_does_not_claim_placeholder_is_detected():
    assert midibridge.metadata(None, {}, [note()])["resolved_grid"] is None
    midi = read(midibridge.midi_bytes([note()], None))
    assert not any(m.type == "time_signature" for t in midi.tracks for m in t)
    assert midibridge.metadata(None, {"bpm": 120, "beats_per_bar": 4}, [note()])["bpm"] == 120


def _type1_bass_midi(tempo_events, note_ticks, *, bar_offset=None):
    midi = mido.MidiFile(type=1, ticks_per_beat=480)
    conductor = mido.MidiTrack()
    if bar_offset is not None:
        conductor.append(mido.MetaMessage("marker", text=f"muscriptor:bar_offset={bar_offset}", time=0))
    prev = 0
    for tick, tempo in tempo_events:
        conductor.append(mido.MetaMessage("set_tempo", tempo=tempo, time=tick - prev))
        prev = tick
    midi.tracks.append(conductor)

    bass = mido.MidiTrack()
    bass.append(mido.Message("program_change", channel=0, program=33, time=0))
    prev = 0
    for tick in note_ticks:
        bass.append(mido.Message("note_on", channel=0, note=40, velocity=100, time=tick - prev))
        bass.append(mido.Message("note_off", channel=0, note=40, velocity=0, time=10))
        prev = tick + 10
    midi.tracks.append(bass)
    return midi


def _bass_velocities(midi, track_idx=1):
    return [m.velocity for m in midi.tracks[track_idx] if m.type == "note_on" and m.velocity > 0]


def test_velocity_assignment_80bpm_track0_tempo():
    # 80 BPM = 750000 us/beat -> 640 ticks/s at 480 ticks/beat.
    tempo = mido.bpm2tempo(80)
    # Worked example: [1.0s (v=35), 2.0s (v=115), 2.05s (v=60)] quantized to [1.0s, 2.0s].
    midi_worked = _type1_bass_midi([(0, tempo)], [640, 1280])
    notes_worked = [
        dict(note(1.0), velocity=35),
        dict(note(2.0), velocity=115),
        dict(note(2.05), velocity=60),
    ]
    midibridge._apply_note_velocities(midi_worked, notes_worked)
    assert _bass_velocities(midi_worked) == [35, 115]

    # Case that misaligns under hardcoded 120 BPM (tick 1280 would be read as 1.333s -> closer to 1.05s).
    midi_misalign = _type1_bass_midi([(0, tempo)], [640, 1280])
    notes_misalign = [
        dict(note(1.0), velocity=35),
        dict(note(1.05), velocity=60),
        dict(note(2.0), velocity=115),
    ]
    midibridge._apply_note_velocities(midi_misalign, notes_misalign)
    assert _bass_velocities(midi_misalign) == [35, 115]


def test_velocity_assignment_wandering_tempo_map_and_bar_offset():
    # 0..480 ticks at 120 BPM (0.5s), 480..960 ticks at 60 BPM (1.0s -> 1.5s total),
    # 960..1440 ticks at 150 BPM (0.4s -> 1.9s total). With bar_offset=0.5s:
    # tick 480 -> 0.0s, tick 960 -> 1.0s, tick 1440 -> 1.4s.
    tempos = [(0, mido.bpm2tempo(120)), (480, mido.bpm2tempo(60)), (960, mido.bpm2tempo(150))]
    midi = _type1_bass_midi(tempos, [480, 1440], bar_offset=0.5)
    notes = [
        dict(note(0.0), velocity=30),
        dict(note(0.9), velocity=70),
        dict(note(1.4), velocity=122),
    ]
    midibridge._apply_note_velocities(midi, notes)
    assert _bass_velocities(midi) == [30, 122]


def test_velocity_assignment_empty_track0_type0_and_invalid_velocities():
    # Empty Track 0 defaults to 500000 us/beat (120 BPM = 960 ticks/s).
    midi_empty_t0 = _type1_bass_midi([], [960, 1920])
    midibridge._apply_note_velocities(
        midi_empty_t0,
        [dict(note(1.0), velocity=41), dict(note(2.0), velocity=99)],
    )
    assert _bass_velocities(midi_empty_t0) == [41, 99]

    # Type-0 MIDI with inline set_tempo (80 BPM = 640 ticks/s).
    midi_t0 = mido.MidiFile(type=0, ticks_per_beat=480)
    track = mido.MidiTrack()
    track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(80), time=0))
    track.append(mido.Message("program_change", channel=0, program=33, time=0))
    track.append(mido.Message("note_on", channel=0, note=40, velocity=100, time=640))
    track.append(mido.Message("note_off", channel=0, note=40, velocity=0, time=10))
    track.append(mido.Message("note_on", channel=0, note=40, velocity=100, time=630))
    track.append(mido.Message("note_off", channel=0, note=40, velocity=0, time=10))
    midi_t0.tracks.append(track)
    midibridge._apply_note_velocities(
        midi_t0,
        [dict(note(1.0), velocity=35), dict(note(1.05), velocity=60), dict(note(2.0), velocity=115)],
    )
    assert _bass_velocities(midi_t0, track_idx=0) == [35, 115]

    # Non-finite and invalid velocity values safely fall back to default 100.
    midi_bad = _type1_bass_midi([(0, 500000)], [480, 960, 1440, 1920, 2400])
    midibridge._apply_note_velocities(
        midi_bad,
        [
            dict(note(0.5), velocity=float("nan")),
            dict(note(1.0), velocity=float("inf")),
            dict(note(1.5), velocity=float("-inf")),
            dict(note(2.0), velocity="bad"),
            dict(note(2.5), velocity=True),
        ],
    )
    assert _bass_velocities(midi_bad) == [100, 100, 100, 100, 100]
