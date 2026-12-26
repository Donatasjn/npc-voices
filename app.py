"""Единственное окно программы: внутри него и вход игрока, и мастерская.

Сервер живёт в этом же процессе, поэтому окно закрыли - игра закончилась, ничего лишнего не остаётся.
"""

import asyncio
import ctypes
import logging
import os
import socket
import sys
import threading
import time
import webbrowser

import webview

import server

TITLE = "Голоса NPC"
LOCK_PORT = 47653  # занят, пока окно открыто: второй запуск просто покажет его
WEBVIEW2 = r"\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
QUIT_QUESTION = "Игроки сейчас в игре. Если закрыть программу, связь с ними прервётся. Закрыть?"
SPLASH = """<!doctype html><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:grid;place-items:center;background:#101614;color:#a3b1aa;font:18px Georgia,serif}
</style><body>Голоса NPC</body>"""

log = logging.getLogger("npc")


class Backend(threading.Thread):
    """Сервер в фоновом потоке."""

    def __init__(self):
        super().__init__(daemon=True)
        self.started = threading.Event()
        self.url = ""
        self.error = ""
        self.app = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None

    def run(self) -> None:
        try:
            asyncio.run(self._serve())
        except Exception as error:
            log.exception("Сервер остановился")
            self.error = str(error) or "Подробности в файле log.txt."
        finally:
            self.started.set()

    async def _serve(self) -> None:
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()

        def ready(app, url: str) -> None:
            self.app, self.url = app, url
            self.started.set()

        await server.serve(ready, self._stop)

    def stop(self) -> None:
        if self._loop and self.is_alive():
            self._loop.call_soon_threadsafe(self._stop.set)
            self.join(10)

    def players_online(self) -> bool:
        return bool(self.app) and time.monotonic() - self.app[server.SEEN]["player"] < 60


def show_message(text: str, icon: int = 0x10) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, icon)


def has_webview2() -> bool:
    """Есть ли в Windows компонент, который рисует страницы внутри окна."""
    import winreg
    for root, prefix in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"),
                         (winreg.HKEY_CURRENT_USER, "Software")):
        try:
            with winreg.OpenKey(root, prefix + WEBVIEW2) as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


def set_icon() -> None:
    """Из исходников окно запускает Python, поэтому иконку ставим сами. У exe она своя."""
    user = ctypes.windll.user32
    user.FindWindowW.restype = user.LoadImageW.restype = ctypes.c_void_p
    handle = user.FindWindowW(None, TITLE)
    if handle:
        for kind, size in ((0, 16), (1, 32)):
            image = user.LoadImageW(None, str(server.STATIC / "icon.ico"), 1, size, size, 0x10)
            user.SendMessageW(ctypes.c_void_p(handle), 0x80, kind, ctypes.c_void_p(image))


def run_window(backend: Backend, lock: socket.socket) -> None:
    webview.settings["ALLOW_DOWNLOADS"] = True  # «Скачать файл» в карточке персонажа
    window = webview.create_window(
        TITLE, html=SPLASH, width=1180, height=820, min_size=(380, 560), background_color="#101614", text_select=True
    )

    def answer_second_launch() -> None:
        while True:
            try:
                lock.accept()[0].close()
            except OSError:
                return
            window.restore()
            window.show()

    def follow() -> None:
        window.events.shown.wait(20)
        set_icon()
        backend.started.wait()
        if backend.error or not backend.url:
            window.destroy()
            return
        window.load_url(backend.url)
        threading.Thread(target=answer_second_launch, daemon=True).start()
        while backend.is_alive():
            window.confirm_close = backend.players_online()
            time.sleep(3)

    webview.start(
        lambda: threading.Thread(target=follow, daemon=True).start(),
        gui="edgechromium", private_mode=False, storage_path=str(server.DATA_DIR / "window"),
        localization={"global.quitConfirmation": QUIT_QUESTION, "global.ok": "Закрыть", "global.cancel": "Остаться"},
    )


def main() -> None:
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        with socket.socket() as other:
            other.settimeout(2)
            other.connect_ex(("127.0.0.1", LOCK_PORT))
        return
    lock.listen()
    server.DATA_DIR.mkdir(parents=True, exist_ok=True)
    # У программы без консоли нет вывода, ошибки складываем в файл.
    sys.stdout = sys.stderr = open(server.DATA_DIR / "log.txt", "w", encoding="utf-8", buffering=1)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", datefmt="%H:%M", stream=sys.stderr)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("npc.voices")

    backend = Backend()
    backend.start()
    if os.environ.get("NPC_NO_WINDOW"):  # для автоматической проверки
        backend.join()
    elif has_webview2():
        run_window(backend, lock)
        lock.close()  # пока мы доделываем дела, программу уже можно открыть снова
    else:
        backend.started.wait()
        if backend.url:
            webbrowser.open(backend.url)
            show_message("Программа открылась в браузере. Когда закончите играть, нажмите ОК, чтобы её остановить.", 0x40)
    backend.stop()
    if backend.error:
        show_message(f"Программа не запустилась.\n\n{backend.error}")


if __name__ == "__main__":
    main()
