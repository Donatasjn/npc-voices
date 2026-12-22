"""Проверка apk на эмуляторе: приложение само находит сервер, игрок входит и говорит с персонажем.

Запуск: python android/check.py NPC-Voices.apk папка-для-снимков
Эмулятор видит компьютер по адресу 10.0.2.2, то есть как соседа по сети Wi-Fi.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["NPC_DATA_DIR"] = tempfile.mkdtemp()

from aiohttp import web  # noqa: E402

import server  # noqa: E402
from store import Store  # noqa: E402

APK, SHOTS = sys.argv[1], Path(sys.argv[2])
PACKAGE = "io.github.npcvoices"


class Echo:
    """Вместо ИИ."""

    history_limit = 30

    async def decide(self, system, task, schema):
        return json.dumps({"secrets": [], "touches": False, "outside_game": False})

    async def stream(self, system, messages):
        yield "Добрый вечер, путник! Комната стоит пять серебряных."


def adb(*args: str) -> bytes:
    return subprocess.run(["adb", *args], check=True, capture_output=True, timeout=120).stdout


def nodes() -> list[tuple[str, str, tuple[int, int]]]:
    """Видимые элементы: текст, класс, середина."""
    try:
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
        tree = ElementTree.fromstring(adb("exec-out", "cat", "/sdcard/ui.xml"))
    except (subprocess.CalledProcessError, ElementTree.ParseError):
        return []  # экран как раз перерисовывался
    found = []
    for node in tree.iter("node"):
        x1, y1, x2, y2 = map(int, re.findall(r"-?\d+", node.get("bounds")))
        text = " ".join(filter(None, (node.get("text"), node.get("content-desc"))))
        found.append((text, node.get("class"), ((x1 + x2) // 2, (y1 + y2) // 2)))
    return found


def shot(name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    (SHOTS / f"{name}.png").write_bytes(adb("exec-out", "screencap", "-p"))


def wait_for(text: str, seconds: int = 60) -> tuple[int, int]:
    end = time.time() + seconds
    while time.time() < end:
        for found, _, place in nodes():
            if text.lower() in found.lower():
                print(f"вижу: {text}", flush=True)
                return place
        time.sleep(1)
    shot("не-нашли")
    print(adb("logcat", "-d", "-b", "crash,main", "-t", "400", "*:E").decode("utf-8", "replace")[-6000:])
    raise SystemExit(f"На экране нет «{text}». Есть: {[n[0] for n in nodes() if n[0]]}")


def tap(place: tuple[int, int]) -> None:
    adb("shell", "input", "tap", str(place[0]), str(place[1]))
    time.sleep(1)


def type_into(field: int, text: str) -> None:
    edits = [place for _, kind, place in nodes() if kind == "android.widget.EditText"]
    tap(edits[field])
    adb("shell", "input", "text", text)
    adb("shell", "input", "keyevent", "111")  # Esc прячет клавиатуру
    time.sleep(1)


def run_server(store_ready: threading.Event, shared: dict) -> None:
    async def main() -> None:
        store = Store(":memory:")
        shared["key"] = store.master_key()
        runner = web.AppRunner(server.make_app(store, Echo()), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", 8000).start()
        store_ready.set()
        await asyncio.Event().wait()

    asyncio.run(main())


def master(key: str, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        "http://127.0.0.1:8000" + path, json.dumps(body).encode(),
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


adb("install", "-r", APK)
adb("shell", "am", "start", "-W", "-n", f"{PACKAGE}/.MainActivity")
wait_for("Игра не найдена")
shot("1-не-найдена")

ready, shared = threading.Event(), {}
threading.Thread(target=run_server, args=(ready, shared), daemon=True).start()
if not ready.wait(20):
    raise SystemExit("Сервер не запустился")
session = master(shared["key"], "/api/m/sessions", {"name": "Серая Гавань"})
master(shared["key"], f"/api/m/sessions/{session['id']}/npcs",
       {"name": "Борин", "role": "трактирщик", "visible": True})

tap(wait_for("Искать снова"))
wait_for("Код партии")
shot("2-вход")
type_into(0, session["code"])
type_into(1, "Anna")
wait_for("Серая Гавань")
adb("shell", "input", "swipe", "300", "900", "300", "300", "300")  # кнопка может быть ниже края экрана
time.sleep(1)
tap(wait_for("Войти в партию"))
tap(wait_for("трактирщик"))
wait_for("вас слушает")
type_into(0, "Hello")
tap(wait_for("Отправить"))
wait_for("пять серебряных")
shot("3-разговор")

# Вход сохраняется после перезапуска.
adb("shell", "am", "force-stop", PACKAGE)
adb("shell", "am", "start", "-W", "-n", f"{PACKAGE}/.MainActivity")
wait_for("Anna")
shot("4-после-перезапуска")
print("apk работает")
