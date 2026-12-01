"""Доменные модели метаданных КонсультантПлюс."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class ConsultantDocumentStatus(StrEnum):
    """Нормализованный статус документа в СПС."""

    ACTIVE = "Действует"
    NOT_IN_FORCE = "Не вступил в силу"
    REPEALED_OR_CANCELED = "Утратил силу или отменён"


class ConsultantDocumentStatusInfo(BaseModel):
    """Исходный и нормализованный статус документа."""

    raw: str | None = None
    normalized: ConsultantDocumentStatus | None = None

    @property
    def display(self) -> str:
        """Вернуть нормализованное, исходное или резервное значение."""
        if self.normalized is not None:
            return self.normalized.value
        if self.raw and self.raw.strip():
            return self.raw
        return "Не удалось определить"


_STATUS_SEARCH_MAP = {
    "Все акты, кроме утративших силу, отмененных и не вступивших в силу": (ConsultantDocumentStatus.ACTIVE),
    "Все акты, кроме утративших силу и отмененных": (ConsultantDocumentStatus.ACTIVE),
    "Не вступил в силу": ConsultantDocumentStatus.NOT_IN_FORCE,
    "Утратил силу или отменен": ConsultantDocumentStatus.REPEALED_OR_CANCELED,
}


def normalize_consultant_document_status(
    raw_status: Any,
) -> ConsultantDocumentStatusInfo:
    """Нормализовать ``status_search``, не теряя новые значения СПС."""
    if not isinstance(raw_status, str):
        return ConsultantDocumentStatusInfo()

    normalized = _STATUS_SEARCH_MAP.get(raw_status.strip())
    return ConsultantDocumentStatusInfo(
        raw=raw_status,
        normalized=normalized,
    )
