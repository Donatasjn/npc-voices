"""Сервер «Голоса NPC»: мастер запускает его у себя, игроки заходят браузером с телефонов."""

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import segno
from aiohttp import web

import agent
import finder
import importer
import llm
from ai_setup import AIKeeper
from store import NPC_TEXT_FIELDS, Store, new_id
from tunnel import Internet

VERSION = "0.4.0"
STATIC = Path(__file__).parent / "static"
# Не рядом с кодом: папка проекта может лежать в облаке, а здесь переписка и ключ API.
DATA_DIR = Path(os.environ.get("NPC_DATA_DIR") or Path.home() / ".npc-voices")
HOST = os.environ.get("NPC_HOST", "0.0.0.0")
PORTS = range(8000, 8010)
MAX_UPLOAD = 25_000_000
MAX_AVATAR = 5_000_000
MAX_MESSAGE = 2000
MAX_PLAYERS = 40
# Столько раз в минуту можно ошибиться с кодом партии: одному телефону в сети Wi-Fi и всем гостям из интернета вместе.
JOIN_MISSES = 10
INTERNET_JOIN_MISSES = 30
MIN_PASSWORD = 6
PASSWORD_MISSES = 5  # в минуту, на всех вместе
RETURN_SECONDS = 600  # столько живёт просьба вернуться в партию
DEFAULT_PROVIDER = "ollama"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = os.environ.get("NPC_MODEL", "qwen3.5:9b")

CSP = (
    "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

log = logging.getLogger("npc")
ChatKey = tuple[str, str]  # (npc_id, player_id)


@dataclass
class Job:
    """Ответ персонажа, который пишется прямо сейчас."""

    text: str = ""
    task: asyncio.Task | None = None


@dataclass
class Talk:
    """Запущенные ответы и последние ошибки по каждому разговору."""

    store: Store
    provider: llm.Claude | llm.Ollama | None = None  # подменяется в тестах
    jobs: dict[ChatKey, Job] = field(default_factory=dict)
    errors: dict[ChatKey, llm.LLMError] = field(default_factory=dict)

    def current_provider(self) -> llm.Claude | llm.Ollama:
        if self.provider:
            return self.provider
        if self.store.setting("provider", DEFAULT_PROVIDER) == "ollama":
            return llm.Ollama(
                self.store.setting("ollama_url", DEFAULT_OLLAMA_URL),
                self.store.setting("ollama_model", DEFAULT_OLLAMA_MODEL),
            )
        return llm.Claude(self.store.setting("claude_key"))

    def start(self, npc: dict, player: dict) -> None:
        key = (npc["id"], player["id"])
        self.errors.pop(key, None)
        job = self.jobs[key] = Job()
        job.task = asyncio.create_task(self._run(key, job, npc, player))

    async def _run(self, key: ChatKey, job: Job, npc: dict, player: dict) -> None:
        # Задача не привязана к запросу: ответ сохранится, даже если телефон игрока уснул.
        try:
            world = self.store.session(npc["session_id"])["world"]
            history = self.store.messages(*key)
            provider = self.current_provider()
            revealed = self.store.revealed(*key)
            verdict = await agent.judge(provider, npc, history, revealed)
            revealed.update(verdict.revealed)
            async for piece in agent.speak(provider, world, npc, player, history, revealed, verdict):
                job.text += piece
            if not job.text.strip():
                raise llm.LLMError("Персонаж промолчал. Попробуйте ещё раз.", "Модель вернула пустой ответ.")
            self.store.add_message(*key, "npc", job.text.strip())
            # После реплики: если ответ сорвался, секрет остаётся нераскрытым.
            self.store.reveal(*key, verdict.revealed)
        except llm.LLMError as error:
            log.warning("Нет ответа персонажа: %s", error.for_master)
            self.errors[key] = error
        except Exception:
            log.exception("Сбой при ответе персонажа")
            self.errors[key] = llm.LLMError(llm.NOT_READY, "Внутренняя ошибка, подробности в окне сервера.")
        finally:
            if self.jobs.get(key) is job:
                del self.jobs[key]

    def stop(self, npc_id: str = "", player_id: str = "") -> None:
        """Прерывает ответы персонажа, игрока или одного разговора."""
        def matches(key: ChatKey) -> bool:
            return (not npc_id or key[0] == npc_id) and (not player_id or key[1] == player_id)

        for key in [key for key in self.jobs if matches(key)]:
            self.jobs.pop(key).task.cancel()
        for key in [key for key in self.errors if matches(key)]:
            del self.errors[key]

    def view(self, key: ChatKey, after: int, for_master: bool) -> dict:
        history = self.store.messages(*key)
        shown = [m for m in history if for_master or m["kind"] != "hint"]
        last = next((m for m in reversed(history) if m["kind"] != "hint"), None)
        job = self.jobs.get(key)
        error = self.errors.get(key)
        if job:
            status, detail = "thinking", ""
        elif last and last["kind"] == "player":
            status = "stuck"
            detail = "Персонаж не ответил." if not error else error.for_master if for_master else error.for_player
        else:
            status, detail = "idle", ""
        messages = []
        for message in shown:
            if message["id"] > after:
                item = {key_: message[key_] for key_ in ("id", "kind", "text", "created")}
                if for_master:
                    item["by_master"] = bool(message["by_master"])
                messages.append(item)
        return {
            # Меняется, если мастер очистил разговор: клиент поймёт, что историю надо загрузить заново.
            "first_id": shown[0]["id"] if shown else 0,
            "messages": messages,
            "status": status,
            "partial": job.text if job else "",
            "error": detail,
        }


@dataclass
class Return:
    """Просьба игрока вернуться под своим именем: у него новый телефон или сменился адрес игры."""

    session_id: str
    player: dict
    created: float
    status: str = "waiting"  # waiting, allowed, denied


STORE = web.AppKey("store", Store)
TALK = web.AppKey("talk", Talk)
PORT = web.AppKey("port", dict)
AI = web.AppKey("ai", AIKeeper)
INTERNET = web.AppKey("internet", Internet)
SEEN = web.AppKey("seen", dict)  # когда последний раз приходил запрос от игрока
MISSES = web.AppKey("misses", dict)
RETURNS = web.AppKey("returns", dict)
routes = web.RouteTableDef()


# --- общие помощники ---
def fail(status: int, message: str, **extra) -> web.HTTPException:
    classes = {400: web.HTTPBadRequest, 401: web.HTTPUnauthorized, 403: web.HTTPForbidden, 404: web.HTTPNotFound,
               409: web.HTTPConflict, 413: web.HTTPRequestEntityTooLarge, 429: web.HTTPTooManyRequests}
    body = {"text": web.json_response({"error": message, **extra}).text, "content_type": "application/json"}
    if status == 413:
        return web.HTTPRequestEntityTooLarge(max_size=MAX_UPLOAD, actual_size=MAX_UPLOAD, **body)
    return classes[status](**body)


async def read_json(request: web.Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        raise fail(400, "Запрос не читается.") from None
    if not isinstance(data, dict):
        raise fail(400, "Запрос не читается.")
    return data


def text_field(data: dict, name: str, limit: int, required: str = "") -> str:
    value = data.get(name, "")
    value = value.strip() if isinstance(value, str) else ""
    if required and not value:
        raise fail(400, required)
    if len(value) > limit:
        raise fail(400, f"Слишком длинный текст: {len(value)} знаков, можно до {limit}.")
    return value


def bearer(request: web.Request) -> str:
    return request.headers.get("Authorization", "").removeprefix("Bearer ").strip()


def after_id(request: web.Request) -> int:
    value = request.query.get("after", "0")
    return int(value) if value.isascii() and value.isdigit() and len(value) < 16 else 0


@web.middleware
async def guard(request: web.Request, handler):
    if request.path.startswith("/api/m/"):
        key = request.app[STORE].master_key()
        if not hmac.compare_digest(bearer(request).encode(), key.encode()):
            raise fail(401, "Войдите как мастер.")
    elif request.path.startswith("/api/p/"):
        player = request.app[STORE].player_by_token(bearer(request))
        if not player:
            raise fail(401, "Вы больше не в этой партии. Войдите снова.")
        request["player"] = player
        request.app[SEEN]["player"] = time.monotonic()
    return await handler(request)


async def add_headers(request: web.Request, response: web.StreamResponse) -> None:
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers.setdefault("Cache-Control", "no-store" if request.path.startswith("/api/") else "no-cache")


# --- страницы ---
@routes.get("/")
async def player_page(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "index.html")


@routes.get("/master")
async def master_page(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "master.html")


@routes.get("/api/hello")
async def hello(_: web.Request) -> web.Response:
    """По этому ответу приложение на телефоне находит компьютер мастера в домашней сети."""
    return web.json_response({"app": "npc-voices", "version": VERSION})


@routes.get("/api/avatar/{npc}")
async def avatar(request: web.Request) -> web.Response:
    found = request.app[STORE].avatar(request.match_info["npc"])
    if not found:
        raise fail(404, "Портрета нет.")
    return web.Response(body=found[0], content_type=found[1], headers={"Cache-Control": "private, max-age=86400"})


# --- вход игрока ---
def check_misses(app: web.Application, who: str, limit: int, message: str) -> None:
    """Не даёт подбирать коды и пароли: после нескольких промахов просит подождать минуту."""
    misses, now = app[MISSES], time.monotonic()
    for key in list(misses):
        misses[key] = [moment for moment in misses[key] if moment > now - 60]
        if not misses[key]:
            del misses[key]
    if len(misses.get(who, [])) >= limit:
        raise fail(429, message)


def add_miss(app: web.Application, who: str) -> None:
    app[MISSES].setdefault(who, []).append(time.monotonic())


def session_by_code(request: web.Request, code: str) -> dict:
    """Ищет партию и не даёт подбирать код перебором."""
    who = request.remote or ""
    # Гости из интернета приходят через ssh на этом же компьютере, их адресов мы не знаем.
    limit = INTERNET_JOIN_MISSES if who in ("127.0.0.1", "::1") else JOIN_MISSES
    check_misses(request.app, who, limit, "Слишком много неверных кодов. Подождите минуту.")
    session = request.app[STORE].session_by_code(code)
    if not session:
        add_miss(request.app, who)
        raise fail(404, "Партия с таким кодом не найдена. Проверьте код у мастера.")
    return session


@routes.get("/api/join/{code}")
async def join_preview(request: web.Request) -> web.Response:
    return web.json_response({"name": session_by_code(request, request.match_info["code"])["name"]})


@routes.get("/api/where/{code}")
async def where(request: web.Request) -> web.Response:
    """Ответ маяка: главная ссылка игры, в которой есть партия с этим кодом."""
    session_by_code(request, request.match_info["code"])
    return web.json_response({"url": request.app[INTERNET].link.url})


@routes.post("/api/join")
async def join(request: web.Request) -> web.Response:
    store = request.app[STORE]
    data = await read_json(request)
    session = session_by_code(request, text_field(data, "code", 20, "Введите код партии."))
    name = text_field(data, "name", 40, "Введите имя персонажа.")
    if store.name_taken(session["id"], name):
        raise fail(409, "Герой с таким именем уже есть в партии.", taken=True)
    if len(store.players(session["id"])) >= MAX_PLAYERS:
        raise fail(409, "В партии больше нет мест. Скажите мастеру.")
    player = store.create_player(session["id"], name, text_field(data, "about", 1000))
    return web.json_response({"token": player["token"]})


def fresh_returns(app: web.Application) -> dict[str, Return]:
    returns = app[RETURNS]
    for key in [key for key, item in returns.items() if item.created < time.monotonic() - RETURN_SECONDS]:
        del returns[key]
    return returns


@routes.post("/api/return")
async def ask_return(request: web.Request) -> web.Response:
    data = await read_json(request)
    session = session_by_code(request, text_field(data, "code", 20, "Введите код партии."))
    name = text_field(data, "name", 40, "Введите имя персонажа.").casefold()
    player = next((p for p in request.app[STORE].players(session["id"]) if p["name"].casefold() == name), None)
    if not player:
        raise fail(404, "Героя с таким именем в партии нет.")
    returns = fresh_returns(request.app)
    for key in [key for key, item in returns.items() if item.player["id"] == player["id"]]:
        del returns[key]
    key = new_id()
    returns[key] = Return(session["id"], player, time.monotonic())
    return web.json_response({"id": key})


@routes.get("/api/return/{id}")
async def check_return(request: web.Request) -> web.Response:
    returns = fresh_returns(request.app)
    item = returns.get(request.match_info["id"])
    if not item:
        return web.json_response({"status": "denied"})
    if item.status == "waiting":
        return web.json_response({"status": "waiting"})
    del returns[request.match_info["id"]]  # вход выдаётся один раз
    player = request.app[STORE].player(item.player["id"])
    if item.status == "allowed" and player:
        return web.json_response({"status": "allowed", "token": player["token"]})
    return web.json_response({"status": "denied"})


@routes.post("/api/m/returns/{id}")
async def answer_return(request: web.Request) -> web.Response:
    item = fresh_returns(request.app).get(request.match_info["id"])
    if item:
        item.status = "allowed" if (await read_json(request)).get("allow") is True else "denied"
    return web.json_response({})


# --- вход мастера ---
def password_hash(password: str, salt: bytes) -> str:
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


@routes.post("/api/master/login")
async def master_login(request: web.Request) -> web.Response:
    store = request.app[STORE]
    password = text_field(await read_json(request), "password", 200, "Введите пароль мастера.")
    saved = store.setting("password")
    if not saved:
        raise fail(409, "Пароль мастера ещё не задан. Его задают в настройках на компьютере мастера.")
    check_misses(request.app, "master", PASSWORD_MISSES, "Слишком много попыток. Подождите минуту.")
    salt = bytes.fromhex(saved.partition(":")[0])
    if not hmac.compare_digest(await asyncio.to_thread(password_hash, password, salt), saved):
        add_miss(request.app, "master")
        raise fail(403, "Пароль не подошёл.")
    return web.json_response({"key": store.master_key()})


@routes.put("/api/m/password")
async def set_password(request: web.Request) -> web.Response:
    """Вместе с паролем меняется ключ: все остальные устройства выходят из мастерской."""
    store = request.app[STORE]
    password = text_field(await read_json(request), "password", 200)
    if password and len(password) < MIN_PASSWORD:
        raise fail(400, f"Нужно хотя бы {MIN_PASSWORD} знаков.")
    hashed = await asyncio.to_thread(password_hash, password, secrets.token_bytes(16)) if password else ""
    store.set_setting("password", hashed)
    store.set_setting("master_key", "")
    return web.json_response({"key": store.master_key()})


# --- мастер: доступ через интернет, поиск игры, ИИ ---
def party_codes(store: Store) -> list[str]:
    return [session["code"] for session in store.sessions()]


def sync_beacons(request: web.Request) -> None:
    request.app[INTERNET].sync(own_port(request), party_codes(request.app[STORE]))


def own_port(request: web.Request) -> int:
    return request.app[PORT].get("port", PORTS[0])


@routes.get("/api/m/tunnel")
async def tunnel_view(request: web.Request) -> web.Response:
    return web.json_response(request.app[INTERNET].view())


@routes.post("/api/m/tunnel")
async def tunnel_switch(request: web.Request) -> web.Response:
    internet, on = request.app[INTERNET], (await read_json(request)).get("on") is True
    request.app[STORE].set_setting("internet", "1" if on else "")  # помним выбор до следующего запуска
    if on:
        internet.start(own_port(request), party_codes(request.app[STORE]))
    else:
        internet.stop()
    return web.json_response(internet.view())


@routes.post("/api/m/find")
async def find_game(request: web.Request) -> web.Response:
    """Ищет чужую игру по коду. Доступно только своему окну: гостям незачем искать от нашего имени."""
    code = text_field(await read_json(request), "code", 20, "Введите код партии.").upper()
    if not finder.CODE.fullmatch(code):
        raise fail(400, "В коде шесть букв и цифр, например K7MPQ2.")
    if request.app[STORE].session_by_code(code):
        return web.json_response({"url": ""})
    url = await finder.find(code, own_port(request))
    if not url:
        raise fail(404, "Партия не нашлась. Проверьте код и что программа у мастера открыта. "
                        "Если вы не в одной сети Wi-Fi, мастер должен включить доступ через интернет.")
    return web.json_response({"url": url})


@routes.get("/api/m/ai")
async def ai_view(request: web.Request) -> web.Response:
    return web.json_response(request.app[AI].state)


@routes.post("/api/m/ai")
async def ai_start(request: web.Request) -> web.Response:
    request.app[AI].start()
    return web.json_response(request.app[AI].state)

# --- игрок ---
def public_npc(npc: dict) -> dict:
    """Только то, что игроку можно видеть: ни знаний, ни секретов."""
    return {key: npc[key] for key in ("id", "name", "role", "public_desc", "has_avatar", "avatar_rev")}


def player_npc(request: web.Request) -> dict:
    npc = request.app[STORE].npc(request.match_info["npc"])
    if not npc or not npc["visible"] or npc["session_id"] != request["player"]["session_id"]:
        raise fail(404, "Этого персонажа сейчас нет рядом.")
    return npc


@routes.get("/api/p/state")
async def player_state(request: web.Request) -> web.Response:
    store, player = request.app[STORE], request["player"]
    session = store.session(player["session_id"])
    last = {c["npc_id"]: c for c in store.chats(session["id"]) if c["player_id"] == player["id"]}
    npcs = []
    for npc in store.npcs(session["id"]):
        if npc["visible"]:
            chat = last.get(npc["id"])
            preview = {"kind": chat["kind"], "text": chat["text"][:120]} if chat else None
            npcs.append({**public_npc(npc), "last": preview})
    return web.json_response({
        "session": {"name": session["name"], "code": session["code"], "paused": bool(session["paused"])},
        "me": {"name": player["name"], "about": player["about"]},
        "npcs": npcs,
    })


@routes.patch("/api/p/me")
async def update_me(request: web.Request) -> web.Response:
    about = text_field(await read_json(request), "about", 1000)
    request.app[STORE].update_player(request["player"]["id"], {"about": about})
    return web.json_response({})


@routes.get("/api/p/chats/{npc}")
async def player_chat(request: web.Request) -> web.Response:
    npc, player = player_npc(request), request["player"]
    view = request.app[TALK].view((npc["id"], player["id"]), after_id(request), for_master=False)
    paused = bool(request.app[STORE].session(player["session_id"])["paused"])
    return web.json_response({**view, "paused": paused})


def ready_to_talk(request: web.Request, npc: dict) -> None:
    player = request["player"]
    if request.app[STORE].session(player["session_id"])["paused"]:
        raise fail(409, "Мастер поставил разговоры на паузу.")
    if (npc["id"], player["id"]) in request.app[TALK].jobs:
        raise fail(409, "Персонаж ещё отвечает.")


@routes.post("/api/p/chats/{npc}")
async def say(request: web.Request) -> web.Response:
    data = await read_json(request)
    npc, player = player_npc(request), request["player"]
    text = text_field(data, "text", MAX_MESSAGE, "Напишите реплику.")
    ready_to_talk(request, npc)
    request.app[STORE].add_message(npc["id"], player["id"], "player", text)
    request.app[TALK].start(npc, player)
    return web.json_response({}, status=202)


@routes.post("/api/p/chats/{npc}/retry")
async def retry(request: web.Request) -> web.Response:
    npc, player = player_npc(request), request["player"]
    ready_to_talk(request, npc)
    talk = request.app[TALK]
    if talk.view((npc["id"], player["id"]), 0, for_master=False)["status"] == "stuck":
        talk.start(npc, player)
    return web.json_response({}, status=202)


# --- мастер: партии ---
def the_session(request: web.Request) -> dict:
    session = request.app[STORE].session(request.match_info["session"])
    if not session:
        raise fail(404, "Партия не найдена.")
    return session


@routes.get("/api/m/state")
async def master_state(request: web.Request) -> web.Response:
    store = request.app[STORE]
    return web.json_response({
        "sessions": store.sessions(),
        "lan": [f"http://{ip}:{own_port(request)}" for ip in finder.lan_addresses()],
        "has_password": bool(store.setting("password")),
    })


@routes.post("/api/m/sessions")
async def create_session(request: web.Request) -> web.Response:
    data = await read_json(request)
    name = text_field(data, "name", 80, "Введите название партии.")
    session = request.app[STORE].create_session(name, text_field(data, "world", 20_000))
    sync_beacons(request)
    return web.json_response(session)


@routes.get("/api/m/sessions/{session}")
async def session_view(request: web.Request) -> web.Response:
    session, store, talk = the_session(request), request.app[STORE], request.app[TALK]
    chats = store.chats(session["id"])
    for chat in chats:
        key = (chat["npc_id"], chat["player_id"])
        chat["text"] = chat["text"][:160]
        chat["status"] = (
            "thinking" if key in talk.jobs else "stuck" if chat["kind"] == "player" else "idle"
        )
    returns = [
        {"id": key, "name": item.player["name"]} for key, item in fresh_returns(request.app).items()
        if item.status == "waiting" and item.session_id == session["id"]
    ]
    return web.json_response({
        "session": session, "npcs": store.npcs(session["id"]),
        "players": store.players(session["id"]), "chats": chats, "returns": returns,
    })


@routes.patch("/api/m/sessions/{session}")
async def update_session(request: web.Request) -> web.Response:
    session, data = the_session(request), await read_json(request)
    fields: dict = {}
    if "name" in data:
        fields["name"] = text_field(data, "name", 80, "Введите название партии.")
    if "world" in data:
        fields["world"] = text_field(data, "world", 20_000)
    if "paused" in data:
        fields["paused"] = int(data["paused"] is True)
    request.app[STORE].update_session(session["id"], fields)
    return web.json_response({})


@routes.delete("/api/m/sessions/{session}")
async def delete_session(request: web.Request) -> web.Response:
    session, store = the_session(request), request.app[STORE]
    for npc in store.npcs(session["id"]):
        request.app[TALK].stop(npc_id=npc["id"])
    store.delete_session(session["id"])
    request.app[INTERNET].forget(session["code"])
    sync_beacons(request)
    return web.json_response({})


# --- мастер: персонажи ---
def the_npc(request: web.Request) -> dict:
    npc = request.app[STORE].npc(request.match_info["npc"])
    if not npc:
        raise fail(404, "Персонаж не найден.")
    return npc


def npc_fields(data: dict) -> dict:
    clean = importer.clean_npc(data)
    fields = {key: clean[key] for key in (*NPC_TEXT_FIELDS, "secrets") if key in data}
    if "name" in fields and not fields["name"]:
        raise fail(400, "Введите имя персонажа.")
    if "visible" in data:
        fields["visible"] = int(data["visible"] is True)
    return fields


@routes.post("/api/m/sessions/{session}/npcs")
async def create_npc(request: web.Request) -> web.Response:
    session, data = the_session(request), await read_json(request)
    fields = npc_fields({"name": "", **data})
    return web.json_response(request.app[STORE].create_npc(session["id"], fields))


@routes.post("/api/m/sessions/{session}/import")
async def import_npcs(request: web.Request) -> web.Response:
    session, store = the_session(request), request.app[STORE]
    created, errors = [], []
    async for part in await request.multipart():
        if not part.filename:
            continue
        data = bytes(await part.read())
        try:
            for npc in importer.parse_file(part.filename, data):
                picture = npc.pop("avatar", None)
                saved = store.create_npc(session["id"], npc)
                if picture and len(picture) <= MAX_AVATAR:
                    store.set_avatar(saved["id"], picture, importer.image_type(picture))
                created.append({"id": saved["id"], "name": saved["name"]})
        except importer.BadFile as error:
            errors.append(f"{part.filename}: {error}")
    return web.json_response({"created": created, "errors": errors})


@routes.patch("/api/m/npcs/{npc}")
async def update_npc(request: web.Request) -> web.Response:
    npc = the_npc(request)
    request.app[STORE].update_npc(npc["id"], npc_fields(await read_json(request)))
    return web.json_response({})


@routes.delete("/api/m/npcs/{npc}")
async def delete_npc(request: web.Request) -> web.Response:
    npc = the_npc(request)
    request.app[TALK].stop(npc_id=npc["id"])
    request.app[STORE].delete_npc(npc["id"])
    return web.json_response({})


@routes.put("/api/m/npcs/{npc}/avatar")
async def set_avatar(request: web.Request) -> web.Response:
    npc, data = the_npc(request), await request.read()
    media_type = importer.image_type(data)
    if not media_type or len(data) > MAX_AVATAR:
        raise fail(400, "Нужна картинка PNG, JPEG или WebP до 5 МБ.")
    request.app[STORE].set_avatar(npc["id"], data, media_type)
    return web.json_response({})


@routes.delete("/api/m/npcs/{npc}/avatar")
async def delete_avatar(request: web.Request) -> web.Response:
    request.app[STORE].set_avatar(the_npc(request)["id"], None, None)
    return web.json_response({})


# --- мастер: игроки и разговоры ---
@routes.delete("/api/m/players/{player}")
async def delete_player(request: web.Request) -> web.Response:
    player_id = request.match_info["player"]
    request.app[TALK].stop(player_id=player_id)
    request.app[STORE].delete_player(player_id)
    return web.json_response({})


def master_chat(request: web.Request) -> ChatKey:
    npc, player = the_npc(request), request.app[STORE].player(request.match_info["player"])
    if not player or player["session_id"] != npc["session_id"]:
        raise fail(404, "Разговор не найден.")
    return npc["id"], player["id"]


@routes.get("/api/m/chats/{npc}/{player}")
async def watch_chat(request: web.Request) -> web.Response:
    key = master_chat(request)
    view = request.app[TALK].view(key, after_id(request), for_master=True)
    return web.json_response({**view, "revealed": sorted(request.app[STORE].revealed(*key))})


@routes.post("/api/m/chats/{npc}/{player}")
async def step_in(request: web.Request) -> web.Response:
    """hint - тайное указание персонажу, npc - реплика, написанная мастером за персонажа."""
    data = await read_json(request)
    key = master_chat(request)
    text = text_field(data, "text", MAX_MESSAGE, "Напишите текст.")
    kind = data.get("kind")
    if kind not in ("hint", "npc"):
        raise fail(400, "Неизвестный вид сообщения.")
    if kind == "npc":
        request.app[TALK].stop(*key)  # мастер перехватил ответ
    request.app[STORE].add_message(*key, kind, text, by_master=True)
    return web.json_response({})


@routes.delete("/api/m/chats/{npc}/{player}")
async def clear_chat(request: web.Request) -> web.Response:
    key = master_chat(request)
    request.app[TALK].stop(*key)
    request.app[STORE].clear_chat(*key)
    return web.json_response({})


# --- мастер: настройки ---
@routes.get("/api/m/settings")
async def get_settings(request: web.Request) -> web.Response:
    store = request.app[STORE]
    url = store.setting("ollama_url", DEFAULT_OLLAMA_URL)
    return web.json_response({
        "provider": store.setting("provider", DEFAULT_PROVIDER),
        "has_claude_key": bool(store.setting("claude_key")),  # сам ключ наружу не отдаём
        "ollama_url": url,
        "ollama_model": store.setting("ollama_model", DEFAULT_OLLAMA_MODEL),
        "ollama_models": await llm.Ollama(url, "").models(),
    })


@routes.put("/api/m/settings")
async def put_settings(request: web.Request) -> web.Response:
    store, data = request.app[STORE], await read_json(request)
    if data.get("provider") not in ("claude", "ollama"):
        raise fail(400, "Выберите, кто отвечает за персонажей.")
    url = text_field(data, "ollama_url", 200) or DEFAULT_OLLAMA_URL
    if not url.startswith(("http://", "https://")):
        raise fail(400, "Адрес Ollama должен начинаться с http://")
    model, key = text_field(data, "ollama_model", 200), text_field(data, "claude_key", 400)
    store.set_setting("provider", data["provider"])
    store.set_setting("ollama_url", url)
    store.set_setting("ollama_model", model)
    if key or data.get("forget_claude_key") is True:
        store.set_setting("claude_key", key)
    request.app[AI].start(again=True)  # новую модель, возможно, надо скачать
    return web.json_response({})


@routes.post("/api/m/settings/test")
async def test_settings(request: web.Request) -> web.Response:
    try:
        return web.json_response({"ok": True, "text": await agent.self_test(request.app[TALK].current_provider())})
    except llm.LLMError as error:
        return web.json_response({"ok": False, "text": error.for_master})


@routes.post("/api/m/qr")
async def qr(request: web.Request) -> web.Response:
    text = text_field(await read_json(request), "text", 500, "Нет ссылки.")
    # Всегда чёрным по белому: инвертированный код читают не все камеры.
    return web.json_response({"image": segno.make(text, error="m").svg_data_uri(scale=6, border=3, light="#fff")})


# --- запуск ---
def make_app(store: Store, provider=None) -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=MAX_UPLOAD)
    app[STORE] = store
    app[TALK] = Talk(store, provider)
    app[PORT] = {}
    app[AI] = AIKeeper(DATA_DIR, app[TALK].current_provider)
    app[INTERNET] = Internet(DATA_DIR)
    app[SEEN] = {"player": float("-inf")}
    app[MISSES] = {}
    app[RETURNS] = {}
    app.add_routes(routes)
    app.router.add_static("/static", STATIC)
    app.on_response_prepare.append(add_headers)

    async def shutdown(app: web.Application) -> None:
        app[TALK].stop()
        app[INTERNET].stop()
        await app[AI].close()
        store.close()

    app.on_cleanup.append(shutdown)
    return app


async def serve(ready: Callable[[web.Application, str], None], stop: asyncio.Event) -> None:
    """Работает, пока не попросят остановиться. ready получает приложение и адрес страницы для своего окна."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    store = Store(DATA_DIR / "data.db")
    app = make_app(store)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        for port in PORTS:
            try:
                await web.TCPSite(runner, HOST, port).start()
                break
            except OSError:
                continue
        else:
            raise RuntimeError(f"Порты {PORTS[0]}-{PORTS[-1]} заняты. Закройте лишние программы и повторите.")
        app[PORT]["port"] = port
        if store.setting("internet"):
            app[INTERNET].start(port, party_codes(store))
        ready(app, f"http://localhost:{port}/#key={store.master_key()}")
        await stop.wait()
    finally:
        await runner.cleanup()


async def console() -> None:
    """Запуск без окна, для разработки: python server.py"""
    await serve(lambda _, url: print(f"\n  {url}\n\n  Остановить: Ctrl+C\n", flush=True), asyncio.Event())


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="  %(asctime)s %(message)s", datefmt="%H:%M")
    try:
        asyncio.run(console())
    except KeyboardInterrupt:
        print("  Сервер остановлен.")
