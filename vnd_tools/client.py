"""Прямой gRPC-клиент ConsExt с контрактом и повторами клиента к-агента."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar, cast

import grpc
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import Message

from .generated import consult_ext_service_pb2 as cons_pb2
from .generated import consult_ext_service_pb2_grpc as cons_grpc

logger = logging.getLogger(__name__)
ResultT = TypeVar("ResultT")
SearchChunk = dict[str, Any]
DocumentTextChunk = dict[str, Any]
RPC_TIMEOUT_SECONDS = 60.0
_MAX_ATTEMPTS = 3
_INITIAL_BACKOFF_S = 0.2
_MAX_BACKOFF_S = 2.0
_RETRYABLE_CODES = {grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.RESOURCE_EXHAUSTED}


def as_dict(message: Message) -> dict[str, Any]:
    """Преобразовать protobuf в словарь с исходными именами полей."""
    return MessageToDict(message, preserving_proto_field_name=True)


class ConsultantClient:
    """Использовать переданный канал без авторизации; выполнять RPC как к-агент."""

    def __init__(self, channel, *, timeout_s: float = RPC_TIMEOUT_SECONDS, max_concurrency: int = 5) -> None:
        """Создать stub, общий дедлайн операции и общий семафор RPC."""
        if timeout_s <= 0:
            raise ValueError("timeout_s должен быть положительным")
        if max_concurrency <= 0:
            raise ValueError("max_concurrency должен быть положительным")
        self.timeout_s = timeout_s
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self.stub = cons_grpc.ConsExtStub(channel)

    async def _call_with_retry(
        self, operation: Callable[[float], Awaitable[ResultT]], *, operation_name: str = "consultant_grpc"
    ) -> ResultT:
        """Ограничить всю операцию общим дедлайном без инфраструктурных метрик."""
        del operation_name
        async with asyncio.timeout(self.timeout_s):
            return await self._retry(operation)

    async def _retry(
        self,
        operation: Callable[[float], Awaitable[ResultT]],
    ) -> ResultT:
        """Выполнить RPC с общим дедлайном и повторами временных ошибок.

        Args:
            operation: Асинхронная функция одного RPC. Она получает оставшееся
                время общего дедлайна в секундах.

        Returns:
            Значение, возвращённое ``operation``.

        Raises:
            TimeoutError: Если общий дедлайн истёк до начала попытки.
            grpc.aio.AioRpcError: Если ошибка не подлежит повтору, попытки
                исчерпаны или времени на задержку не осталось.

        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout_s

        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                async with self._semaphore:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise TimeoutError(f"Истёк общий тайм-аут gRPC-операции ({self.timeout_s:g} сек.)")
                    return await operation(remaining)
            except grpc.aio.AioRpcError as exc:
                if attempt == _MAX_ATTEMPTS or exc.code() not in _RETRYABLE_CODES:
                    raise

                base_delay = min(
                    _INITIAL_BACKOFF_S * (2 ** (attempt - 1)),
                    _MAX_BACKOFF_S,
                )
                delay = base_delay * random.uniform(0.8, 1.2)
                remaining = deadline - loop.time()
                if remaining <= delay:
                    raise
                logger.warning(
                    "Повтор временно недоступной gRPC-операции К+: попытка %s/%s, статус %s, задержка %.3f с",
                    attempt,
                    _MAX_ATTEMPTS,
                    exc.code().name,
                    delay,
                )
                await asyncio.sleep(delay)

        raise AssertionError("цикл retry должен вернуть результат или исключение")

    @staticmethod
    def _document(base: str, doc_num: int) -> Message:
        """Собрать protobuf-идентификатор документа ``BankDocExt``.

        Args:
            base: Непустое имя информационной базы.
            doc_num: Положительный номер документа.

        Returns:
            Идентификатор документа для запросов ConsExt.

        Raises:
            ValueError: Если база пуста или номер документа не положительный.

        """
        if not base.strip():
            raise ValueError("base не должен быть пустым")
        if doc_num <= 0:
            raise ValueError("doc_num должен быть положительным")
        return cons_pb2.BankDocExt(bank_name=base, doc_num=doc_num)

    async def quick_search(
        self,
        query: str,
        *,
        get_title: bool = True,
        get_highlight_info: bool = True,
        get_contents_item: bool = True,
        get_universal_ref: bool = True,
        chunk_size: int = 0,
        max_results: int | None = None,
    ) -> list[SearchChunk]:
        """Быстрый поиск документов (``QuickSearchExt``).

        Args:
            query: обязательная поисковая строка.
            get_title: вернуть название документа.
            get_highlight_info: вернуть snippet/цитаты с подсветкой.
            get_contents_item: вернуть пункт оглавления (дерево ``parent_item``).
            get_universal_ref: вернуть универсальную ссылку.
            chunk_size: размер пакета; ``0`` — выбирает сервер.
            max_results: клиентский лимит документов; ``None`` не ограничивает.

        Returns:
            JSON chunks ответа; документы находятся в ``chunk["documents"]``.

        Raises:
            ValueError: Если ``query`` пуст после удаления пробелов.

        """
        query = query.strip()
        if not query:
            raise ValueError("query обязателен и не должен быть пустым")
        request = cons_pb2.QuickSearchExtRequest(
            query=query,
            get_title=get_title,
            get_highlight_info=get_highlight_info,
            get_contents_item=get_contents_item,
            get_universal_ref=get_universal_ref,
            chunk_size=chunk_size,
        )

        async def collect(timeout: float) -> list[SearchChunk]:
            """Материализовать поток поиска в пределах оставшегося дедлайна."""
            chunks: list[SearchChunk] = []
            remaining = max_results
            call = self.stub.QuickSearchExt(request, timeout=timeout, wait_for_ready=True)
            try:
                async for message in call:
                    raw_chunk = as_dict(message)
                    raw_chunk.setdefault("documents", [])
                    chunk = cast(SearchChunk, raw_chunk)
                    if remaining is not None:
                        documents = chunk.get("documents", [])[:remaining]
                        chunk["documents"] = documents
                        remaining -= len(documents)
                    chunks.append(chunk)
                    if remaining is not None and remaining <= 0:
                        break
            finally:
                cancel = getattr(call, "cancel", None)
                if cancel is not None:
                    cancel()
            return chunks

        return await self._call_with_retry(collect, operation_name="consultant_quick_search")

    async def get_document_info(self, base: str, doc_num: int) -> dict[str, Any]:
        """Получить карточку документа через ``GetDocAttrInfo``.

        Args:
            base: имя информационной базы документа, не ``slice_name``.
            doc_num: номер документа в этой ИБ (> 0).

        Returns:
            JSON-словарь с названием, видом документа, номерами, органами,
            датами и количеством абзацев.

        Raises:
            ValueError: Если база пуста или номер документа не положительный.

        """
        request = cons_pb2.GetDocAttrInfoRequest(
            doc=self._document(base, doc_num),
        )

        async def call(timeout: float) -> dict[str, Any]:
            """Выполнить unary RPC метаданных с оставшимся дедлайном."""
            response = await self.stub.GetDocAttrInfo(
                request,
                timeout=timeout,
                wait_for_ready=True,
            )
            return as_dict(response)

        return await self._call_with_retry(call, operation_name="consultant_doc_info")

    async def get_document_text(
        self,
        base: str,
        doc_num: int,
        *,
        par_num_begin: int = -1,
        par_num_end: int = -1,
        label: int = 0,
        get_title: bool = True,
        get_text: bool = True,
        get_contents_item: bool = True,
        get_ref_info: bool = True,
        get_ref_par_num: bool = True,
        chunk_size: int = 0,
    ) -> list[DocumentTextChunk]:
        """Получить текст/блок документа (``GetDocBlockInfo``).

        Args:
            base: имя ИБ (``bank_name``), не slice_name.
            doc_num: номер документа (> 0).
            par_num_begin: начальный абзац; ``-1`` — с первого.
            par_num_end: конечный абзац; ``-1`` — до последнего.
            label: метка нормы для совместимости с MCP; в gRPC не используется.
            get_title: вернуть название документа.
            get_text: вернуть текст абзацев (``chunk["text"]`` — list[str]).
            get_contents_item: вернуть пункты оглавления для диапазона.
            get_ref_info: запросить прямые ссылки из текста.
            get_ref_par_num: номера абзацев в ссылках.
            chunk_size: размер пакета; ``0`` — выбирает сервер.

        Returns:
            JSON chunks ``GetDocBlockInfo``. Обычно один chunk.

        Raises:
            ValueError: Если база пуста или номер документа не положительный.

        """
        del label
        request = cons_pb2.GetDocBlockInfoRequest(
            doc=self._document(base, doc_num),
            par_num_begin=par_num_begin,
            par_num_end=par_num_end,
            get_title=get_title,
            get_text=get_text,
            get_contents_item=get_contents_item,
            get_ref_info=get_ref_info,
            get_ref_par_num=get_ref_par_num,
            chunk_size=chunk_size,
        )

        async def collect(timeout: float) -> list[DocumentTextChunk]:
            """Материализовать поток текста в пределах оставшегося дедлайна."""
            chunks: list[DocumentTextChunk] = []
            async for message in self.stub.GetDocBlockInfo(
                request,
                timeout=timeout,
                wait_for_ready=True,
            ):
                raw_chunk = as_dict(message)
                raw_chunk.setdefault("text", [])
                chunks.append(cast(DocumentTextChunk, raw_chunk))
            return chunks

        return await self._call_with_retry(collect, operation_name="consultant_get_document_text")
