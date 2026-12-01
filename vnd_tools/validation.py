"""Общие ограничения входных данных для поисковых интеграций."""

from __future__ import annotations

from collections.abc import Sequence

MAX_SEARCH_QUERIES = 5
MAX_SEARCH_QUERY_LENGTH = 500


def normalize_search_queries(queries: Sequence[str]) -> list[str]:
    """Проверить и нормализовать ограниченный пакет поисковых запросов."""
    if isinstance(queries, str):
        raise ValueError("queries должен быть последовательностью строк, а не строкой")

    normalized = list(queries)
    if not 1 <= len(normalized) <= MAX_SEARCH_QUERIES:
        raise ValueError(f"Количество поисковых запросов должно быть от 1 до {MAX_SEARCH_QUERIES}")

    result: list[str] = []
    for query in normalized:
        if not isinstance(query, str):
            raise ValueError("Каждый поисковый запрос должен быть строкой")
        stripped = query.strip()
        if not stripped:
            raise ValueError("Поисковые запросы не должны быть пустыми")
        if len(stripped) > MAX_SEARCH_QUERY_LENGTH:
            raise ValueError(f"Длина поискового запроса не должна превышать {MAX_SEARCH_QUERY_LENGTH} символов")
        result.append(stripped)
    return result
