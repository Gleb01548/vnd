"""Проверки статусов в поисковой выдаче ВНД."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from vnd_tools.vnd_search_tool import VndSearchTool


def _document(bank: str, number: int, title: str) -> dict:
    """Собрать поисковую карточку с лишними полями, не нужными в ответе."""
    return {
        "doc_par_label": {"bank_name": bank, "doc_num": number, "label": 100001},
        "title": title,
        "universal_ref": "https://example.test/document",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,expected",
    [
        ("Не вступил в силу", "Не вступил в силу"),
        ("Утратил силу или отменен", "Утратил силу или отменён"),
        ("Специальный статус", "Специальный статус"),
        (None, "Не удалось определить"),
        (RuntimeError("Карточка недоступна"), "Не удалось определить"),
        (TimeoutError("Таймаут карточки"), "Не удалось определить"),
    ],
)
async def test_status_and_errors_preserve_documents_and_search_order(status, expected):
    client = AsyncMock()
    client.quick_search.return_value = [{"documents": [_document("SVB", 1, "Первый"), _document("SVB", 2, "Второй")]}]

    async def info(bank, number):
        assert bank == "SVB"
        if number == 1:
            await asyncio.sleep(0.01)
            if isinstance(status, Exception):
                raise status
            return {"status_search": status}
        return {"status_search": "Действует"}

    client.get_document_info.side_effect = info
    output = await VndSearchTool(client).vnd_search_tool("залог")
    assert output == (
        f"1. Первый\ndoc_id: SVB/1\nСтатус документа в СПС: {expected}\n\n"
        "2. Второй\ndoc_id: SVB/2\nСтатус документа в СПС: Действует"
    )
    assert client.get_document_info.await_count == 2
    client.get_document_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancellation_stops_all_status_requests():
    client = AsyncMock()
    client.quick_search.return_value = [{"documents": [_document("SVB", n, str(n)) for n in range(1, 11)]}]
    all_started = asyncio.Event()
    started = []
    cancelled = []

    async def info(bank, number):
        started.append(number)
        if len(started) == 10:
            all_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(number)

    client.get_document_info.side_effect = info
    task = asyncio.create_task(VndSearchTool(client).vnd_search_tool("залог"))
    try:
        await asyncio.wait_for(all_started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert sorted(cancelled) == list(range(1, 11))
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
