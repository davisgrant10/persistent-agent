"""Offline test doubles. ScriptedChatModel replays canned AI messages - results from it are LABELED as scripted, never as real model output."""

from __future__ import annotations

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedChatModel(BaseChatModel):
    script: list[Any] = []  # list of AIMessage (or str)
    cursor: int = 0
    seen: list[list[Any]] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(
        self, tools, **kwargs
    ):  # tool-calling agents need this; we ignore the schema
        return self

    def _generate(
        self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs
    ) -> ChatResult:
        self.seen.append(messages)
        item = self.script[min(self.cursor, len(self.script) - 1)]
        self.cursor += 1
        msg = item if isinstance(item, AIMessage) else AIMessage(content=str(item))
        return ChatResult(generations=[ChatGeneration(message=msg)])
