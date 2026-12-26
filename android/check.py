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
    journal = adb("logcat", "-d", "-b", "all").decode("utf-8", "replace").splitlines()
    about = [line for line in journal if re.search(r" E AndroidRuntime|FATAL|am_crash|E .*(npcvoices|zxing|journeyapps)", line)]
    print("\n".join(line[:300] for line in about[-60:]), flush=True)
    raise SystemExit(f"На экране нет «{text}». Есть: {[n[0] for n in nodes() if n[0]]}")


def tap(place: tuple[int, int]) -> None:
    adb("shell", "input", "tap", str(place[0]), str(place[1]))
    time.sleep(1)


def scroll_down() -> None:
    """Ведём палец по середине: от самого края Android уходит на рабочий стол."""
    width, height = map(int, re.findall(rb"(\d+)x(\d+)", adb("shell", "wm", "size"))[-1])
    x, low, high = str(width // 2), str(height * 7 // 10), str(height * 3 // 10)
    adb("shell", "input", "swipe", x, low, x, high, "400")
    time.sleep(1)


def type_into(field: int, text: str) -> None:
    for _ in range(20):
        edits = [place for _, kind, place in nodes() if kind == "android.widget.EditText"]
        if len(edits) > field:
            break
        time.sleep(1)  # экран перерисовывался, список элементов пришёл неполным
    tap(edits[field])
    adb("shell", "input", "text", text)
    time.sleep(1)


def type_code(code: str) -> None:
    """Первый экран: после шестого знака поиск начинается сам и сам прячет клавиатуру."""
    type_into(0, code)


def type_on_page(field: int, text: str) -> None:
    type_into(field, text)
    if b"mInputShown=true" in adb("shell", "dumpsys", "input_method"):
        adb("shell", "input", "keyevent", "111")  # Esc прячет клавиатуру, а без неё сработал бы как «Назад»
        time.sleep(1)


def run_server(port: int, internet: bool) -> dict:
    """Сервер мастера в фоновом потоке. С internet ждёт, пока загорятся маяки партий."""
    ready, shared = threading.Event(), {"port": port}

    async def main() -> None:
        store = Store(":memory:")
        shared["key"], party = store.master_key(), store.create_session("Дальний Берег" if internet else "Серая Гавань", "")
        shared["code"], shared["id"] = party["code"], party["id"]
        app = server.make_app(store, Echo())
        app[server.PORT]["port"] = port
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()
        if internet:
            app[server.INTERNET].start(port, server.party_codes(store))
            links = [app[server.INTERNET].link, *app[server.INTERNET].beacons.values()]
            while any(link.status != "on" for link in links):
                await asyncio.sleep(0.5)
        ready.set()
        await asyncio.Event().wait()

    threading.Thread(target=lambda: asyncio.run(main()), daemon=True).start()
    if not ready.wait(60):
        raise SystemExit("Сервер не запустился")
    return shared

def master(shared: dict, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{shared['port']}{path}", json.dumps(body).encode(),
        {"Authorization": f"Bearer {shared['key']}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def launch() -> None:
    adb("shell", "am", "force-stop", PACKAGE)
    adb("shell", "am", "start", "-W", "-n", f"{PACKAGE}/.MainActivity")


adb("install", "-r", APK)
launch()
wait_for("Введите код партии")
shot("1-первый-экран")
type_code("ABC234")
wait_for("Партия не нашлась")

# Партия рядом: телефон находит компьютер по коду в той же сети.
near = run_server(8000, internet=False)
master(near, f"/api/m/sessions/{near['id']}/npcs", {"name": "Борин", "role": "трактирщик", "visible": True})
launch()
wait_for("Введите код партии")
type_code(near["code"])
wait_for("Имя вашего героя")
wait_for("Серая Гавань")
type_on_page(1, "Anna")
shot("2-вход")
scroll_down()  # кнопка может быть ниже края экрана
tap(wait_for("Войти в партию"))
tap(wait_for("трактирщик"))
wait_for("вас слушает")
type_on_page(0, "Hello")
tap(wait_for("Отправить"))
wait_for("пять серебряных")
shot("3-разговор")

# Вход сохраняется после перезапуска.
launch()
tap(wait_for("Вернуться: Серая Гавань"))
wait_for("Anna")
shot("4-вернулись")

# Сканер открывается и просит навести камеру.
adb("shell", "pm", "grant", PACKAGE, "android.permission.CAMERA")
launch()
tap(wait_for("Сканировать QR-код"))
wait_for("Наведите камеру")
shot("5-сканер")

# Партия далеко: в сети её нет, телефон вычисляет адрес маяка из кода и заходит через интернет.
far = run_server(8123, internet=True)
launch()
wait_for("Введите код партии")
type_code(far["code"])
wait_for("Имя вашего героя")
wait_for("Дальний Берег")
shot("6-через-интернет")
print("apk работает")