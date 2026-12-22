"""Временная ссылка https://….trycloudflare.com, по которой игроки заходят из любой точки мира.

Работает через cloudflared: он сам держит связь с Cloudflare, роутер настраивать не нужно.
Адрес живёт, пока запущено приложение, в следующий раз будет другим.
"""

import asyncio
import logging
import re
import subprocess
from pathlib import Path

import aiohttp

import downloads
from downloads import SetupError

log = logging.getLogger("npc")

VERSION = "2026.12.2"
PROGRAM_URL = (
    f"https://github.com/cloudflare/cloudflared/releases/download/{VERSION}/cloudflared-windows-amd64.exe"
)
PROGRAM_SHA256 = "6957105acaf646bd45a85f651057bde93738a7124dc41d6324f8abfe530a7264"
CONNECT_SECONDS = 40
ADDRESS = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
CONNECTED = "Registered tunnel connection"
# Спрашиваем адрес не у Windows: если спросить слишком рано, она надолго запомнит, что его нет.
DNS_QUERY = "https://cloudflare-dns.com/dns-query"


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
        try:
            program = await self._program()
            self.detail = "Соединяемся с интернетом…"
            url, output = await asyncio.wait_for(self._connect(program, port), CONNECT_SECONDS)
            self.detail = "Ждём, пока ссылка заработает…"
            await self._wait_for_dns(url)
            self.status, self.url, self.detail = "on", url, ""
            async for _ in output:  # читаем до конца, иначе cloudflared встанет на полном буфере
                pass
            raise SetupError("Связь через интернет прервалась. Включите её снова, ссылка будет новой.")
        except TimeoutError:
            self._fail("Не удаётся соединиться. Чаще всего мешает VPN: выключите его на компьютере и повторите.")
        except SetupError as error:
            self._fail(str(error))
        except Exception:
            log.exception("Сбой доступа через интернет")
            self._fail("Внутренняя ошибка, подробности в log.txt.")

    def _fail(self, detail: str) -> None:
        self._kill()
        self.status, self.url, self.detail = "problem", "", detail

    async def _program(self) -> Path:
        program = self.folder / f"cloudflared-{VERSION}.exe"
        if not program.exists():
            self.detail = "Скачиваем помощника для связи, 53 МБ. Это нужно один раз."
            part = program.with_suffix(".part")
            await downloads.with_retries(lambda: downloads.fetch(PROGRAM_URL, part))
            await asyncio.to_thread(downloads.check_sum, part, PROGRAM_SHA256)
            part.rename(program)
        return program

    async def _connect(self, program: Path, port: int) -> tuple[str, asyncio.StreamReader]:
        # Свой пустой файл настроек: с чужим из папки пользователя временные ссылки не работают.
        config = self.folder / "cloudflared.yml"
        config.touch()
        self._process = await asyncio.create_subprocess_exec(
            str(program), "tunnel", "--config", str(config), "--no-autoupdate", "--url", f"http://127.0.0.1:{port}",
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=downloads.NO_WINDOW,
        )
        url, lines = "", []
        async for raw in self._process.stderr:
            line = raw.decode("utf-8", "replace").strip()
            lines = [*lines[-9:], line]
            if found := ADDRESS.search(line):
                url = url or found[0]
            if CONNECTED in line and url:
                return url, self._process.stderr
        log.warning("cloudflared остановился:\n%s", "\n".join(lines))
        if any("429" in line for line in lines):
            raise SetupError("Cloudflare просит подождать: слишком много новых ссылок. Повторите через несколько минут.")
        raise SetupError("Не удалось создать ссылку. Проверьте интернет, выключите VPN и повторите.")

    @staticmethod
    async def _wait_for_dns(url: str) -> None:
        query = {"name": url.removeprefix("https://"), "type": "A"}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5), trust_env=True) as http:
            for _ in range(15):
                try:
                    async with http.get(DNS_QUERY, params=query, headers={"Accept": "application/dns-json"}) as response:
                        if (await response.json(content_type=None)).get("Answer"):
                            return
                except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError):
                    pass  # проверка вспомогательная: не вышло - отдаём ссылку как есть
                await asyncio.sleep(1)
