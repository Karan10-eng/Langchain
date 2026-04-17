from __future__ import annotations

import asyncio
from uuid import uuid4

from Orchestrator.debug import debug_breakpoint, trace
from Orchestrator.middleware import consume_execution_log, reset_execution_log
from Orchestrator.response_assembler import ResponseAssembler
from Orchestrator.schemas import UserRequest, UserResponse


# Interrupt/resume handling is intentionally disabled in this simplified
# read-through version of the service.
# Tool results are collected in a simple array during one invoke() call and
# consumed immediately afterwards to prepare the UI response.
# The remaining path is now:
# request -> orchestrator.invoke(...) -> collected tool results -> UI response.


class OrchestrationService:
    def __init__(self, orchestrator):
        self.orchestrator = orchestrator
        self.response_assembler = ResponseAssembler()

    def _messages_for_request(self, request: UserRequest) -> list[dict[str, str]]:
        # Short-term memory is held by the LangGraph checkpointer, so each turn only
        # needs to provide the latest user message.
        messages = [{'role': 'user', 'content': request.message}]
        trace('service.messages_for_request', {'messages': messages})
        return messages

    def _config_for_request(self, request: UserRequest, request_id: str) -> dict[str, dict[str, str]]:
        thread_id = request.conversation_id or f'request:{request_id}'
        config = {'configurable': {'thread_id': thread_id}}
        trace('service.config_for_request', config)
        return config

    async def _invoke_orchestrator_async(self, payload, *, config: dict[str, dict[str, str]]):
        ainvoke = getattr(self.orchestrator, 'ainvoke', None)
        if callable(ainvoke):
            return await ainvoke(payload, config=config)
        return self.orchestrator.invoke(payload, config=config)

    def _build_response(
        self,
        result,
        execution_records,
    ) -> UserResponse:
        structured = result.get('structured_response')
        if execution_records:
            trace(
                'service.execution_records',
                {'execution_records': [record.model_dump() for record in execution_records]},
            )
            response = self.response_assembler.build_response(execution_records, structured)
            trace(
                'service.response',
                response.model_dump(),
            )
            return response

        if structured is not None:
            debug_breakpoint(
                'service.handle.structured_response',
                structured.model_dump() if hasattr(structured, 'model_dump') else structured,
            )
            response = UserResponse(
                answer=structured.answer,
                result=structured.result,
                needs_followup=structured.needs_followup,
                followup_questions=structured.followup_questions,
            )
            trace(
                'service.response',
                response.model_dump(),
            )
            return response

        final_message = result['messages'][-1].content
        response = UserResponse(answer=str(final_message))
        trace(
            'service.response',
            response.model_dump(),
        )
        return response

    def handle(self, request: UserRequest) -> UserResponse:
        return asyncio.run(self.handle_async(request))

    async def handle_async(self, request: UserRequest) -> UserResponse:
        debug_breakpoint(
            'service.handle_async.start',
            {
                'message': request.message,
                'user_id': request.user_id,
                'conversation_id': request.conversation_id,
            },
        )
        request_id = str(uuid4())
        payload = {
            'messages': self._messages_for_request(request),
            'request_id': request_id,
            'user_id': request.user_id,
            'conversation_id': request.conversation_id,
            'metadata': request.metadata,
        }
        config = self._config_for_request(request, request_id)
        reset_execution_log()
        trace(
            'service.request',
            {
                'message': request.message,
                'user_id': request.user_id,
                'conversation_id': request.conversation_id,
                'payload': payload,
                'config': config,
            },
        )
        trace('service.invoke.start', {'thread_id': config['configurable']['thread_id']})
        # The async path is the single implementation; sync handle() delegates here.
        result = await self._invoke_orchestrator_async(payload, config=config)
        trace('service.invoke.end', {'keys': list(result.keys())})
        execution_records = consume_execution_log()
        response = self._build_response(result, execution_records)
        return response
