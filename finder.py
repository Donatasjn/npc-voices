"""Поиск игры по одному только коду партии: рядом в сети Wi-Fi или через интернет.

Каталога партий нет. Из кода вычисляется ключ ssh, а из ключа - адрес на srv.us. Мастер держит по этому
адресу «маяк», который отвечает ссылкой на игру, а игрок вычисляет тот же адрес у себя.
Те же вычисления повторены в android/…/Finder.java, менять их можно только вместе.
"""

import asyncio
import base64
import hashlib
import ipaddress
import os
import re
import socket
import struct

import aiohttp

SERVICE = "srv.us"
CODE = re.compile(r"[2-9A-HJ-NP-Z]{6}")
PUBLIC_URL = re.compile(rf"https://[a-z0-9-]+\.{re.escape(SERVICE)}")
KEY_SALT = b"npc-voices:beacon:1"
KEY_ROUNDS = 200_000  # чтобы перебирать коды по адресам маяков было долго
PORTS = (8000, 8001)
CONNECT_SECONDS = 0.6


# --- ключ маяка ---
_P = 2**255 - 19
_D = -121665 * pow(121666, -1, _P) % _P
_BASE_Y = 4 * pow(5, -1, _P) % _P


def _recover_x(y: int) -> int:
    x2 = (y * y - 1) * pow(_D * y * y + 1, -1, _P) % _P
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * pow(2, (_P - 1) // 4, _P) % _P
    return _P - x if x % 2 else x


def _add(a: tuple, b: tuple) -> tuple:
    p = (a[1] - a[0]) * (b[1] - b[0]) % _P
    q = (a[1] + a[0]) * (b[1] + b[0]) % _P
    r = 2 * a[3] * b[3] * _D % _P
    s = 2 * a[2] * b[2] % _P
    e, f, g, h = q - p, s - r, s + r, q + p
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def public_key(seed: bytes) -> bytes:
    """Открытый ключ Ed25519 (RFC 8032). Нужен только для вычисления адреса, подписывает всё сам ssh."""
    scalar = int.from_bytes(hashlib.sha512(seed).digest()[:32], "little")
    scalar = scalar & ((1 << 254) - 8) | (1 << 254)
    x = _recover_x(_BASE_Y)
    point, step = (0, 1, 1, 0), (x, _BASE_Y, 1, x * _BASE_Y % _P)
    while scalar:
        if scalar & 1:
            point = _add(point, step)
        step = _add(step, step)
        scalar >>= 1
    inverse = pow(point[2], -1, _P)
    x, y = point[0] * inverse % _P, point[1] * inverse % _P
    return (y | (x & 1) << 255).to_bytes(32, "little")


def beacon_seed(code: str) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), KEY_SALT, KEY_ROUNDS)


def _field(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def beacon_host(public: bytes) -> str:
    """Так srv.us выводит адрес первого туннеля из ключа."""
    blob = _field(b"ssh-ed25519") + _field(public)
    return base64.b32encode(hashlib.sha256(blob + b"\x001").digest()[:16]).decode().lower().rstrip("=") + "." + SERVICE


def ssh_key_file(seed: bytes) -> str:
    """Закрытый ключ в формате OpenSSH."""
    public = public_key(seed)
    blob = _field(b"ssh-ed25519") + _field(public)
    check = os.urandom(4)
    private = check + check + blob + _field(seed + public) + _field(b"npc-voices")
    private += bytes(range(1, -len(private) % 8 + 1))
    body = b"openssh-key-v1\0" + _field(b"none") + _field(b"none") + _field(b"") + struct.pack(">I", 1)
    text = base64.b64encode(body + _field(blob) + _field(private)).decode()
    lines = "\n".join(text[i:i + 70] for i in range(0, len(text), 70))
    return f"-----BEGIN OPENSSH PRIVATE KEY-----\n{lines}\n-----END OPENSSH PRIVATE KEY-----\n"


# --- поиск ---
def lan_addresses() -> list[str]:
    """Адреса компьютера в домашней сети. Сеть VPN (198.18.*) телефонам не видна, её пропускаем."""
    home = [ipaddress.ip_network(net) for net in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")]
    try:
        found = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return []
    ranked = [(i, ip) for ip in found for i, net in enumerate(home) if ipaddress.ip_address(ip) in net]
    return [ip for _, ip in sorted(ranked)]


async def _knock(address: str, port: int, gate: asyncio.Semaphore) -> str | None:
    async with gate:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_SECONDS)
        except (OSError, TimeoutError):
            return None
        writer.close()
        return f"http://{address}:{port}"


async def _has_party(http: aiohttp.ClientSession, base: str, code: str) -> bool:
    try:
        async with http.get(f"{base}/api/hello") as response:
            if (await response.json(content_type=None)).get("app") != "npc-voices":
                return False
        async with http.get(f"{base}/api/join/{code}") as response:
            return response.status == 200
    except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError):
        return False


async def find_nearby(http: aiohttp.ClientSession, code: str, own_port: int) -> str | None:
    mine = lan_addresses()
    prefixes = {address.rpartition(".")[0] for address in mine}
    gate = asyncio.Semaphore(200)
    doors = [
        _knock(f"{prefix}.{host}", port, gate)
        for port in PORTS for prefix in prefixes for host in range(1, 255)
        if not (f"{prefix}.{host}" in mine and port == own_port)
    ]
    for base in filter(None, await asyncio.gather(*doors)):
        if await _has_party(http, base, code):
            return base
    return None


async def find_far(http: aiohttp.ClientSession, code: str) -> str | None:
    host = await asyncio.to_thread(lambda: beacon_host(public_key(beacon_seed(code))))
    try:
        async with http.get(f"https://{host}/api/where/{code}") as response:
            url = (await response.json(content_type=None)).get("url", "") if response.status == 200 else ""
    except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError):
        return None
    # Маяк может поставить любой, кто знает код, поэтому ведём только на адреса того же сервиса.
    return url if isinstance(url, str) and PUBLIC_URL.fullmatch(url) else None


async def find(code: str, own_port: int) -> str | None:
    """Адрес игры, в которой есть партия с этим кодом. Домашняя сеть быстрее, поэтому она важнее."""
    timeout = aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as http:
        far = asyncio.create_task(find_far(http, code))
        try:
            return await find_nearby(http, code, own_port) or await far
        finally:
            far.cancel()
