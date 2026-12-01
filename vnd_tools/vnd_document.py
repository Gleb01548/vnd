"""Загрузка и поиск содержимого конкретного ВНД с общими лимитами работы."""

import asyncio
import logging
import re
from collections.abc import Sequence
from urllib.parse import urlencode

from .client import ConsultantClient
from .config import DEFAULT_VND_BANK_SUBSTRINGS, VndSettings
from .consultant import ConsultantDocumentStatus, normalize_consultant_document_status
from .models import DocId
from .validation import normalize_search_queries
from .vnd_banks import is_vnd_bank
from .vnd_ranking import rank_vnd_chunks

logger = logging.getLogger(__name__)

FULL_TEXT_LIMIT = 8000
TOOL_TIMEOUT_SECONDS = 60.0
MAX_CONCURRENT_DOCUMENTS = 10


def parse_vnd_doc_id(doc_id: str, *, bank_substrings: Sequence[str]) -> DocId:
    """Проверить идентификатор и принадлежность банка к ВНД до сетевого вызова."""
    match = re.fullmatch(r"([^/\s]+)/([0-9]+)", doc_id.strip())
    if match is None or int(match[2]) <= 0:
        raise ValueError("doc_id должен иметь формат BANK/положительный_номер, например SVB/12345")
    bank = match[1].upper()
    if not is_vnd_bank(bank, bank_substrings):
        raise ValueError(
            "Инструмент доступен только для ВНД: код банка в doc_id должен содержать одну из подстрок: "
            + ", ".join(bank_substrings)
        )
    return DocId(bank_name=bank, doc_num=int(match[2]))


class VndDocumentService:
    """Ограничивать полный цикл чтения ВНД общим семафором экземпляра сервиса."""

    def __init__(
        self, client: ConsultantClient, *, bank_substrings: Sequence[str] | None = None, document_base_url: str | None = None
    ) -> None:
        """Сохранить клиент и создать десять слотов на время жизни сервиса."""
        self._client = client
        self._document_base_url = (
            VndSettings(document_base_url=document_base_url) if document_base_url is not None else VndSettings()
        ).document_base_url
        self._bank_substrings = tuple(DEFAULT_VND_BANK_SUBSTRINGS if bank_substrings is None else bank_substrings)
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOCUMENTS)

    async def read(self, doc_id: str, query: str) -> str:
        """Прочитать ВНД с бюджетом 60 секунд, включая очередь и формирование ответа.

        Синхронные вызовы BM25 не прерываются таймером: превышение дедлайна
        проверяется между этапами и перед возвратом. Внешняя отмена пробрасывается.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + TOOL_TIMEOUT_SECONDS
        document = parse_vnd_doc_id(doc_id, bank_substrings=self._bank_substrings)
        query = normalize_search_queries([query])[0]

        def check_deadline() -> None:
            """Отклонить результат синхронного этапа, вышедшего за общий дедлайн."""
            if loop.time() >= deadline:
                raise TimeoutError("Истёк общий дедлайн чтения ВНД")

        timeout = asyncio.timeout_at(deadline)
        try:
            async with timeout, self._semaphore:
                check_deadline()
                blocks = await self._client.get_document_text(
                    document.bank_name,
                    document.doc_num,
                    par_num_begin=-1,
                    par_num_end=-1,
                    label=0,
                    get_contents_item=False,
                    get_ref_info=False,
                    get_ref_par_num=False,
                )
                check_deadline()
                try:
                    info = await self._client.get_document_info(document.bank_name, document.doc_num)
                except Exception as exc:
                    logger.warning("Не удалось получить статус ВНД %s: %s: %s", document, type(exc).__name__, exc)
                    info = {}
                check_deadline()
                status = normalize_consultant_document_status(info.get("status_search"))
                text = "\n".join(paragraph for block in blocks for paragraph in (block.get("text") or []))
                check_deadline()
                url = self._document_base_url + "?" + urlencode({"req": "doc", "base": document.bank_name, "n": document.doc_num})
                header = f"doc_id: {document}\nСтатус документа в СПС: {status.display}\n"
                if status.display not in ConsultantDocumentStatus:
                    header += "Актуальность документа не подтверждена.\n"
                header += f"Ссылка на документ целиком: {url}\n\n"
                if not text.strip():
                    answer = header + "СПС вернула пустой текст документа. Содержание документа не получено."
                elif len(text) <= FULL_TEXT_LIMIT:
                    answer = header + (
                        f"Возвращён весь текст документа, полученный от СПС: его длина — {len(text)} символов, "
                        f"не более {FULL_TEXT_LIMIT}. Нарезка и отбор фрагментов не применялись.\n\n"
                        f"Полный текст:\n{text}"
                    )
                else:
                    fragments = rank_vnd_chunks(text, query, check_deadline=check_deadline)
                    if not fragments:
                        answer = header + (
                            "Документ загружен, но лексических совпадений с запросом не найдено. "
                            "Это не доказывает отсутствие ответа в документе."
                        )
                    else:
                        rendered = []
                        for number, fragment in enumerate(fragments, 1):
                            chunk = fragment.chunk
                            rendered.append(
                                f"Фрагмент {number}. Символы {chunk.start + 1}–{chunk.end} "
                                f"из {len(text)} (нумерация с 1, границы включены):\n{chunk.text}"
                            )
                        answer = header + "Возвращены выбранные фрагменты, не полный документ.\n\n" + "\n\n".join(rendered)
                check_deadline()
                return answer
        except TimeoutError as exc:
            if not timeout.expired() and loop.time() < deadline:
                raise  # Собственный сетевой таймаут не выдаём за общий дедлайн.
            raise TimeoutError(
                f"ВНД {document} не обработан за отведённое время "
                f"(общий лимит {TOOL_TIMEOUT_SECONDS:g} секунд, включая ожидание свободного слота)."
            ) from exc
