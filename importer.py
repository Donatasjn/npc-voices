"""Разбор файлов персонажей: .txt, .md, .docx и .json."""

import base64
import binascii
import io
import json
import re
import zipfile
from pathlib import PurePath
from xml.etree import ElementTree

MAX_FIELD = 20_000
MAX_DOCX_XML = 20_000_000

LABELS = {
    "name": ("имя", "имя персонажа", "персонаж", "name"),
    "role": ("роль", "кто это", "профессия", "занятие", "role"),
    "public_desc": ("внешность", "описание для игроков", "что видят игроки", "appearance"),
    "personality": ("характер", "личность", "описание", "история", "биография", "personality", "description"),
    "speech": ("речь", "манера речи", "голос", "speech"),
    "stats": ("характеристики", "статы", "параметры", "навыки", "stats"),
    "knowledge": ("знает", "знания", "что знает", "может рассказать", "что может рассказать", "knowledge"),
    "limits": ("не знает", "чего не знает", "о чем молчит", "ограничения", "limits"),
    "secrets": ("секреты", "секрет", "тайны", "тайна", "secrets"),
}
FIELD_BY_LABEL = {label: field for field, labels in LABELS.items() for label in labels}

# «Имя: Борин», «**Имя:** Борин», «## Знания», «- Характер: ворчливый»
LABEL_LINE = re.compile(r"^\s*(?:#{1,6}\s*|[-*•]\s+)?[*_]*([^:*_#]{2,40}?)[*_]*\s*(?::[*_]*\s*(.*))?$")
CONDITION = re.compile(r"\s*(?:\||\(|—|-|;)?\s*условие\s*:\s*(.+?)\)?\s*$", re.IGNORECASE)
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")

IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


class BadFile(ValueError):
    """Файл не удалось разобрать; текст ошибки показывается мастеру."""


def image_type(data: bytes) -> str | None:
    for signature, media_type in IMAGE_SIGNATURES:
        if data.startswith(signature):
            return media_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def parse_file(filename: str, data: bytes) -> list[dict]:
    """Возвращает персонажей из файла. Ключ avatar (bytes) есть, только если картинка была внутри."""
    suffix = PurePath(filename).suffix.lower()
    stem = PurePath(filename).stem.strip() or "Без имени"
    if suffix == ".json":
        return _from_json(data, stem)
    if suffix in (".txt", ".md"):
        return parse_text(_decode(data), stem)
    if suffix == ".docx":
        return parse_text(_docx_text(data), stem)
    raise BadFile("такой формат не поддерживается, нужен .txt, .md, .docx или .json")


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise BadFile("не удалось прочитать текст, сохраните файл в кодировке UTF-8")


def _docx_text(data: bytes) -> str:
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                raise BadFile("документ слишком большой")
            root = ElementTree.fromstring(archive.read(info))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise BadFile("файл Word повреждён или это не .docx") from error
    lines = []
    for paragraph in root.iter(f"{w}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{w}t":
                parts.append(node.text or "")
            elif node.tag == f"{w}br":
                parts.append("\n")
            elif node.tag == f"{w}tab":
                parts.append(" ")
        lines.append("".join(parts))
    return "\n".join(lines)


def _label(line: str) -> tuple[str, str] | None:
    match = LABEL_LINE.match(line)
    if not match:
        return None
    field = FIELD_BY_LABEL.get(match[1].strip().lower().replace("ё", "е"))
    has_colon = match[2] is not None
    # Без двоеточия подписью считается только заголовок markdown.
    if not field or not (has_colon or line.lstrip().startswith("#")):
        return None
    return field, (match[2] or "").strip()


def parse_text(text: str, fallback_name: str) -> list[dict]:
    """Каждое новое «Имя:» начинает следующего персонажа. Текст без подписей идёт в знания."""
    people: list[dict[str, list[str]]] = [{}]
    field = "knowledge"
    for line in text.splitlines():
        found = _label(line)
        if found:
            field, line = found
            if field == "name" and "name" in people[-1]:
                people.append({})
            people[-1].setdefault(field, [])
            if field == "name":
                people[-1]["name"].append(line)
                # После имени ждём подписи; свободный текст снова пойдёт в знания.
                field = "knowledge"
                continue
        if line.strip() or field in people[-1]:
            people[-1].setdefault(field, []).append(line)

    result = []
    for person in people:
        raw = {key: "\n".join(lines).strip() for key, lines in person.items()}
        if not any(raw.values()):
            continue
        raw["name"] = raw.get("name") or fallback_name
        raw["secrets"] = _secrets_from_text(raw.get("secrets", ""))
        result.append(clean_npc(raw))
    if not result:
        raise BadFile("файл пустой")
    return result


def _secrets_from_text(text: str) -> list[dict]:
    result = []
    for line in text.splitlines():
        line = BULLET.sub("", line).strip()
        if not line:
            continue
        match = CONDITION.search(line)
        if match and match.start() == 0 and result:
            result[-1]["condition"] = match[1].strip()
        elif match:
            result.append({"text": line[: match.start()].strip(), "condition": match[1].strip()})
        else:
            result.append({"text": line, "condition": ""})
    return result


def _from_json(data: bytes, stem: str) -> list[dict]:
    try:
        parsed = json.loads(_decode(data))
    except (json.JSONDecodeError, RecursionError) as error:
        raise BadFile("ошибка в JSON, файл не читается") from error
    if isinstance(parsed, dict) and isinstance(parsed.get("npcs"), list):
        parsed = parsed["npcs"]
    entries = parsed if isinstance(parsed, list) else [parsed]
    if not entries or not all(isinstance(entry, dict) for entry in entries):
        raise BadFile("в JSON нет персонажей")
    result = []
    for entry in entries:
        # Карточки персонажей Character Card V2 хранят поля внутри data.
        if isinstance(entry.get("data"), dict):
            entry = entry["data"]
        raw = dict(entry)
        if raw.get("description"):
            raw["personality"] = "\n".join(
                str(part) for part in (raw["description"], raw.get("personality")) if part
            )
        raw["name"] = raw.get("name") or stem
        npc = clean_npc(raw)
        avatar = _avatar_from_data_url(raw.get("avatar"))
        if avatar:
            npc["avatar"] = avatar
        result.append(npc)
    return result


def _avatar_from_data_url(value: object) -> bytes | None:
    if not isinstance(value, str) or not value.startswith("data:image/"):
        return None
    try:
        data = base64.b64decode(value.partition(",")[2], validate=True)
    except binascii.Error:
        return None
    return data if image_type(data) else None


def clean_npc(raw: dict) -> dict:
    """Приводит поля персонажа к строкам допустимой длины."""
    def text(value: object, limit: int = MAX_FIELD) -> str:
        if isinstance(value, dict):
            value = "\n".join(f"{key}: {item}" for key, item in value.items())
        elif isinstance(value, list):
            value = "\n".join(f"- {item}" for item in value)
        return str(value if value is not None else "").strip()[:limit]

    secrets = []
    raw_secrets = raw.get("secrets")
    if isinstance(raw_secrets, str):
        raw_secrets = _secrets_from_text(raw_secrets)
    for item in raw_secrets if isinstance(raw_secrets, list) else []:
        if isinstance(item, str):
            item = {"text": item}
        if isinstance(item, dict) and text(item.get("text")):
            secrets.append({
                "text": text(item.get("text"), 4000),
                "condition": text(item.get("condition"), 1000),
                "locked": item.get("locked") is True,
            })
    return {
        "name": text(raw.get("name"), 80).replace("\n", " "),
        "role": text(raw.get("role"), 200).replace("\n", " "),
        "public_desc": text(raw.get("public_desc"), 2000),
        **{key: text(raw.get(key)) for key in ("personality", "speech", "stats", "knowledge", "limits")},
        "secrets": secrets[:50],
    }
