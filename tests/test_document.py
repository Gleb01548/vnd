"""Проверки чтения ВНД, статуса, семафора и дедлайна самостоятельного стенда."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from vnd_tools.vnd_document import VndDocumentService
from vnd_tools.vnd_document_tool import VndDocumentTool


@pytest.mark.asyncio
@pytest.mark.parametrize("doc_id", ["LAW/123", "SVB", "SVB/0", "SVB/-1", "SVB/1/2", "LAW/1SVB", "SVB /1", "SVB/x"])
async def test_invalid_document_never_reaches_network(doc_id):
    client = AsyncMock()
    client.get_document_info.return_value = {}
    with pytest.raises(ValueError):
        await VndDocumentTool(client).vnd_document_tool(doc_id, "залог")
    client.get_document_text.assert_not_awaited()
    client.get_document_info.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw,expected,unconfirmed",
    [
        ("Действует", "Действует", False),
        ("Не вступил в силу", "Не вступил в силу", False),
        ("Утратил силу или отменен", "Утратил силу или отменён", False),
        ("Специальный статус банка", "Специальный статус банка", True),
        (None, "Не удалось определить", True),
    ],
)
async def test_document_status_is_returned_without_discarding_text(raw, expected, unconfirmed):
    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.return_value = [{"text": ["Текст ВНД"]}]
    client.get_document_info.return_value = {"status_search": raw}
    output = await VndDocumentService(client).read("SVB/1", "залог")
    assert f"Статус документа в СПС: {expected}\n" in output
    assert ("Актуальность документа не подтверждена" in output) is unconfirmed
    assert output.endswith("Полный текст:\nТекст ВНД")


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RuntimeError("Нет доступа"), TimeoutError("Таймаут карточки")])
async def test_status_error_keeps_loaded_text(error):
    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.return_value = [{"text": ["Текст ВНД"]}]
    client.get_document_info.side_effect = error
    output = await VndDocumentService(client).read("SVB/1", "залог")
    assert "Статус документа в СПС: Не удалось определить" in output
    assert "Актуальность документа не подтверждена" in output
    assert output.endswith("Полный текст:\nТекст ВНД")


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["cancel", "timeout"])
async def test_status_request_obeys_cancellation_deadline_and_releases_slot(outcome):
    started = asyncio.Event()

    async def blocked(*_args):
        started.set()
        await asyncio.Event().wait()

    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.return_value = [{"text": ["Текст ВНД"]}]
    client.get_document_info.side_effect = blocked
    with patch("vnd_tools.vnd_document.MAX_CONCURRENT_DOCUMENTS", 1):
        service = VndDocumentService(client)
    with patch("vnd_tools.vnd_document.TOOL_TIMEOUT_SECONDS", 0.02 if outcome == "timeout" else 60):
        task = asyncio.create_task(service.read("SVB/1", "залог"))
        try:
            await asyncio.wait_for(started.wait(), 1)
            if outcome == "cancel":
                task.cancel()
            with pytest.raises(asyncio.CancelledError if outcome == "cancel" else TimeoutError):
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    client.get_document_info.side_effect = None
    client.get_document_info.return_value = {}
    assert "Полный текст" in await asyncio.wait_for(service.read("SVB/2", "залог"), 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("bank", ["svb", "svb_archive", "XSVB01"])
async def test_svb_substring_matches_case_insensitively(bank):
    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.return_value = [{"text": ["Текст"]}]
    output = await VndDocumentTool(client).vnd_document_tool(f"{bank}/12", "несуществующий вопрос")
    assert f"doc_id: {bank.upper()}/12" in output
    assert output.endswith("Полный текст:\nТекст")
    client.get_document_info.assert_awaited_once_with(bank.upper(), 12)


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["", " \n ", "я" * 501])
async def test_query_validation_precedes_loading(query):
    client = AsyncMock()
    client.get_document_info.return_value = {}
    with pytest.raises(ValidationError):
        await VndDocumentTool(client).vnd_document_tool("SVB/1", query)
    client.get_document_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_text_no_matches_and_network_error_are_distinct():
    client = AsyncMock()
    client.get_document_info.return_value = {}
    service = VndDocumentService(client)
    client.get_document_text.return_value = [{"text": [" \n "]}]
    assert "СПС вернула пустой текст" in await service.read("SVB/1", "залог")
    client.get_document_text.return_value = [{"text": ["отпуск " * 1500]}]
    assert "лексических совпадений с запросом не найдено" in await service.read("SVB/1", "кварк")
    client.get_document_text.side_effect = RuntimeError("Сбой загрузки")
    with pytest.raises(RuntimeError, match="Сбой загрузки"):
        await service.read("SVB/1", "залог")


@pytest.mark.asyncio
async def test_all_transport_blocks_are_included_in_short_document():
    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.return_value = [{"text": ["Первый", "Второй"]}, {"text": ["Третий"]}]
    output = await VndDocumentTool(client).vnd_document_tool("SVB/1", "вопрос")
    assert output.endswith("Полный текст:\nПервый\nВторой\nТретий")


@pytest.mark.asyncio
async def test_transport_timeout_is_not_relabelled_as_expired_tool_deadline():
    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.side_effect = TimeoutError("Таймаут транспорта")
    with pytest.raises(TimeoutError, match=r"^Таймаут транспорта$"):
        await VndDocumentService(client).read("SVB/1", "текст")


@pytest.mark.asyncio
async def test_at_most_ten_calls_load_documents_and_eleventh_waits():
    gate = asyncio.Event()
    ten_started = asyncio.Event()
    active = maximum = calls = 0

    async def load(*_args, **_kwargs):
        nonlocal active, maximum, calls
        active += 1
        calls += 1
        maximum = max(maximum, active)
        if calls == 10:
            ten_started.set()
        try:
            await gate.wait()
            return [{"text": ["Текст"]}]
        finally:
            active -= 1

    client = SimpleNamespace(get_document_text=load, get_document_info=AsyncMock(return_value={}))
    service = VndDocumentService(client)
    tasks = [asyncio.create_task(service.read(f"SVB/{n}", "текст")) for n in range(1, 12)]
    try:
        await asyncio.wait_for(ten_started.wait(), 1)
        await asyncio.sleep(0)
        assert calls == maximum == 10
        gate.set()
        results = await asyncio.wait_for(asyncio.gather(*tasks), 1)
        assert len(results) == calls == 11
        assert maximum == 10
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_waiting_for_slot_consumes_total_deadline():
    gate = asyncio.Event()
    started = asyncio.Event()

    async def load(*_args, **_kwargs):
        started.set()
        await gate.wait()
        return [{"text": ["Текст"]}]

    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.side_effect = load
    with patch("vnd_tools.vnd_document.MAX_CONCURRENT_DOCUMENTS", 1):
        service = VndDocumentService(client)
    first = asyncio.create_task(service.read("SVB/1", "текст"))
    try:
        await asyncio.wait_for(started.wait(), 1)
        with (
            patch("vnd_tools.vnd_document.TOOL_TIMEOUT_SECONDS", 0.02),
            pytest.raises(TimeoutError, match="ожидание свободного слота"),
        ):
            await service.read("SVB/2", "текст")
        assert client.get_document_text.await_count == 1
        gate.set()
        await first
        assert "Полный текст" in await service.read("SVB/3", "текст")
    finally:
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["cancel", "timeout", "error"])
async def test_slot_is_released_after_unsuccessful_loading(outcome):
    started = asyncio.Event()

    async def blocked(*_args, **_kwargs):
        started.set()
        if outcome == "error":
            raise RuntimeError("Сеть недоступна")
        await asyncio.Event().wait()

    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.side_effect = blocked
    with patch("vnd_tools.vnd_document.MAX_CONCURRENT_DOCUMENTS", 1):
        service = VndDocumentService(client)
    with patch("vnd_tools.vnd_document.TOOL_TIMEOUT_SECONDS", 0.02 if outcome == "timeout" else 60):
        task = asyncio.create_task(service.read("SVB/1", "текст"))
        try:
            await asyncio.wait_for(started.wait(), 1)
            if outcome == "cancel":
                task.cancel()
            expected = {"cancel": asyncio.CancelledError, "timeout": TimeoutError, "error": RuntimeError}[outcome]
            with pytest.raises(expected):
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    client.get_document_text.side_effect = None
    client.get_document_text.return_value = [{"text": ["Текст"]}]
    assert "Полный текст" in await asyncio.wait_for(service.read("SVB/2", "текст"), 1)


@pytest.mark.asyncio
async def test_overdue_synchronous_ranking_result_is_rejected_and_slot_released():
    client = AsyncMock()
    client.get_document_info.return_value = {}
    client.get_document_text.return_value = [{"text": ["текст " * 1500]}]

    def slow_rank(*_args, **_kwargs):
        time.sleep(0.03)
        return []

    with patch("vnd_tools.vnd_document.MAX_CONCURRENT_DOCUMENTS", 1):
        service = VndDocumentService(client)
    with (
        patch("vnd_tools.vnd_document.TOOL_TIMEOUT_SECONDS", 0.01),
        patch("vnd_tools.vnd_document.rank_vnd_chunks", slow_rank),
        pytest.raises(TimeoutError, match="общий лимит"),
    ):
        await service.read("SVB/1", "текст")
    client.get_document_text.return_value = [{"text": ["Текст"]}]
    assert "Полный текст" in await asyncio.wait_for(service.read("SVB/2", "текст"), 1)
