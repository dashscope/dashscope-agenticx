# -*- coding: utf-8 -*-
"""Scripted-response helpers for M0-C spike tests."""

from __future__ import annotations

from dashscope_agenticx.providers.base import LLMResponse, ToolCall


def tool_call(name: str, text: str, call_id: str) -> ToolCall:
    return ToolCall(id=call_id, name=name, arguments={"text": text})


def response_with_calls(*calls: ToolCall) -> LLMResponse:
    return LLMResponse(content="", tool_calls=list(calls))


def final_response(text: str = "done") -> LLMResponse:
    return LLMResponse(content=text)
