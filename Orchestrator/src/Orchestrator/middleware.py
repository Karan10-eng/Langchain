from __future__ import annotations

from typing import Any

from langchain.agents.middleware.types import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.errors import GraphInterrupt
from langgraph.types import Command

from Orchestrator.debug import trace
from Orchestrator.schemas import ExecutionRecord
from Orchestrator.tools.outcome_adapters import (
    build_execution_record,
    build_interrupt_outcome,
    tool_message_to_outcome,
)


# Simple request-scoped collector used by service.py:
# service resets it before invoke(), middleware appends records during tool
# calls, and service consumes it after invoke() to build the UI response.
_EXECUTION_LOG: list[ExecutionRecord] = []


def reset_execution_log() -> None:
    _EXECUTION_LOG.clear()


def consume_execution_log() -> list[ExecutionRecord]:
    records = [*_EXECUTION_LOG]
    _EXECUTION_LOG.clear()
    return records


def _append_execution_record(record: ExecutionRecord) -> None:
    _EXECUTION_LOG.append(record)


def _tool_result_preview(result: Any) -> dict[str, Any]:
    if isinstance(result, Command):
        update = result.update if isinstance(result.update, dict) else {}
        return {
            'type': type(result).__name__,
            'update_keys': list(update.keys()),
            'goto': result.goto,
        }
    return {
        'type': type(result).__name__,
        'content': getattr(result, 'content', None),
        'artifact': getattr(result, 'artifact', None),
        'status': getattr(result, 'status', None),
    }


def _record_from_tool_message(tool_name: str, tool_call_id: str | None, message: ToolMessage):
    outcome = tool_message_to_outcome(message)
    if outcome is None:
        return None
    return build_execution_record(tool_name=tool_name, tool_call_id=tool_call_id, outcome=outcome)


def _command_with_execution_record(
    command: Command,
    *,
    tool_name: str,
    tool_call_id: str | None,
) -> None:
    if not isinstance(command.update, dict):
        return

    update = dict(command.update)
    messages = update.get('messages', [])
    if not isinstance(messages, list):
        return

    matching_message = next(
        (
            message
            for message in messages
            if isinstance(message, ToolMessage) and message.tool_call_id == tool_call_id
        ),
        None,
    )
    if matching_message is None:
        return

    record = _record_from_tool_message(tool_name, tool_call_id, matching_message)
    if record is None:
        return

    _append_execution_record(record)
    trace('middleware.tool_call.recorded', record.model_dump())


def _capture_execution_record(result: Any, *, tool_name: str, tool_call_id: str | None) -> None:
    # Store normalized tool results in a simple in-memory array so the
    # service layer can build UI-facing tool results after invoke() returns.
    if isinstance(result, ToolMessage):
        record = _record_from_tool_message(tool_name, tool_call_id, result)
        if record is not None:
            _append_execution_record(record)
            trace('middleware.tool_call.recorded', record.model_dump())
    elif isinstance(result, Command):
        _command_with_execution_record(
            result,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
        )


def _capture_interrupt_records(exc: GraphInterrupt, *, tool_call_id: str | None) -> None:
    interrupts = exc.args[0] if exc.args else ()
    for interrupt_item in interrupts or ():
        record = build_execution_record(
            tool_name='interrupt',
            tool_call_id=tool_call_id,
            outcome=build_interrupt_outcome(interrupt_item),
        )
        _append_execution_record(record)
        trace('middleware.tool_call.recorded', record.model_dump())


class ToolCallLoggingMiddleware(AgentMiddleware):
    def wrap_tool_call(self, request: ToolCallRequest, handler):
        tool_name = request.tool_call.get('name') or getattr(request.tool, 'name', 'tool')
        tool_call_id = request.tool_call.get('id')
        trace(
            'middleware.tool_call.before',
            {
                'tool_name': tool_name,
            },
        )
        trace(
            'orchestrator.tool_call.start',
            {
                'tool_name': tool_name,
                'tool_args': request.tool_call.get('args', {}),
            },
        )
        try:
            result = handler(request)
        except GraphInterrupt as exc:
            _capture_interrupt_records(exc, tool_call_id=tool_call_id)
            trace(
                'orchestrator.tool_call.interrupt',
                {
                    'tool_name': tool_name,
                },
            )
            raise
        except Exception as exc:
            trace(
                'orchestrator.tool_call.error',
                {
                    'tool_name': tool_name,
                    'error': str(exc),
                },
            )
            raise

        _capture_execution_record(result, tool_name=tool_name, tool_call_id=tool_call_id)

        trace(
            'orchestrator.tool_call.end',
            {
                'tool_name': tool_name,
                'result': _tool_result_preview(result),
            },
        )
        trace(
            'middleware.tool_call.after',
            {
                'tool_name': tool_name,
            },
        )
        return result

    async def awrap_tool_call(self, request: ToolCallRequest, handler):
        tool_name = request.tool_call.get('name') or getattr(request.tool, 'name', 'tool')
        tool_call_id = request.tool_call.get('id')
        trace(
            'middleware.tool_call.before',
            {
                'tool_name': tool_name,
            },
        )
        trace(
            'orchestrator.tool_call.start',
            {
                'tool_name': tool_name,
                'tool_args': request.tool_call.get('args', {}),
            },
        )
        try:
            result = await handler(request)
        except GraphInterrupt as exc:
            _capture_interrupt_records(exc, tool_call_id=tool_call_id)
            trace(
                'orchestrator.tool_call.interrupt',
                {
                    'tool_name': tool_name,
                },
            )
            raise
        except Exception as exc:
            trace(
                'orchestrator.tool_call.error',
                {
                    'tool_name': tool_name,
                    'error': str(exc),
                },
            )
            raise

        _capture_execution_record(result, tool_name=tool_name, tool_call_id=tool_call_id)

        trace(
            'orchestrator.tool_call.end',
            {
                'tool_name': tool_name,
                'result': _tool_result_preview(result),
            },
        )
        trace(
            'middleware.tool_call.after',
            {
                'tool_name': tool_name,
            },
        )
        return result
