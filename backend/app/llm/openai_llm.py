"""OpenAI implementation: structured outputs (`chat.completions.parse`) and native tool calling."""
from __future__ import annotations

import json
import logging

from ..config import get_settings
from .base import T, ToolCallReq, ToolDecision, record_usage

log = logging.getLogger(__name__)


def make_client():
    s = get_settings()
    try:  # Langfuse's drop-in wrapper traces every call when keys are configured.
        if s.langfuse_public_key and s.langfuse_secret_key:
            from langfuse.openai import OpenAI  # type: ignore
        else:
            raise ImportError
    except ImportError:
        from openai import OpenAI
    return OpenAI(api_key=s.openai_api_key, base_url=s.openai_base_url or None, timeout=45, max_retries=2)


def _usage(task: str, model: str, resp) -> None:
    u = getattr(resp, "usage", None)
    if u is not None:
        record_usage(task, model, u.prompt_tokens or 0, u.completion_tokens or 0)


class OpenAILLM:
    def __init__(self, model: str | None = None, client=None):
        self.model = model or get_settings().llm_model
        self.client = client or make_client()
        self.name = f"openai:{self.model}"

    def structured(self, system: str, user: str, schema: type[T], *, task: str,
                   context: dict | None = None) -> T:
        content = user if not context else f"{user}\n\nContext (JSON):\n{json.dumps(context, default=str)}"
        resp = self.client.chat.completions.parse(
            model=self.model, temperature=0, response_format=schema,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": content}])
        _usage(task, self.model, resp)
        parsed = resp.choices[0].message.parsed
        if parsed is None:
            raise ValueError(f"{task}: model refused or returned no parsable output")
        return parsed

    def choose_tools(self, system: str, messages: list[dict], tools: list[str], *, task: str,
                     context: dict | None = None) -> ToolDecision:
        from ..tools.gateway import openai_tool_schemas

        sys = system if not context else f"{system}\n\nContext (JSON):\n{json.dumps(context, default=str)}"
        resp = self.client.chat.completions.create(
            model=self.model, temperature=0, tools=openai_tool_schemas(tools), tool_choice="auto",
            parallel_tool_calls=False, messages=[{"role": "system", "content": sys}, *messages])
        _usage(task, self.model, resp)
        msg = resp.choices[0].message
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCallReq(tc.function.name, args, tc.id))
        return ToolDecision(calls=calls, text=msg.content)

    def generate(self, system: str, messages: list[dict], *, task: str, context: dict) -> str:
        sys = f"{system}\n\nGrounding context (JSON) - use only these facts:\n{json.dumps(context, default=str)}"
        resp = self.client.chat.completions.create(
            model=self.model, temperature=0.2, max_tokens=500,
            messages=[{"role": "system", "content": sys}, *messages])
        _usage(task, self.model, resp)
        return (resp.choices[0].message.content or "").strip()
