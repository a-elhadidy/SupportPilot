"""The LLM interface every agent node uses, plus per-turn usage metering.

Three calls cover everything the agents need:
  structured(system, user, Schema)        -> Schema instance   (router, critic, summaries, rerank)
  choose_tools(system, messages, tools)   -> tool calls or a final text (specialist tool loops)
  generate(system, messages, context)     -> reply text         (drafting answers)

`context` is the structured material a reply must be grounded in (tool results, retrieved
docs, critic feedback). The OpenAI client serialises it into the prompt; the offline client
fills reply templates from it.
"""
from __future__ import annotations

import contextvars
import uuid
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


@dataclass
class ToolCallReq:
    name: str
    args: dict
    id: str = field(default_factory=lambda: "call_" + uuid.uuid4().hex[:12])


@dataclass
class ToolDecision:
    calls: list[ToolCallReq]
    text: str | None = None  # set when the model answers instead of calling tools


@dataclass
class UsageMeter:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0
    by_task: dict = field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, task: str, model: str, prompt: int, completion: int) -> None:
        from .pricing import cost_of

        cost = cost_of(model, prompt, completion)
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.cost_usd += cost
        self.calls += 1
        t = self.by_task.setdefault(task, {"calls": 0, "tokens": 0, "cost_usd": 0.0})
        t["calls"] += 1
        t["tokens"] += prompt + completion
        t["cost_usd"] = round(t["cost_usd"] + cost, 6)


_meter: contextvars.ContextVar[UsageMeter | None] = contextvars.ContextVar("usage_meter", default=None)


def current_meter() -> UsageMeter | None:
    return _meter.get()


def start_meter() -> UsageMeter:
    m = UsageMeter()
    _meter.set(m)
    return m


def record_usage(task: str, model: str, prompt: int, completion: int) -> None:
    m = _meter.get()
    if m is not None:
        m.add(task, model, prompt, completion)


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class LLM(Protocol):
    name: str

    def structured(self, system: str, user: str, schema: type[T], *, task: str,
                   context: dict | None = None) -> T: ...

    def choose_tools(self, system: str, messages: list[dict], tools: list[str], *, task: str,
                     context: dict | None = None) -> ToolDecision: ...

    def generate(self, system: str, messages: list[dict], *, task: str, context: dict) -> str: ...
