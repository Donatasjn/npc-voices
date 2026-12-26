"""Запуск из исходников: один раз ставит библиотеки и открывает программу (app.py).

Работает на обычном Python без библиотек. Окошко появляется, только пока идёт установка.
Готовый NPC-Voices.exe собирается прямо из app.py, ему этот файл не нужен.
"""

import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

APP = Path(__file__).resolve().parent
HOME = Path(os.environ.get("NPC_DATA_DIR") or Path.home() / ".npc-voices")
SCRIPTS = HOME / "venv" / "Scripts"
INSTALLED = HOME / "installed.txt"
TITLE = "Голоса NPC"


def wanted() -> str:
    return (APP / "requirements.txt").read_text("utf-8")


def ready() -> bool:
    return (SCRIPTS / "pythonw.exe").exists() and INSTALLED.exists() and INSTALLED.read_text("utf-8") == wanted()


def quiet_run(*command: str) -> bool:
    return subprocess.run(
        command, cwd=APP, creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode == 0


def install() -> str:
    """Возвращает текст ошибки или пустую строку."""
    HOME.mkdir(parents=True, exist_ok=True)
    if not (SCRIPTS / "python.exe").exists():
        if not quiet_run(str(Path(sys.base_prefix) / "python.exe"), "-m", "venv", str(HOME / "venv")):
            return "Не удалось подготовить Python. Переустановите его с python.org и повторите."
    if not quiet_run(
        str(SCRIPTS / "python.exe"), "-m", "pip", "install", "-q", "--no-cache-dir", "--disable-pip-version-check",
        "-r", "requirements.txt",
    ):
        return "Не удалось скачать библиотеки. Проверьте интернет и повторите."
    INSTALLED.write_text(wanted(), "utf-8")
    return ""


def install_with_window() -> str:
    root = tk.Tk()
    root.title(TITLE)
    root.configure(bg="#101614", padx=28, pady=24)
    root.resizable(False, False)
    root.iconbitmap(default=str(APP / "static" / "icon.ico"))
    tk.Label(root, text="Готовим программу", bg="#101614", fg="#e6ece8", font=("Georgia", 15, "bold")).pack(anchor="w")
    tk.Label(root, text="Скачиваем библиотеки, это нужно один раз.", bg="#101614", fg="#a3b1aa",
             font=("Segoe UI", 11)).pack(anchor="w", pady=(4, 14))
    bar = ttk.Progressbar(root, mode="indeterminate", length=360)
    bar.pack()
    bar.start(12)
    result = []
    worker = threading.Thread(target=lambda: result.append(install()), daemon=True)
    worker.start()

    def watch() -> None:
        if worker.is_alive():
            root.after(150, watch)
        else:
            root.destroy()

    watch()
    root.mainloop()
    return result[0] if result else "Установка прервана."


def main() -> None:
    if not ready():
        if error := install_with_window():
            tk.Tk().withdraw()
            messagebox.showerror(TITLE, error)
            return
    subprocess.Popen(
        [str(SCRIPTS / "pythonw.exe"), "app.py"], cwd=APP, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    )


if __name__ == "__main__":
    main()
