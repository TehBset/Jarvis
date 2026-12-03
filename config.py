"""Настройки Джарвиса. Меняй здесь, перезапуск — ./run.sh"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# --- Микрофон и распознавание ---
MIC_DEVICE = None            # None = системный микрофон по умолчанию; можно номер или имя ("MacBook Air Microphone")
SAMPLE_RATE = 16000
VOSK_MODEL = ROOT / "models" / "vosk-model-small-ru-0.22"
# Как Vosk может "услышать" слово Jarvis. Любое из них будит помощника.
WAKE_WORDS = ["джарвис", "джервис"]
# Whisper для точного распознавания самой команды (первый запуск скачает ~1.6 ГБ)
WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"
SILENCE_SEC = 1.6            # сколько тишины (без речи по VAD) = конец фразы; увеличь, если обрывает
MAX_COMMAND_SEC = 25         # максимальная длина команды
WAKE_PREFIX_SEC = 4          # сколько секунд звука до срабатывания Vosk отдавать Whisper (там должно быть имя)
DUCK_FACTOR = 0.25           # пока слушаю команду, громкость × 0.25 (1 = не трогать)
FOLLOWUP_SEC = 8             # после ответа столько секунд можно говорить без «Джарвис» (0 = выключить)
FOLLOWUP_BEEP = True         # тихий звук, когда окно диалога открылось
# Звук «команда принята в работу» (из /System/Library/Sounds: Glass, Hero, Morse, Purr, Submarine…; "" = без звука)
ACCEPT_SOUND = "Glass"
MIN_RMS = 350                # нижний порог громкости речи (подними, если шумно)

# --- Claude Code ---
CLAUDE_BIN = "/opt/homebrew/bin/claude"
# True = игнорировать ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN и т.п. из терминала
# и всегда ходить через твой вход claude.ai (claude → /login)
CLAUDE_USE_OWN_LOGIN = True
# Папка, в которой запускается Claude: отсюда он берёт CLAUDE.md, память проекта и настройки.
WORKDIR = ROOT
# Дополнительные папки, куда Claude может лезть (лабы, документы и т.п.)
EXTRA_DIRS = [Path.home() / "Documents", Path.home() / "Desktop", Path.home() / "Downloads"]
# Сколько минут держать один разговор (чтобы "Джарвис, а теперь добавь вывод" понимал контекст)
SESSION_TIMEOUT_MIN = 15
# Если от Claude столько секунд нет ни одного события — считаем, что связь зависла, и перезапускаем
CLAUDE_STALL_SEC = 90
TOOL_STALL_SEC = 900       # а пока работает команда/инструмент (сборка лабы и т.п.) — ждём дольше
CLAUDE_RETRIES = 1
USE_CHROME = True            # Claude in Chrome: может открывать сайты и кликать в твоём Chrome
# False = Claude может только то, что в ALLOWED_TOOLS (безопаснее).
# True  = bypassPermissions: любые команды без вопросов. Включай осознанно.
FULL_ACCESS = True
ALLOWED_TOOLS = [
    "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch", "TodoWrite", "Task",
    "Bash(open:*)", "Bash(osascript:*)", "Bash(ls:*)", "Bash(mkdir:*)", "Bash(cat:*)",
    "Bash(python3:*)", "Bash(pip:*)", "Bash(pandoc:*)", "Bash(cp:*)", "Bash(mv:*)",
    f"Bash({ROOT}/.venv/bin/python:*)",
    "mcp__claude-in-chrome",
]

# --- Голос ---
# Клон голоса (XTTS v2) по образцам из voice/*.wav. Пока он грузится или если сломался — говорит Милена.
USE_CLONED_VOICE = True
TTS_DEVICE = "mps"           # видеочип Mac (~6–10 с на фразу); "cpu" — в 2,5 раза медленнее, если mps сбоит
TTS_VOICE = "Milena"
TTS_RATE = 190
MAX_SPOKEN_CHARS = 320       # длинные ответы озвучиваются не целиком (полный текст — в logs/ и уведомлении)
