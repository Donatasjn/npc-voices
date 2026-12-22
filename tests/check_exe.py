"""Проверка готового exe на чистом компьютере: сам скачивает ИИ, отвечает и всё за собой закрывает.

Запуск: python tests/check_exe.py dist/NPC-Voices.exe
Модель задаёт переменная NPC_MODEL; для проверки берут самую маленькую.
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"
AI_MINUTES = 20


def request(path: str, key: str = "", method: str = "GET") -> dict:
    call = urllib.request.Request(BASE + path, method=method, headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(call, timeout=300) as response:
        return json.load(response)


def running(name: str) -> bool:
    listed = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}"], capture_output=True, check=True).stdout
    return name.encode() in listed


folder = Path(tempfile.mkdtemp())
app = subprocess.Popen(
    [sys.argv[1]], env={**os.environ, "NPC_DATA_DIR": str(folder), "NPC_NO_BROWSER": "1", "NPC_HOST": "127.0.0.1"}
)
for _ in range(60):
    try:
        hello = request("/api/hello")
        break
    except urllib.error.URLError:
        time.sleep(1)
else:
    raise SystemExit("exe не ответил")
print("exe отвечает, версия", hello["version"], flush=True)
if os.environ.get("GITHUB_REF_TYPE") == "tag" and os.environ["GITHUB_REF_NAME"] != f"v{hello['version']}":
    raise SystemExit("Метка релиза не совпадает с VERSION в server.py")

with sqlite3.connect(folder / "data.db") as db:
    [key] = db.execute("SELECT value FROM settings WHERE key = 'master_key'").fetchone()

start, answer = time.time(), {}
while time.time() - start < AI_MINUTES * 60:
    answer = request("/api/m/settings/test", key, "POST")
    if answer["ok"]:
        break
    time.sleep(10)
else:
    raise SystemExit(f"ИИ не заработал: {answer}\n{(folder / 'log.txt').read_text('utf-8')}")
print(f"ИИ скачался и ответил через {time.time() - start:.0f} с: {answer['text']}", flush=True)
if not (folder / "ollama" / "ollama.exe").exists():
    raise SystemExit("Ollama не скачалась в папку приложения")

# Закрываем грубо, как при сбое окна: сервер и Ollama должны остановиться сами.
subprocess.run(["taskkill", "/F", "/PID", str(app.pid)], check=True, capture_output=True)
subprocess.run(["taskkill", "/F", "/FI", "WINDOWTITLE eq Голоса NPC"], capture_output=True)
for _ in range(30):
    if not running("ollama.exe") and not running("NPC-Voices.exe"):
        break
    time.sleep(1)
else:
    raise SystemExit("После закрытия остались процессы")
print("всё закрылось")
