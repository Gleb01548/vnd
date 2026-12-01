"""Настройки банков ВНД и ссылок для самостоятельного стенда."""

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class VndSettings(BaseModel):
    """Проверять список банков ВНД и базовый адрес ссылок."""

    model_config = ConfigDict(extra="forbid")
    document_base_url: str = "https://sberdocs.sberbank.ru/fedconsultant/cgi/online.cgi"
    vnd_bank_substrings: list[str] = Field(default_factory=lambda: ["SVB"], min_length=1)

    @field_validator("document_base_url")
    @classmethod
    def validate_document_base_url(cls, value: str) -> str:
        """Проверить адрес страницы документа без параметров запроса и фрагмента."""
        value = value.strip()
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "?" in value
            or "#" in value
        ):
            raise ValueError("Нужен HTTP(S)-адрес страницы документа без логина, пароля, query и fragment")
        return value

    @field_validator("vnd_bank_substrings")
    @classmethod
    def normalize_vnd_bank_substrings(cls, values: list[str]) -> list[str]:
        """Убрать пробелы и дубликаты, запретив пустые подстроки банков ВНД."""
        normalized = [value.strip().upper() for value in values]
        if any(not value for value in normalized):
            raise ValueError("Подстроки банков ВНД не должны быть пустыми")
        return list(dict.fromkeys(normalized))


DEFAULT_VND_BANK_SUBSTRINGS = tuple(VndSettings().vnd_bank_substrings)
