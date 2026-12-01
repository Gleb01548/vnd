"""Проверки инструментов через настоящий локальный gRPC-сервер ConsExt."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import grpc
import pytest
import pytest_asyncio
from pydantic import ValidationError

from vnd_tools import VndTools, open_tools
from vnd_tools.client import ConsultantClient
from vnd_tools.config import VndSettings
from vnd_tools.connection import resolve_channel_target
from vnd_tools.generated import consult_ext_service_pb2 as cons
from vnd_tools.generated import consult_ext_service_pb2_grpc as cons_grpc


def document(bank, number, title):
    """Создать protobuf-карточку документа без текста."""
    return cons.QuickSearchExtDocInfo(doc_par_label=cons.BankDocLabelParagraphExt(bank_name=bank, doc_num=number), title=title)


@pytest_asyncio.fixture
async def rpc():
    """Открыть тестовый ConsExt на свободном локальном порту без авторизации."""
    state = SimpleNamespace(
        search_chunks=[],
        text_chunks=[],
        calls=[],
        error=None,
        block=False,
        started=asyncio.Event(),
        cancelled=asyncio.Event(),
        status="Все акты, кроме утративших силу и отмененных",
        status_error=None,
        status_block=False,
        status_started=asyncio.Event(),
        transient_failures=0,
        transient_code=grpc.StatusCode.UNAVAILABLE,
    )

    async def responses(name, request, context, chunks):
        """Записать запрос и вернуть поток, ошибку или ожидать отмены."""
        state.calls.append((name, request))
        metadata = dict(context.invocation_metadata())
        assert "authorization" not in metadata and "x-api-key" not in metadata
        state.started.set()
        try:
            if state.transient_failures:
                state.transient_failures -= 1
                await context.abort(state.transient_code, "Временный сбой")
            if state.error is not None:
                await context.abort(state.error, "Ошибка загрузки")
            if state.block:
                await asyncio.Event().wait()
            for chunk in chunks:
                yield chunk
        except asyncio.CancelledError:
            state.cancelled.set()
            raise

    class Servicer(cons_grpc.ConsExtServicer):
        """Обслуживать три настоящих RPC с сериализацией protobuf."""

        async def GetDocAttrInfo(self, request, context):
            """Вернуть карточку со статусом или смоделировать сбой её получения."""
            state.calls.append(("info", request))
            metadata = dict(context.invocation_metadata())
            assert "authorization" not in metadata and "x-api-key" not in metadata
            state.status_started.set()
            if state.transient_failures:
                state.transient_failures -= 1
                await context.abort(state.transient_code, "Временный сбой")
            if state.status_error is not None:
                await context.abort(state.status_error, "Карточка недоступна")
            try:
                if state.status_block:
                    await asyncio.Event().wait()
                return cons.GetDocAttrInfoResponse(status_search=state.status)
            except asyncio.CancelledError:
                state.cancelled.set()
                raise

        async def QuickSearchExt(self, request, context):
            """Вернуть поток поисковых карточек."""
            async for chunk in responses("search", request, context, state.search_chunks):
                yield chunk

        async def GetDocBlockInfo(self, request, context):
            """Вернуть поток абзацев полного документа."""
            async for chunk in responses("read", request, context, state.text_chunks):
                yield chunk

    server = grpc.aio.server()
    cons_grpc.add_ConsExtServicer_to_server(Servicer(), server)
    port = server.add_insecure_port("127.0.0.1:0")
    assert port
    state.target = f"127.0.0.1:{port}"
    await server.start()
    try:
        async with grpc.aio.insecure_channel(state.target) as channel:
            state.client = ConsultantClient(channel)
            yield state
    finally:
        await server.stop(0)


@pytest.mark.asyncio
async def test_search_filters_after_reading_all_chunks(rpc):
    docs = [document("LAW", n, "Закон") for n in range(1, 11)] + [
        document("SVB", 1, "Первый"),
        document("svb", 1, "Дубликат"),
        document("svb_archive", 2, "Второй"),
        document("QSOV", 3, "Письмо"),
        document("XSVB01", 4, "Третий"),
        document("SVB", 5, "  Четвёртый  "),
        document("SVB", 6, "Пятый"),
        document("SVB", 7, "Шестой"),
        document("SVB", 8, "Седьмой"),
        document("SVB", 9, "Восьмой"),
        document("SVB", 10, "Девятый"),
        document("SVB", 11, "Десятый"),
        document("SVB", 12, "Одиннадцатый"),
    ]
    rpc.search_chunks = [cons.QuickSearchExtResponse(documents=[doc]) for doc in docs]
    output = await VndTools(rpc.client).vnd_search_tool("  залог  ")
    assert output == (
        "1. Первый\ndoc_id: SVB/1\nСтатус документа в СПС: Действует\n\n"
        "2. Второй\ndoc_id: SVB_ARCHIVE/2\nСтатус документа в СПС: Действует\n\n"
        "3. Третий\ndoc_id: XSVB01/4\nСтатус документа в СПС: Действует\n\n"
        "4. Четвёртый\ndoc_id: SVB/5\nСтатус документа в СПС: Действует\n\n"
        "5. Пятый\ndoc_id: SVB/6\nСтатус документа в СПС: Действует\n\n"
        "6. Шестой\ndoc_id: SVB/7\nСтатус документа в СПС: Действует\n\n"
        "7. Седьмой\ndoc_id: SVB/8\nСтатус документа в СПС: Действует\n\n"
        "8. Восьмой\ndoc_id: SVB/9\nСтатус документа в СПС: Действует\n\n"
        "9. Девятый\ndoc_id: SVB/10\nСтатус документа в СПС: Действует\n\n"
        "10. Десятый\ndoc_id: SVB/11\nСтатус документа в СПС: Действует"
    )
    assert len(rpc.calls) == 11
    assert [(name, request.doc.bank_name, request.doc.doc_num) for name, request in rpc.calls[1:]] == [
        ("info", "SVB", 1),
        ("info", "SVB_ARCHIVE", 2),
        ("info", "XSVB01", 4),
        ("info", "SVB", 5),
        ("info", "SVB", 6),
        ("info", "SVB", 7),
        ("info", "SVB", 8),
        ("info", "SVB", 9),
        ("info", "SVB", 10),
        ("info", "SVB", 11),
    ]
    name, request = rpc.calls[0]
    assert name == "search" and request.query == "залог"
    assert request.get_title
    assert not request.get_highlight_info and not request.get_contents_item and not request.get_universal_ref


@pytest.mark.asyncio
@pytest.mark.parametrize("docs", [[], [document("LAW", 1, "Закон")], [document("SVB", 1, " ")]])
async def test_search_without_titles(rpc, docs):
    rpc.search_chunks = [cons.QuickSearchExtResponse(documents=docs)]
    assert await VndTools(rpc.client).vnd_search_tool("залог") == "ВНД не найдены."


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["", " \n ", "я" * 501])
async def test_invalid_query_precedes_request(rpc, query):
    with pytest.raises(ValidationError):
        await VndTools(rpc.client).vnd_search_tool(query)
    assert not rpc.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("length", [8000, 8001])
async def test_document_boundary_through_grpc_stream(rpc, length):
    first = "Залог имущества.\n" * 200
    second = ("Залог имущества.\n" * 600)[: length - len(first) - 1]
    text = first + "\n" + second
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=[part]) for part in (first, second)]
    output = await VndTools(rpc.client).vnd_document_tool(" svb01/123 ", "залогом")
    name, request = rpc.calls[0]
    assert name == "read"
    assert request.doc.bank_name == "SVB01" and request.doc.doc_num == 123
    assert request.par_num_begin == request.par_num_end == -1
    assert request.get_title and request.get_text
    assert not request.get_contents_item and not request.get_ref_info and not request.get_ref_par_num
    assert "base=SVB01&n=123" in output and "dst=" not in output
    assert "https://sberdocs.sberbank.ru/fedconsultant/cgi/online.cgi?" in output
    assert "Статус документа в СПС: Действует\n" in output
    assert "Актуальность документа не подтверждена" not in output
    info_name, info_request = rpc.calls[1]
    assert info_name == "info" and info_request.doc.bank_name == "SVB01" and info_request.doc.doc_num == 123
    if length == 8000:
        assert "Возвращён весь текст документа, полученный от СПС" in output
        assert output.split("Полный текст:\n", 1)[1] == text
    else:
        assert "Возвращены выбранные фрагменты, не полный документ" in output
        assert output.count("Фрагмент ") == 3
        assert "из 8001" in output


@pytest.mark.asyncio
@pytest.mark.parametrize("method,args", [("vnd_search_tool", ("залог",)), ("vnd_document_tool", ("SVB/1", "залог"))])
async def test_grpc_errors_are_not_empty_results(rpc, method, args):
    rpc.error = grpc.StatusCode.UNAVAILABLE
    with pytest.raises(grpc.aio.AioRpcError) as exc:
        await getattr(VndTools(rpc.client), method)(*args)
    assert exc.value.code() == grpc.StatusCode.UNAVAILABLE


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "http://"])
@pytest.mark.parametrize("from_environment", [False, True])
async def test_open_tools_connects_directly_without_credentials(rpc, monkeypatch, tmp_path, prefix, from_environment):
    rpc.search_chunks = [cons.QuickSearchExtResponse(documents=[document("SVB", 1, "Положение")])]
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=["Текст ВНД"])]
    env_file = tmp_path / ".env"
    url = prefix + rpc.target
    if from_environment:
        env_file.write_text("BASE_URL=unused.example:50051\n")
        monkeypatch.setenv("BASE_URL", url)
    else:
        env_file.write_text(f"BASE_URL={url}\n")
        monkeypatch.delenv("BASE_URL", raising=False)
    async with open_tools(env_file) as tools:
        assert await tools.vnd_search_tool("залог") == "1. Положение\ndoc_id: SVB/1\nСтатус документа в СПС: Действует"
        assert (await tools.vnd_document_tool("SVB/1", "залог")).endswith("Полный текст:\nТекст ВНД")


@pytest.mark.parametrize(
    "url,expected",
    [
        (" host.example:50051 ", ("host.example:50051", False)),
        ("http://host.example:50051/", ("host.example:50051", False)),
        ("https://host.example:8443", ("host.example:8443", True)),
        ("https://host.example", ("host.example:443", True)),
        ("http://host.example", ("host.example:80", False)),
        ("[::1]:50051", ("[::1]:50051", False)),
    ],
)
def test_channel_target_format(url, expected):
    assert resolve_channel_target(url) == expected


@pytest.mark.parametrize(
    "url",
    ["", "host.example", "http://host.example/consultant/mcp", "ftp://host.example:21", "user:pass@host:50051", "host:0"],
)
def test_invalid_channel_target(url):
    with pytest.raises(ValueError):
        resolve_channel_target(url)


@pytest.mark.asyncio
async def test_https_selects_tls_channel_without_call_credentials(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("BASE_URL=https://host.example:8443\n")
    monkeypatch.delenv("BASE_URL", raising=False)
    channel = MagicMock()
    channel.__aenter__ = AsyncMock(return_value=channel)
    channel.__aexit__ = AsyncMock(return_value=None)
    channel.channel_ready = AsyncMock()
    secure_channel = MagicMock(return_value=channel)
    monkeypatch.setattr("vnd_tools.connection.grpc.aio.secure_channel", secure_channel)
    credentials = object()
    monkeypatch.setattr("vnd_tools.connection.grpc.ssl_channel_credentials", lambda: credentials)
    async with open_tools(env_file):
        secure_channel.assert_called_once_with("host.example:8443", credentials)
    channel.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["", "   "])
async def test_missing_base_url_fails_before_connection(monkeypatch, tmp_path, value):
    monkeypatch.delenv("BASE_URL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(f"BASE_URL={value}\n")
    with pytest.raises(ValueError, match="Задайте BASE_URL"):
        async with open_tools(env_file):
            pytest.fail("Подключение без BASE_URL не должно открываться")


@pytest.mark.asyncio
async def test_rpc_deadline_cancels_server_stream(rpc):
    rpc.block = True
    rpc.client.timeout_s = 0.05
    with pytest.raises((grpc.aio.AioRpcError, TimeoutError)) as exc:
        await VndTools(rpc.client).vnd_document_tool("SVB/1", "залог")
    if isinstance(exc.value, grpc.aio.AioRpcError):
        assert exc.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED
    await asyncio.wait_for(rpc.cancelled.wait(), 1)


@pytest.mark.asyncio
async def test_cancelling_tool_cancels_server_stream(rpc):
    rpc.block = True
    task = asyncio.create_task(VndTools(rpc.client).vnd_document_tool("SVB/1", "залог"))
    try:
        await asyncio.wait_for(rpc.started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(rpc.cancelled.wait(), 1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("value", [[], [""], ["SVB", " "], "SVB", [123]])
def test_invalid_bank_configuration(value):
    with pytest.raises(ValidationError):
        VndSettings(vnd_bank_substrings=value)


@pytest.mark.asyncio
@pytest.mark.parametrize("from_environment", [False, True])
async def test_configured_bank_substrings_apply_to_search_and_read(rpc, monkeypatch, tmp_path, from_environment):
    rpc.search_chunks = [
        cons.QuickSearchExtResponse(
            documents=[
                document("SVB", 1, "Старый банк"),
                document("internal_archive", 2, "Первый"),
                document("XSBER01", 3, "Второй"),
            ]
        )
    ]
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=["Текст ВНД"])]
    env_file = tmp_path / ".env"
    config_value = '[" internal ", "sber", "INTERNAL"]'
    if from_environment:
        env_file.write_text(f'BASE_URL={rpc.target}\nVND_BANK_SUBSTRINGS=["SVB"]\n')
        monkeypatch.setenv("VND_BANK_SUBSTRINGS", config_value)
    else:
        env_file.write_text(f"BASE_URL={rpc.target}\nVND_BANK_SUBSTRINGS={config_value}\n")
        monkeypatch.delenv("VND_BANK_SUBSTRINGS", raising=False)
    monkeypatch.delenv("BASE_URL", raising=False)
    async with open_tools(env_file) as tools:
        assert await tools.vnd_search_tool("залог") == (
            "1. Первый\ndoc_id: INTERNAL_ARCHIVE/2\nСтатус документа в СПС: Действует\n\n"
            "2. Второй\ndoc_id: XSBER01/3\nСтатус документа в СПС: Действует"
        )
        for doc_id in ("INTERNAL_ARCHIVE/2", "XSBER01/3"):
            assert (await tools.vnd_document_tool(doc_id, "залог")).endswith("Полный текст:\nТекст ВНД")
        rpc.calls.clear()
        with pytest.raises(ValueError, match="INTERNAL, SBER"):
            await tools.vnd_document_tool("SVB/1", "залог")
        assert not rpc.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("from_environment", [False, True])
async def test_document_url_configuration(rpc, monkeypatch, tmp_path, from_environment):
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=["Текст ВНД"])]
    env_file = tmp_path / ".env"
    selected = "https://login.consultant.ru/link/"
    monkeypatch.delenv("BASE_URL", raising=False)
    if from_environment:
        env_file.write_text(f"BASE_URL={rpc.target}\nEXTERNAL__KPLUS__DOCUMENT_BASE_URL=https://other.example/\n")
        monkeypatch.setenv("EXTERNAL__KPLUS__DOCUMENT_BASE_URL", selected)
    else:
        env_file.write_text(f"BASE_URL={rpc.target}\nEXTERNAL__KPLUS__DOCUMENT_BASE_URL={selected}\n")
        monkeypatch.delenv("EXTERNAL__KPLUS__DOCUMENT_BASE_URL", raising=False)
    async with open_tools(env_file) as tools:
        answer = await tools.vnd_document_tool("SVB/42", "залог")
        assert f"Ссылка на документ целиком: {selected}?req=doc&base=SVB&n=42\n" in answer


@pytest.mark.parametrize(
    "value",
    [
        "",
        "docs.example",
        "ftp://docs.example/",
        "https:///link/",
        "https://docs.example/?req=doc",
        "https://docs.example/#part",
        "https://user:pass@docs.example/",
    ],
)
def test_invalid_document_url(value):
    with pytest.raises(ValidationError, match="document_base_url"):
        VndSettings(document_base_url=value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,expected",
    [
        ("Не вступил в силу", "Не вступил в силу"),
        ("Утратил силу или отменен", "Утратил силу или отменён"),
        ("Специальный статус", "Специальный статус"),
        ("", "Не удалось определить"),
    ],
)
async def test_status_is_returned_through_grpc(rpc, status, expected):
    rpc.status = status
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=["Текст ВНД"])]
    answer = await VndTools(rpc.client).vnd_document_tool("SVB/42", "залог")
    assert f"Статус документа в СПС: {expected}\n" in answer
    assert answer.endswith("Полный текст:\nТекст ВНД")


@pytest.mark.asyncio
async def test_status_rpc_failure_keeps_text(rpc):
    rpc.status_error = grpc.StatusCode.PERMISSION_DENIED
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=["Текст ВНД"])]
    answer = await VndTools(rpc.client).vnd_document_tool("SVB/42", "залог")
    assert "Статус документа в СПС: Не удалось определить" in answer
    assert "Актуальность документа не подтверждена" in answer
    assert answer.endswith("Полный текст:\nТекст ВНД")


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["cancel", "timeout"])
async def test_status_rpc_obeys_tool_deadline_and_cancellation(rpc, monkeypatch, outcome):
    rpc.status_block = True
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=["Текст ВНД"])]
    if outcome == "timeout":
        monkeypatch.setattr("vnd_tools.vnd_document.TOOL_TIMEOUT_SECONDS", 0.05)
    task = asyncio.create_task(VndTools(rpc.client).vnd_document_tool("SVB/42", "залог"))
    try:
        await asyncio.wait_for(rpc.status_started.wait(), 1)
        if outcome == "cancel":
            task.cancel()
        with pytest.raises(asyncio.CancelledError if outcome == "cancel" else TimeoutError):
            await task
        await asyncio.wait_for(rpc.cancelled.wait(), 1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_search_keeps_documents_when_status_rpc_fails(rpc):
    rpc.search_chunks = [cons.QuickSearchExtResponse(documents=[document("SVB", 1, "Положение")])]
    rpc.status_error = grpc.StatusCode.PERMISSION_DENIED
    output = await VndTools(rpc.client).vnd_search_tool("залог")
    assert output == "1. Положение\ndoc_id: SVB/1\nСтатус документа в СПС: Не удалось определить"
    assert [name for name, _ in rpc.calls] == ["search", "info"]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.RESOURCE_EXHAUSTED])
@pytest.mark.parametrize("method", ["quick_search", "get_document_text", "get_document_info"])
async def test_transient_rpc_errors_are_retried_like_agent(rpc, monkeypatch, code, method):
    """Три RPC повторяются не более трёх раз при тех же кодах, что у к-агента."""
    monkeypatch.setattr("vnd_tools.client._INITIAL_BACKOFF_S", 0)
    rpc.transient_failures = 2
    rpc.transient_code = code
    rpc.search_chunks = [cons.QuickSearchExtResponse(documents=[document("SVB", 1, "Положение")])]
    rpc.text_chunks = [cons.GetDocBlockInfoResponse(text=["Текст документа"])]
    args = ("залог",) if method == "quick_search" else ("SVB", 1)
    result = await getattr(rpc.client, method)(*args)
    assert result
    assert len(rpc.calls) == 3


@pytest.mark.asyncio
async def test_retry_limit_does_not_hide_rpc_failure(rpc, monkeypatch):
    """После третьего сбоя ошибка остаётся ошибкой, а не пустой выдачей."""
    monkeypatch.setattr("vnd_tools.client._INITIAL_BACKOFF_S", 0)
    rpc.error = grpc.StatusCode.UNAVAILABLE
    with pytest.raises(grpc.aio.AioRpcError) as exc:
        await rpc.client.quick_search("залог")
    assert exc.value.code() == grpc.StatusCode.UNAVAILABLE
    assert len(rpc.calls) == 3


@pytest.mark.asyncio
async def test_nonretryable_rpc_error_is_not_repeated(rpc):
    """Ошибку доступа не повторяем, как и в транспорте к-агента."""
    rpc.error = grpc.StatusCode.PERMISSION_DENIED
    with pytest.raises(grpc.aio.AioRpcError):
        await rpc.client.quick_search("залог")
    assert len(rpc.calls) == 1


@pytest.mark.asyncio
async def test_rpc_semaphore_is_shared_by_calls():
    """Параллельные карточки ограничены одним семафором клиента."""
    client = ConsultantClient(MagicMock(), max_concurrency=2)
    active = 0
    peak = 0
    ready = asyncio.Event()
    release = asyncio.Event()

    async def get_info(request, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == 2:
            ready.set()
        try:
            await release.wait()
            return cons.GetDocAttrInfoResponse(title="Положение")
        finally:
            active -= 1

    client.stub = SimpleNamespace(GetDocAttrInfo=get_info)
    tasks = [asyncio.create_task(client.get_document_info("SVB", n)) for n in range(1, 7)]
    try:
        await asyncio.wait_for(ready.wait(), 1)
        assert active == peak == 2
        release.set()
        assert len(await asyncio.gather(*tasks)) == 6
        assert peak == 2
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
