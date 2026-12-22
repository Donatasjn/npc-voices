"""Постоянная ссылка https://….srv.us, по которой игроки заходят из любой точки мира.

Связь держит ssh, встроенный в Windows: он сам соединяется с сервисом srv.us, роутер настраивать не нужно.
Адрес вычисляется из ключа, который лежит в папке данных, поэтому каждый раз получается тем же самым.
"""

import asyncio
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

import downloads
from downloads import SetupError

log = logging.getLogger("npc")

SERVICE = "srv.us"
# Имя пользователя указано явно, иначе ssh отправил бы сервису имя учётной записи Windows.
LOGIN = f"npc@{SERVICE}"
KEY = "internet_key"
CONNECT_SECONDS = 25
FIRST_ATTEMPTS = 3
RECONNECT_PAUSE = 3
ADDRESS = re.compile(rf"https://[a-z0-9-]+\.{re.escape(SERVICE)}")


def find_tool(name: str) -> str:
    built_in = Path(os.environ.get("SystemRoot", "")) / "System32" / "OpenSSH" / f"{name}.exe"
    found = str(built_in) if built_in.is_file() else shutil.which(name)
    if not found:
        raise SetupError(
            "В Windows не хватает компонента «Клиент OpenSSH». Добавьте его: "
            "Параметры, Приложения, Дополнительные компоненты."
        )
    return found


class Tunnel:
    def __init__(self, folder: Path):
        self.folder = folder
        self.status = "off"  # off, starting, on, problem
        self.url = ""
        self.detail = ""
        self._task: asyncio.Task | None = None
        self._process: asyncio.subprocess.Process | None = None

    def view(self) -> dict:
        return {"status": self.status, "url": self.url, "detail": self.detail}

    def start(self, port: int) -> None:
        if self.status in ("starting", "on"):
            return
        self.status, self.url, self.detail = "starting", "", "Создаём ссылку…"
        self._task = asyncio.create_task(self._run(port))

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        self._kill()
        self.status, self.url, self.detail = "off", "", ""

    def _kill(self) -> None:
        if self._process and self._process.returncode is None:
            downloads.kill_tree(self._process.pid)
        self._process = None

    async def _run(self, port: int) -> None:
        """Держит связь, пока не попросят остановиться. После обрыва адрес остаётся прежним."""
        failures = 0
        try:
            await self._make_key()
            while True:
                try:
                    self.url = await asyncio.wait_for(self._connect(port), CONNECT_SECONDS)
                    self.status, self.detail, failures = "on", "", 0
                    async for _ in self._process.stdout:  # закончится вместе со связью
                        pass
                except (SetupError, TimeoutError) as error:
                    failures += 1
                    if self.status == "starting" and failures >= FIRST_ATTEMPTS:
                        raise SetupError(
                            "Не удаётся соединиться с сервисом srv.us. Проверьте интернет. "
                            "Если включён VPN, выключите его и повторите."
                        ) from error
                self._kill()
                if self.status == "on":
                    self.detail = "Связь прервалась, восстанавливаем. Ссылка останется прежней."
                await asyncio.sleep(RECONNECT_PAUSE)
        except SetupError as error:
            self._fail(str(error))
        except Exception:
            log.exception("Сбой доступа через интернет")
            self._fail("Внутренняя ошибка, подробности в log.txt.")

    def _fail(self, detail: str) -> None:
        self._kill()
        self.status, self.url, self.detail = "problem", "", detail

    async def _make_key(self) -> None:
        if (self.folder / KEY).exists():
            return
        process = await self._spawn(
            find_tool("ssh-keygen"), "-q", "-t", "ed25519", "-N", "", "-C", "npc-voices", "-f", KEY
        )
        if await process.wait() != 0:
            raise SetupError("Не удалось создать ключ для ссылки. Проверьте, что на диске есть место.")

    async def _connect(self, port: int) -> str:
        self._process = await self._spawn(
            find_tool("ssh"), "-T", "-F", "none", "-i", KEY,
            "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UserKnownHostsFile=internet_hosts",
            "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3",
            "-R", f"1:127.0.0.1:{port}", LOGIN,
        )
        lines = []
        async for raw in self._process.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if found := ADDRESS.search(line):
                return found[0]
            lines = [*lines[-9:], line]
        log.warning("ssh не соединился:\n%s", "\n".join(lines))
        raise SetupError("ssh завершился")

    async def _spawn(self, *command: str) -> asyncio.subprocess.Process:
        # Пути к ключам относительные: в имени папки пользователя могут быть пробелы и кириллица.
        return await asyncio.create_subprocess_exec(
            *command, cwd=self.folder, creationflags=downloads.NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
