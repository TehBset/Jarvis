#!/usr/bin/env python3
"""Найти и включить трек.  play_music.py "федук хлопья летят наверх"

1) Если заданы SPOTIFY_CLIENT_ID и SPOTIFY_CLIENT_SECRET (в .env рядом с проектом или в окружении) —
   ищет через Spotify Web API и включает в приложении Spotify.
2) Иначе — находит видео на YouTube (yt-dlp, без скачивания) и открывает его в Chrome.
"""
import base64
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def spotify(query: str) -> str | None:
    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    if not (cid and secret):
        return None
    auth = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=b"grant_type=client_credentials",
                                 headers={"Authorization": f"Basic {auth}"})
    token = json.load(urllib.request.urlopen(req, timeout=10))["access_token"]
    url = "https://api.spotify.com/v1/search?" + urllib.parse.urlencode({"q": query, "type": "track", "limit": 1})
    items = json.load(urllib.request.urlopen(
        urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}), timeout=10))["tracks"]["items"]
    if not items:
        return None
    t = items[0]
    subprocess.run(["open", "-g", "-a", "Spotify"])
    subprocess.run(["osascript", "-e", f'delay 1\ntell application "Spotify" to play track "{t["uri"]}"'], check=True)
    return f'Spotify: {", ".join(a["name"] for a in t["artists"])} — {t["name"]}'


def youtube(query: str) -> str | None:
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": True, "skip_download": True}) as ydl:
        res = ydl.extract_info(f"ytsearch1:{query}", download=False)
    entries = res.get("entries") or []
    if not entries:
        return None
    v = entries[0]
    subprocess.run(["open", "-a", "Google Chrome", f"https://www.youtube.com/watch?v={v['id']}"], check=True)
    return f"YouTube: {v.get('title')}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    query = " ".join(sys.argv[1:])
    load_env()
    for finder in (spotify, youtube):
        try:
            found = finder(query)
        except Exception as e:  # noqa: BLE001
            print(f"{finder.__name__} не сработал: {e}", file=sys.stderr)
            continue
        if found:
            print("Играет", found)
            return
    sys.exit(f"Не нашёл: {query}")


if __name__ == "__main__":
    main()
