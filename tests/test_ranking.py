"""Проверки сохранности текста при нарезке и библиотечного ранжирования ВНД."""

from itertools import pairwise
from unittest.mock import patch

import pytest

from vnd_tools.vnd_ranking import TextChunk, rank_vnd_chunks, split_vnd_text


def _check_deadline():
    """Не ограничивать время в проверках содержимого."""


@pytest.mark.parametrize("text", ["Первый абзац.\n" * 900, "слово\t" * 2000, "я" * 10000, "Текст"])
def test_chunks_cover_source_and_obey_size_limit(text):
    chunks = split_vnd_text(text, check_deadline=_check_deadline)
    assert chunks[0].start == 0 and chunks[-1].end == len(text)
    for chunk in chunks:
        assert chunk.text == text[chunk.start : chunk.end]
        assert 0 < len(chunk.text) <= 2500
    for previous, current in pairwise(chunks):
        assert previous.start < current.start <= previous.end
        assert current.end > previous.end
        assert previous.end - current.start >= 500
    if " " in text or "\t" in text:
        assert all(c.start == 0 or text[c.start - 1].isspace() for c in chunks)


def test_empty_text_and_text_without_tokens():
    assert split_vnd_text("", check_deadline=_check_deadline) == []
    assert rank_vnd_chunks("—" * 9000, "залог", check_deadline=_check_deadline) == []
    assert rank_vnd_chunks("", "залог", check_deadline=_check_deadline) == []
    assert rank_vnd_chunks("залог", "...", check_deadline=_check_deadline) == []


def test_words_longer_than_overlap_are_not_cut_when_they_fit_in_chunk():
    text = ("а" * 1800 + "\n") * 6
    chunks = split_vnd_text(text, check_deadline=_check_deadline)
    assert chunks[0].start == 0 and chunks[-1].end == len(text)
    for chunk in chunks:
        assert len(chunk.text) <= 2500
        assert chunk.start == 0 or text[chunk.start - 1].isspace()
        assert chunk.end == len(text) or text[chunk.end - 1].isspace()
    assert all(a.start < b.start <= a.end for a, b in pairwise(chunks))


def test_stemming_yo_numbers_and_original_text():
    text = "Пункт 7.2. УЧЁТ залога и залогом обеспеченного обязательства."
    for query in ["учет", "залогами", "7.2"]:
        results = rank_vnd_chunks(text, query, check_deadline=_check_deadline)
        assert len(results) == 1
        assert results[0].score > 0
        assert results[0].chunk.text == text
    assert rank_vnd_chunks(text, "кварк", check_deadline=_check_deadline) == []


def test_top_three_and_equal_scores_follow_source_order():
    chunks = [TextChunk(i * 10, i * 10 + 5, "залог") for i in range(5)]
    with patch("vnd_tools.vnd_ranking.split_vnd_text", return_value=chunks):
        results = rank_vnd_chunks("залог", "залог", check_deadline=_check_deadline)
    assert [result.chunk for result in results] == chunks[:3]
    assert len({result.score for result in results}) == 1


def test_single_digit_numbers_affect_ranking():
    chunks = [TextChunk(0, 8, "пункт 8"), TextChunk(20, 28, "пункт 7")]
    with patch("vnd_tools.vnd_ranking.split_vnd_text", return_value=chunks):
        results = rank_vnd_chunks("", "7", check_deadline=_check_deadline)
    assert [result.chunk for result in results] == [chunks[1]]


def test_deadline_is_checked_during_splitting_and_after_library_call():
    calls = 0

    def check():
        """Остановить нарезку после нескольких проверок времени."""
        nonlocal calls
        calls += 1
        if calls == 3:
            raise TimeoutError

    with pytest.raises(TimeoutError):
        split_vnd_text("слово " * 5000, check_deadline=check)
    expired = False

    def index(*_args, **_kwargs):
        """Смоделировать истечение дедлайна внутри синхронного вызова."""
        nonlocal expired
        expired = True

    def check_index():
        """Обнаружить превышение времени сразу после индексации."""
        if expired:
            raise TimeoutError

    with patch("vnd_tools.vnd_ranking.bm25s.BM25.index", index), pytest.raises(TimeoutError):
        rank_vnd_chunks("залог", "залог", check_deadline=check_index)
