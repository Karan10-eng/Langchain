from __future__ import annotations

from typing import Any

from Orchestrator.debug import trace
from Orchestrator.schemas import (
    ExecutionRecord,
    ToolAnswerItem,
    ToolResultItem,
    UserResponse,
)


def _interrupt_answer(record: ExecutionRecord) -> str:
    if record.questions:
        return record.questions[0]
    pending_action = record.output.get('pending_action', {})
    if isinstance(pending_action, dict):
        question = pending_action.get('question')
        if question:
            return str(question)
    return record.message


def default_presenter(record: ExecutionRecord) -> ToolResultItem:
    if record.kind == 'failure':
        answer: Any = record.error or record.message
    elif record.kind == 'interrupt':
        answer = _interrupt_answer(record)
    else:
        answer = record.output or record.message

    presentation = ToolResultItem(
        tool_name=record.tool_name,
        kind=record.kind,
        intent=record.intent,
        answer=answer,
        message=record.message,
        output=record.output,
        details=record.details,
        error=record.error,
    )
    trace('response_assembler.default_presenter', presentation.model_dump())
    return presentation


class ResponseAssembler:
    def present_record(self, record: ExecutionRecord) -> ToolResultItem:
        return default_presenter(record)

    def build_response(self, execution_records: list[ExecutionRecord], structured) -> UserResponse:
        tool_results = [self.present_record(record) for record in execution_records]

        if len(tool_results) == 1:
            answer = tool_results[0].answer
        else:
            answer = [
                ToolAnswerItem(tool_name=tool_result.tool_name, answer=tool_result.answer).model_dump()
                for tool_result in tool_results
            ]

        result = {'tool_results': [tool_result.model_dump() for tool_result in tool_results]}
        if structured is not None and getattr(structured, 'result', None):
            result['final'] = structured.result

        response = UserResponse(
            answer=answer,
            result=result,
            needs_followup=getattr(structured, 'needs_followup', False) if structured is not None else False,
            followup_questions=(
                getattr(structured, 'followup_questions', []) if structured is not None else []
            ),
        )
        trace('response_assembler.build_response', response.model_dump())
        return response
