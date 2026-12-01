"""Прямое gRPC-подключение самостоятельного стенда к КонсультантПлюс."""

import asyncio
import json
import os
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import grpc
from dotenv import dotenv_values

from .client import ConsultantClient
from .config import VndSettings
from .vnd_document_tool import VndDocumentTool
from .vnd_search_tool import VndSearchTool


class VndTools:
    """Два инструмента с собственными сервисами и общим соединением."""

    def __init__(
        self, client: ConsultantClient, *, bank_substrings: Sequence[str] | None = None, document_base_url: str | None = None
    ) -> None:
        """Создать инструменты с общим клиентом на весь контекст подключения."""
        self.vnd_search_tool = VndSearchTool(client, bank_substrings=bank_substrings).vnd_search_tool
        self.vnd_document_tool = VndDocumentTool(
            client, bank_substrings=bank_substrings, document_base_url=document_base_url
        ).vnd_document_tool


def resolve_channel_target(base_url: str) -> tuple[str, bool]:
    """Извлечь host:port; схема https включает TLS без авторизации."""
    value = base_url.strip()
    parsed = urlsplit(value if "://" in value else f"//{value}")
    if parsed.scheme not in {"", "http", "https"}:
        raise ValueError("BASE_URL должен быть host:port, http://host:port или https://host:port")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("BASE_URL должен содержать адрес gRPC-сервера без пути, учётных данных и параметров")
    port = parsed.port
    if port is None:
        port = {"http": 80, "https": 443}.get(parsed.scheme)
    if not port:
        raise ValueError("Укажите порт gRPC-сервера в BASE_URL")
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    return f"{host}:{port}", parsed.scheme == "https"


@asynccontextmanager
async def open_tools(env_file: str | Path | None = None) -> AsyncIterator[VndTools]:
    """Открыть gRPC-канал без авторизации и закрыть его при выходе из контекста.

    По умолчанию читается только .env этого стенда, без поиска в родителях.
    Переменные процесса имеют приоритет над значениями файла.
    """
    env_path = Path(env_file) if env_file is not None else Path(__file__).resolve().parent.parent / ".env"
    values = {**dotenv_values(env_path), **os.environ}

    url = (values.get("BASE_URL") or "").strip()
    if not url:
        raise ValueError(f"Задайте BASE_URL в {env_path} или окружении процесса")
    overrides = {}
    if "VND_BANK_SUBSTRINGS" in values:
        overrides["vnd_bank_substrings"] = json.loads(values["VND_BANK_SUBSTRINGS"] or "")
    if "EXTERNAL__KPLUS__DOCUMENT_BASE_URL" in values:
        overrides["document_base_url"] = values["EXTERNAL__KPLUS__DOCUMENT_BASE_URL"] or ""
    config = VndSettings(**overrides)
    target, tls = resolve_channel_target(url)
    channel = grpc.aio.secure_channel(target, grpc.ssl_channel_credentials()) if tls else grpc.aio.insecure_channel(target)
    async with channel:
        async with asyncio.timeout(60):
            await channel.channel_ready()
        yield VndTools(
            ConsultantClient(channel),
            bank_substrings=config.vnd_bank_substrings,
            document_base_url=config.document_base_url,
        )
