from __future__ import annotations

from .base import LLM

_llm: LLM | None = None


def get_llm() -> LLM:
    """OpenAI when OPENAI_API_KEY is set, otherwise the deterministic offline model."""
    global _llm
    if _llm is None:
        from ..config import get_settings

        if get_settings().has_openai:
            from .openai_llm import OpenAILLM

            _llm = OpenAILLM()
        else:
            from .offline import OfflineLLM

            _llm = OfflineLLM()
    return _llm


def set_llm(llm: LLM | None) -> None:
    global _llm
    _llm = llm
