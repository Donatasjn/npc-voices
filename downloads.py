"""Общее для программ, которые приложение скачивает и запускает само."""

import asyncio
import ctypes
import hashlib
import logging
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import aiohttp

log = logging.getLogger("npc")

GB = 1_000_000_000
ATTEMPTS = 6
RETRY_PAUSE = 5
CHUNK = 1 << 20
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class SetupError(Exception):
    """Подготовить программу не удалось; текст показывается мастеру."""


def gigabytes(size: float) -> str:
    return f"{size / GB:.1f}".replace(".", ",")


def need_space(folder: Path, size: float) -> None:
    free = shutil.disk_usage(folder).free
    if free < size:
        raise SetupError(
            f"Не хватает места: нужно {gigabytes(size)} ГБ, на диске {folder.anchor} свободно {gigabytes(free)} ГБ."
        )


async def with_retries(action: Callable[[], Awaitable[None]]) -> None:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            await action()
            return
        except (aiohttp.ClientError, TimeoutError) as error:
            log.warning("Загрузка прервалась (%s из %s): %r", attempt, ATTEMPTS, error)
            if attempt == ATTEMPTS:
                raise SetupError(
                    "Загрузка не удаётся. Проверьте интернет и повторите: она продолжится с того же места."
                ) from error
            await asyncio.sleep(RETRY_PAUSE)


async def fetch(url: str, target: Path, show: Callable[[int, int], None] = lambda done, total: None) -> None:
    """Скачивает файл, продолжая с того места, где остановились."""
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
                show(done, total)


def check_sum(file: Path, expected: str) -> None:
    """Не тот файл удаляет: запускать его нельзя, а продолжать загрузку с него бессмысленно."""
    with open(file, "rb") as opened:
        actual = hashlib.file_digest(opened, "sha256").hexdigest()
    if actual != expected:
        file.unlink()
        raise SetupError("Файл скачался с ошибкой. Повторите загрузку.")


_job = None


def tie_to_us(pid: int) -> None:
    """Просит Windows закрыть программу вместе с нашей, даже если нашу завершат силой."""
    global _job
    if sys.platform != "win32":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.OpenProcess.restype = ctypes.c_void_p
    if _job is None:
        _job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: заполняем только флаги KILL_ON_JOB_CLOSE.
        limits = (ctypes.c_byte * (144 if sys.maxsize > 2**32 else 112))()
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000
        kernel.SetInformationJobObject(_job, 9, limits, len(limits))
    process = kernel.OpenProcess(0x0101, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    if process:
        kernel.AssignProcessToJobObject(_job, ctypes.c_void_p(process))
        kernel.CloseHandle(ctypes.c_void_p(process))


def kill_tree(pid: int) -> None:
    subprocess.run(
        ["taskkill", "/T", "/F", "/PID", str(pid)], creationflags=NO_WINDOW,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
