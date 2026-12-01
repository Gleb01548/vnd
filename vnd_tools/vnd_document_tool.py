"""Инструмент чтения конкретного ВНД и поиска по его полному тексту."""

from collections.abc import Sequence

from .client import ConsultantClient
from .search_inputs import SearchQuery, VndDocumentInput
from .vnd_document import VndDocumentService


class VndDocumentTool:
    """Предоставлять агенту чтение ВНД через сервис с общими лимитами."""

    def __init__(
        self, k_client: ConsultantClient, *, bank_substrings: Sequence[str] | None = None, document_base_url: str | None = None
    ) -> None:
        """Создать один сервис на время жизни инструмента и графа агента."""
        self._service = VndDocumentService(k_client, bank_substrings=bank_substrings, document_base_url=document_base_url)

    async def vnd_document_tool(self, doc_id: str, query: SearchQuery) -> str:
        """Прочитать конкретный внутренний нормативный документ банка (ВНД).

        Принимает только doc_id настроенных банков ВНД. Получи идентификатор через
        vnd_search_tool. Документы до 8000 символов возвращаются целиком с явной отметкой.
        Для более длинных возвращаются до трёх исходных фрагментов по запросу.
        BM25 сопоставляет слова и их формы, но не гарантирует понимания синонимов
        и точного поиска пункта. Фрагменты могут пересекаться и не заменяют весь
        документ. Возвращает статус документа в СПС; если статус неизвестен,
        актуальность не подтверждена, но доступный текст возвращается.

        Args:
            doc_id: Идентификатор ВНД в формате BANK/doc_num, например SVB/12345.
            query: Вопрос или ключевые слова для поиска внутри выбранного ВНД.

        Returns:
            Полный текст либо до трёх фрагментов с doc_id, ссылкой и границами.
            Пустой текст и отсутствие совпадений обозначаются отдельно.

        """
        params = VndDocumentInput(doc_id=doc_id, query=query)
        return await self._service.read(params.doc_id, params.query)
