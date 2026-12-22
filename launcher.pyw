"""Окно запуска: ставит библиотеки, держит сервер и открывает мастерскую.

Работает на обычном Python без библиотек, поэтому открывается сразу, даже в первый раз.
Из этого же файла собирается NPC-Voices.exe: в нём библиотеки уже внутри, а сервер - тот же exe с ключом --server.
"""

import ctypes
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk

FROZEN = getattr(sys, "frozen", False)  # запущены как exe
APP = Path(__file__).resolve().parent
HOME = Path(os.environ.get("NPC_DATA_DIR") or Path.home() / ".npc-voices")
VENV_PYTHON = HOME / "venv" / "Scripts" / "python.exe"
INSTALLED = HOME / "installed.txt"
ICON = APP / "static" / "icon.ico"
TITLE = "Голоса NPC"
LOCK_PORT = 47653  # занят, пока окно открыто: второй щелчок по иконке попадёт сюда
OLLAMA_PORT = 11434
NO_WINDOW = subprocess.CREATE_NO_WINDOW

BG, SURFACE, TEXT, MUTED = "#101614", "#222c28", "#e6ece8", "#a3b1aa"
ACCENT, ON_ACCENT, BAD = "#e3a94f", "#1d1505", "#f3a9a1"


class SetupError(Exception):
    """Приложение не запустилось; текст показывается в окне."""


def quiet_run(*command: str) -> bool:
    return subprocess.run(
        command, cwd=APP, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode == 0


def prepare(say) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    if FROZEN:
        return
    wanted = (APP / "requirements.txt").read_text("utf-8")
    if VENV_PYTHON.exists() and INSTALLED.exists() and INSTALLED.read_text("utf-8") == wanted:
        return
    say("Первый запуск: готовим приложение", "Скачиваем библиотеки, это займёт пару минут.")
    python = Path(sys.base_prefix) / "python.exe"
    if not VENV_PYTHON.exists() and not quiet_run(str(python), "-m", "venv", str(HOME / "venv")):
        raise SetupError("Не удалось подготовить Python. Переустановите его с python.org и повторите.")
    if not quiet_run(
        str(VENV_PYTHON), "-m", "pip", "install", "-q", "--no-cache-dir", "--disable-pip-version-check",
        "-r", "requirements.txt",
    ):
        raise SetupError("Не удалось скачать библиотеки. Проверьте интернет и повторите.")
    INSTALLED.write_text(wanted, "utf-8")


def start_ollama() -> subprocess.Popen | None:
    """Ollama обычно запускается вместе с Windows. Если её закрыли, поднимаем сами."""
    program = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", OLLAMA_PORT)) == 0 or not program.exists():
            return None
    return subprocess.Popen(
        [str(program), "serve"], creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def open_workshop(url: str) -> None:
    """Edge умеет показать страницу отдельным окном без вкладок. Нет Edge - откроется обычный браузер."""
    if os.environ.get("NPC_NO_BROWSER"):
        return
    for root in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        edge = Path(root or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if edge.exists():
            subprocess.Popen([str(edge), f"--app={url}"])
            return
    webbrowser.open(url)


class Backend:
    """Подготовка и сервер в фоновом потоке. Окну сообщает о событиях через очередь."""

    def __init__(self, events: queue.Queue):
        self.events = events
        self.server: subprocess.Popen | None = None
        self.ollama: subprocess.Popen | None = None
        self.stopping = False

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _say(self, title: str, detail: str) -> None:
        self.events.put({"kind": "loading", "title": title, "detail": detail})

    def _run(self) -> None:
        try:
            self._say("Запускаем…", "")
            prepare(self._say)
            self.ollama = self.ollama or start_ollama()
            environment = {
                **os.environ, "NPC_LAUNCHER": "1", "PYTHONUTF8": "1",
                "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1",
            }
            with open(HOME / "log.txt", "w", encoding="utf-8") as log:
                self.server = subprocess.Popen(
                    [sys.executable, "--server"] if FROZEN else [str(VENV_PYTHON), "server.py"],
                    cwd=HOME if FROZEN else APP, env=environment, creationflags=NO_WINDOW,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, encoding="utf-8",
                )
                if self.stopping:
                    self.server.stdin.close()
                for line in self.server.stdout:
                    try:
                        self.events.put(json.loads(line))
                    except ValueError:
                        log.write(line)
                self.server.wait()
            if not self.stopping:
                raise SetupError(f"Приложение остановилось. Подробности в файле {HOME / 'log.txt'}")
        except SetupError as error:
            self.events.put({"kind": "failed", "title": "Не получилось запустить", "detail": str(error)})
        except OSError as error:
            self.events.put({"kind": "failed", "title": "Не получилось запустить", "detail": str(error)})

    def stop(self) -> None:
        """Сервер завершается сам, когда закрывается его ввод: успевает освободить видеокарту."""
        self.stopping = True
        if self.server and self.server.poll() is None:
            try:
                self.server.stdin.close()
                self.server.wait(timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                self.server.kill()
        if self.ollama and self.ollama.poll() is None:
            quiet_run("taskkill", "/T", "/F", "/PID", str(self.ollama.pid))


class Window:
    def __init__(self, lock: socket.socket):
        self.events: queue.Queue = queue.Queue()
        self.backend = Backend(self.events)
        self.url = ""

        self.root = root = tk.Tk()
        root.title(TITLE)
        root.configure(bg=BG, padx=24, pady=20)
        root.resizable(False, False)
        if ICON.exists():
            root.iconbitmap(default=str(ICON))
        root.protocol("WM_DELETE_WINDOW", self.quit)

        self.title = tk.Label(root, bg=BG, fg=TEXT, font=("Georgia", 15, "bold"), anchor="w", justify="left", wraplength=380)
        self.detail = tk.Label(root, bg=BG, fg=MUTED, font=("Segoe UI", 11), anchor="w", justify="left", wraplength=380)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Npc.Horizontal.TProgressbar", background=ACCENT, troughcolor=SURFACE, bordercolor=BG,
                        lightcolor=ACCENT, darkcolor=ACCENT)
        self.bar = ttk.Progressbar(root, mode="indeterminate", length=380, style="Npc.Horizontal.TProgressbar")
        buttons = tk.Frame(root, bg=BG)
        self.main = self._button(buttons, "Открыть мастерскую", self.main_action, ACCENT, ON_ACCENT)
        self.exit = self._button(buttons, "Остановить и выйти", self.quit, SURFACE, TEXT)

        self.title.grid(sticky="w")
        self.detail.grid(sticky="w", pady=(4, 14))
        self.bar.grid(sticky="we")
        buttons.grid(sticky="we", pady=(16, 0))
        self.main.pack(side="left", padx=(0, 12))
        self.exit.pack(side="right")
        root.columnconfigure(0, minsize=380)

        threading.Thread(target=self._listen, args=(lock,), daemon=True).start()
        self.backend.start()
        self._drain()

    @staticmethod
    def _button(parent: tk.Widget, text: str, command, background: str, color: str) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command, bg=background, fg=color, activebackground=background,
            activeforeground=color, disabledforeground=MUTED, relief="flat", bd=0, padx=16, pady=8,
            font=("Segoe UI", 11, "bold"), cursor="hand2",
        )

    def _listen(self, lock: socket.socket) -> None:
        while True:
            try:
                lock.accept()[0].close()
            except OSError:
                return
            self.events.put({"kind": "show"})

    def _drain(self) -> None:
        while not self.events.empty():
            self._handle(self.events.get())
        self.root.after(100, self._drain)

    def _handle(self, event: dict) -> None:
        kind = event["kind"]
        if kind == "show":
            self.root.deiconify()
            self.root.lift()
            if self.url:
                open_workshop(self.url)
            return
        if kind == "started":
            self.url = event["url"]
            open_workshop(self.url)
        if kind == "failed":
            self.url = ""
        self.title.configure(text=event["title"], fg=BAD if kind in ("failed", "problem") else TEXT)
        self.detail.configure(text=event["detail"])
        self.main.configure(
            text="Запустить снова" if kind == "failed" else "Открыть мастерскую",
        )
        self._enable(bool(self.url) or kind == "failed")
        if kind in ("loading", "started"):
            self.bar.grid()
            self.bar.start(12)
        else:
            self.bar.stop()
            self.bar.grid_remove()

    def _enable(self, on: bool) -> None:
        self.main.configure(state="normal" if on else "disabled", bg=ACCENT if on else SURFACE)

    def main_action(self) -> None:
        if self.url:
            open_workshop(self.url)
        else:
            self.backend.start()

    def quit(self) -> None:
        self.title.configure(text="Останавливаем…", fg=TEXT)
        self.detail.configure(text="")
        self._enable(False)
        self.exit.configure(state="disabled")
        self.root.update()
        self.backend.stop()
        self.root.destroy()


def main() -> None:
    if sys.argv[1:] == ["--server"]:
        import server
        server.main()
        return
    if FROZEN:
        # Иначе Ollama и браузер, запущенные отсюда, искали бы библиотеки внутри exe.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        # Приложение уже открыто: просим то окно показаться.
        with socket.socket() as other:
            other.settimeout(2)
            other.connect_ex(("127.0.0.1", LOCK_PORT))
        return
    lock.listen()
    # Своя иконка на панели задач вместо иконки Python и чёткий текст на экранах с масштабом.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("npc.voices")
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    Window(lock).root.mainloop()


if __name__ == "__main__":
    main()
