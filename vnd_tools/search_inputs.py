"""Схемы аргументов двух инструментов ВНД."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .validation import MAX_SEARCH_QUERY_LENGTH, normalize_search_queries

SearchQuery = Annotated[str, Field(min_length=1, max_length=MAX_SEARCH_QUERY_LENGTH)]


class VndSearchInput(BaseModel):
    """Аргументы поиска названий внутренних нормативных документов."""

    model_config = ConfigDict(extra="forbid")
    query: SearchQuery

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        """Обрезать пробелы и проверить непустой поисковый запрос."""
        return normalize_search_queries([value])[0]


class VndDocumentInput(VndSearchInput):
    """Аргументы чтения конкретного ВНД и поиска фрагментов в его тексте."""

    doc_id: Annotated[str, Field(min_length=1)]
