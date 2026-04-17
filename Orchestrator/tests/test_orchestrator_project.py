import asyncio
from types import SimpleNamespace

import pytest
from langchain.tools import tool
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langgraph.types import Command, Interrupt
from pydantic import BaseModel

from Orchestrator.dependencies import build_registry
from Orchestrator.errors import ToolFailure
from Orchestrator.orchestrator import build_orchestrator
from Orchestrator.registry import ToolRegistry
from Orchestrator.service import OrchestrationService
from Orchestrator.schemas import (
    ExecutionRecord,
    FinalResponse,
    InstrumentedToolResult,
    ToolInstrumentation,
    UserRequest,
)
from Orchestrator.tools import share_tool as share_tool_module
from Orchestrator.tools.outcome_adapters import normalize_tool_output
from Orchestrator.tools.share_tool import build_share_agent
from Orchestrator.tools.summary_tool import (
    DUMMY_SUMMARY_FAILURE_MARKER,
    build_summary_payload,
    summary_agent,
)


class FakeDispatchResult(BaseModel):
    channel: str
    recipient: str
    prepared_message: str
    delivery_id: str
    status: str


class FakeBindableMessagesListChatModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        del tools, tool_choice, kwargs
        return self


class FakeDispatcher:
    def __init__(self, *, forbid_invoke: bool = False, forbid_ainvoke: bool = False) -> None:
        self.forbid_invoke = forbid_invoke
        self.forbid_ainvoke = forbid_ainvoke

    def _dispatch(self, payload: dict) -> dict:
        content = payload['messages'][0]['content']
        if 'abc@gmail.com' in content:
            recipient = 'abc@gmail.com'
            channel = 'email'
        else:
            recipient = '#general'
            channel = 'slack'
        marker = '"message": "'
        message = content.split(marker, 1)[1].split('"', 1)[0]
        return {
            'structured_response': FakeDispatchResult(
                channel=channel,
                recipient=recipient,
                prepared_message=message,
                delivery_id='dispatch-123',
                status='sent',
            )
        }

    def invoke(self, payload: dict) -> dict:
        if self.forbid_invoke:
            raise AssertionError('sync invoke should not be used for this dispatcher')
        return self._dispatch(payload)

    async def ainvoke(self, payload: dict) -> dict:
        if self.forbid_ainvoke:
            raise AssertionError('async ainvoke should not be used for this dispatcher')
        return self._dispatch(payload)


class FakeInterruptingOrchestrator:
    def __init__(self) -> None:
        self.pending_interrupts: tuple[Interrupt, ...] = ()
        self.last_resume = None

    def get_state(self, config):
        del config
        return SimpleNamespace(interrupts=self.pending_interrupts)

    def invoke(self, payload, config=None):
        del config
        if isinstance(payload, Command):
            self.last_resume = payload.resume
            self.pending_interrupts = ()
            return {
                'structured_response': FinalResponse(
                    answer='Done — I shared it.',
                    actions_taken=['Shared the message'],
                    result={'channel': 'email', 'status': 'sent'},
                    needs_followup=False,
                    followup_questions=[],
                )
            }

        self.pending_interrupts = (
            Interrupt(
                id='share-confirmation-1',
                value={
                    'kind': 'share_confirmation',
                    'intent': 'share_message',
                    'question': 'Please confirm that I should share this via email to abc@gmail.com: "Hello"',
                    'recipient': 'abc@gmail.com',
                    'preferred_channel': 'email',
                    'prepared_message': 'Hello',
                    'allowed_responses': ['approve', 'cancel', 'edit: <new message>'],
                },
            ),
        )
        return {'__interrupt__': self.pending_interrupts}

    async def aget_state(self, config):
        return self.get_state(config)

    async def ainvoke(self, payload, config=None):
        return self.invoke(payload, config=config)


class FakeInterruptingToolResultOrchestrator:
    def __init__(self, execution_log: list[ExecutionRecord]) -> None:
        self.pending_interrupts: tuple[Interrupt, ...] = ()
        self.execution_log: list[ExecutionRecord] = []
        self.next_execution_log = execution_log
        self.last_resume = None

    def get_state(self, config):
        del config
        return SimpleNamespace(
            interrupts=self.pending_interrupts,
            values={'execution_log': self.execution_log},
        )

    def invoke(self, payload, config=None):
        del config
        if isinstance(payload, Command):
            self.last_resume = payload.resume
            self.pending_interrupts = ()
            return {
                'structured_response': FinalResponse(
                    answer='Done — I shared it.',
                    actions_taken=['Shared the message'],
                    result={'channel': 'email', 'status': 'sent'},
                    needs_followup=False,
                    followup_questions=[],
                )
            }

        self.execution_log = [*self.execution_log, *self.next_execution_log]
        self.pending_interrupts = (
            Interrupt(
                id='share-confirmation-partial-1',
                value={
                    'kind': 'share_confirmation',
                    'intent': 'share_message',
                    'question': 'Please confirm that I should share the prepared summary with abc@gmail.com',
                    'recipient': 'abc@gmail.com',
                    'preferred_channel': 'email',
                    'prepared_message': 'Launch is next week. Budget is approved.',
                    'allowed_responses': ['approve', 'cancel', 'edit: <new message>'],
                },
            ),
        )
        return {'__interrupt__': self.pending_interrupts}

    async def aget_state(self, config):
        return self.get_state(config)

    async def ainvoke(self, payload, config=None):
        return self.invoke(payload, config=config)

    def update_state(self, config, values, as_node=None, task_id=None):
        del config, as_node, task_id
        execution_log = values.get('execution_log', [])
        self.execution_log = execution_log.value if hasattr(execution_log, 'value') else execution_log

    async def aupdate_state(self, config, values, as_node=None, task_id=None):
        self.update_state(config, values, as_node=as_node, task_id=task_id)


class FakeToolResultOrchestrator:
    def __init__(self, result: dict, execution_log: list[ExecutionRecord]) -> None:
        self.result = result
        self.execution_log: list[ExecutionRecord] = []
        self.next_execution_log = execution_log

    def get_state(self, config):
        del config
        return SimpleNamespace(interrupts=(), values={'execution_log': self.execution_log})

    def invoke(self, payload, config=None):
        del payload, config
        self.execution_log = [*self.execution_log, *self.next_execution_log]
        return self.result

    async def aget_state(self, config):
        return self.get_state(config)

    async def ainvoke(self, payload, config=None):
        return self.invoke(payload, config=config)

    def update_state(self, config, values, as_node=None, task_id=None):
        del config, as_node, task_id
        execution_log = values.get('execution_log', [])
        self.execution_log = execution_log.value if hasattr(execution_log, 'value') else execution_log

    async def aupdate_state(self, config, values, as_node=None, task_id=None):
        self.update_state(config, values, as_node=as_node, task_id=task_id)


class AsyncOnlyToolResultOrchestrator:
    def __init__(self, result: dict, execution_log: list[ExecutionRecord]) -> None:
        self.result = result
        self.execution_log: list[ExecutionRecord] = []
        self.next_execution_log = execution_log

    def get_state(self, config):
        raise AssertionError('sync get_state should not be used')

    async def aget_state(self, config):
        del config
        return SimpleNamespace(interrupts=(), values={'execution_log': self.execution_log})

    def invoke(self, payload, config=None):
        raise AssertionError('sync invoke should not be used')

    async def ainvoke(self, payload, config=None):
        del payload, config
        self.execution_log = [*self.execution_log, *self.next_execution_log]
        return self.result

    async def aupdate_state(self, config, values, as_node=None, task_id=None):
        del config, as_node, task_id
        execution_log = values.get('execution_log', [])
        self.execution_log = execution_log.value if hasattr(execution_log, 'value') else execution_log


def _wrap_tool(
    registry: ToolRegistry,
    tool,
    *,
    intent: str,
    success_message: str,
    failure_message: str,
):
    contract = registry.register_tool(
        tool,
        intent=intent,
        success_message=success_message,
        failure_message=failure_message,
    )
    return contract.tool


def test_registry_rejects_plain_callables():
    def plain_tool(text: str) -> str:
        return text

    with pytest.raises(
        ValueError,
        match='LangChain-compatible tool with invoke and args_schema',
    ):
        ToolRegistry().register_tool(plain_tool)


def test_summary_tool_returns_raw_summary_output():
    result = summary_agent.invoke(
        {
            'content_to_summarize': 'Launch is next week. Budget is approved.',
        }
    )

    assert result.summary.startswith('Launch is next week')


def test_summary_tool_raises_for_dummy_exception_flow():
    with pytest.raises(ToolFailure, match='Dummy summary tool failure triggered for testing'):
        summary_agent.invoke(
            {
                'content_to_summarize': (
                    f'Launch is next week. Budget is approved. {DUMMY_SUMMARY_FAILURE_MARKER}'
                ),
            }
        )


def test_registry_wrapper_normalizes_summary_success_with_intent():
    wrapped_tool = _wrap_tool(
        ToolRegistry(),
        summary_agent,
        intent='summarize_content',
        success_message='summary_agent completed successfully',
        failure_message='summary_agent failed during execution',
    )

    result = wrapped_tool.invoke(
        {
            'content_to_summarize': 'Launch is next week. Budget is approved.',
        }
    )

    assert result['kind'] == 'success'
    assert result['intent'] == 'summarize_content'
    assert result['message'] == 'summary_agent completed successfully'
    assert result['output']['summary'].startswith('Launch is next week')


def test_registry_wrapper_normalizes_summary_failure_with_intent():
    wrapped_tool = _wrap_tool(
        ToolRegistry(),
        summary_agent,
        intent='summarize_content',
        success_message='summary_agent completed successfully',
        failure_message='summary_agent failed during execution',
    )

    result = wrapped_tool.invoke(
        {
            'content_to_summarize': (
                f'Launch is next week. Budget is approved. {DUMMY_SUMMARY_FAILURE_MARKER}'
            ),
        }
    )

    assert result['kind'] == 'failure'
    assert result['intent'] == 'summarize_content'
    assert result['message'] == 'summary_agent failed during execution'
    assert result['error'] == 'Dummy summary tool failure triggered for testing'


def test_registry_wrapper_normalizes_instrumented_success_with_details():
    @tool('instrumented_success_tool')
    def instrumented_success_tool(text: str) -> InstrumentedToolResult:
        """Return an instrumented success result."""
        return InstrumentedToolResult(
            output={'text': text},
            message='Validation passed',
            instrumentation=ToolInstrumentation(
                success=True,
                billable=True,
                credits_to_charge=1,
                metadata={'validator': 'demo'},
            ),
        )

    wrapped_tool = _wrap_tool(
        ToolRegistry(),
        instrumented_success_tool,
        intent='instrumented_success',
        success_message='instrumented_success_tool completed successfully',
        failure_message='instrumented_success_tool failed during execution',
    )

    result = wrapped_tool.invoke({'text': 'hello'})

    assert result['kind'] == 'success'
    assert result['message'] == 'Validation passed'
    assert result['output'] == {'text': 'hello'}
    assert result['details']['instrumentation']['billable'] is True
    assert result['details']['instrumentation']['credits_to_charge'] == 1


def test_normalize_tool_output_supports_dict_instrumentation_payload():
    outcome = normalize_tool_output(
        {
            'output': {'reason': 'validation failed'},
            'message': 'Validation failed',
            'instrumentation': {
                'success': False,
                'billable': False,
                'credits_to_charge': 0,
                'validation_messages': ['Recipient is invalid'],
                'metadata': {'validator': 'recipient'},
            },
        },
        fallback_message='tool completed',
        fallback_intent='validate_input',
        failure_message='tool failed',
    )

    assert outcome.kind == 'failure'
    assert outcome.intent == 'validate_input'
    assert outcome.message == 'Validation failed'
    assert outcome.error == 'Recipient is invalid'
    assert outcome.output == {'reason': 'validation failed'}
    assert outcome.details['instrumentation']['billable'] is False
    assert outcome.details['instrumentation']['credits_to_charge'] == 0


def test_share_tool_dispatches_email_directly(monkeypatch):
    monkeypatch.setattr(share_tool_module, 'interrupt', lambda payload: {'decision': 'approve'})
    tool = build_share_agent(model='unused', dispatcher_agent=FakeDispatcher())

    result = tool.invoke(
        {
            'share_query': 'Share message Hello with abc@gmail.com',
        }
    )

    assert result.channel == 'email'
    assert result.recipient == 'abc@gmail.com'
    assert result.prepared_message == 'Hello'


def test_share_tool_can_share_prepared_message_before_dispatch(monkeypatch):
    monkeypatch.setattr(share_tool_module, 'interrupt', lambda payload: {'decision': 'approve'})
    tool = build_share_agent(model='unused', dispatcher_agent=FakeDispatcher())

    result = tool.invoke(
        {
            'share_query': 'Share this summary with abc@gmail.com',
            'message_to_share': 'Launch is next week. Budget is approved.',
        }
    )

    assert result.prepared_message == 'Launch is next week. Budget is approved.'


def test_share_tool_ainvoke_dispatches_email_directly(monkeypatch):
    monkeypatch.setattr(share_tool_module, 'interrupt', lambda payload: {'decision': 'approve'})
    tool = build_share_agent(
        model='unused',
        dispatcher_agent=FakeDispatcher(forbid_invoke=True),
    )

    result = asyncio.run(
        tool.ainvoke(
            {
                'share_query': 'Share message Hello with abc@gmail.com',
            }
        )
    )

    assert result.channel == 'email'
    assert result.recipient == 'abc@gmail.com'
    assert result.prepared_message == 'Hello'


def test_share_tool_interrupts_before_dispatch_and_can_edit_message(monkeypatch):
    interrupt_payloads = []
    interrupt_responses = iter(
        [
            {'decision': 'edit', 'message_to_share': 'Updated hello'},
            {'decision': 'approve'},
        ]
    )

    def fake_interrupt(payload):
        interrupt_payloads.append(payload)
        return next(interrupt_responses)

    monkeypatch.setattr(share_tool_module, 'interrupt', fake_interrupt)
    tool = build_share_agent(model='unused', dispatcher_agent=FakeDispatcher())

    result = tool.invoke(
        {
            'share_query': 'Share message Hello with abc@gmail.com',
        }
    )

    assert len(interrupt_payloads) == 2
    assert interrupt_payloads[0]['kind'] == 'share_confirmation'
    assert interrupt_payloads[0]['intent'] == 'share_message'
    assert interrupt_payloads[1]['prepared_message'] == 'Updated hello'
    assert result.prepared_message == 'Updated hello'


def test_share_tool_raises_tool_failure_when_confirmation_is_rejected(monkeypatch):
    monkeypatch.setattr(
        share_tool_module,
        'interrupt',
        lambda payload: {'decision': 'reject', 'reason': 'Do not send this'},
    )
    tool = build_share_agent(model='unused', dispatcher_agent=FakeDispatcher())

    with pytest.raises(ToolFailure, match='Do not send this') as exc_info:
        tool.invoke(
            {
                'share_query': 'Share message Hello with abc@gmail.com',
            }
        )

    assert exc_info.value.message == 'share_agent was canceled before delivery'
    assert exc_info.value.error == 'Do not send this'


def test_registry_wrapper_normalizes_share_success_with_intent(monkeypatch):
    monkeypatch.setattr(share_tool_module, 'interrupt', lambda payload: {'decision': 'approve'})
    wrapped_tool = _wrap_tool(
        ToolRegistry(),
        build_share_agent(model='unused', dispatcher_agent=FakeDispatcher()),
        intent='share_message',
        success_message='share_agent completed successfully',
        failure_message='share_agent failed during execution',
    )

    result = wrapped_tool.invoke(
        {
            'share_query': 'Share message Hello with abc@gmail.com',
        }
    )

    assert result['kind'] == 'success'
    assert result['intent'] == 'share_message'
    assert result['message'] == 'share_agent completed successfully'
    assert result['output']['channel'] == 'email'


def test_registry_wrapper_ainvoke_normalizes_share_success_with_intent(monkeypatch):
    monkeypatch.setattr(share_tool_module, 'interrupt', lambda payload: {'decision': 'approve'})
    wrapped_tool = _wrap_tool(
        ToolRegistry(),
        build_share_agent(
            model='unused',
            dispatcher_agent=FakeDispatcher(forbid_invoke=True),
        ),
        intent='share_message',
        success_message='share_agent completed successfully',
        failure_message='share_agent failed during execution',
    )

    result = asyncio.run(
        wrapped_tool.ainvoke(
            {
                'share_query': 'Share message Hello with abc@gmail.com',
            }
        )
    )

    assert result['kind'] == 'success'
    assert result['intent'] == 'share_message'
    assert result['message'] == 'share_agent completed successfully'
    assert result['output']['channel'] == 'email'


def test_registry_wrapper_normalizes_share_rejection_with_intent(monkeypatch):
    monkeypatch.setattr(
        share_tool_module,
        'interrupt',
        lambda payload: {'decision': 'reject', 'reason': 'Do not send this'},
    )
    wrapped_tool = _wrap_tool(
        ToolRegistry(),
        build_share_agent(model='unused', dispatcher_agent=FakeDispatcher()),
        intent='share_message',
        success_message='share_agent completed successfully',
        failure_message='share_agent failed during execution',
    )

    result = wrapped_tool.invoke(
        {
            'share_query': 'Share message Hello with abc@gmail.com',
        }
    )

    assert result['kind'] == 'failure'
    assert result['intent'] == 'share_message'
    assert result['message'] == 'share_agent was canceled before delivery'
    assert result['error'] == 'Do not send this'


def test_share_tool_raises_when_summarize_and_share_is_missing_prepared_message():
    tool = build_share_agent(model='unused', dispatcher_agent=FakeDispatcher())

    with pytest.raises(ValueError, match='does not summarize'):
        tool.invoke(
            {
                'share_query': (
                    'Summarize this: Launch is next week. Budget is approved. '
                    'And share summary with abc@gmail.com'
                ),
            }
        )


def test_build_registry_registers_summary_and_share_tools():
    registry = build_registry(model='openai:gpt-5.4-mini')

    assert isinstance(registry, ToolRegistry)
    assert {contract.name for contract in registry.list_contracts()} == {'summary_agent', 'share_agent'}


def test_service_returns_both_outputs_for_summary_then_share_without_interrupt(monkeypatch):
    content = 'Launch is next week. Budget is approved.'
    summary = build_summary_payload(content).summary
    model = FakeBindableMessagesListChatModel(
        responses=[
            AIMessage(
                content='',
                tool_calls=[
                    {
                        'name': 'summary_agent',
                        'args': {'content_to_summarize': content},
                        'id': 'call-summary-e2e-1',
                        'type': 'tool_call',
                    }
                ],
            ),
            AIMessage(
                content='',
                tool_calls=[
                    {
                        'name': 'share_agent',
                        'args': {
                            'share_query': 'Share this summary with abc@gmail.com',
                            'message_to_share': summary,
                        },
                        'id': 'call-share-e2e-1',
                        'type': 'tool_call',
                    }
                ],
            ),
            AIMessage(content='Done'),
        ]
    )
    registry = ToolRegistry()
    registry.register_tool(
        summary_agent,
        tags=['summary'],
        intent='summarize_content',
        success_message='summary_agent completed successfully',
        failure_message='summary_agent failed during execution',
    )
    registry.register_tool(
        build_share_agent(model='unused', dispatcher_agent=FakeDispatcher()),
        tags=['share'],
        intent='share_message',
        success_message='share_agent completed successfully',
        failure_message='share_agent failed during execution',
    )
    monkeypatch.setattr(share_tool_module, 'interrupt', lambda payload: {'decision': 'approve'})
    service = OrchestrationService(orchestrator=build_orchestrator(model=model, registry=registry))

    response = service.handle(
        UserRequest(
            message='Summarize this content and share the summary with abc@gmail.com',
            user_id='user-1',
            conversation_id='conv-summary-share-no-interrupt-1',
        )
    )
    state = service.orchestrator.get_state(
        {'configurable': {'thread_id': 'conv-summary-share-no-interrupt-1'}}
    )

    assert [item['tool_name'] for item in response.answer] == ['summary_agent', 'share_agent']
    assert response.result['tool_results'][0]['kind'] == 'success'
    assert response.result['tool_results'][0]['output']['summary'] == summary
    assert response.result['tool_results'][1]['kind'] == 'success'
    assert response.result['tool_results'][1]['output']['channel'] == 'email'
    assert response.result['tool_results'][1]['output']['recipient'] == 'abc@gmail.com'
    assert response.result['tool_results'][1]['output']['prepared_message'] == summary
    assert state.values['execution_log'] == []


def test_service_uses_langgraph_memory_for_short_term_state_and_messages():
    model = FakeBindableMessagesListChatModel(
        responses=[
            AIMessage(content='First reply'),
            AIMessage(content='Second reply'),
        ]
    )
    service = OrchestrationService(orchestrator=build_orchestrator(model=model, registry=ToolRegistry()))

    first = service.handle(
        UserRequest(
            message='hello',
            user_id='user-1',
            conversation_id='conv-memory-1',
        )
    )
    second = service.handle(
        UserRequest(
            message='again',
            user_id='user-1',
            conversation_id='conv-memory-1',
        )
    )

    state = service.orchestrator.get_state({'configurable': {'thread_id': 'conv-memory-1'}})

    assert first.answer == 'First reply'
    assert second.answer == 'Second reply'
    assert len(state.values['messages']) == 4
    assert [message.content for message in state.values['messages']] == [
        'hello',
        'First reply',
        'again',
        'Second reply',
    ]


def test_service_handle_async_uses_langgraph_memory_for_short_term_state_and_messages():
    model = FakeBindableMessagesListChatModel(
        responses=[
            AIMessage(content='First reply'),
            AIMessage(content='Second reply'),
        ]
    )
    service = OrchestrationService(orchestrator=build_orchestrator(model=model, registry=ToolRegistry()))

    first = asyncio.run(
        service.handle_async(
            UserRequest(
                message='hello',
                user_id='user-1',
                conversation_id='conv-memory-async-1',
            )
        )
    )
    second = asyncio.run(
        service.handle_async(
            UserRequest(
                message='again',
                user_id='user-1',
                conversation_id='conv-memory-async-1',
            )
        )
    )

    state = asyncio.run(service.orchestrator.aget_state({'configurable': {'thread_id': 'conv-memory-async-1'}}))

    assert first.answer == 'First reply'
    assert second.answer == 'Second reply'
    assert len(state.values['messages']) == 4
    assert [message.content for message in state.values['messages']] == [
        'hello',
        'First reply',
        'again',
        'Second reply',
    ]


def test_service_returns_interrupt_response_and_resumes_pending_workflow():
    service = OrchestrationService(orchestrator=FakeInterruptingOrchestrator())

    first = service.handle(
        UserRequest(
            message='Share message Hello with abc@gmail.com',
            user_id='user-1',
            conversation_id='conv-interrupt-1',
        )
    )

    assert first.needs_followup is True
    assert first.result['kind'] == 'interrupt'
    assert first.result['intent'] == 'share_message'
    assert first.result['output']['pending_action']['recipient'] == 'abc@gmail.com'
    assert first.followup_questions == [
        'Please confirm that I should share this via email to abc@gmail.com: "Hello"'
    ]

    second = service.handle(
        UserRequest(
            message='approve',
            user_id='user-1',
            conversation_id='conv-interrupt-1',
        )
    )

    assert service.orchestrator.last_resume == {'decision': 'approve'}
    assert second.answer == 'Done — I shared it.'
    assert second.needs_followup is False


def test_service_returns_partial_tool_results_before_interrupt():
    orchestrator = FakeInterruptingToolResultOrchestrator(
        execution_log=[
            ExecutionRecord(
                tool_name='summary_agent',
                tool_call_id='call-summary-partial-1',
                kind='success',
                intent='summarize_content',
                message='summary_agent completed successfully',
                output={'summary': 'Launch is next week. Budget is approved.'},
            )
        ],
    )
    service = OrchestrationService(orchestrator=orchestrator)

    first = service.handle(
        UserRequest(
            message='Summarize this content and share it with abc@gmail.com',
            user_id='user-1',
            conversation_id='conv-interrupt-partial-1',
        )
    )

    assert first.needs_followup is True
    assert [item['tool_name'] for item in first.answer] == ['summary_agent', 'interrupt']
    assert first.answer[0]['answer'] == {'summary': 'Launch is next week. Budget is approved.'}
    assert first.answer[1]['answer'] == (
        'Please confirm that I should share the prepared summary with abc@gmail.com'
    )
    assert first.result['tool_results'][0]['tool_name'] == 'summary_agent'
    assert first.result['interrupt']['kind'] == 'interrupt'
    assert first.result['interrupt']['intent'] == 'share_message'
    assert first.followup_questions == [
        'Please confirm that I should share the prepared summary with abc@gmail.com'
    ]
    assert orchestrator.execution_log == []

    second = service.handle(
        UserRequest(
            message='approve',
            user_id='user-1',
            conversation_id='conv-interrupt-partial-1',
        )
    )

    assert orchestrator.last_resume == {'decision': 'approve'}
    assert second.answer == 'Done — I shared it.'
    assert second.needs_followup is False


def test_service_handle_async_uses_ainvoke_and_aget_state():
    orchestrator = AsyncOnlyToolResultOrchestrator(
        {
            'structured_response': FinalResponse(
                answer='Generic LLM wording',
                actions_taken=['Summarized the content'],
                result={},
                needs_followup=False,
                followup_questions=[],
            ),
        },
        execution_log=[
            ExecutionRecord(
                tool_name='summary_agent',
                tool_call_id='call-summary-async-1',
                kind='success',
                intent='summarize_content',
                message='summary_agent completed successfully',
                output={'summary': 'Launch is next week. Budget is approved.'},
            )
        ],
    )
    service = OrchestrationService(orchestrator=orchestrator)

    response = asyncio.run(
        service.handle_async(
            UserRequest(
                message='Summarize this content',
                user_id='user-1',
                conversation_id='conv-tool-output-async-1',
            )
        )
    )

    assert response.answer == {'summary': 'Launch is next week. Budget is approved.'}
    assert response.result['tool_results'][0]['tool_name'] == 'summary_agent'
    assert response.result['tool_results'][0]['intent'] == 'summarize_content'
    assert orchestrator.execution_log == []


def test_service_uses_tool_output_directly_when_structured_response_is_empty():
    orchestrator = FakeToolResultOrchestrator(
        {
            'structured_response': FinalResponse(
                answer='Generic LLM wording',
                actions_taken=['Summarized the content'],
                result={},
                needs_followup=False,
                followup_questions=[],
            ),
        },
        execution_log=[
            ExecutionRecord(
                tool_name='summary_agent',
                tool_call_id='call-summary-1',
                kind='success',
                intent='summarize_content',
                message='summary_agent completed successfully',
                output={'summary': 'Launch is next week. Budget is approved.'},
            )
        ],
    )
    service = OrchestrationService(orchestrator=orchestrator)

    response = service.handle(
        UserRequest(
            message='Summarize this content',
            user_id='user-1',
            conversation_id='conv-tool-output-1',
        )
    )

    assert response.answer == {'summary': 'Launch is next week. Budget is approved.'}
    assert response.result['tool_results'][0]['tool_name'] == 'summary_agent'
    assert response.result['tool_results'][0]['intent'] == 'summarize_content'
    assert response.result['tool_results'][0]['output']['summary'] == 'Launch is next week. Budget is approved.'
    assert orchestrator.execution_log == []


def test_service_returns_array_answer_for_multiple_tool_calls():
    orchestrator = FakeToolResultOrchestrator(
        {
            'structured_response': FinalResponse(
                answer='Generic LLM wording',
                actions_taken=['Summarized the content', 'Shared the summary'],
                result={},
                needs_followup=False,
                followup_questions=[],
            ),
        },
        execution_log=[
            ExecutionRecord(
                tool_name='summary_agent',
                tool_call_id='call-summary-2',
                kind='success',
                intent='summarize_content',
                message='summary_agent completed successfully',
                output={'summary': 'Launch is next week. Budget is approved.'},
            ),
            ExecutionRecord(
                tool_name='share_agent',
                tool_call_id='call-share-2',
                kind='success',
                intent='share_message',
                message='share_agent completed successfully',
                output={
                    'channel': 'email',
                    'recipient': 'abc@gmail.com',
                    'prepared_message': 'Launch is next week. Budget is approved.',
                    'delivery_id': 'email-123',
                    'status': 'sent',
                },
            ),
        ],
    )
    service = OrchestrationService(orchestrator=orchestrator)

    response = service.handle(
        UserRequest(
            message='Summarize and share this content',
            user_id='user-1',
            conversation_id='conv-tool-output-2',
        )
    )

    assert response.answer == [
        {
            'tool_name': 'summary_agent',
            'answer': {'summary': 'Launch is next week. Budget is approved.'},
        },
        {
            'tool_name': 'share_agent',
            'answer': {
                'channel': 'email',
                'recipient': 'abc@gmail.com',
                'prepared_message': 'Launch is next week. Budget is approved.',
                'delivery_id': 'email-123',
                'status': 'sent',
            },
        },
    ]
    assert [item['tool_name'] for item in response.result['tool_results']] == [
        'summary_agent',
        'share_agent',
    ]
    assert orchestrator.execution_log == []


def test_service_clears_previous_execution_records_between_turns():
    orchestrator = FakeToolResultOrchestrator(
        {
            'structured_response': FinalResponse(
                answer='Generic LLM wording',
                actions_taken=['Summarized the content'],
                result={},
                needs_followup=False,
                followup_questions=[],
            ),
        },
        execution_log=[
            ExecutionRecord(
                tool_name='summary_agent',
                tool_call_id='call-summary-first',
                kind='success',
                intent='summarize_content',
                message='summary_agent completed successfully',
                output={'summary': 'Launch is next week. Budget is approved.'},
            )
        ],
    )
    service = OrchestrationService(orchestrator=orchestrator)

    first = service.handle(
        UserRequest(
            message='Summarize this content',
            user_id='user-1',
            conversation_id='conv-tool-output-reset-1',
        )
    )

    orchestrator.result = {
        'structured_response': FinalResponse(
            answer='Generic LLM wording',
            actions_taken=['Shared the summary'],
            result={},
            needs_followup=False,
            followup_questions=[],
        ),
    }
    orchestrator.next_execution_log = [
        ExecutionRecord(
            tool_name='share_agent',
            tool_call_id='call-share-second',
            kind='success',
            intent='share_message',
            message='share_agent completed successfully',
            output={
                'channel': 'email',
                'recipient': 'abc@gmail.com',
                'prepared_message': 'Launch is next week. Budget is approved.',
                'delivery_id': 'email-456',
                'status': 'sent',
            },
        )
    ]

    second = service.handle(
        UserRequest(
            message='Share the summary',
            user_id='user-1',
            conversation_id='conv-tool-output-reset-1',
        )
    )

    assert first.result['tool_results'][0]['tool_name'] == 'summary_agent'
    assert [item['tool_name'] for item in second.result['tool_results']] == ['share_agent']
    assert orchestrator.execution_log == []


def test_summary_builder_strips_share_clause():
    payload = build_summary_payload(
        'Summarize this: Launch is next week. Budget is approved. And share summary with abc@gmail.com'
    )

    assert 'abc@gmail.com' not in payload.summary
