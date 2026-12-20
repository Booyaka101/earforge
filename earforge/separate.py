"""Shared sequential audio separation cascade (Mel-Band RoFormer + htdemucs_ft).

Defines the lightweight separation contract shared with breakdig without
importing any heavy ML dependencies (``audio-separator``, ``demucs``, ``torch``)
at module import time. All backends are imported lazily inside their loader or
constructor and raise :class:`SeparationUnavailable` with actionable install
instructions when absent.
"""

from __future__ import annotations

import importlib
import importlib.util
import math
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np

STEMS: tuple[str, ...] = ("drums", "bass", "vocals", "other")
SEPARATION_SAMPLE_RATE: int = 44100
DEFAULT_VOCAL_MODEL: str = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
DEFAULT_INSTRUMENTAL_MODEL: str = "htdemucs_ft"

_SILENCE_FLOOR_DB: float = -120.0
_INSTALL_HINT: str = (
    "Install optional separation dependencies with "
    "`pip install 'earforge[separate]'` (or `pip install audio-separator demucs torch`)."
)

DRUM_INSTRUMENTS: frozenset[str] = frozenset({"drums"})
BASS_INSTRUMENTS: frozenset[str] = frozenset(
    {"electric_bass", "acoustic_bass", "contrabass"}
)
VOCAL_INSTRUMENTS: frozenset[str] = frozenset({"voice", "vocals"})


class SeparationUnavailable(RuntimeError):
    """Raised when optional separation backends are not installed."""


@runtime_checkable
class SeparationStage(Protocol):
    """Single separation pass over float32 ``(frames, channels)`` audio."""

    name: str
    stems: tuple[str, ...]

    def separate_array(
        self, audio: np.ndarray, sample_rate: int
    ) -> dict[str, np.ndarray]:
        """Separate float32 ``(frames, channels)`` audio into matching-shape stems."""
        ...


@dataclass
class SeparationResult:
    """Output of a single-stage or sequential separation pass."""

    stems: dict[str, np.ndarray]
    sample_rate: int
    stages_run: tuple[str, ...]
    gated_heavy_pass: bool
    bleed_metric_db: float | None = None
    residual_energy_db: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def separation_available() -> bool:
    """Return True if optional separation backends are discoverable without importing them."""
    return importlib.util.find_spec("audio_separator") is not None or (
        importlib.util.find_spec("demucs") is not None
        and importlib.util.find_spec("torch") is not None
    )


def _require_module(module_name: str, feature: str) -> Any:
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise SeparationUnavailable(
            f"{feature} requires optional package '{module_name}', which is not installed. "
            f"{_INSTALL_HINT}"
        ) from exc


def as_float32_2d(audio: np.ndarray) -> np.ndarray:
    """Normalize a 1D or 2D audio array to contiguous float32 ``(frames, channels)``."""
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        return np.ascontiguousarray(arr[:, np.newaxis], dtype=np.float32)
    if arr.ndim == 2:
        return np.ascontiguousarray(arr, dtype=np.float32)
    raise ValueError(f"expected 1D or 2D audio array, got shape {arr.shape}")


def rms_energy(audio: np.ndarray) -> float:
    """Root-mean-square amplitude computed in float64 for numerical stability."""
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.asarray(audio, dtype=np.float64) ** 2)))


def energy_ratio_db(numerator: np.ndarray, denominator: np.ndarray) -> float:
    """Return ``20 * log10(rms(numerator) / rms(denominator))`` with a finite floor."""
    num = rms_energy(numerator)
    den = rms_energy(denominator)
    if den <= 1e-12 or num <= 1e-12:
        return _SILENCE_FLOOR_DB
    return max(_SILENCE_FLOOR_DB, 20.0 * math.log10(num / den))


def is_stem_silent(stem: np.ndarray, *, peak_threshold_db: float = -50.0) -> bool:
    """Return True when a stem has negligible peak energy."""
    if stem.size == 0:
        return True
    peak = float(np.max(np.abs(stem)))
    return peak < (10.0 ** (peak_threshold_db / 20.0))


def _estimate_bleed_db(vocals: np.ndarray, instrumental: np.ndarray) -> float:
    """Estimate normalized cross-energy overlap between vocals and instrumental in dB."""
    v = np.asarray(vocals, dtype=np.float64).ravel()
    inst = np.asarray(instrumental, dtype=np.float64).ravel()
    denom = float(np.sqrt(np.dot(v, v) * np.dot(inst, inst)))
    if denom <= 1e-12:
        return _SILENCE_FLOOR_DB
    corr = abs(float(np.dot(v, inst))) / denom
    if corr <= 1e-6:
        return _SILENCE_FLOOR_DB
    return max(_SILENCE_FLOOR_DB, 20.0 * math.log10(corr))


def _align_stem_shape(stem: np.ndarray, target_shape: tuple[int, int]) -> np.ndarray:
    """Ensure a stage output is float32 with exact ``(frames, channels)`` shape."""
    arr = as_float32_2d(stem)
    target_frames, target_channels = target_shape
    if arr.shape[1] != target_channels:
        if arr.shape[1] == 1 and target_channels > 1:
            arr = np.repeat(arr, target_channels, axis=1)
        elif target_channels == 1:
            arr = np.mean(arr, axis=1, keepdims=True, dtype=np.float32)
        else:
            raise ValueError(
                f"stem channel count {arr.shape[1]} does not match target {target_channels}"
            )
    if arr.shape[0] < target_frames:
        pad = np.zeros((target_frames - arr.shape[0], target_channels), dtype=np.float32)
        arr = np.concatenate([arr, pad], axis=0)
    elif arr.shape[0] > target_frames:
        arr = arr[:target_frames]
    return np.ascontiguousarray(arr, dtype=np.float32)


def _decode_pcm_bytes(raw: bytes, sampwidth: int, channels: int) -> np.ndarray:
    """Decode stdlib wave PCM bytes into float32 ``(frames, channels)`` in [-1, 1]."""
    if sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 3:
        raw_u8 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        packed = (
            raw_u8[:, 0].astype(np.int32)
            | (raw_u8[:, 1].astype(np.int32) << 8)
            | (raw_u8[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(packed & 0x800000, packed - 0x1000000, packed)
        data = signed.astype(np.float32) / 8388608.0
    elif sampwidth == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported PCM sample width: {sampwidth} bytes")
    return np.ascontiguousarray(data.reshape(-1, channels), dtype=np.float32)


def read_audio_float32(path: Path | str) -> tuple[np.ndarray, int]:
    """Read a WAV (or soundfile-supported audio file) as float32 ``(frames, channels)``."""
    src = Path(path)
    try:
        with wave.open(str(src), "rb") as w:
            sr = w.getframerate()
            channels = w.getnchannels()
            sampwidth = w.getsampwidth()
            raw = w.readframes(w.getnframes())
        return _decode_pcm_bytes(raw, sampwidth, channels), sr
    except (wave.Error, ValueError):
        try:
            soundfile = importlib.import_module("soundfile")
        except ImportError as exc:
            raise ValueError(
                f"could not decode '{src.name}' as PCM WAV and 'soundfile' is not installed"
            ) from exc
        data, sr = soundfile.read(str(src), dtype="float32", always_2d=True)
        return np.ascontiguousarray(data, dtype=np.float32), int(sr)


def write_audio_wav(path: Path | str, audio: np.ndarray, sample_rate: int) -> Path:
    """Write float32 audio as 16-bit PCM WAV using stdlib ``wave``."""
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    arr = as_float32_2d(audio)
    pcm = np.clip(np.round(arr * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(arr.shape[1])
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(pcm.tobytes())
    return dst


def recover_residual_float32(
    mix: np.ndarray,
    stems: dict[str, np.ndarray],
    target_stem: str = "other",
) -> tuple[dict[str, np.ndarray], float]:
    """Add the exact float32 residual ``mix - sum(stems)`` into ``target_stem``.

    Returns ``(updated_stems, residual_energy_db)`` so summing all returned
    float32 stems reconstructs ``mix`` with zero energy loss.
    """
    mix_f32 = np.asarray(mix, dtype=np.float32)
    updated: dict[str, np.ndarray] = {}
    for name, arr in stems.items():
        stem_f32 = np.asarray(arr, dtype=np.float32)
        if stem_f32.shape != mix_f32.shape:
            raise ValueError(
                f"stem '{name}' shape {stem_f32.shape} does not match mix shape {mix_f32.shape}"
            )
        updated[name] = stem_f32.copy()

    if target_stem not in updated:
        updated[target_stem] = np.zeros_like(mix_f32, dtype=np.float32)

    other_sum = np.zeros_like(mix_f32, dtype=np.float32)
    for name, arr in updated.items():
        if name != target_stem:
            other_sum = (other_sum + arr).astype(np.float32)

    total = (other_sum + updated[target_stem]).astype(np.float32)
    residual = (mix_f32 - total).astype(np.float32)
    residual_db = energy_ratio_db(residual, mix_f32)

    updated[target_stem] = (mix_f32 - other_sum).astype(np.float32)
    return updated, residual_db


def _match_output_stem(filename: str, requested: tuple[str, ...]) -> str | None:
    lower = Path(filename).stem.lower()
    for stem in requested:
        if f"({stem})" in lower:
            return stem
    for stem in requested:
        if stem in lower:
            return stem
    return None


def _collect_separator_files(
    out_files: list[str],
    output_dir: Path,
    requested: tuple[str, ...],
    target_shape: tuple[int, int],
) -> dict[str, np.ndarray]:
    found: dict[str, np.ndarray] = {}
    for raw_path in out_files:
        path = Path(raw_path)
        if not path.is_absolute():
            path = output_dir / path
        stem_name = _match_output_stem(path.name, requested)
        if stem_name is None or not path.exists():
            continue
        arr, _ = read_audio_float32(path)
        found[stem_name] = _align_stem_shape(arr, target_shape)
    for stem_name in requested:
        if stem_name not in found:
            found[stem_name] = np.zeros(target_shape, dtype=np.float32)
    return found


class AudioSeparatorStage:
    """SeparationStage backed by ``audio_separator`` (Mel-Band RoFormer / BS-RoFormer).

    Lazily imports ``audio_separator`` inside the constructor and never at
    module import time.
    """

    def __init__(
        self,
        model_filename: str = DEFAULT_VOCAL_MODEL,
        *,
        name: str | None = None,
        stems: tuple[str, ...] = ("vocals",),
        model_file_dir: Path | None = None,
    ) -> None:
        self.model_filename = model_filename
        self.name = name or f"mel_band_roformer:{model_filename}"
        self.stems = tuple(stems)
        self.model_file_dir = Path(model_file_dir) if model_file_dir is not None else None
        mod = _require_module("audio_separator.separator", "Mel-Band RoFormer separation")
        self._separator_cls = mod.Separator
        self._separator: Any = None

    def _ensure_loaded(self, output_dir: Path) -> Any:
        if self._separator is None:
            kwargs: dict[str, Any] = {
                "output_dir": str(output_dir),
                "output_format": "WAV",
            }
            if self.model_file_dir is not None:
                kwargs["model_file_dir"] = str(self.model_file_dir)
            separator = self._separator_cls(**kwargs)
            separator.load_model(model_filename=self.model_filename)
            self._separator = separator
        else:
            self._separator.output_dir = str(output_dir)
        return self._separator

    def separate_array(
        self, audio: np.ndarray, sample_rate: int
    ) -> dict[str, np.ndarray]:
        mix = as_float32_2d(audio)
        with tempfile.TemporaryDirectory(prefix="earforge-roformer-") as tmp:
            tmp_dir = Path(tmp)
            src = write_audio_wav(tmp_dir / "mix.wav", mix, sample_rate)
            separator = self._ensure_loaded(tmp_dir)
            out_files = separator.separate(str(src))
            return _collect_separator_files(out_files, tmp_dir, self.stems, mix.shape)


class DemucsStage:
    """SeparationStage backed by ``demucs`` (``htdemucs_ft``) imported lazily."""

    def __init__(
        self,
        model_name: str = DEFAULT_INSTRUMENTAL_MODEL,
        *,
        name: str | None = None,
        stems: tuple[str, ...] = ("drums", "bass", "other"),
        device: str = "cpu",
    ) -> None:
        self.model_name = model_name
        self.name = name or model_name
        self.stems = tuple(stems)
        self.device = device
        self._torch = _require_module("torch", f"Demucs ({model_name}) separation")
        self._pretrained = _require_module(
            "demucs.pretrained", f"Demucs ({model_name}) separation"
        )
        self._apply = _require_module(
            "demucs.apply", f"Demucs ({model_name}) separation"
        )
        self._model: Any = None

    def _ensure_loaded(self) -> Any:
        if self._model is None:
            model = self._pretrained.get_model(self.model_name)
            model.to(self.device)
            model.eval()
            self._model = model
        return self._model

    def separate_array(
        self, audio: np.ndarray, sample_rate: int
    ) -> dict[str, np.ndarray]:
        mix = as_float32_2d(audio)
        model = self._ensure_loaded()
        stereo = mix if mix.shape[1] == 2 else np.repeat(mix[:, :1], 2, axis=1)
        tensor = self._torch.from_numpy(stereo.T.copy()).unsqueeze(0).to(self.device)
        with self._torch.no_grad():
            estimates = self._apply.apply_model(model, tensor, device=self.device)[0]
        estimates_np = estimates.detach().cpu().numpy()
        sources = list(getattr(model, "sources", STEMS))
        out: dict[str, np.ndarray] = {}
        for stem in self.stems:
            if stem in sources:
                idx = sources.index(stem)
                out[stem] = _align_stem_shape(estimates_np[idx].T, mix.shape)
            else:
                out[stem] = np.zeros(mix.shape, dtype=np.float32)
        return out


class SequentialPreSeparator:
    """Two-stage sequential pre-separation cascade with exact float32 residual recovery.

    Stage 1 runs a Mel-Band RoFormer vocal extractor on the full mix.
    Stage 2 subtracts vocals in exact float32 (``instrumental = mix - vocals``)
    and runs ``htdemucs_ft`` strictly on ``instrumental`` so vocal harmonics
    cannot bleed into drums, bass, or other stems. Finally,
    :func:`recover_residual_float32` folds any float32 reconstruction residual
    back into ``other``.
    """

    def __init__(
        self,
        vocal_stage: SeparationStage | None = None,
        instrumental_stage: SeparationStage | None = None,
        *,
        vocal_model: str = DEFAULT_VOCAL_MODEL,
        instrumental_model: str = DEFAULT_INSTRUMENTAL_MODEL,
        device: str = "cpu",
    ) -> None:
        self._vocal_stage = vocal_stage
        self._instrumental_stage = instrumental_stage
        self.vocal_model = vocal_model
        self.instrumental_model = instrumental_model
        self.device = device

    def _resolve_stages(self) -> tuple[SeparationStage, SeparationStage]:
        vocal = self._vocal_stage
        if vocal is None:
            vocal = AudioSeparatorStage(
                model_filename=self.vocal_model,
                name="mel_band_roformer",
                stems=("vocals",),
            )
            self._vocal_stage = vocal

        instrumental = self._instrumental_stage
        if instrumental is None:
            instrumental = DemucsStage(
                model_name=self.instrumental_model,
                name=self.instrumental_model,
                stems=("drums", "bass", "other"),
                device=self.device,
            )
            self._instrumental_stage = instrumental
        return vocal, instrumental

    def separate_array(
        self, audio: np.ndarray, sample_rate: int = SEPARATION_SAMPLE_RATE
    ) -> SeparationResult:
        """Run the sequential cascade on float32 ``(frames, channels)`` audio."""
        mix = as_float32_2d(audio)
        vocal_stage, instrumental_stage = self._resolve_stages()

        vocal_out = vocal_stage.separate_array(mix, sample_rate)
        if "vocals" not in vocal_out:
            raise ValueError(
                f"vocal stage '{vocal_stage.name}' did not return a 'vocals' stem"
            )
        vocals = _align_stem_shape(vocal_out["vocals"], mix.shape)

        # Exact 32-bit float subtraction before instrumental separation.
        instrumental = (mix - vocals).astype(np.float32)

        inst_out = instrumental_stage.separate_array(instrumental, sample_rate)
        raw_stems: dict[str, np.ndarray] = {"vocals": vocals}
        for stem in ("drums", "bass", "other"):
            if stem in inst_out:
                raw_stems[stem] = _align_stem_shape(inst_out[stem], mix.shape)
            else:
                raw_stems[stem] = np.zeros(mix.shape, dtype=np.float32)

        stems, residual_db = recover_residual_float32(
            mix, raw_stems, target_stem="other"
        )
        ordered_stems = {stem: stems[stem] for stem in STEMS}
        bleed_db = _estimate_bleed_db(ordered_stems["vocals"], instrumental)

        return SeparationResult(
            stems=ordered_stems,
            sample_rate=int(sample_rate),
            stages_run=(vocal_stage.name, instrumental_stage.name),
            gated_heavy_pass=False,
            bleed_metric_db=bleed_db,
            residual_energy_db=residual_db,
            metadata={
                "subtraction_dtype": "float32",
                "frames": mix.shape[0],
                "channels": mix.shape[1],
            },
        )

    def separate_file(self, wav_path: Path | str) -> SeparationResult:
        """Load an audio file as float32 and run the sequential separation cascade."""
        audio, sr = read_audio_float32(wav_path)
        return self.separate_array(audio, sr)


def stem_for_instrument(instrument: str) -> str:
    """Map a MuScriptor instrument group name to its 4-stem target."""
    name = (instrument or "").strip().lower()
    if name in DRUM_INSTRUMENTS:
        return "drums"
    if name in BASS_INSTRUMENTS:
        return "bass"
    if name in VOCAL_INSTRUMENTS:
        return "vocals"
    return "other"


def route_instruments_to_stems(
    instruments: list[str] | None,
    all_instruments: list[str] | tuple[str, ...],
) -> dict[str, list[str]]:
    """Partition requested (or all known) instruments across the four stems."""
    selected = list(instruments) if instruments is not None else list(all_instruments)
    routed: dict[str, list[str]] = {stem: [] for stem in STEMS}
    for inst in selected:
        routed[stem_for_instrument(inst)].append(inst)
    return routed


def separate_for_transcription(
    wav_path: Path | str,
    pre_separator: SequentialPreSeparator | None = None,
) -> SeparationResult:
    """Strictly separate ``wav_path`` for transcription, raising ``SeparationUnavailable`` if missing."""
    separator = pre_separator if pre_separator is not None else SequentialPreSeparator()
    if hasattr(separator, "separate_file"):
        return separator.separate_file(wav_path)
    audio, sr = read_audio_float32(wav_path)
    return separator.separate_array(audio, sr)
