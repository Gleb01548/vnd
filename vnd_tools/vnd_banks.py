"""Общее правило отнесения информационного банка К+ к ВНД."""

from collections.abc import Sequence


def is_vnd_bank(bank_name: str, bank_substrings: Sequence[str]) -> bool:
    """Проверить вхождение любой настроенной подстроки без учёта регистра."""
    bank = bank_name.upper()
    return any(substring.upper() in bank for substring in bank_substrings)
