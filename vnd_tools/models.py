"""Минимальная модель идентификатора документа без зависимостей от агента."""

from dataclasses import dataclass


@dataclass(frozen=True)
class DocId:
    """Идентификатор документа в банке КонсультантПлюс."""

    bank_name: str
    doc_num: int

    def __str__(self) -> str:
        """Вернуть переносимое представление BANK/номер."""
        return f"{self.bank_name}/{self.doc_num}"
