from __future__ import annotations

import asyncio
from uuid import uuid4

from Orchestrator.debug import debug_breakpoint, trace
from Orchestrator.middleware import consume_execution_log, reset_execution_log
from Orchestrator.response_assembler import ResponseAssembler
from Orchestrator.schemas import ExecutionRecord, UserRequest, UserResponse
from langgraph.types import Command, Interrupt, Overwrite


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

    async def _get_state_async(self, *, config: dict[str, dict[str, str]]):
        aget_state = getattr(self.orchestrator, 'aget_state', None)
        if callable(aget_state):
            return await aget_state(config)

        get_state = getattr(self.orchestrator, 'get_state', None)
        if callable(get_state):
            return get_state(config)

        return None

    async def _update_state_async(
        self,
        *,
        config: dict[str, dict[str, str]],
        values: dict[str, object],
    ) -> None:
        aupdate_state = getattr(self.orchestrator, 'aupdate_state', None)
        if callable(aupdate_state):
            await aupdate_state(config, values)
            return

        update_state = getattr(self.orchestrator, 'update_state', None)
        if callable(update_state):
            update_state(config, values)

    def _interrupt_payload(self, interrupt_item: Interrupt | dict) -> dict[str, object]:
        payload = interrupt_item.value if isinstance(interrupt_item, Interrupt) else interrupt_item
        return payload if isinstance(payload, dict) else {'question': str(payload)}

    def _interrupt_record(self, interrupt_item: Interrupt | dict) -> ExecutionRecord:
        payload = self._interrupt_payload(interrupt_item)
        question = str(payload.get('question') or 'Confirmation is required before continuing.')
        details: dict[str, object] = {}
        interrupt_id = getattr(interrupt_item, 'id', None)
        if interrupt_id:
            details['interrupt_id'] = interrupt_id
        kind = payload.get('kind')
        if kind:
            details['interrupt_kind'] = kind

        return ExecutionRecord(
            tool_name='interrupt',
            kind='interrupt',
            intent=str(payload.get('intent') or ''),
            message=question,
            output={'pending_action': payload},
            questions=[question],
            details=details,
        )

    def _resume_value_for_request(self, request: UserRequest) -> dict[str, str]:
        metadata_resume = request.metadata.get('resume')
        if isinstance(metadata_resume, dict) and metadata_resume.get('decision'):
            resume_value = {str(key): value for key, value in metadata_resume.items()}
            trace('service.resume_value', {'source': 'metadata', 'resume_value': resume_value})
            return resume_value

        text = request.message.strip()
        lowered = text.lower()
        if lowered.startswith('edit:'):
            resume_value = {'decision': 'edit', 'message_to_share': text.split(':', 1)[1].strip()}
        elif lowered in {'approve', 'approved', 'yes', 'confirm', 'confirmed', 'ok', 'okay'}:
            resume_value = {'decision': 'approve'}
        elif lowered in {'cancel', 'reject', 'rejected', 'no', 'stop'}:
            resume_value = {'decision': 'reject', 'reason': text}
        else:
            resume_value = {'decision': 'reject', 'reason': text or 'User canceled the share request'}

        trace('service.resume_value', {'source': 'message', 'resume_value': resume_value})
        return resume_value

    async def _execution_records_from_state(
        self,
        *,
        config: dict[str, dict[str, str]],
    ) -> list[ExecutionRecord]:
        state = await self._get_state_async(config=config)
        values = getattr(state, 'values', {}) or {}
        raw_records = values.get('execution_log', [])
        raw_records = raw_records.value if hasattr(raw_records, 'value') else raw_records
        records = [
            record if isinstance(record, ExecutionRecord) else ExecutionRecord.model_validate(record)
            for record in raw_records or []
        ]
        if 'execution_log' in values:
            await self._update_state_async(
                config=config,
                values={'execution_log': Overwrite([])},
            )
        trace(
            'service.execution_records.from_state',
            {'execution_record_count': len(records)},
        )
        return records

    async def _consume_execution_records(
        self,
        *,
        config: dict[str, dict[str, str]],
    ) -> list[ExecutionRecord]:
        runtime_records = consume_execution_log()
        if runtime_records:
            trace(
                'service.execution_records.from_runtime',
                {'execution_record_count': len(runtime_records)},
            )
            return runtime_records
        return await self._execution_records_from_state(config=config)

    async def _pending_interrupts(
        self,
        *,
        config: dict[str, dict[str, str]],
    ) -> tuple[Interrupt, ...]:
        state = await self._get_state_async(config=config)
        interrupts = tuple(getattr(state, 'interrupts', ()) or ())
        trace('service.pending_interrupts', {'count': len(interrupts)})
        return interrupts

    def _build_interrupt_response(
        self,
        *,
        interrupts: tuple[Interrupt, ...],
        execution_records: list[ExecutionRecord],
    ) -> UserResponse:
        interrupt_record = self._interrupt_record(interrupts[0])
        interrupt_result = self.response_assembler.present_record(interrupt_record)

        if execution_records:
            response = self.response_assembler.build_response(
                [*execution_records, interrupt_record],
                structured=None,
            )
            response.result['interrupt'] = interrupt_result.model_dump()
            response.needs_followup = True
            response.followup_questions = interrupt_record.questions
            trace('service.interrupt_response', response.model_dump())
            return response

        response = UserResponse(
            answer=interrupt_result.answer,
            result={
                'kind': interrupt_record.kind,
                'intent': interrupt_record.intent,
                'message': interrupt_record.message,
                'output': interrupt_record.output,
                'questions': interrupt_record.questions,
                'details': interrupt_record.details,
                'error': interrupt_record.error,
            },
            needs_followup=True,
            followup_questions=interrupt_record.questions,
        )
        trace('service.interrupt_response', response.model_dump())
        return response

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
        pending_interrupts = await self._pending_interrupts(config=config)
        if pending_interrupts:
            result = await self._invoke_orchestrator_async(
                Command(resume=self._resume_value_for_request(request)),
                config=config,
            )
        else:
            # The async path is the single implementation; sync handle() delegates here.
            result = await self._invoke_orchestrator_async(payload, config=config)
        trace('service.invoke.end', {'keys': list(result.keys())})
        execution_records = await self._consume_execution_records(config=config)
        interrupts = tuple(result.get('__interrupt__', ()) or ())
        if interrupts:
            return self._build_interrupt_response(
                interrupts=interrupts,
                execution_records=execution_records,
            )
        response = self._build_response(result, execution_records)
        return response
