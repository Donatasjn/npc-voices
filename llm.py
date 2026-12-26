"""Два способа обратиться к модели: Claude через интернет или локальная Ollama.

У обоих одинаковые методы: stream() отдаёт реплику по кусочкам, decide() возвращает JSON по схеме.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import aiohttp
import anthropic

CLAUDE_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 8000  # сюда входят и размышления модели, сама реплика короткая
OLLAMA_CONTEXT = 8192
OLLAMA_KEEP_ALIVE = "1h"  # иначе модель выгрузится через 5 минут тишины и будет долго грузиться снова

NOT_READY = "Персонаж пока не может ответить. Скажите мастеру."


class LLMError(Exception):
    """Ответа не будет. Первый аргумент показывается игроку, второй - мастеру."""

    def __init__(self, for_player: str, for_master: str):
        super().__init__(for_master)
        self.for_player = for_player
        self.for_master = for_master


class Claude:
    history_limit = 200

    def __init__(self, api_key: str = ""):
        # Без ключа SDK сам найдёт ANTHROPIC_API_KEY или вход через `ant auth login`.
        self.api_key = api_key

    async def _request(self, system: str, messages: list[dict], output_config: dict) -> AsyncIterator[str]:
        try:
            async with (
                anthropic.AsyncAnthropic(api_key=self.api_key or None, timeout=90) as client,
                client.messages.stream(
                    model=CLAUDE_MODEL,
                    max_tokens=MAX_TOKENS,
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    output_config=output_config,
                    messages=messages,
                ) as stream,
            ):
                async for text in stream.text_stream:
                    yield text
                final = await stream.get_final_message()
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
            raise LLMError(NOT_READY, f"Claude не принял ключ доступа: {error.message}") from error
        except anthropic.RateLimitError as error:
            raise LLMError(
                "Слишком много разговоров сразу. Повторите через минуту.", "Claude: превышен лимит запросов."
            ) from error
        except anthropic.APIStatusError as error:
            raise LLMError(NOT_READY, f"Claude вернул ошибку {error.status_code}: {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise LLMError(
                "Нет связи с ИИ. Повторите чуть позже.", "Нет связи с Claude: проверьте интернет."
            ) from error
        except (anthropic.AnthropicError, TypeError) as error:
            # Так SDK сообщает, что не нашёл ни ключа, ни сохранённого входа.
            raise LLMError(NOT_READY, "Claude не подключён: укажите ключ API в настройках ИИ.") from error
        if final.stop_reason == "refusal":
            raise LLMError(
                "Персонаж не может ответить на это. Попробуйте сказать иначе.",
                "Claude отказался отвечать на реплику по правилам безопасности.",
            )

    def stream(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        return self._request(system, messages, {"effort": "medium"})

    async def decide(self, system: str, task: str, schema: dict) -> str:
        config = {"effort": "medium", "format": {"type": "json_schema", "schema": schema}}
        messages = [{"role": "user", "content": task}]
        return "".join([piece async for piece in self._request(system, messages, config)])


class Ollama:
    history_limit = 30

    def __init__(self, url: str, model: str):
        self.url = url.rstrip("/")
        self.model = model

    async def models(self) -> list[str]:
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as http,
                http.get(f"{self.url}/api/tags") as response,
            ):
                response.raise_for_status()
                return [model["name"] for model in (await response.json())["models"]]
        except (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError):
            return []

    @asynccontextmanager
    async def _post(self, path: str, body: dict):
        if not self.model:
            raise LLMError(NOT_READY, "Не выбрана модель Ollama: укажите её в настройках ИИ.")
        body = {"model": self.model, "keep_alive": OLLAMA_KEEP_ALIVE, **body}
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300, connect=5)) as http,
                http.post(f"{self.url}{path}", json=body) as response,
            ):
                if response.status == 404:
                    raise LLMError(
                        NOT_READY, f"Модель {self.model} ещё не скачана. Ход загрузки виден вверху мастерской."
                    )
                if response.status != 200:
                    detail = (await response.text())[:300]
                    raise LLMError(NOT_READY, f"Ollama вернула ошибку {response.status}: {detail}")
                yield response
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            raise LLMError(
                NOT_READY, f"ИИ ещё не запущен (Ollama, {self.url}). Что происходит, видно вверху мастерской."
            ) from error

    async def warm_up(self) -> None:
        """Заранее загружает модель в видеокарту: с диска это может занять больше минуты."""
        async with self._post("/api/generate", {"stream": False, "options": {"num_ctx": OLLAMA_CONTEXT}}):
            pass

    async def unload(self) -> None:
        """Освобождает видеокарту, когда игра закончена."""
        try:
            async with asyncio.timeout(4), self._post("/api/generate", {"stream": False, "keep_alive": 0}):
                pass
        except (LLMError, TimeoutError):
            pass  # закрытию приложения это мешать не должно

    async def stream(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        body = {
            "messages": [{"role": "system", "content": system}, *messages],
            "think": False,
            # Заводские настройки Qwen (температура 1, штраф за повторы 1.5) портят русскую речь.
            "options": {
                "num_ctx": OLLAMA_CONTEXT, "num_predict": 500,
                "temperature": 0.6, "top_p": 0.9, "presence_penalty": 0, "repeat_penalty": 1.05,
            },
        }
        async with self._post("/api/chat", body) as response:
            async for line in response.content:
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise LLMError(NOT_READY, f"Ollama: {chunk['error']}")
                if text := chunk.get("message", {}).get("content"):
                    yield text

    async def decide(self, system: str, task: str, schema: dict) -> str:
        body = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": task}],
            "think": False, "stream": False, "format": schema,
            "options": {"num_ctx": OLLAMA_CONTEXT, "num_predict": 1500, "temperature": 0},
        }
        async with self._post("/api/chat", body) as response:
            return (await response.json()).get("message", {}).get("content", "")
