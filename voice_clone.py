"""Клон голоса через XTTS v2: образец(ы) из voice/*.wav → речь на русском. Кэширует готовые фразы."""
import hashlib
import re
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

import config as C

CACHE = C.ROOT / "voice" / "cache"
SR = 24000


def _load_audio(path, sampling_rate):
    """Замена torchaudio.load (ему нужен ffmpeg): читаем через libsndfile."""
    import torchaudio.functional as F
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    audio = torch.from_numpy(data.mean(axis=1, keepdims=True).T.copy())
    if sr != sampling_rate:
        audio = F.resample(audio, sr, sampling_rate)
    return audio.clamp(-1, 1)


def split_sentences(text: str, limit: int = 180) -> list[str]:
    """XTTS для русского держит ~180 символов за раз: режем по предложениям, длинные — по запятым."""
    out = []
    for sent in re.split(r"(?<=[.!?…])\s+", text.strip()):
        while len(sent) > limit:
            cut = sent.rfind(", ", 0, limit) + 1  # по запятой, если она не слишком рано
            if cut < limit // 2:
                cut = sent.rfind(" ", 0, limit)
            out.append(sent[:cut].strip())
            sent = sent[cut:].lstrip(" ,")
        if sent:
            out.append(sent)
    return out


def reference_files() -> list[Path]:
    d = C.ROOT / "voice"
    return sorted(p for ext in ("wav", "mp3", "flac", "ogg") for p in d.glob(f"*.{ext}"))


class ClonedVoice:
    def __init__(self):
        refs = reference_files()
        if not refs:
            raise FileNotFoundError("Положи образец голоса в voice/jarvis.wav")
        import TTS.tts.models.xtts as xtts_mod
        xtts_mod.load_audio = _load_audio
        from TTS.api import TTS
        self.tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(C.TTS_DEVICE)
        self.model = self.tts.synthesizer.tts_model
        # gpt_cond_len: сколько секунд образцов идёт на манеру речи (по умолчанию всего 6)
        self.gpt_cond, self.speaker = self.model.get_conditioning_latents(
            audio_path=[str(p) for p in refs], gpt_cond_len=30, gpt_cond_chunk_len=6, max_ref_length=30)
        self.tag = "v2" + hashlib.md5(b"".join(p.read_bytes()[:65536] for p in refs)).hexdigest()[:8]
        CACHE.mkdir(parents=True, exist_ok=True)

    def warmup(self):
        with torch.inference_mode():
            self.model.inference("Прогрев системы.", "ru", self.gpt_cond, self.speaker, temperature=0.65)

    def file_for(self, text: str) -> Path:
        """Путь к wav с озвученной фразой (синтезирует, если ещё нет в кэше)."""
        key = hashlib.md5(f"{self.tag}|{text}".encode()).hexdigest()
        path = CACHE / f"{key}.wav"
        if not path.exists():
            parts = []
            with torch.inference_mode():
                for sent in split_sentences(text):
                    out = self.model.inference(sent, "ru", self.gpt_cond, self.speaker, temperature=0.65)
                    parts += [np.asarray(out["wav"], dtype=np.float32), np.zeros(int(SR * 0.18), np.float32)]
            wav = np.concatenate(parts)
            sf.write(str(path), wav, SR)
        return path
