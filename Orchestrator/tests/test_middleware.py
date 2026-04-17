from types import SimpleNamespace

from langchain_core.messages import ToolMessage

from Orchestrator.middleware import ToolCallLoggingMiddleware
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
