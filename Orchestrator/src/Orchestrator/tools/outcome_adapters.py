from __future__ import annotations

from inspect import isawaitable
import json
from typing import Any, Type

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphInterrupt
from langgraph.types import Interrupt
from pydantic import BaseModel, Field

from Orchestrator.debug import debug_breakpoint, trace
from Orchestrator.errors import ToolFailure
from Orchestrator.schemas import ExecutionRecord, ToolOutcome


def _serialize_output(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, BaseModel):
        return raw.model_dump()
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        return {'text': raw}
    return {'value': raw}


def tool_message_content_text(message: ToolMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get('text')
                parts.append(str(text) if text is not None else json.dumps(item))
            else:
                parts.append(str(item))
        return ''.join(parts)
    return str(content or '')


def tool_message_to_outcome(message: ToolMessage) -> ToolOutcome | None:
    content_text = tool_message_content_text(message)
    if not content_text:
        return None

    try:
        payload = json.loads(content_text)
    except Exception:
        return None

    try:
        return ToolOutcome.model_validate(payload)
    except Exception:
        return None


def build_execution_record(
    tool_name: str,
    tool_call_id: str | None,
    outcome: ToolOutcome,
) -> ExecutionRecord:
    record = ExecutionRecord(
        tool_name=tool_name,
        tool_call_id=tool_call_id,
        kind=outcome.kind,
        intent=outcome.intent,
        message=outcome.message,
        output=outcome.output,
        questions=outcome.questions,
        details=outcome.details,
        error=outcome.error,
    )
    trace('outcome_adapters.execution_record', record.model_dump())
    return record


def build_success_outcome(
    raw: Any,
    message: str,
    intent: str | None = None,
    details: dict[str, Any] | None = None,
) -> ToolOutcome:
    trace(
        'outcome_adapters.success',
        {
            'intent': intent,
            'raw_type': type(raw).__name__,
            'message': message,
        },
    )
    return ToolOutcome(
        kind='success',
        intent=intent,
        message=message,
        output=_serialize_output(raw),
        details=details or {},
    )


def build_failure_outcome(
    message: str,
    error: str,
    intent: str | None = None,
    *,
    output: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
) -> ToolOutcome:
    trace(
        'outcome_adapters.failure',
        {
            'intent': intent,
            'message': message,
            'error': error,
        },
    )
    return ToolOutcome(
        kind='failure',
        intent=intent,
        message=message,
        output=output or {},
        details=details or {},
        error=error,
    )


def build_interrupt_outcome(interrupt_item: Interrupt | dict | Any) -> ToolOutcome:
    payload = interrupt_item.value if isinstance(interrupt_item, Interrupt) else interrupt_item
    if not isinstance(payload, dict):
        payload = {'question': str(payload)}

    question = str(payload.get('question') or 'Confirmation is required before continuing.')
    details: dict[str, Any] = {}
    interrupt_id = getattr(interrupt_item, 'id', None)
    if interrupt_id:
        details['interrupt_id'] = interrupt_id
    kind = payload.get('kind')
    if kind:
        details['interrupt_kind'] = kind

    outcome = ToolOutcome(
        kind='interrupt',
        intent=str(payload.get('intent')) if payload.get('intent') is not None else None,
        message=question,
        output={'pending_action': payload},
        questions=[question],
        details=details,
    )
    trace('outcome_adapters.interrupt', outcome.model_dump())
    return outcome


def normalize_tool_output(
    raw: Any,
    fallback_message: str = 'Tool execution completed',
    fallback_intent: str | None = None,
    failure_message: str = 'Tool execution failed',
) -> ToolOutcome:
    debug_breakpoint(
        'outcome_adapters.normalize_tool_output',
        {
            'raw_type': type(raw).__name__,
            'fallback_message': fallback_message,
            'fallback_intent': fallback_intent,
        },
    )
    trace(
        'outcome_adapters.normalize_tool_output',
        {
            'raw_type': type(raw).__name__,
            'fallback_message': fallback_message,
            'fallback_intent': fallback_intent,
        },
    )

    if isinstance(raw, ToolOutcome):
        return raw

    if isinstance(raw, BaseModel):
        return build_success_outcome(raw=raw, message=fallback_message, intent=fallback_intent)

    if isinstance(raw, dict):
        structured = raw.get('structured_response')
        if structured is not None:
            return build_success_outcome(
                raw=structured,
                message=fallback_message,
                intent=fallback_intent,
            )

        try:
            return ToolOutcome.model_validate(raw)
        except Exception:
            return build_success_outcome(raw=raw, message=fallback_message, intent=fallback_intent)

    return build_success_outcome(raw=raw, message=fallback_message, intent=fallback_intent)


class NormalizedToolAdapter(BaseTool):
    model_config = {'arbitrary_types_allowed': True}

    name: str
    description: str
    args_schema: Type[BaseModel]
    wrapped_tool: Any = Field(exclude=True)
    intent: str | None = None
    success_message: str
    failure_message: str

    def _normalize_result(self, raw: Any) -> dict:
        return normalize_tool_output(
            raw,
            fallback_message=self.success_message,
            fallback_intent=self.intent,
            failure_message=self.failure_message,
        ).model_dump()

    def _run(self, **kwargs: Any) -> dict:
        try:
            if hasattr(self.wrapped_tool, 'invoke'):
                raw = self.wrapped_tool.invoke(kwargs)
            else:
                raw = self.wrapped_tool(**kwargs)
        except GraphInterrupt:
            raise
        except ToolFailure as exc:
            return build_failure_outcome(
                message=exc.message or self.failure_message,
                error=exc.error or exc.message or 'Tool reported failure',
                intent=self.intent,
            ).model_dump()
        except Exception as exc:
            return build_failure_outcome(
                message=self.failure_message,
                error=str(exc),
                intent=self.intent,
            ).model_dump()

        return self._normalize_result(raw)

    async def _arun(self, **kwargs: Any) -> dict:
        try:
            if hasattr(self.wrapped_tool, 'ainvoke'):
                raw = await self.wrapped_tool.ainvoke(kwargs)
            elif hasattr(self.wrapped_tool, 'invoke'):
                raw = self.wrapped_tool.invoke(kwargs)
            else:
                raw = self.wrapped_tool(**kwargs)
                if isawaitable(raw):
                    raw = await raw
        except GraphInterrupt:
            raise
        except ToolFailure as exc:
            return build_failure_outcome(
                message=exc.message or self.failure_message,
                error=exc.error or exc.message or 'Tool reported failure',
                intent=self.intent,
            ).model_dump()
        except Exception as exc:
            return build_failure_outcome(
                message=self.failure_message,
                error=str(exc),
                intent=self.intent,
            ).model_dump()

        return self._normalize_result(raw)

# `coerce_to_langchain_tool(...)` is intentionally disabled.
# The registry now accepts only already-formed LangChain-compatible tools
# (for example `BaseTool` instances or `@tool` outputs) and no longer wraps
# plain callables on registration.
#
# def coerce_to_langchain_tool(
#     raw_tool: Any,
#     *,
#     name: str | None = None,
#     description: str | None = None,
# ) -> Any:
#     trace(
#         'outcome_adapters.coerce_tool',
#         {
#             'incoming_type': type(raw_tool).__name__,
#             'name_override': name,
#         },
#     )
#     if hasattr(raw_tool, 'invoke') and hasattr(raw_tool, 'args_schema'):
#         return raw_tool
#     if callable(raw_tool):
#         if description:
#             tool_name = name or getattr(raw_tool, '__name__', 'tool')
#             return langchain_tool(tool_name, description=description)(raw_tool)
#         return langchain_tool(raw_tool)
#     return raw_tool
