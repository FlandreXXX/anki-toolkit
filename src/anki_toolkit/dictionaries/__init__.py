"""Локальный поиск японских акцентов и жизненный цикл словарей."""

from .model import DictionaryError, ErrorKind, Operation, Progress
from .service import DictionaryService

__all__ = ["DictionaryError", "DictionaryService", "ErrorKind", "Operation", "Progress"]
