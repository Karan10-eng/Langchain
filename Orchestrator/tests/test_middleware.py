from types import SimpleNamespace

from langchain_core.messages import ToolMessage
from langgraph.errors import GraphInterrupt
from langgraph.types import Interrupt

from Orchestrator.middleware import (
    ToolCallLoggingMiddleware,
    consume_execution_log,
    reset_execution_log,
)
from Orchestrator.tools.share_tool import build_share_agent
from Orchestrator.tools.summary_tool import summary_agent


def test_summary_tool_hides_state_backed_fields_from_schema():
    assert set(summary_agent.args) == {'content_to_summarize'}


def test_share_tool_hides_state_backed_fields_from_schema():
    share_agent = build_share_agent(model='unused', dispatcher_agent=object())

    assert set(share_agent.args) == {'share_query', 'message_to_share'}


def test_tool_call_logging_middleware_returns_handler_result():
    middleware = ToolCallLoggingMiddleware()
    request = SimpleNamespace(
        tool_call={
            'name': 'summary_agent',
            'args': {
                'content_to_summarize': 'Launch is next week. Budget is approved.',
            },
        }
    )
    result = ToolMessage(content='{"kind":"success"}', tool_call_id='call-1')

    observed = middleware.wrap_tool_call(request, lambda _: result)

    assert observed is result


def test_tool_call_logging_middleware_records_interrupt_for_ui():
    middleware = ToolCallLoggingMiddleware()
    request = SimpleNamespace(
        tool_call={
            'name': 'share_agent',
            'id': 'call-share-1',
            'args': {
                'share_query': 'Share message Hello with abc@gmail.com',
            },
        }
    )
    reset_execution_log()

    try:
        middleware.wrap_tool_call(
            request,
            lambda _: (_ for _ in ()).throw(
                GraphInterrupt(
                    (
                        Interrupt(
                            id='interrupt-1',
                            value={
                                'kind': 'share_confirmation',
                                'intent': 'share_message',
                                'question': 'Please confirm delivery',
                                'recipient': 'abc@gmail.com',
                                'preferred_channel': 'email',
                                'prepared_message': 'Hello',
                            },
                        ),
                    )
                )
            ),
        )
    except GraphInterrupt:
        pass

    records = consume_execution_log()

    assert len(records) == 1
    assert records[0].tool_name == 'interrupt'
    assert records[0].kind == 'interrupt'
    assert records[0].intent == 'share_message'
    assert records[0].questions == ['Please confirm delivery']
