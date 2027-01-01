"""CPU-only tests for shared BS-RoFormer / htdemucs_ft separation cascade."""

from __future__ import annotations

import importlib
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from muscriptor.events import NoteEndEvent, NoteStartEvent, ProgressEvent
from muscriptor.utils.beats import BeatGrid

from earforge import separate, transcribe
from earforge.separate import (
    AudioSeparatorStage,
    DemucsStage,
    SEPARATION_SAMPLE_RATE,
    STEMS,
    SeparationResult,
    SeparationStage,
    SeparationUnavailable,
    SequentialPreSeparator,
    is_stem_silent,
    read_audio_float32,
    recover_residual_float32,
    route_instruments_to_stems,
    separate_for_transcription,
    stem_for_instrument,
    write_audio_wav,
)
from earforge.server import create_app
from tests.conftest import StubModel, make_wav, sse_events


def _tone(
    freq_hz: float,
    start_s: float,
    dur_s: float,
    total_s: float,
    sr: int,
    amp: float = 0.5,
    channels: int = 2,
) -> np.ndarray:
    n = int(round(total_s * sr))
    sig = np.zeros(n, dtype=np.float32)
    i0 = int(round(start_s * sr))
    i1 = min(n, int(round((start_s + dur_s) * sr)))
    if i1 > i0:
        t = np.arange(i1 - i0, dtype=np.float64) / sr
        sig[i0:i1] = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    if channels == 1:
        return sig[:, np.newaxis]
    return np.stack([sig, sig * 0.9], axis=1).astype(np.float32)


def _drum_burst(
    start_s: float,
    dur_s: float,
    total_s: float,
    sr: int,
    amp: float = 0.6,
    channels: int = 2,
) -> np.ndarray:
    """High-frequency percussive burst at 2400 Hz with fast decay."""
    n = int(round(total_s * sr))
    sig = np.zeros(n, dtype=np.float32)
    i0 = int(round(start_s * sr))
    i1 = min(n, int(round((start_s + dur_s) * sr)))
    if i1 > i0:
        t = np.arange(i1 - i0, dtype=np.float64) / sr
        env = np.exp(-t * 35.0)
        sig[i0:i1] = (amp * env * np.sin(2.0 * np.pi * 2400.0 * t)).astype(np.float32)
    if channels == 1:
        return sig[:, np.newaxis]
    return np.stack([sig, sig], axis=1).astype(np.float32)


class _KnownVocalStage:
    """Deterministic vocal stage returning a pre-computed vocal array."""

    name = "synthetic_roformer"
    stems = ("vocals",)

    def __init__(self, vocals: np.ndarray, *, leak_scale: float = 1.0):
        self._vocals = np.asarray(vocals, dtype=np.float32)
        self._leak_scale = leak_scale
        self.received_shapes: list[tuple[int, ...]] = []
        self.received_inputs: list[np.ndarray] = []

    def separate_array(
        self, audio: np.ndarray, sample_rate: int
    ) -> dict[str, np.ndarray]:
        self.received_shapes.append(audio.shape)
        self.received_inputs.append(audio.copy())
        return {"vocals": (self._vocals * self._leak_scale).astype(np.float32)}


class _KnownInstrumentalStage:
    """Deterministic htdemucs_ft stand-in splitting instrumental into drums/bass/other."""

    name = "synthetic_htdemucs_ft"
    stems = ("drums", "bass", "other")

    def __init__(
        self,
        drums: np.ndarray,
        bass: np.ndarray,
        other: np.ndarray,
        *,
        drop_other_scale: float = 1.0,
    ):
        self._drums = np.asarray(drums, dtype=np.float32)
        self._bass = np.asarray(bass, dtype=np.float32)
        self._other = np.asarray(other, dtype=np.float32)
        self._drop_other_scale = drop_other_scale
        self.received_inputs: list[np.ndarray] = []

    def separate_array(
        self, audio: np.ndarray, sample_rate: int
    ) -> dict[str, np.ndarray]:
        self.received_inputs.append(audio.copy())
        return {
            "drums": self._drums.copy(),
            "bass": self._bass.copy(),
            "other": (self._other * self._drop_other_scale).astype(np.float32),
        }


class _BleedSensitiveModel:
    """Deterministic CPU model whose hallucinations vanish once stems are isolated.

    Inspects band energies inside the WAV it receives:
    - 2400 Hz -> drum hit (pitch 36)
    - 110 Hz  -> electric_bass note (pitch 45)
    - 523 Hz  -> voice note (pitch 72)
    - 330 Hz  -> acoustic_piano note (pitch 64)

    When unseparated bleed occurs (e.g. vocals + piano or drums + bass present
    in the same audio passed to the model), it hallucinates cross-stem phantom
    notes, mirroring real polyphonic transcription failure on dense mixes.
    """

    def __init__(self) -> None:
        self.transcribe_calls: list[dict] = []
        self.beat_grid_paths: list[Path] = []

    @staticmethod
    def _band_rms(mono: np.ndarray, sr: int, hz: float, bw: float = 35.0) -> float:
        spec = np.abs(np.fft.rfft(mono.astype(np.float64))) / max(1, len(mono))
        freqs = np.fft.rfftfreq(len(mono), d=1.0 / sr)
        mask = (freqs >= hz - bw) & (freqs <= hz + bw)
        return float(np.sqrt(np.sum(spec[mask] ** 2))) if mask.any() else 0.0

    def transcribe(self, audio, instruments=None, batch_size=1, no_eos_is_ok=True):
        wav, sr = read_audio_float32(Path(audio))
        mono = wav.mean(axis=1)
        self.transcribe_calls.append({"audio": str(audio), "instruments": instruments})

        allowed = set(instruments) if instruments is not None else None

        def allow(inst: str) -> bool:
            return allowed is None or inst in allowed

        e_drums = self._band_rms(mono, sr, 2400.0, bw=120.0)
        e_bass = self._band_rms(mono, sr, 110.0)
        e_vocal = self._band_rms(mono, sr, 523.0)
        e_piano = self._band_rms(mono, sr, 330.0)

        yield ProgressEvent(completed=0, total=2)
        idx = 0

        def emit_note(inst: str, pitch: int, t0: float, t1: float):
            nonlocal idx
            s = NoteStartEvent(pitch=pitch, start_time=t0, index=idx, instrument=inst)
            idx += 1
            return s, NoteEndEvent(end_time=t1, start_event=s)

        if e_drums > 0.01 and allow("drums"):
            for ev in emit_note("drums", 36, 0.1, 0.16):
                yield ev
        if e_bass > 0.02 and allow("electric_bass"):
            for ev in emit_note("electric_bass", 45, 0.2, 0.6):
                yield ev
        if e_vocal > 0.02 and allow("voice"):
            for ev in emit_note("voice", 72, 0.3, 0.7):
                yield ev
        if e_piano > 0.02 and allow("acoustic_piano"):
            for ev in emit_note("acoustic_piano", 64, 0.4, 0.8):
                yield ev

        # Cross-stem bleed hallucinations when competing stems coexist in one mix:
        if e_vocal > 0.02 and e_piano > 0.02 and allow("acoustic_piano"):
            for ev in emit_note("acoustic_piano", 72, 0.32, 0.68):
                yield ev
        if e_drums > 0.01 and e_bass > 0.02 and allow("electric_bass"):
            for ev in emit_note("electric_bass", 60, 0.11, 0.19):
                yield ev

        yield ProgressEvent(completed=2, total=2)

    def detect_beat_grid_for(self, audio, mode):
        self.beat_grid_paths.append(Path(audio))
        return BeatGrid(bpm=120.0, beats_per_bar=4, first_downbeat=0.0)


def test_module_import_does_not_load_heavy_ml_deps():
    code = (
        "import sys; import earforge.separate; "
        "heavy = [m for m in ('audio_separator', 'demucs', 'torch') if m in sys.modules]; "
        "assert not heavy, f'unexpected heavy imports: {heavy}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_shared_contract_constants_and_reexports():
    assert STEMS == ("drums", "bass", "vocals", "other")
    assert SEPARATION_SAMPLE_RATE == 44100
    for name in (
        "STEMS",
        "SEPARATION_SAMPLE_RATE",
        "SeparationUnavailable",
        "SeparationStage",
        "SeparationResult",
        "recover_residual_float32",
        "AudioSeparatorStage",
        "SequentialPreSeparator",
        "separate_for_transcription",
    ):
        assert hasattr(transcribe, name)
        assert getattr(transcribe, name) is getattr(separate, name)


@pytest.mark.parametrize("channels", [1, 2])
def test_recover_residual_float32_exact_reconstruction(channels):
    sr = 16000
    drums = _drum_burst(0.1, 0.05, 0.5, sr, channels=channels)
    bass = _tone(110.0, 0.0, 0.5, 0.5, sr, amp=0.3, channels=channels)
    vocals = _tone(440.0, 0.0, 0.5, 0.5, sr, amp=0.25, channels=channels)
    other = _tone(330.0, 0.0, 0.5, 0.5, sr, amp=0.2, channels=channels)
    mix = (drums + bass + vocals + other).astype(np.float32)

    # Deliberately drop 40% of `other` energy so a meaningful residual exists.
    imperfect = {
        "drums": drums,
        "bass": bass,
        "vocals": vocals,
        "other": (other * 0.6).astype(np.float32),
    }
    recovered, residual_db = recover_residual_float32(mix, imperfect, target_stem="other")
    reconstructed = sum(recovered.values())
    np.testing.assert_allclose(reconstructed, mix, atol=1e-6)
    assert residual_db > -30.0

    # Zero residual yields floor dB.
    exact = {"drums": drums, "bass": bass, "vocals": vocals, "other": other}
    _, zero_db = recover_residual_float32(mix, exact, target_stem="other")
    assert zero_db <= -100.0


def test_recover_residual_float32_validates_shapes_and_creates_target():
    mix = np.ones((100, 2), dtype=np.float32)
    with pytest.raises(ValueError, match="shape"):
        recover_residual_float32(mix, {"drums": np.zeros((50, 2), dtype=np.float32)})

    updated, res_db = recover_residual_float32(
        mix, {"drums": np.full((100, 2), 0.25, dtype=np.float32)}, target_stem="other"
    )
    assert "other" in updated
    np.testing.assert_allclose(updated["drums"] + updated["other"], mix, atol=1e-6)
    assert res_db > -10.0


@pytest.mark.parametrize("channels", [1, 2])
def test_sequential_pre_separator_float32_subtraction_and_residual(channels):
    sr = SEPARATION_SAMPLE_RATE
    dur = 0.25
    drums = _drum_burst(0.02, 0.05, dur, sr, amp=0.4, channels=channels)
    bass = _tone(110.0, 0.0, dur, dur, sr, amp=0.3, channels=channels)
    vocals = _tone(523.0, 0.0, dur, dur, sr, amp=0.35, channels=channels)
    other = _tone(330.0, 0.0, dur, dur, sr, amp=0.25, channels=channels)
    mix = (drums + bass + vocals + other).astype(np.float32)

    vocal_stage = _KnownVocalStage(vocals)
    inst_stage = _KnownInstrumentalStage(drums, bass, other, drop_other_scale=0.5)
    assert isinstance(vocal_stage, SeparationStage)
    assert isinstance(inst_stage, SeparationStage)

    sep = SequentialPreSeparator(vocal_stage=vocal_stage, instrumental_stage=inst_stage)
    result = sep.separate_array(mix, sr)

    assert isinstance(result, SeparationResult)
    assert tuple(result.stems.keys()) == STEMS
    assert result.sample_rate == sr
    assert result.stages_run == ("synthetic_roformer", "synthetic_htdemucs_ft")
    assert result.gated_heavy_pass is False
    assert result.residual_energy_db is not None
    assert result.bleed_metric_db is not None
    assert result.metadata["subtraction_dtype"] == "float32"

    # Instrumental stage must receive exact float32 `mix - vocals`, NOT full `mix`.
    expected_instrumental = (mix - vocals).astype(np.float32)
    np.testing.assert_allclose(inst_stage.received_inputs[0], expected_instrumental, atol=1e-6)

    # All stems match input shape/dtype and reconstruct `mix` in float32.
    for stem_arr in result.stems.values():
        assert stem_arr.dtype == np.float32
        assert stem_arr.shape == mix.shape
    reconstructed = sum(result.stems.values())
    np.testing.assert_allclose(reconstructed, mix, atol=1e-6)


def test_missing_optional_backends_raise_actionable_error(monkeypatch):
    real_import = importlib.import_module

    def missing(name, *args, **kwargs):
        if name.startswith(("audio_separator", "demucs", "torch")):
            raise ImportError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(separate.importlib, "import_module", missing)

    with pytest.raises(SeparationUnavailable) as exc_asep:
        AudioSeparatorStage()
    assert "audio_separator" in str(exc_asep.value)
    assert "earforge[separate]" in str(exc_asep.value)

    with pytest.raises(SeparationUnavailable) as exc_demucs:
        DemucsStage()
    assert "earforge[separate]" in str(exc_demucs.value)

    sep = SequentialPreSeparator()
    with pytest.raises(SeparationUnavailable):
        sep.separate_array(np.zeros((1000, 2), dtype=np.float32), 44100)


def test_audio_separator_stage_roundtrip_with_injected_fake_backend(monkeypatch):
    sr = 16000
    mix = _tone(440.0, 0.0, 0.2, 0.2, sr, amp=0.5, channels=2)

    class _FakeSeparator:
        def __init__(self, output_dir, output_format="WAV", model_file_dir=None):
            self.output_dir = output_dir
            self.loaded_model = None

        def load_model(self, model_filename):
            self.loaded_model = model_filename

        def separate(self, input_wav):
            audio, rate = read_audio_float32(input_wav)
            out = Path(self.output_dir) / "mix_(Vocals)_roformer.wav"
            write_audio_wav(out, audio * 0.5, rate)
            return [str(out)]

    fake_mod = type("FakeMod", (), {"Separator": _FakeSeparator})
    monkeypatch.setattr(separate.importlib, "import_module", lambda name: fake_mod)

    stage = AudioSeparatorStage(model_filename="fake_roformer.ckpt", stems=("vocals",))
    assert stage.name == "bs_roformer:fake_roformer.ckpt"
    out = stage.separate_array(mix, sr)
    assert set(out) == {"vocals"}
    assert out["vocals"].shape == mix.shape
    assert out["vocals"].dtype == np.float32
    np.testing.assert_allclose(out["vocals"], mix * 0.5, atol=1e-3)


def test_instrument_routing_and_silent_stem_detection():
    assert stem_for_instrument("drums") == "drums"
    assert stem_for_instrument("electric_bass") == "bass"
    assert stem_for_instrument("acoustic_bass") == "bass"
    assert stem_for_instrument("contrabass") == "bass"
    assert stem_for_instrument("voice") == "vocals"
    assert stem_for_instrument("acoustic_piano") == "other"
    assert stem_for_instrument("clean_electric_guitar") == "other"

    routed = route_instruments_to_stems(
        ["drums", "electric_bass", "voice", "acoustic_piano"],
        ["drums", "electric_bass", "voice", "acoustic_piano", "violin"],
    )
    assert routed == {
        "drums": ["drums"],
        "bass": ["electric_bass"],
        "vocals": ["voice"],
        "other": ["acoustic_piano"],
    }

    assert is_stem_silent(np.zeros((1000, 1), dtype=np.float32))
    assert is_stem_silent(np.full((1000, 1), 1e-4, dtype=np.float32))
    assert not is_stem_silent(np.full((1000, 1), 0.05, dtype=np.float32))


def test_pre_separation_eliminates_hallucinations_and_preserves_sse_contract(tmp_path):
    sr = transcribe.SAMPLE_RATE
    dur = 1.0
    drums = _drum_burst(0.1, 0.06, dur, sr, amp=0.5, channels=1)
    bass = _tone(110.0, 0.2, 0.4, dur, sr, amp=0.35, channels=1)
    vocals = _tone(523.0, 0.3, 0.4, dur, sr, amp=0.35, channels=1)
    other = _tone(330.0, 0.4, 0.4, dur, sr, amp=0.35, channels=1)
    mix = (drums + bass + vocals + other).astype(np.float32)

    wav_path = write_audio_wav(tmp_path / "dense_mix.wav", mix, sr)

    # 1) Raw full-mix transcription suffers cross-stem bleed hallucinations.
    raw_model = _BleedSensitiveModel()
    raw_events: list[dict] = []
    raw_result = transcribe.run_transcription(
        raw_model, wav_path, raw_events.append, cancel=None
    )
    raw_pitches = {(n["instrument"], n["pitch"]) for n in raw_result["notes"]}
    assert ("acoustic_piano", 72) in raw_pitches  # hallucinated from vocal bleed
    assert ("electric_bass", 60) in raw_pitches   # hallucinated from drum bleed
    assert raw_result["note_count"] == 6

    # 2) Sequential RoFormer + float32 subtraction + htdemucs_ft eliminates them.
    sep = SequentialPreSeparator(
        vocal_stage=_KnownVocalStage(vocals),
        instrumental_stage=_KnownInstrumentalStage(drums, bass, other),
    )
    sep_model = _BleedSensitiveModel()
    sep_events: list[dict] = []
    sep_result = transcribe.run_transcription(
        sep_model,
        wav_path,
        sep_events.append,
        cancel=None,
        pre_separator=sep,
    )
    sep_pitches = {(n["instrument"], n["pitch"]) for n in sep_result["notes"]}
    assert sep_pitches == {
        ("drums", 36),
        ("electric_bass", 45),
        ("voice", 72),
        ("acoustic_piano", 64),
    }
    assert sep_result["note_count"] == 4

    # Beat grid detection stayed anchored on original wav_path.
    assert sep_model.beat_grid_paths == [wav_path]

    # Monotonic re-indexing and exact SSE wire contract preserved.
    starts = [e for e in sep_events if e["type"] == "start"]
    ends = [e for e in sep_events if e["type"] == "end"]
    assert [e["index"] for e in starts] == [0, 1, 2, 3]
    assert {e["index"] for e in starts} == {e["start_event_index"] for e in ends}
    for s in starts:
        assert set(s.keys()) == {"type", "pitch", "start_time", "index", "instrument"}


def test_pre_separation_skips_near_silent_stems(tmp_path):
    sr = transcribe.SAMPLE_RATE
    dur = 1.0
    drums = _drum_burst(0.1, 0.06, dur, sr, amp=0.5, channels=1)
    bass = _tone(110.0, 0.2, 0.4, dur, sr, amp=0.35, channels=1)
    silent = np.zeros_like(drums)
    mix = (drums + bass).astype(np.float32)
    wav_path = write_audio_wav(tmp_path / "bass_drums.wav", mix, sr)

    sep = SequentialPreSeparator(
        vocal_stage=_KnownVocalStage(silent),
        instrumental_stage=_KnownInstrumentalStage(drums, bass, silent),
    )
    model = _BleedSensitiveModel()
    transcribe.run_transcription(
        model, wav_path, lambda ev: None, cancel=None, pre_separator=sep
    )
    # Only 2 active stems (drums and bass); vocals and other were skipped.
    assert len(model.transcribe_calls) == 2
    assert model.transcribe_calls[0]["instruments"] == ["drums"]
    assert "electric_bass" in model.transcribe_calls[1]["instruments"]


def test_graceful_fallback_and_strict_mode_when_separation_missing(tmp_path, monkeypatch):
    real_import = importlib.import_module

    def missing(name, *args, **kwargs):
        if name.startswith(("audio_separator", "demucs", "torch")):
            raise ImportError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(separate.importlib, "import_module", missing)
    wav_path = make_wav(tmp_path / "song.wav", seconds=0.5)

    # Graceful fallback in run_transcription emits banner and completes on full mix.
    emitted: list[dict] = []
    stub = StubModel()
    res = transcribe.run_transcription(
        stub, wav_path, emitted.append, cancel=None, pre_separate=True
    )
    assert res["cancelled"] is False
    assert res["note_count"] == 44
    banners = [e for e in emitted if e["type"] == "banner"]
    assert len(banners) == 1
    assert banners[0]["kind"] == "separation_fallback"
    assert "earforge[separate]" in banners[0]["message"]

    # Strict mode raises SeparationUnavailable.
    with pytest.raises(SeparationUnavailable):
        transcribe.run_transcription(
            StubModel(),
            wav_path,
            lambda ev: None,
            cancel=None,
            pre_separate=True,
            strict_separation=True,
        )

    with pytest.raises(SeparationUnavailable):
        separate_for_transcription(wav_path)


def test_server_pre_separate_form_flag_and_factory(home, tools_path, tmp_path, monkeypatch):
    if not tools_path["ffmpeg"]:
        pytest.skip("ffmpeg not available")

    factory_calls: list[int] = []

    def make_sep():
        factory_calls.append(1)

        class _PassthroughVocal:
            name = "fake_roformer"
            stems = ("vocals",)

            def separate_array(self, audio, sample_rate):
                return {"vocals": np.zeros_like(audio, dtype=np.float32)}

        class _PassthroughInst:
            name = "fake_htdemucs_ft"
            stems = ("drums", "bass", "other")

            def separate_array(self, audio, sample_rate):
                return {
                    "drums": audio.copy(),
                    "bass": np.zeros_like(audio, dtype=np.float32),
                    "other": np.zeros_like(audio, dtype=np.float32),
                }

        return SequentialPreSeparator(
            vocal_stage=_PassthroughVocal(),
            instrumental_stage=_PassthroughInst(),
        )

    app = create_app(
        model="medium",
        library=home,
        model_factory=lambda size: StubModel(),
        pre_separator_factory=make_sep,
    )
    client = TestClient(app)
    wav = make_wav(tmp_path / "song.wav", seconds=0.5)

    # Default (pre_separate omitted / false): factory is NOT called.
    r1 = client.post("/api/jobs", files={"file": ("a.wav", wav.read_bytes(), "audio/wav")})
    assert r1.status_code == 200
    jid1 = r1.json()["id"]
    deadline = time.time() + 10.0
    while time.time() < deadline and client.get(f"/api/jobs/{jid1}").json()["status"] == "running":
        time.sleep(0.05)
    assert factory_calls == []

    # pre_separate=true invokes pre_separator_factory and completes cleanly.
    r2 = client.post(
        "/api/jobs",
        files={"file": ("b.wav", wav.read_bytes(), "audio/wav")},
        data={"pre_separate": "true"},
    )
    assert r2.status_code == 200
    jid2 = r2.json()["id"]
    events = sse_events(client.get(f"/api/jobs/{jid2}/events").text)
    assert events[-1]["type"] == "job_complete"
    assert factory_calls == [1]

    # When factory raises SeparationUnavailable, server gracefully falls back with banner.
    def broken_factory():
        raise SeparationUnavailable("missing audio-separator")

    app_fb = create_app(
        model="medium",
        library=home,
        model_factory=lambda size: StubModel(),
        pre_separator_factory=broken_factory,
    )
    client_fb = TestClient(app_fb)
    r3 = client_fb.post(
        "/api/jobs",
        files={"file": ("c.wav", wav.read_bytes(), "audio/wav")},
        data={"pre_separate": "true"},
    )
    assert r3.status_code == 200
    fb_events = sse_events(client_fb.get(f"/api/jobs/{r3.json()['id']}/events").text)
    assert any(
        e["type"] == "banner" and e.get("kind") == "separation_fallback"
        for e in fb_events
    )
    assert fb_events[-1]["type"] == "job_complete"
