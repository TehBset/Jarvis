#!/usr/bin/env python3
"""Один раз: скачать XTTS v2 (спросит согласие с лицензией CPML — только некоммерческое использование)
и проверить клон на твоём образце из voice/."""
import subprocess
import sys

from voice_clone import ClonedVoice, reference_files

refs = reference_files()
if not refs:
    sys.exit("Сначала положи образец голоса в voice/jarvis.wav (10–30 с чистой речи).")
print("Образцы:", ", ".join(p.name for p in refs))
v = ClonedVoice()
text = " ".join(sys.argv[1:]) or "Добрый вечер, сэр. Все системы работают в штатном режиме."
path = v.file_for(text)
print("Готово:", path)
subprocess.run(["afplay", str(path)])
