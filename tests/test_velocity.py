"""CPU-only tests for attack-RMS MIDI velocity recovery and MIDI/server persistence."""

from __future__ import annotations

import io
import time
import wave
from pathlib import Path

import mido
import numpy as np
import pytest
from fastapi.testclient import TestClient
from muscriptor.events import NoteEndEvent, NoteStartEvent, ProgressEvent
from muscriptor.utils.beats import BeatGrid

from earforge import corrections, midibridge, synth, transcribe
from earforge.separate import write_audio_wav
from earforge.server import create_app
from tests.conftest import sse_events


def _dynamic_notes_audio(
    sr: int = 32000,
    amps: tuple[float, float, float] = (0.05, 0.25, 0.90),
    channels: int = 1,
) -> tuple[np.ndarray, list[dict]]:
    """Three sequential notes at soft, medium, and loud amplitudes."""
    total_s = 1.5
    n = int(total_s * sr)
    sig = np.zeros(n, dtype=np.float32)
    notes: list[dict] = []
    pitches = [60, 64, 67]
    freqs = [261.63, 329.63, 392.00]
    for idx, (amp, pitch, hz) in enumerate(zip(amps, pitches, freqs)):
        t0 = 0.1 + idx * 0.45
        t1 = t0 + 0.30
        i0 = int(round(t0 * sr))
        i1 = int(round(t1 * sr))
        t = np.arange(i1 - i0, dtype=np.float64) / sr
        sig[i0:i1] += (amp * np.sin(2.0 * np.pi * hz * t)).astype(np.float32)
        notes.append(
            {
                "type": "start",
                "index": idx,
                "instrument": "acoustic_piano",
                "pitch": pitch,
                "start_time": t0,
                "end_time": t1,
            }
        )
    if channels == 2:
        arr = np.stack([sig, sig], axis=1).astype(np.float32)
    else:
        arr = sig[:, np.newaxis]
    return arr, notes


def _note_on_velocities(midi_bytes: bytes) -> list[tuple[int, int]]:
    midi = mido.MidiFile(file=io.BytesIO(midi_bytes))
    out: list[tuple[int, int]] = []
    for track in midi.tracks:
        for msg in track:
            if msg.type == "note_on" and msg.velocity > 0:
                out.append((msg.note, msg.velocity))
    return out


def test_recover_note_velocities_monotonic_from_array_and_wav(tmp_path):
    sr = 32000
    audio, notes = _dynamic_notes_audio(sr=sr, channels=2)
    original_snapshot = [dict(n) for n in notes]

    # From numpy array
    recovered_arr = transcribe.recover_note_velocities(notes, audio, sample_rate=sr)
    assert notes == original_snapshot  # input not mutated
    vels_arr = [n["velocity"] for n in recovered_arr]
    assert len(vels_arr) == 3
    assert 20 <= vels_arr[0] < vels_arr[1] < vels_arr[2] <= 127
    assert vels_arr[2] - vels_arr[0] >= 35

    # From WAV file via stdlib wave
    wav_path = write_audio_wav(tmp_path / "dynamics.wav", audio, sr)
    recovered_wav = transcribe.recover_note_velocities(notes, wav_path)
    vels_wav = [n["velocity"] for n in recovered_wav]
    assert 20 <= vels_wav[0] < vels_wav[1] < vels_wav[2] <= 127
    for a, b in zip(vels_arr, vels_wav):
        assert abs(a - b) <= 1


def test_recover_note_velocities_24bit_pcm_wav(tmp_path):
    sr = 16000
    audio, notes = _dynamic_notes_audio(sr=sr, channels=1)
    wav24 = tmp_path / "pcm24.wav"
    scaled = np.clip(np.round(audio[:, 0] * 8388607.0), -8388608, 8388607).astype("<i4")
    raw_bytes = scaled.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    with wave.open(str(wav24), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(sr)
        w.writeframes(raw_bytes)

    recovered = transcribe.recover_note_velocities(notes, wav24)
    vels = [n["velocity"] for n in recovered]
    assert vels[0] < vels[1] < vels[2]


def test_recover_note_velocities_silent_and_missing_fallback():
    _, notes = _dynamic_notes_audio()
    silent = np.zeros((32000, 1), dtype=np.float32)

    res_silent = transcribe.recover_note_velocities(notes, silent, sample_rate=32000)
    assert [n["velocity"] for n in res_silent] == [100, 100, 100]

    res_missing = transcribe.recover_note_velocities(notes, Path("does_not_exist_12345.wav"))
    assert [n["velocity"] for n in res_missing] == [100, 100, 100]

    res_none = transcribe.recover_note_velocities(notes, None)
    assert [n["velocity"] for n in res_none] == [100, 100, 100]

    assert transcribe.recover_note_velocities([], silent, sample_rate=32000) == []

    with pytest.raises(ValueError, match="sample_rate"):
        transcribe.recover_note_velocities(notes, silent)


def test_recover_note_velocities_isolated_stem_unmasks_soft_instrument():
    sr = 32000
    n = sr
    t = np.arange(n, dtype=np.float64) / sr
    # Loud drum hit AND soft bass note happen at the exact same onset t=0.2s.
    drums = np.zeros((n, 1), dtype=np.float32)
    bass = np.zeros((n, 1), dtype=np.float32)
    i0, i1 = int(0.2 * sr), int(0.35 * sr)
    drums[i0:i1, 0] = (0.90 * np.sin(2.0 * np.pi * 1200.0 * t[: i1 - i0])).astype(np.float32)
    bass[i0:i1, 0] = (0.06 * np.sin(2.0 * np.pi * 110.0 * t[: i1 - i0])).astype(np.float32)
    mix = drums + bass

    notes = [
        {"index": 0, "instrument": "drums", "pitch": 36, "start_time": 0.2, "end_time": 0.35},
        {"index": 1, "instrument": "electric_bass", "pitch": 40, "start_time": 0.2, "end_time": 0.35},
    ]

    from_mix = transcribe.recover_note_velocities(notes, mix, sample_rate=sr)
    from_stems = transcribe.recover_note_velocities(
        notes, mix, sample_rate=sr, stem_audio={"drums": drums, "bass": bass}
    )

    # On full mix, loud drum masks soft bass so both get identical velocity.
    assert from_mix[0]["velocity"] == from_mix[1]["velocity"]
    # With isolated stems, bass recovers its true soft velocity far below drums.
    assert from_stems[0]["velocity"] > from_stems[1]["velocity"] + 30


def test_pair_events_folds_velocities_and_keeps_legacy_clean():
    s0 = NoteStartEvent(pitch=60, start_time=0.1, index=0, instrument="acoustic_piano")
    s1 = NoteStartEvent(pitch=64, start_time=0.5, index=1, instrument="acoustic_piano")
    legacy_stream = [
        transcribe.event_to_dict(s0),
        transcribe.event_to_dict(NoteEndEvent(end_time=0.4, start_event=s0)),
        transcribe.event_to_dict(s1),
        transcribe.event_to_dict(NoteEndEvent(end_time=0.8, start_event=s1)),
    ]
    # event_to_dict shape unchanged and legacy notes carry no velocity key
    assert "velocity" not in legacy_stream[0]
    legacy_paired = transcribe.pair_events(legacy_stream)
    assert all("velocity" not in n for n in legacy_paired)

    # With velocities event folded in (with out-of-range clamping)
    with_vel = [
        *legacy_stream,
        {"type": "velocities", "values": {"0": 0, "1": 140, "bad": 50}},
    ]
    paired = transcribe.pair_events(with_vel)
    assert [n["velocity"] for n in paired] == [1, 127]


def test_stem_midi_bytes_respects_velocity_and_legacy_default():
    notes = [
        {"start_time": 0.0, "end_time": 0.2, "pitch": 60, "velocity": 32},
        {"start_time": 0.3, "end_time": 0.5, "pitch": 64, "velocity": 88},
        {"start_time": 0.6, "end_time": 0.8, "pitch": 67, "velocity": 127},
        {"start_time": 0.9, "end_time": 1.1, "pitch": 72},  # legacy default 100
        {"start_time": 1.2, "end_time": 1.4, "pitch": 74, "velocity": 0},  # clamped to 1
    ]
    data = synth.stem_midi_bytes(notes, program=0, is_drums=False)
    assert _note_on_velocities(data) == [
        (60, 32),
        (64, 88),
        (67, 127),
        (72, 100),
        (74, 1),
    ]


def test_midibridge_midi_bytes_applies_velocities_including_drums_and_quantize():
    notes = [
        {"start_time": 0.25, "end_time": 0.45, "instrument": "acoustic_piano", "pitch": 60, "velocity": 35},
        {"start_time": 0.75, "end_time": 0.95, "instrument": "acoustic_piano", "pitch": 64, "velocity": 85},
        {"start_time": 1.25, "end_time": 1.45, "instrument": "acoustic_piano", "pitch": 67, "velocity": 124},
        {"start_time": 0.25, "end_time": 0.30, "instrument": "drums", "pitch": 36, "velocity": 48},
        {"start_time": 0.75, "end_time": 0.80, "instrument": "drums", "pitch": 36, "velocity": 119},
    ]
    grid = BeatGrid(120, 4, 0.0, onset_delay=0.0, beat_subdivision=2)

    for quantize in (False, True):
        data = midibridge.midi_bytes(notes, grid, quantize=quantize)
        midi = mido.MidiFile(file=io.BytesIO(data))
        piano_track = next(t for t in midi.tracks if t.name == "acoustic_piano")
        drum_track = next(t for t in midi.tracks if t.name == "drums")
        piano_vels = [(m.note, m.velocity) for m in piano_track if m.type == "note_on" and m.velocity > 0]
        drum_vels = [(m.note, m.velocity) for m in drum_track if m.type == "note_on" and m.velocity > 0]
        assert piano_vels == [(60, 35), (64, 85), (67, 124)]
        assert drum_vels == [(36, 48), (36, 119)]

    # Quantization collapsing two near-simultaneous same-pitch notes still assigns cleanly.
    overlapping = [
        {"start_time": 0.24, "end_time": 0.27, "instrument": "acoustic_piano", "pitch": 60, "velocity": 40},
        {"start_time": 0.26, "end_time": 0.40, "instrument": "acoustic_piano", "pitch": 60, "velocity": 120},
        {"start_time": 1.00, "end_time": 1.25, "instrument": "acoustic_piano", "pitch": 60, "velocity": 90},
    ]
    q_data = midibridge.midi_bytes(overlapping, grid, quantize=True)
    q_vels = [v for _, v in _note_on_velocities(q_data)]
    assert len(q_vels) >= 2
    assert q_vels[-1] == 90

    # Legacy notes without "velocity" remain at 100.
    legacy = [
        {"start_time": 0.25, "end_time": 0.5, "instrument": "electric_bass", "pitch": 40},
    ]
    assert _note_on_velocities(midibridge.midi_bytes(legacy, grid)) == [(40, 100)]


class _DynamicStubModel:
    """Emits three notes matching `_dynamic_notes_audio` timestamps."""

    def transcribe(self, audio, instruments=None, batch_size=1, no_eos_is_ok=True):
        yield ProgressEvent(completed=0, total=1)
        for idx, pitch in enumerate((60, 64, 67)):
            t0 = 0.1 + idx * 0.45
            s = NoteStartEvent(
                pitch=pitch, start_time=t0, index=idx, instrument="acoustic_piano"
            )
            yield s
            yield NoteEndEvent(end_time=t0 + 0.30, start_event=s)
        yield ProgressEvent(completed=1, total=1)

    def detect_beat_grid_for(self, audio, mode):
        return BeatGrid(bpm=120.0, beats_per_bar=4, first_downbeat=0.0)


def test_server_persists_replays_and_preserves_velocities_across_grid_save(
    home, tools_path, tmp_path
):
    if not tools_path["ffmpeg"]:
        pytest.skip("ffmpeg not available")

    audio, _ = _dynamic_notes_audio(sr=32000, amps=(0.05, 0.25, 0.90), channels=1)
    wav = write_audio_wav(tmp_path / "dynamic_song.wav", audio, 32000)

    app = create_app(
        model="medium",
        library=home,
        model_factory=lambda size: _DynamicStubModel(),
    )
    client = TestClient(app)

    resp = client.post(
        "/api/jobs",
        files={"file": ("dynamic_song.wav", wav.read_bytes(), "audio/wav")},
    )
    assert resp.status_code == 200
    job_id = resp.json()["id"]

    deadline = time.time() + 15.0
    while time.time() < deadline:
        if client.get(f"/api/jobs/{job_id}").json()["status"] != "running":
            break
        time.sleep(0.05)

    # SSE replay contains compact `velocities` event right before `job_complete`.
    events = sse_events(client.get(f"/api/jobs/{job_id}/events").text)
    assert events[-1]["type"] == "job_complete"
    assert events[-2]["type"] == "velocities"
    vel_values = events[-2]["values"]
    assert vel_values["0"] < vel_values["1"] < vel_values["2"]

    # Stored notes fold velocities automatically.
    stored = corrections.stored_notes(home, job_id)
    assert [n["velocity"] for n in stored] == [
        vel_values["0"],
        vel_values["1"],
        vel_values["2"],
    ]

    # Full MIDI and stem MIDI exports both carry the recovered monotonic velocities.
    full_vels = _note_on_velocities(client.get(f"/api/jobs/{job_id}/export/midi").content)
    stem_vels = _note_on_velocities(
        client.get(f"/api/jobs/{job_id}/export/stem/acoustic_piano.mid").content
    )
    expected = [(60, vel_values["0"]), (64, vel_values["1"]), (67, vel_values["2"])]
    assert full_vels == expected
    assert stem_vels == expected

    # Grid correction regenerates MIDI while preserving the exact recovered velocities.
    save_resp = client.put(
        f"/api/jobs/{job_id}/grid",
        json={"expected_revision": 0, "bpm": 110.0, "beats_per_bar": 4, "first_downbeat": 0.1},
    )
    assert save_resp.status_code == 200, save_resp.text
    corrected_vels = _note_on_velocities(
        client.get(f"/api/jobs/{job_id}/export/midi").content
    )
    assert corrected_vels == expected
