"""Поиск названий и идентификаторов внутренних нормативных документов банка."""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from .client import ConsultantClient
from .config import DEFAULT_VND_BANK_SUBSTRINGS
from .consultant import ConsultantDocumentStatusInfo, normalize_consultant_document_status
from .validation import normalize_search_queries
from .vnd_banks import is_vnd_bank

VND_TITLE_LIMIT = 10
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VndSearchDocument:
    """Реквизиты ВНД для последующей загрузки его текста."""

    doc_id: str
    title: str
    status: ConsultantDocumentStatusInfo = field(default_factory=ConsultantDocumentStatusInfo)


class VndSearchService:
    """Искать ВНД через клиент, общий для вызовов экземпляра сервиса."""

    def __init__(self, client: ConsultantClient, *, bank_substrings: Sequence[str] | None = None) -> None:
        """Сохранить общий Consultant-клиент приложения."""
        self._client = client
        self._bank_substrings = tuple(DEFAULT_VND_BANK_SUBSTRINGS if bank_substrings is None else bank_substrings)

    async def search(self, query: str) -> list[VndSearchDocument]:
        """Вернуть первые десять уникальных ВНД со статусами в порядке выдачи К+."""
        query = normalize_search_queries([query])[0]
        chunks = await self._client.quick_search(
            query=query,
            get_title=True,
            get_highlight_info=False,
            get_contents_item=False,
            get_universal_ref=False,
            max_results=None,
        )
        documents: list[VndSearchDocument] = []
        seen: set[tuple[str, int]] = set()
        for chunk in chunks:
            for document in chunk.get("documents", []):
                label = document.get("doc_par_label") or {}
                bank = str(label.get("bank_name") or "").upper()
                if not is_vnd_bank(bank, self._bank_substrings):
                    continue
                doc_num = label.get("doc_num")
                title = document.get("title")
                if doc_num is None or not isinstance(title, str) or not title.strip():
                    continue
                key = (bank, int(doc_num))
                if key in seen:
                    continue
                seen.add(key)
                documents.append(VndSearchDocument(doc_id=f"{bank}/{key[1]}", title=title.strip()))
                if len(documents) == VND_TITLE_LIMIT:
                    break
            if len(documents) == VND_TITLE_LIMIT:
                break
        return list(await asyncio.gather(*(self._with_status(document) for document in documents)))

    async def _with_status(self, document: VndSearchDocument) -> VndSearchDocument:
        """Добавить статус выбранного ВНД, сохранив карточку при ошибке запроса."""
        bank, number = document.doc_id.split("/")
        try:
            info = await self._client.get_document_info(bank, int(number))
            status = normalize_consultant_document_status(info.get("status_search"))
        except Exception as exc:
            logger.warning("Не удалось получить статус найденного ВНД %s: %s: %s", document.doc_id, type(exc).__name__, exc)
            status = ConsultantDocumentStatusInfo()
        return replace(document, status=status)
