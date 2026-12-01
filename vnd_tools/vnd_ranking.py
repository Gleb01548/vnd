"""Нарезка исходного текста ВНД и ранжирование библиотекой BM25S."""

import re
from collections.abc import Callable
from dataclasses import dataclass

import bm25s
import Stemmer

CHUNK_SIZE = 2500
CHUNK_OVERLAP = 500
FRAGMENT_LIMIT = 3
TOKEN_PATTERN = r"(?u)\b\w+(?:[.-]\w+)*\b"


@dataclass(frozen=True)
class TextChunk:
    """Исходный фрагмент с границами [start, end) в символах загруженного текста."""

    start: int
    end: int
    text: str


@dataclass(frozen=True)
class RankedChunk:
    """Фрагмент и его лексическая оценка BM25."""

    chunk: TextChunk
    score: float


def split_vnd_text(text: str, *, check_deadline: Callable[[], None]) -> list[TextChunk]:
    """Нарезать весь текст, выравнивая перекрытие по словам и сохраняя исходные символы.

    Если отдельное слово длиннее максимального чанка, разрезать его по лимиту,
    чтобы обеспечить продвижение и ограниченный размер каждого фрагмента.
    """
    chunks = []
    start = 0
    while start < len(text):
        check_deadline()
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            lower = start + CHUNK_SIZE // 2
            boundary = text.rfind("\n", lower, end)
            if boundary != -1:
                end = boundary + 1
            else:
                boundaries = list(re.finditer(r"\s+", text[start:end]))
                if boundaries:
                    end = start + boundaries[-1].end()
        chunks.append(TextChunk(start=start, end=end, text=text[start:end]))
        if end == len(text):
            break
        desired_start = max(start + 1, end - CHUNK_OVERLAP)
        next_start = desired_start
        # Предпочитаем сдвиг влево, но не повторяем тот же блок бесконечно.
        while next_start > start and not text[next_start - 1].isspace():
            next_start -= 1
        if next_start == start:
            next_boundary = re.search(r"\s+", text[desired_start:end])
            # Для длинных слов перекрытие может быть меньше 500 символов.
            next_start = desired_start + next_boundary.end() if next_boundary else desired_start
        start = next_start
    return chunks


def rank_vnd_chunks(text: str, query: str, *, check_deadline: Callable[[], None]) -> list[RankedChunk]:
    """Выбрать до трёх исходных фрагментов с положительной оценкой BM25.

    Индекс и русский стеммер принадлежат только этому вызову. Нормализация
    применяется к поисковому представлению; исходный текст не изменяется.
    """
    chunks = split_vnd_text(text, check_deadline=check_deadline)
    stemmer = Stemmer.Stemmer("russian")

    def tokenize(value: str) -> list[str]:
        """Нормализовать слова, сохранив числа, номера пунктов и стоп-слова."""
        check_deadline()
        tokens = bm25s.tokenize(
            value.lower().replace("ё", "е"),
            stopwords=[],
            stemmer=stemmer,
            token_pattern=TOKEN_PATTERN,
            return_ids=False,
            show_progress=False,
        )
        check_deadline()
        return tokens[0]

    query_tokens = tokenize(query)
    if not query_tokens:
        return []
    tokenized = [tokenize(chunk.text) for chunk in chunks]
    # Пустые блоки не индексируем: у документа может быть текст без слов и чисел.
    nonempty = [(chunk, tokens) for chunk, tokens in zip(chunks, tokenized, strict=True) if tokens]
    if not nonempty:
        return []
    check_deadline()
    index = bm25s.BM25(method="lucene", k1=1.5, b=0.75, backend="numpy")
    index.index([tokens for _, tokens in nonempty], show_progress=False)
    check_deadline()
    scores = index.get_scores(query_tokens)
    check_deadline()
    ranked = [RankedChunk(chunk, float(score)) for (chunk, _), score in zip(nonempty, scores, strict=True) if score > 0]
    ranked.sort(key=lambda item: (-item.score, item.chunk.start))
    check_deadline()
    return ranked[:FRAGMENT_LIMIT]
