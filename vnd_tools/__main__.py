"""Командная строка для проверки инструментов на доступном gRPC-сервере К+."""

import argparse
import asyncio
import sys

from .connection import open_tools


async def run(args: argparse.Namespace) -> None:
    """Подключиться к gRPC и напечатать ответ выбранного инструмента."""
    async with open_tools(args.env_file) as tools:
        if args.command == "search":
            result = await tools.vnd_search_tool(args.query)
        else:
            result = await tools.vnd_document_tool(args.doc_id, args.query)
        print(result)


def main() -> None:
    """Разобрать параметры и запустить один вызов в собственном цикле событий."""
    parser = argparse.ArgumentParser(description="Поиск и чтение ВНД через gRPC КонсультантПлюс")
    parser.add_argument("--env-file", help="Путь к .env; по умолчанию .env рядом с pyproject.toml стенда")
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search", help="Получить первые десять названий, doc_id и статусов ВНД")
    search.add_argument("query")
    read = commands.add_parser("read", help="Получить текст или три фрагмента конкретного ВНД")
    read.add_argument("doc_id", help="Например SVB/12345")
    read.add_argument("query")
    args = parser.parse_args()
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
