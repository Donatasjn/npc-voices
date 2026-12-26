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


def request(path: str, key: str = "", method: str = "GET", body: dict | None = None, base: str = BASE) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "npc-voices-check"}
    call = urllib.request.Request(base + path, data, headers, method=method)
    with urllib.request.urlopen(call, timeout=300) as response:
        return json.load(response)


def running(name: str) -> bool:
    listed = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}"], capture_output=True, check=True).stdout
    return name.encode() in listed


folder = Path(tempfile.mkdtemp())
app = subprocess.Popen(
    [sys.argv[1]], env={**os.environ, "NPC_DATA_DIR": str(folder), "NPC_HOST": "127.0.0.1"}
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

for _ in range(60):
    if running("msedgewebview2.exe"):
        break
    time.sleep(1)
else:
    raise SystemExit(f"Окно программы не открылось\n{(folder / 'log.txt').read_text('utf-8')}")
if request("/api/m/ai", key)["status"] != "missing":
    raise SystemExit("На чистом компьютере программа должна сказать, что ИИ ещё не скачан")
print("окно открыто, ИИ не скачан", flush=True)
request("/api/m/ai", key, "POST")  # это делает мастерская, когда её открывают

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

# Игрок заходит по ссылке из интернета и говорит с персонажем.
party = request("/api/m/sessions", key, "POST", {"name": "Проверка"})
npc = request(f"/api/m/sessions/{party['id']}/npcs", key, "POST", {"name": "Борин", "role": "трактирщик", "visible": True})
tunnel, start = request("/api/m/tunnel", key, "POST", {"on": True}), time.time()
while tunnel["status"] == "starting" and time.time() - start < 180:
    time.sleep(1)
    tunnel = request("/api/m/tunnel", key)
if tunnel["status"] != "on":
    raise SystemExit(f"Ссылка через интернет не появилась: {tunnel}\n{(folder / 'log.txt').read_text('utf-8')}")
print(f"ссылка через интернет готова за {time.time() - start:.0f} с", flush=True)
public = tunnel["url"]
if request("/api/hello", base=public)["app"] != "npc-voices":
    raise SystemExit("По ссылке открылось что-то другое")
token = request("/api/join", method="POST", body={"code": party["code"], "name": "Аня"}, base=public)["token"]
chat = f"/api/p/chats/{npc['id']}"
request(chat, token, "POST", {"text": "Добрый вечер!"}, public)
for _ in range(120):
    talk = request(chat, token, base=public)
    if talk["status"] != "thinking":
        break
    time.sleep(1)
if talk["status"] != "idle" or len(talk["messages"]) != 2:
    raise SystemExit(f"Разговор через интернет не удался: {talk}")
print("игрок поговорил через интернет", flush=True)

# Закрываем грубо, как при сбое: Ollama и ssh должны закрыться вслед за программой.
subprocess.run(["taskkill", "/F", "/IM", "NPC-Voices.exe"], check=True, capture_output=True)
for _ in range(30):
    if not any(map(running, ("ollama.exe", "NPC-Voices.exe", "ssh.exe"))):
        break
    time.sleep(1)
else:
    raise SystemExit("После закрытия остались процессы")
print("всё закрылось")
