"""Готовит локальный ИИ без участия человека: находит, запускает или скачивает Ollama, потом модель.

Своя копия Ollama лежит в папке данных приложения и ничего не меняет в Windows: ни автозапуска,
ни записей в системе. Если Ollama уже установлена, используется она. Модели общие с ней.
"""

import asyncio
import ctypes
import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

import llm

log = logging.getLogger("npc")

OLLAMA_VERSION = "0.40.25"
OLLAMA_ZIP = f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_VERSION}/ollama-windows-amd64.zip"
OLLAMA_SHA256 = "200af8fb0c11526e1f35fff6302edd18908e571da77d30a228eeed49a73b0ec1"
KNOWN_SIZES = {"qwen3.5:9b": 6_600_000_000}  # чтобы сразу показать полный размер, пока Ollama его не сообщила

GB = 1_000_000_000
PROGRAM_SPACE = 6 * GB  # архив и распакованная программа вместе
ATTEMPTS = 6
RETRY_PAUSE = 5
CHUNK = 1 << 20

# report(kind, title, detail, fraction): kind - loading или progress
Report = Callable[..., None]


class SetupError(Exception):
    """ИИ подготовить не удалось; текст показывается мастеру."""


def gigabytes(size: float) -> str:
    return f"{size / GB:.1f}".replace(".", ",")


def need_space(folder: Path, size: float) -> None:
    free = shutil.disk_usage(folder).free
    if free < size:
        raise SetupError(
            f"Не хватает места: нужно {gigabytes(size)} ГБ, на диске {folder.anchor} свободно {gigabytes(free)} ГБ."
        )


def spawn_outside_exe(command: list[str], env: dict) -> subprocess.Popen:
    """Запускает чужую программу так, чтобы она не искала свои библиотеки внутри нашего exe."""
    inside = getattr(sys, "_MEIPASS", None)
    if inside:
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        return subprocess.Popen(
            command, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    finally:
        if inside:
            ctypes.windll.kernel32.SetDllDirectoryW(inside)


class AISetup:
    def __init__(self, folder: Path, report: Report):
        self.folder = folder
        self.report = report
        self.process: subprocess.Popen | None = None

    async def prepare(self, provider: llm.Ollama) -> None:
        """После возврата модель скачана и Ollama отвечает."""
        if not provider.model:
            raise SetupError("Не выбрана модель: укажите её в настройках ИИ.")
        if not await self._answers(provider.url):
            await self._start_program(provider.url)
        if not await self._has_model(provider):
            await self._pull(provider)

    def close(self) -> None:
        """Останавливает Ollama, только если её запускали мы."""
        if self.process and self.process.poll() is None:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(self.process.pid)], creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        self.process = None

    # --- программа ---
    @staticmethod
    async def _answers(url: str) -> bool:
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as http,
                http.get(f"{url}/api/version") as response,
            ):
                return response.status == 200
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return False

    def find_program(self) -> Path | None:
        installed = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        on_path = shutil.which("ollama")
        for candidate in (installed, Path(on_path) if on_path else None, self.folder / "ollama" / "ollama.exe"):
            if candidate and candidate.is_file():
                return candidate
        return None

    async def _start_program(self, url: str) -> None:
        address = urlsplit(url)
        if address.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise SetupError(f"Ollama не отвечает по адресу {url}. Проверьте тот компьютер или адрес в настройках ИИ.")
        program = self.find_program()
        if not program:
            await self._download_program()
            program = self.folder / "ollama" / "ollama.exe"
        self.report("loading", "Запускаем ИИ…", "")
        proxy = urllib.request.getproxies().get("https")
        env = {
            **os.environ, "OLLAMA_HOST": f"{address.hostname}:{address.port or 11434}",
            # Ollama не читает настройки прокси Windows, передаём их сами.
            **({"HTTPS_PROXY": proxy, "NO_PROXY": "127.0.0.1,localhost"} if proxy else {}),
        }
        self.close()
        self.process = spawn_outside_exe([str(program), "serve"], env)
        for _ in range(60):
            if await self._answers(url):
                return
            if self.process.poll() is not None:
                break
            await asyncio.sleep(1)
        raise SetupError("Ollama не запустилась. Перезагрузите компьютер и попробуйте снова.")

    async def _download_program(self) -> None:
        if platform.machine().upper() not in ("AMD64", "X86_64") or sys.platform != "win32":
            raise SetupError("Для этого компьютера установите Ollama сами с ollama.com.")
        archive = self.folder / f"ollama-{OLLAMA_VERSION}.zip.part"
        done = archive.stat().st_size if archive.exists() else 0
        need_space(self.folder, PROGRAM_SPACE - done)
        await self._retry(lambda: self._fetch(OLLAMA_ZIP, archive))
        self.report("loading", "Распаковываем ИИ…", "Шаг 1 из 2 почти готов.")
        await asyncio.to_thread(self._unpack, archive)

    async def _retry(self, action) -> None:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                await action()
                return
            except (aiohttp.ClientError, TimeoutError) as error:
                log.warning("Загрузка прервалась (%s из %s): %r", attempt, ATTEMPTS, error)
                if attempt == ATTEMPTS:
                    raise SetupError(
                        "Не удаётся скачать ИИ. Проверьте интернет и повторите: загрузка продолжится с того же места."
                    ) from error
                await asyncio.sleep(RETRY_PAUSE)

    async def _fetch(self, url: str, target: Path) -> None:
        done = target.stat().st_size if target.exists() else 0
        timeout = aiohttp.ClientTimeout(total=None, connect=30, sock_read=60)
        async with (
            aiohttp.ClientSession(timeout=timeout, trust_env=True) as http,
            http.get(url, headers={"Range": f"bytes={done}-"} if done else {}) as response,
        ):
            if response.status == 416:  # файл уже скачан целиком
                return
            response.raise_for_status()
            if response.status != 206:
                done = 0  # сервер отдаёт файл сначала
            total = done + (response.content_length or 0)
            with open(target, "ab" if done else "wb") as file:
                async for piece in response.content.iter_chunked(CHUNK):
                    file.write(piece)
                    done += len(piece)
                    self._show(1, "программа", done, total)

    def _unpack(self, archive: Path) -> None:
        digest = hashlib.sha256()
        with open(archive, "rb") as file:
            while piece := file.read(CHUNK):
                digest.update(piece)
        if digest.hexdigest() != OLLAMA_SHA256:
            archive.unlink()
            raise SetupError("Файл скачался с ошибкой. Повторите загрузку.")
        fresh = self.folder / "ollama.new"
        shutil.rmtree(fresh, ignore_errors=True)
        with zipfile.ZipFile(archive) as package:
            package.extractall(fresh)
        shutil.rmtree(self.folder / "ollama", ignore_errors=True)
        fresh.rename(self.folder / "ollama")
        archive.unlink()

    # --- модель ---
    @staticmethod
    async def _has_model(provider: llm.Ollama) -> bool:
        names = await provider.models()
        return provider.model in names or f"{provider.model}:latest" in names

    async def _pull(self, provider: llm.Ollama) -> None:
        size = KNOWN_SIZES.get(provider.model, 0)
        if size:
            need_space(Path(os.environ.get("OLLAMA_MODELS") or Path.home()), size + GB)
        self._show(2, "модель", 0, size)
        await self._retry(lambda: self._pull_once(provider, size))

    async def _pull_once(self, provider: llm.Ollama, expected: int) -> None:
        layers: dict[str, tuple[int, int]] = {}
        timeout = aiohttp.ClientTimeout(total=None, connect=10, sock_read=180)
        async with (
            aiohttp.ClientSession(timeout=timeout) as http,
            http.post(f"{provider.url}/api/pull", json={"model": provider.model}) as response,
        ):
            async for line in response.content:
                if not line.strip():
                    continue
                event = json.loads(line)
                if error := event.get("error"):
                    raise self._explain(error, provider.model)
                if event.get("total"):
                    layers[event.get("digest", "")] = (event.get("completed", 0), event["total"])
                    done = sum(layer[0] for layer in layers.values())
                    total = sum(layer[1] for layer in layers.values())
                    self._show(2, "модель", done, max(total, expected))
                elif event.get("status") == "success":
                    return
        raise aiohttp.ClientPayloadError("Ollama оборвала загрузку")

    @staticmethod
    def _explain(error: str, model: str) -> Exception:
        if "non-public" in error:
            return SetupError(
                "Загрузке мешает VPN. Выключите его и нажмите «Повторить». Когда ИИ скачается, VPN можно включить снова."
            )
        if "does not exist" in error or "not found" in error:
            return SetupError(f"Модели {model} нет на ollama.com. Проверьте название в настройках ИИ.")
        if "newer version" in error or "requires" in error:
            return SetupError("Установленная Ollama устарела для этой модели. Обновите её с ollama.com и повторите.")
        if "space" in error:
            return SetupError("На диске кончилось место. Освободите его и нажмите «Повторить».")
        return aiohttp.ClientError(error)  # сеть: попробуем ещё раз

    _last_shown = 0.0

    def _show(self, step: int, what: str, done: int, total: int) -> None:
        now = time.monotonic()
        if done and done < total and now - self._last_shown < 0.5:
            return
        self._last_shown = now if done else 0.0
        amount = f": {gigabytes(done)} из {gigabytes(total)} ГБ" if total else "…"
        self.report(
            "progress", f"Скачиваем ИИ{amount}",
            f"Шаг {step} из 2, {what}. Это нужно один раз. Персонажей можно готовить уже сейчас.",
            fraction=min(done / total, 1) if total else 0,
        )
