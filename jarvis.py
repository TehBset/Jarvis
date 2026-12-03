#!/usr/bin/env python3
"""Джарвис: слушает микрофон, просыпается на «Джарвис», отдаёт команду Claude Code и озвучивает ответ."""
import json
import queue
import os
import random
import signal
import re
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import sounddevice as sd
import vosk

import config as C

CHUNK = 1600  # 0.1 c
CHUNKS_PER_SEC = C.SAMPLE_RATE // CHUNK
WAKE_RE = re.compile(r"(дж?[аеэ]рв[иы][сз]\w*|жарвис\w*|jarvis)[\s,.!?:—-]*", re.I)
STOP_RE = re.compile(r"^(стоп|отмена|отмени|хватит|остановись)\b", re.I)
BYE_RE = re.compile(r"(спасибо|всё|все|пока|отбой|хватит|достаточно|ладно|понял|понятно|окей|ок|ok|okay)"
                    r"( ?(спасибо|джарвис|всё|все|пока|сэр|понял|окей|ок))*", re.I)
SHORT_REPLY_RE = re.compile(r"да|нет|давай|конечно|ага|угу|неа|можно|нужно|надо|громче|тише|дальше|следующую|следующая", re.I)
RESET_RE = re.compile(r"(новый разговор|начни заново|забудь разговор)", re.I)
HALLUCINATION_RE = re.compile(r"субтитр|продолжение следует|спасибо за просмотр|подписывайтесь|ставьте лайк", re.I)
LOG_DIR = C.ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


# ---------------- Голос ----------------
STOCK_PHRASES = ["Принято.", "Поставил в очередь.", "Остановил.", "Готово.",
                 "Хорошо, начинаем с чистого листа.", "Джарвис на связи.",
                 "Слушаю, сэр.", "Уже занимаюсь.", "Как скажете, сэр.", "Будет сделано.", "Обращайтесь, сэр.",
                 "Понял, сэр.", "Окей."]
BOOT_TEXT = "Инициализация. Запуск системы Джарвис."


class Voice:
    def __init__(self):
        self.speaking = threading.Event()
        self.lock = threading.Lock()
        self.clone = None
        self.followup_until = 0.0  # до этого момента можно говорить без имени

    def end_followup(self):
        self.followup_until = 0.0

    @property
    def in_followup(self) -> bool:
        return time.time() < self.followup_until

    def start_clone(self):
        """Грузим после Whisper: две параллельные загрузки моделей конфликтуют (tqdm)."""
        if C.USE_CLONED_VOICE:
            threading.Thread(target=self._load_clone, daemon=True).start()

    def _load_clone(self):
        tos = Path.home() / "Library/Application Support/tts/tts_models--multilingual--multi-dataset--xtts_v2/tos_agreed.txt"
        weights = list((Path.home() / ".cache/huggingface/hub").glob("models--*XTTS*/snapshots/*/model.pth"))
        if not (tos.exists() and weights):
            log("Клон голоса не установлен: запусти один раз .venv/bin/python setup_voice.py")
            self.say(greeting(), followup=True)
            return
        try:
            from voice_clone import ClonedVoice
            clone = ClonedVoice()
            for p in STOCK_PHRASES:  # заранее, чтобы короткие ответы звучали сразу
                clone.file_for(p)
            clone.warmup()  # первый синтез после загрузки всегда медленный — делаем его сейчас
            self.clone = clone
            log("🎙 клонированный голос готов")
        except Exception as e:  # noqa: BLE001
            log("Клон голоса не загрузился, говорю голосом", C.TTS_VOICE, "—", e)
        self.say(greeting(), followup=True)

    def boot(self):
        """Пока грузится голос Джарвиса — женский робоголос объявляет запуск."""
        path = C.ROOT / "voice" / "cache" / "boot_robot.wav"
        try:
            if not path.exists():
                robot_voice(BOOT_TEXT, path)
            subprocess.Popen(["afplay", str(path)])
        except Exception as e:  # noqa: BLE001
            log("Робоголос не вышел:", e)
            subprocess.Popen(["say", "-v", C.TTS_VOICE, BOOT_TEXT])

    def say(self, text: str, followup: bool = False):
        """followup=True — после фразы открыть окно диалога: следующую реплику можно без «Джарвис»."""
        text = clean_for_speech(text)
        if not text:
            return
        with self.lock:
            self.speaking.set()
            self.end_followup()
            try:
                played = False
                if self.clone:
                    try:
                        started = time.time()
                        path = self.clone.file_for(text)  # весь ответ сразу, без пауз между кусками
                        if len(text) > 25:
                            log(f"🔊 озвучка готова за {time.time() - started:.1f} c")
                        subprocess.run(["afplay", str(path)])
                        played = True
                    except Exception as e:  # noqa: BLE001
                        log("Ошибка синтеза:", e)
                if not played:
                    subprocess.run(["say", "-v", C.TTS_VOICE, "-r", str(C.TTS_RATE), text])
            finally:
                if followup and C.FOLLOWUP_SEC > 0:
                    if C.FOLLOWUP_BEEP:  # тихий сигнал «можно говорить»; играем, пока микрофон ещё «глухой»
                        subprocess.run(["afplay", "-v", "0.35", "/System/Library/Sounds/Pop.aiff"])
                    self.followup_until = time.time() + 0.3 + C.FOLLOWUP_SEC
                time.sleep(0.3)  # хвост эха не должен разбудить нас
                self.speaking.clear()

    @staticmethod
    def beep(name="Tink"):
        subprocess.Popen(["afplay", f"/System/Library/Sounds/{name}.aiff"])


def greeting() -> str:
    h = datetime.now().hour
    hello = ("Доброе утро, сэр." if 5 <= h < 12 else "Добрый день, сэр." if 12 <= h < 18
             else "Добрый вечер, сэр." if 18 <= h < 23 else "Доброй ночи, сэр.")
    tail = random.choice(["Все системы в норме. Чем займёмся?", "Джарвис к вашим услугам.",
                          "Все системы работают. Я на связи."])
    if h >= 1 and h < 5:
        tail = random.choice(["Снова не спится?", "Все системы в норме, в отличие от вашего режима сна."])
    return f"{hello} {tail}"


def robot_voice(text: str, path: Path):
    """Женский голос macOS + эффект робота: кольцевая модуляция, металлический гребёнчатый фильтр, лёгкий bitcrush."""
    import soundfile as sf
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = path.with_name(path.stem + "_raw.wav")
    subprocess.run(["say", "-v", C.TTS_VOICE, "-r", "150", "-o", str(raw), "--data-format=LEI16@22050", text], check=True)
    x, sr = sf.read(str(raw), dtype="float32")
    raw.unlink(missing_ok=True)
    t = np.arange(len(x)) / sr
    y = 0.5 * x + 0.7 * x * np.sin(2 * np.pi * 60 * t)       # «металл» в голосе
    for ms, g in ((7, 0.5), (13, 0.3)):                        # гулкий корпус
        d = int(sr * ms / 1000)
        y[d:] += g * y[:-d]
    y = np.round(y * 48) / 48                                  # цифровая «зернистость»
    y = np.concatenate([y, np.zeros(int(sr * 0.25), np.float32)])
    y /= max(1e-6, float(np.abs(y).max())) * 1.12
    sf.write(str(path), y, sr)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ссылка ", text)
    text = re.sub(r"[#*_>|]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > C.MAX_SPOKEN_CHARS:
        cut = text[: C.MAX_SPOKEN_CHARS]
        cut = cut[: max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "), 80) + 1]
        text = cut + " Подробности в уведомлении."
    return text


OVERRIDE_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_USE_", "AWS_BEARER_TOKEN_BEDROCK")


def claude_env() -> dict:
    """Окружение для claude. Убираем переменные, которые уводят запросы на сторонние шлюзы
    (ANTHROPIC_BASE_URL=https://codex.sale и т.п.) — тогда работает обычный вход через claude.ai."""
    env = dict(os.environ)
    if C.CLAUDE_USE_OWN_LOGIN:
        for k in list(env):
            if k.startswith(OVERRIDE_PREFIXES):
                env.pop(k)
    return env


def kill_tree(proc: subprocess.Popen, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def notify(title: str, text: str):
    t = text.replace('"', "'")[:240]
    subprocess.Popen(["osascript", "-e", f'display notification "{t}" with title "{title}"'])


# ---------------- Claude Code ----------------
class Brain:
    def __init__(self, voice: Voice):
        self.voice = voice
        self.tasks: "queue.Queue[str]" = queue.Queue()
        self.proc: subprocess.Popen | None = None
        self.session_id: str | None = None
        self.last_used = 0.0
        self.stopped = False
        prompt = (C.ROOT / "jarvis_prompt.md").read_text(encoding="utf-8")
        self.system_prompt = prompt.replace("{PY}", sys.executable).replace("{ROOT}", str(C.ROOT))
        threading.Thread(target=self._worker, daemon=True).start()

    @property
    def busy(self):
        return self.proc is not None

    def submit(self, cmd: str):
        """Без слов: только короткий звук «принял в работу», заговорит уже с ответом."""
        if C.ACCEPT_SOUND:
            subprocess.Popen(["afplay", "-v", "0.5", f"/System/Library/Sounds/{C.ACCEPT_SOUND}.aiff"])
        if self.busy:
            log("· в очереди после текущей задачи")
        self.tasks.put(cmd)

    def stop(self):
        while not self.tasks.empty():
            self.tasks.get_nowait()
        if self.proc:
            self.stopped = True
            kill_tree(self.proc, signal.SIGTERM)
            self.voice.say("Остановил.")
        else:
            subprocess.run(["killall", "say", "afplay"], capture_output=True)

    def reset(self):
        self.session_id = None
        self.voice.say("Хорошо, начинаем с чистого листа.")

    def _build_cmd(self, text: str) -> list[str]:
        cmd = [C.CLAUDE_BIN, "-p", text, "--output-format", "stream-json", "--verbose",
               "--append-system-prompt", self.system_prompt]
        if C.FULL_ACCESS:
            cmd += ["--permission-mode", "bypassPermissions"]
        else:
            cmd += ["--permission-mode", "acceptEdits", "--allowedTools", ",".join(C.ALLOWED_TOOLS)]
        for d in C.EXTRA_DIRS:
            cmd += ["--add-dir", str(d)]
        if C.USE_CHROME:
            cmd.append("--chrome")
        fresh = time.time() - self.last_used < C.SESSION_TIMEOUT_MIN * 60
        if self.session_id and fresh:
            cmd += ["--resume", self.session_id]
        return cmd

    def _run_once(self, text: str) -> tuple[dict | None, str, str]:
        """Запускает claude, следит за потоком событий. Возвращает (result-событие | None, причина сбоя, сырой лог)."""
        self.proc = proc = subprocess.Popen(self._build_cmd(text), cwd=C.WORKDIR, env=claude_env(), stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                            start_new_session=True)  # своя группа: убиваем вместе с детьми
        last = [time.time()]
        kind = ["system"]  # тип последнего события: ждём ли мы API или работает инструмент
        stalled = threading.Event()

        def watchdog():
            while proc.poll() is None:
                tool_running = kind[0] == "assistant"  # Claude вызвал инструмент и ждёт его результата
                limit = C.TOOL_STALL_SEC if tool_running else C.CLAUDE_STALL_SEC
                if time.time() - last[0] > limit:
                    stalled.set()
                    kill_tree(proc, signal.SIGKILL)
                time.sleep(2)
        threading.Thread(target=watchdog, daemon=True).start()

        raw, result = [], None
        for line in proc.stdout:
            last[0] = time.time()
            raw.append(line)
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind[0] = ev.get("type", kind[0])
            if ev.get("type") == "result":
                result = ev
        proc.wait()
        self.proc = None
        if self.stopped:
            return None, "stopped", "".join(raw)
        if stalled.is_set():
            return None, "stall", "".join(raw)
        if result is None:
            return None, "crash", "".join(raw)
        if result.get("is_error") and result.get("terminal_reason") in ("api_error", "aborted_streaming"):
            return result, "api", "".join(raw)
        return result, "", "".join(raw)

    def _worker(self):
        while True:
            text = self.tasks.get()
            self.stopped = False
            log("→ Claude:", text)
            started = time.time()
            for attempt in range(C.CLAUDE_RETRIES + 1):
                result, problem, raw = self._run_once(text)
                stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                (LOG_DIR / f"{stamp}.jsonl").write_text(f"# {text}\n# problem={problem!r}\n{raw}", encoding="utf-8")
                if problem not in ("stall", "api") or attempt == C.CLAUDE_RETRIES:
                    break
                log(f"Связь с API сбоит ({problem}), молча пробую ещё раз (попытка {attempt + 2})…")
            if problem == "stopped":
                continue
            self.last_used = time.time()
            if result and not problem:
                self.session_id = result.get("session_id") or self.session_id
                answer = result.get("result") or "Готово."
            elif problem in ("stall", "api"):
                answer = "Не могу достучаться до сервера, сэр. Похоже, проблема с сетью или VPN."
            else:
                answer = "Что-то пошло не так. " + raw.strip()[-200:]
            log(f"← Claude ({time.time() - started:.0f} c):", answer[:500])
            notify("Джарвис", answer)
            self.voice.say(answer, followup=True)


# ---------------- Слух ----------------
class Ears:
    def __init__(self):
        log("Загружаю модели…")
        vosk.SetLogLevel(-1)
        self.vosk_model = vosk.Model(str(C.VOSK_MODEL))
        grammar = json.dumps(C.WAKE_WORDS + ["[unk]"], ensure_ascii=False)
        self.wake = vosk.KaldiRecognizer(self.vosk_model, C.SAMPLE_RATE, grammar)
        self.q: "queue.Queue[np.ndarray]" = queue.Queue()
        self.ring = deque(maxlen=CHUNKS_PER_SEC * 6)
        self.noise = deque(maxlen=CHUNKS_PER_SEC * 10)
        import warnings
        from silero_vad import load_silero_vad
        with warnings.catch_warnings():  # библиотека грузит модель старым torch.jit.load — это безвредно
            warnings.simplefilter("ignore", FutureWarning)
            self.vad = load_silero_vad()
        self.vad_buf = np.zeros(0, np.float32)
        import mlx_whisper
        self.whisper = mlx_whisper
        # прогрев (и скачивание модели при первом запуске)
        mlx_whisper.transcribe(np.zeros(C.SAMPLE_RATE, dtype=np.float32), path_or_hf_repo=C.WHISPER_MODEL, language="ru")

    def _cb(self, indata, frames, t, status):
        self.q.put(indata[:, 0].copy())

    def stream(self):
        return sd.InputStream(samplerate=C.SAMPLE_RATE, channels=1, dtype="int16",
                              blocksize=CHUNK, device=C.MIC_DEVICE, callback=self._cb)

    def flush(self):
        while not self.q.empty():
            self.q.get_nowait()
        self.wake.Reset()

    @staticmethod
    def rms(chunk):
        return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))

    def threshold(self):
        floor = float(np.median(self.noise)) if self.noise else 100.0
        return max(C.MIN_RMS, floor * 2.5)

    def wait_wake(self, voice: Voice) -> tuple[list, bool]:
        """Блокирует, пока не услышит имя — или, в окне диалога, просто речь.
        Возвращает (аудио до срабатывания, это_продолжение_диалога)."""
        loud = 0
        was_followup = False
        while True:
            chunk = self.q.get()
            if voice.speaking.is_set():
                self.ring.clear()
                self.wake.Reset()
                loud = 0
                continue
            self.ring.append(chunk)
            level = self.rms(chunk)
            if voice.in_followup:
                was_followup = True
                loud = loud + 1 if self.speech_prob(chunk) >= 0.6 else 0
                if loud >= 3:  # 0.3 c речи подряд (по VAD) — начали отвечать
                    voice.end_followup()
                    return list(self.ring)[-8:], True
            elif was_followup:
                was_followup = False
                log("· диалог закрыт, жду «Джарвис»")
            self.noise.append(level)
            if self.wake.AcceptWaveform(chunk.tobytes()):
                text = json.loads(self.wake.Result()).get("text", "")
            else:
                text = json.loads(self.wake.PartialResult()).get("partial", "")
            if any(w in text for w in C.WAKE_WORDS):
                self.wake.Reset()
                voice.end_followup()
                return list(self.ring)[-int(CHUNKS_PER_SEC * C.WAKE_PREFIX_SEC):], False

    def speech_prob(self, chunk: np.ndarray) -> float:
        """Вероятность речи в куске 0.1 с по Silero VAD (нейросеть: голос vs тишина/шум/музыка)."""
        import torch
        self.vad_buf = np.concatenate([self.vad_buf, chunk.astype(np.float32) / 32768.0])
        best = 0.0
        while len(self.vad_buf) >= 512:
            frame, self.vad_buf = self.vad_buf[:512], self.vad_buf[512:]
            with torch.no_grad():
                best = max(best, self.vad(torch.from_numpy(frame.copy()), C.SAMPLE_RATE).item())
        return best

    def record(self, prefix: list, wait_start_sec: float) -> np.ndarray | None:
        """Пишет речь до паузы. None — если человек так и не заговорил."""
        frames = list(prefix)
        self.vad.reset_states()
        self.vad_buf = np.zeros(0, np.float32)
        for c in prefix:  # «разогреваем» VAD звуком до срабатывания
            self.speech_prob(c)
        heard, silence, elapsed = bool(prefix), 0, 0
        while elapsed < C.MAX_COMMAND_SEC * CHUNKS_PER_SEC:
            chunk = self.q.get()
            frames.append(chunk)
            elapsed += 1
            prob = self.speech_prob(chunk)
            if prob >= 0.5:
                heard, silence = True, 0
            elif prob < 0.3:  # между 0.3 и 0.5 — неуверенно: не считаем ни речью, ни тишиной
                silence += 1
            if not heard and elapsed > wait_start_sec * CHUNKS_PER_SEC:
                return None
            if heard and silence >= C.SILENCE_SEC * CHUNKS_PER_SEC:
                break
        return np.concatenate(frames).astype(np.float32) / 32768.0

    def transcribe(self, audio: np.ndarray) -> str:
        r = self.whisper.transcribe(audio, path_or_hf_repo=C.WHISPER_MODEL, language="ru",
                                    initial_prompt="Голосовая команда помощнику: включи песню, сделай лабораторную.",
                                    condition_on_previous_text=False)
        return r["text"].strip()


def strip_wake(text: str) -> tuple[str, bool]:
    m = WAKE_RE.search(text)
    if m:
        return text[m.end():].strip(" ,.!?"), True
    # Whisper иногда пишет имя криво («Джарлисс», «Чарвис»): ищем похожее слово в начале фразы
    for w in re.finditer(r"[\w-]+", text):
        if w.start() > 40:
            break
        if SequenceMatcher(None, w.group().lower(), "джарвис").ratio() >= 0.7:
            return text[w.end():].strip(" ,.!?"), True
    return text.strip(" ,.!?"), False


def listen_followup(ears: "Ears", prefix: list) -> str | None:
    """Реплика в окне диалога — без имени. Отсекаем шум и обрывки, чтобы не отвечать на чужую речь."""
    audio = ears.record(prefix, wait_start_sec=1)
    if audio is None:
        return None
    raw = ears.transcribe(audio)
    plain = re.sub(r"[^\w\s-]", "", raw).strip()
    if BYE_RE.fullmatch(plain):
        return plain
    text, _ = strip_wake(raw)  # имя необязательно, но если сказал — уберём
    short_ok = SHORT_REPLY_RE.fullmatch(re.sub(r"[^\w\s-]", "", text).strip())
    if not text or HALLUCINATION_RE.search(text) or (len(text.split()) < 2 and not short_ok):
        log("· в диалоге не расслышал:", raw)
        return None
    return text


def listen_command(ears: "Ears", voice: Voice, prefix: list) -> str | None:
    """Дослушивает команду после имени. None — если это было не к Джарвису."""
    audio = ears.record(prefix, wait_start_sec=3)
    heard = ears.transcribe(audio) if audio is not None else ""
    text, named = strip_wake(heard)
    if not named:  # Vosk ослышался, Whisper имени не слышит — это просто разговор рядом
        log("· не ко мне:", heard)
        return None
    if len(text) < 3:  # сказали только «Джарвис» — ждём команду отдельно
        voice.beep("Tink")  # звук, пока работал Whisper, не выбрасываем: человек мог уже начать говорить
        audio = ears.record([], wait_start_sec=6)
        if audio is None:
            voice.beep("Bottle")
            return None
        text, _ = strip_wake(ears.transcribe(audio))
    if not text or HALLUCINATION_RE.search(text):  # типичные выдумки whisper на тишине
        return None
    return text


class duck_volume:
    """Пока слушаем команду — убавляем громкость системы (музыку), потом возвращаем."""
    def __enter__(self):
        self.saved = None
        if C.DUCK_FACTOR >= 1:
            return self
        try:
            vol = int(subprocess.run(["osascript", "-e", "output volume of (get volume settings)"],
                                     capture_output=True, text=True, timeout=3).stdout.strip())
            if vol > 10:
                self.saved = vol
                set_volume(round(vol * C.DUCK_FACTOR))
        except (ValueError, subprocess.SubprocessError):
            pass
        return self

    def __exit__(self, *exc):
        if self.saved is not None:
            set_volume(self.saved)


def set_volume(v: int):
    subprocess.run(["osascript", "-e", f"set volume output volume {v}"], capture_output=True, timeout=3)


def main():
    voice = Voice()
    voice.boot()
    found = [k for k in os.environ if k.startswith(OVERRIDE_PREFIXES)]
    if found and C.CLAUDE_USE_OWN_LOGIN:
        log("⚠ в терминале заданы", ", ".join(found), "— для Claude игнорирую, работаю через твой вход claude.ai")
    ears = Ears()
    voice.start_clone()
    brain = Brain(voice)
    with ears.stream():
        log("Готов. Скажи «Джарвис, …»  (Ctrl+C — выход)")
        if not C.USE_CLONED_VOICE:
            voice.say(greeting(), followup=True)
        ears.flush()
        while True:
            prefix, followup = ears.wait_wake(voice)
            log("💬 продолжаем диалог" if followup else "👂 услышал имя")
            t0 = time.time()
            with duck_volume():
                text = listen_followup(ears, prefix) if followup else listen_command(ears, voice, prefix)
            if text is None:
                ears.flush()
                continue
            log(f"🗣 {text}   ({time.time() - t0:.1f} c)")
            if followup and BYE_RE.fullmatch(text):
                log("· диалог завершён")
                voice.say("Обращайтесь, сэр.")
            elif STOP_RE.match(text):
                brain.stop()
            elif RESET_RE.search(text):
                brain.reset()
            else:
                brain.submit(text)
            ears.flush()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Пока!")
