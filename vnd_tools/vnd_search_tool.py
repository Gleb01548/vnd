"""Инструмент поиска названий ВНД без загрузки их содержимого."""

from collections.abc import Sequence

from .client import ConsultantClient
from .search_inputs import SearchQuery, VndSearchInput
from .vnd_search import VndSearchService


class VndSearchTool:
    """Предоставлять агенту поиск названий ВНД через общий Consultant-клиент."""

    def __init__(self, k_client: ConsultantClient, *, bank_substrings: Sequence[str] | None = None) -> None:
        """Создать один сервис на время жизни инструмента и графа агента."""
        self._service = VndSearchService(k_client, bank_substrings=bank_substrings)

    async def vnd_search_tool(self, query: SearchQuery) -> str:
        """Найти названия внутренних нормативных документов банка (ВНД).

        Оставляет только ВНД и возвращает первые десять уникальных документов.
        Возвращаются названия, doc_id и статусы в СПС; тексты не загружаются.
        При ошибке получения статуса документ остаётся с отметкой «Не удалось определить».
        Для чтения выбранного ВНД передай его doc_id в vnd_document_tool.
        Название не подтверждает содержание документа; не делай из него выводов
        о внутренних правилах банка.

        Args:
            query: Короткий запрос по названию, реквизитам или теме ВНД.

        Returns:
            До десяти названий ВНД с doc_id и статусом или сообщение, что ВНД не найдены.

        """
        params = VndSearchInput(query=query)
        documents = await self._service.search(params.query)
        if not documents:
            return "ВНД не найдены."
        return "\n\n".join(
            f"{index}. {doc.title}\ndoc_id: {doc.doc_id}\nСтатус документа в СПС: {doc.status.display}"
            for index, doc in enumerate(documents, 1)
        )
