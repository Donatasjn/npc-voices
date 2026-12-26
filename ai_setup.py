"""Готовит локальный ИИ без участия человека: находит, запускает или скачивает Ollama, потом модель.

Своя копия Ollama лежит в папке данных приложения и ничего не меняет в Windows: ни автозапуска,
ни записей в системе. Если Ollama уже установлена, используется она. Модели общие с ней.
"""

import asyncio
import ctypes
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

import downloads
import llm
from downloads import GB, SetupError, gigabytes, need_space

log = logging.getLogger("npc")

OLLAMA_VERSION = "0.40.25"
OLLAMA_ZIP = f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_VERSION}/ollama-windows-amd64.zip"
OLLAMA_SHA256 = "200af8fb0c11526e1f35fff6302edd18908e571da77d30a228eeed49a73b0ec1"
PROGRAM_SIZE = 1_700_000_000
KNOWN_SIZES = {"qwen3.5:9b": 6_600_000_000}  # чтобы сразу показать полный размер, пока Ollama его не сообщила

PROGRAM_SPACE = 6 * GB  # архив и распакованная программа вместе

# report(kind, title, detail, fraction): kind - loading или progress
Report = Callable[..., None]


def spawn_outside_exe(command: list[str], env: dict) -> subprocess.Popen:
    """Запускает чужую программу так, чтобы она не искала свои библиотеки внутри нашего exe."""
    inside = getattr(sys, "_MEIPASS", None)  # папка, куда распаковался exe
    if inside:
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        process = subprocess.Popen(
            command, env=env, creationflags=downloads.NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        downloads.tie_to_us(process.pid)
        return process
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

    def installed(self, provider: llm.Ollama) -> bool:
        """Скачаны ли программа и модель. Отвечает сразу: смотрит на диск и ничего не запускает."""
        name, _, tag = provider.model.partition(":")
        models = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")
        place = f"{name if '/' in name else 'library/' + name}/{tag or 'latest'}"
        return bool(self.find_program()) and any(models.glob(f"manifests*/*/{place}"))

    def close(self) -> None:
        """Останавливает Ollama, только если её запускали мы."""
        if self.process and self.process.poll() is None:
            downloads.kill_tree(self.process.pid)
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
        await downloads.with_retries(
            lambda: downloads.fetch(OLLAMA_ZIP, archive, lambda got, total: self._show(1, "программа", got, total))
        )
        self.report("loading", "Распаковываем ИИ…", "Шаг 1 из 2 почти готов.")
        await asyncio.to_thread(self._unpack, archive)

    def _unpack(self, archive: Path) -> None:
        downloads.check_sum(archive, OLLAMA_SHA256)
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
        await downloads.with_retries(lambda: self._pull_once(provider, size))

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
            f"Шаг {step} из 2, {what}. Это нужно один раз, персонажей можно готовить уже сейчас.",
            fraction=min(done / total, 1) if total else 0,
        )


class AIKeeper:
    """Знает, готов ли ИИ, и готовит его по просьбе мастера. Игрокам ИИ на их устройствах не нужен."""

    def __init__(self, folder: Path, current_provider: Callable[[], object]):
        self.setup = AISetup(folder, self._report)
        self.current_provider = current_provider
        # installed, missing, cloud - итог проверки; loading, progress, ready, problem - подготовка.
        self.state = {"status": "missing", "title": "", "detail": "", "fraction": 0}
        self._task: asyncio.Task | None = None
        self.check()

    def _report(self, status: str, title: str, detail: str = "", fraction: float = 0) -> None:
        self.state = {"status": status, "title": title, "detail": detail, "fraction": fraction}

    def check(self) -> None:
        provider = self.current_provider()
        if not isinstance(provider, llm.Ollama):
            self._report("cloud", "ИИ работает через интернет")
        elif self.setup.installed(provider):
            self._report("installed", "ИИ установлен")
        else:
            size = gigabytes(KNOWN_SIZES.get(provider.model, 0) + (0 if self.setup.find_program() else PROGRAM_SIZE))
            self._report("missing", "ИИ ещё не скачан", f"Скачается сам, когда вы откроете мастерскую: {size} ГБ, один раз.")

    def start(self, again: bool = False) -> None:
        """again - начать заново: сменились настройки или мастер нажал «Повторить»."""
        if self._task and not again and self.state["status"] != "problem":
            return
        if self._task:
            self._task.cancel()
        self._task = asyncio.create_task(self._prepare(self._task))

    async def _prepare(self, previous: asyncio.Task | None) -> None:
        if previous:
            await asyncio.gather(previous, return_exceptions=True)
        provider = self.current_provider()
        try:
            if isinstance(provider, llm.Ollama):
                self._report("loading", "Готовим ИИ…")
                await self.setup.prepare(provider)
                self._report("loading", "Будим ИИ…", "Модель загружается в видеокарту, это до двух минут.")
                await provider.warm_up()
            self._report("ready", "ИИ готов")
        except SetupError as error:
            self._report("problem", "ИИ не готов", str(error))
        except llm.LLMError as error:
            self._report("problem", "ИИ не готов", error.for_master)
        except Exception:
            log.exception("Сбой при подготовке ИИ")
            self._report("problem", "ИИ не готов", "Внутренняя ошибка, подробности в log.txt.")

    async def close(self) -> None:
        used = self._task is not None
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        provider = self.current_provider()
        if used and isinstance(provider, llm.Ollama):
            await provider.unload()
        self.setup.close()