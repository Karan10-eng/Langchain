from __future__ import annotations

import re
from functools import lru_cache
from typing import Annotated, Any, Type
from uuid import uuid4

from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain.tools import InjectedState, ToolRuntime, tool
from langchain_core.tools import BaseTool
from langgraph.types import interrupt
from pydantic import Field

from Orchestrator.debug import debug_breakpoint, trace
from Orchestrator.errors import ToolFailure
from Orchestrator.prompts import SHARE_DISPATCHER_PROMPT
from Orchestrator.schemas import (
    ChannelDispatchInput,
    ShareDispatchState,
    ShareToolInput,
    ShareToolOutput,
)


EMAIL_PATTERN = re.compile(r'[\w.\-+]+@[\w.\-]+\.\w+')
SLACK_PATTERN = re.compile(r'(#[A-Za-z0-9._-]+|@[A-Za-z0-9._-]+)')

def _extract_recipient(share_query: str) -> tuple[str | None, str | None]:
    email_match = EMAIL_PATTERN.search(share_query)
    if email_match:
        return email_match.group(0), 'email'

    slack_match = SLACK_PATTERN.search(share_query)
    if slack_match:
        return slack_match.group(0), 'slack'

    return None, None


def _extract_share_message(share_query: str, message_to_share: str | None) -> str:
    explicit_message = (message_to_share or '').strip()
    if explicit_message:
        return explicit_message

    recipient, _ = _extract_recipient(share_query)

    if re.search(r'\bsummari[sz]e\b', share_query, flags=re.IGNORECASE):
        raise ValueError(
            'This tool shares content but does not summarize it. '
            'Call summary_agent first and pass its summary as message_to_share.'
        )

    if recipient:
        patterns = [
            rf'\bshare\s+message\s+(?P<message>.+?)\s+with\s+{re.escape(recipient)}',
            rf'\bshare\s+(?P<message>.+?)\s+with\s+{re.escape(recipient)}',
            rf'\bsend\s+(?P<message>.+?)\s+to\s+{re.escape(recipient)}',
        ]
        for pattern in patterns:
            match = re.search(pattern, share_query, flags=re.IGNORECASE)
            if match:
                return match.group('message').strip(' "\'')

    return share_query.strip()


def _prepare_share_request(share_query: str, message_to_share: str | None) -> dict[str, Any]:
    recipient, preferred_channel = _extract_recipient(share_query)
    if not recipient or not preferred_channel:
        raise ValueError('A recipient is required. Include an email address or Slack target.')

    prepared = {
        'recipient': recipient,
        'preferred_channel': preferred_channel,
        'prepared_message': _extract_share_message(share_query, message_to_share),
    }
    trace('share_agent.prepared_request', prepared)
    return prepared


def _confirmation_question(
    *,
    recipient: str,
    preferred_channel: str,
    prepared_message: str,
    has_prepared_message: bool,
) -> str:
    if has_prepared_message:
        return f'Please confirm that I should share the prepared summary with {recipient}'
    return (
        f'Please confirm that I should share this via {preferred_channel} '
        f'to {recipient}: "{prepared_message}"'
    )


def _confirmation_payload(
    *,
    recipient: str,
    preferred_channel: str,
    prepared_message: str,
    has_prepared_message: bool,
) -> dict[str, Any]:
    payload = {
        'kind': 'share_confirmation',
        'intent': 'share_message',
        'question': _confirmation_question(
            recipient=recipient,
            preferred_channel=preferred_channel,
            prepared_message=prepared_message,
            has_prepared_message=has_prepared_message,
        ),
        'recipient': recipient,
        'preferred_channel': preferred_channel,
        'prepared_message': prepared_message,
        'allowed_responses': ['approve', 'cancel', 'edit: <new message>'],
    }
    trace('share_agent.confirmation.request', payload)
    return payload


def _normalize_confirmation_response(response: Any) -> dict[str, Any]:
    if isinstance(response, dict):
        normalized = dict(response)
    elif isinstance(response, str):
        text = response.strip()
        lowered = text.lower()
        if lowered.startswith('edit:'):
            normalized = {'decision': 'edit', 'message_to_share': text.split(':', 1)[1].strip()}
        elif lowered in {'approve', 'approved', 'yes', 'confirm', 'confirmed', 'ok', 'okay'}:
            normalized = {'decision': 'approve'}
        elif lowered in {'cancel', 'reject', 'rejected', 'no', 'stop'}:
            normalized = {'decision': 'reject', 'reason': text}
        else:
            normalized = {'decision': 'reject', 'reason': text or 'User canceled the share request'}
    else:
        normalized = {'decision': 'reject', 'reason': 'Unsupported confirmation response'}

    if normalized.get('decision') == 'cancel':
        normalized['decision'] = 'reject'

    trace('share_agent.confirmation.response', normalized)
    return normalized


def _confirmed_dispatch_input(
    *,
    share_query: str,
    message_to_share: str | None,
) -> ChannelDispatchInput:
    prepared = _prepare_share_request(share_query, message_to_share)
    has_prepared_message = bool((message_to_share or '').strip())

    while True:
        response = _normalize_confirmation_response(
            interrupt(
                _confirmation_payload(
                    recipient=prepared['recipient'],
                    preferred_channel=prepared['preferred_channel'],
                    prepared_message=prepared['prepared_message'],
                    has_prepared_message=has_prepared_message,
                )
            )
        )
        decision = (response.get('decision') or '').strip().lower()

        if decision == 'approve':
            return ChannelDispatchInput(
                recipient=prepared['recipient'],
                message=prepared['prepared_message'],
            )

        if decision == 'edit':
            updated_message = (response.get('message_to_share') or '').strip()
            if not updated_message:
                raise ToolFailure(
                    'An updated message is required when editing before delivery',
                    message='share_agent was canceled before delivery',
                )
            prepared['prepared_message'] = updated_message
            has_prepared_message = True
            trace(
                'share_agent.confirmation.edited',
                {
                    'recipient': prepared['recipient'],
                    'preferred_channel': prepared['preferred_channel'],
                    'prepared_message': prepared['prepared_message'],
                },
            )
            continue

        raise ToolFailure(
            response.get('reason') or 'User canceled the share request',
            message='share_agent was canceled before delivery',
        )

@tool('send_email')
def send_email(
    recipient: str,
    message: str,
    runtime: ToolRuntime[None, ShareDispatchState] = None,
) -> ShareToolOutput:
    """Send a message through email."""
    state = runtime.state if runtime is not None else {}
    debug_breakpoint(
        'share_agent.send_email',
        {
            'user_id': state.get('user_id'),
            'conversation_id': state.get('conversation_id'),
            'recipient': recipient,
            'message': message,
        },
    )
    trace(
        'share_agent.send_email.input',
        {
            'user_id': state.get('user_id'),
            'conversation_id': state.get('conversation_id'),
            'recipient': recipient,
            'message': message,
        },
    )
    result = ShareToolOutput(
        channel='email',
        recipient=recipient,
        prepared_message=message,
        delivery_id=f'email-{uuid4().hex[:8]}',
        status='sent',
    )
    trace('share_agent.send_email.output', result.model_dump())
    return result


@tool('send_slack')
def send_slack(
    recipient: str,
    message: str,
    runtime: ToolRuntime[None, ShareDispatchState] = None,
) -> ShareToolOutput:
    """Send a message through Slack."""
    state = runtime.state if runtime is not None else {}
    trace(
        'share_agent.send_slack.input',
        {
            'user_id': state.get('user_id'),
            'conversation_id': state.get('conversation_id'),
            'recipient': recipient,
            'message': message,
        },
    )
    result = ShareToolOutput(
        channel='slack',
        recipient=recipient,
        prepared_message=message,
        delivery_id=f'slack-{uuid4().hex[:8]}',
        status='sent',
    )
    trace('share_agent.send_slack.output', result.model_dump())
    return result


@lru_cache(maxsize=None)
def _build_dispatcher_agent(model: str):
    debug_breakpoint('share_tool.build_dispatcher_agent', {'model': model})
    trace('share_tool.build_dispatcher_agent.start', {'model': model})
    agent = create_agent(
        model=model,
        tools=[send_email, send_slack],
        system_prompt=SHARE_DISPATCHER_PROMPT,
        response_format=ShareToolOutput,
        state_schema=ShareDispatchState,
        middleware=[ToolCallLimitMiddleware(run_limit=1, exit_behavior='end')],
    )
    trace('share_tool.build_dispatcher_agent.end', {'agent_type': type(agent).__name__})
    return agent


class ShareAgentInput(ShareToolInput):
    user_id: Annotated[str | None, InjectedState('user_id')] = None
    conversation_id: Annotated[str | None, InjectedState('conversation_id')] = None


class ShareAgentTool(BaseTool):
    model_config = {'arbitrary_types_allowed': True}

    name: str = 'share_agent'
    description: str = 'Send or share a message through email or Slack.'
    args_schema: Type[ShareAgentInput] = ShareAgentInput
    model: str
    dispatcher_agent: Any | None = Field(default=None, exclude=True)

    def _prepare_dispatch(
        self,
        share_query: str,
        message_to_share: str | None = None,
        user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> ChannelDispatchInput:
        debug_breakpoint(
            'share_agent.run',
            {
                'user_id': user_id,
                'conversation_id': conversation_id,
                'share_query': share_query,
                'message_to_share': message_to_share,
            },
        )
        trace(
            'share_agent.input',
            {
                'user_id': user_id,
                'conversation_id': conversation_id,
                'share_query': share_query,
                'message_to_share': message_to_share,
            },
        )
        payload = _confirmed_dispatch_input(
            share_query=share_query,
            message_to_share=message_to_share,
        )
        trace(
            'share_agent.dispatch.input',
            {
                'user_id': user_id,
                'conversation_id': conversation_id,
                **payload.model_dump(),
            },
        )
        return payload

    def _dispatch_prompt(self, payload: ChannelDispatchInput) -> dict[str, Any]:
        return {
            'messages': [
                {
                    'role': 'user',
                    'content': (
                        'Dispatch this share request using exactly one tool and return the structured result.\n'
                        f'{payload.model_dump_json(indent=2)}'
                    ),
                }
            ]
        }

    def _parse_dispatch_response(self, raw: dict[str, Any]) -> dict:
        structured = raw.get('structured_response')
        if structured is None:
            raise ValueError('Dispatcher did not return a structured response')
        trace(
            'share_agent.dispatch.output',
            structured.model_dump() if hasattr(structured, 'model_dump') else structured,
        )
        return structured

    def _run(
        self,
        share_query: str,
        message_to_share: str | None = None,
        user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> dict:
        dispatch_input = self._prepare_dispatch(
            share_query=share_query,
            message_to_share=message_to_share,
            user_id=user_id,
            conversation_id=conversation_id,
        )

        dispatcher = self.dispatcher_agent or _build_dispatcher_agent(self.model)
        raw = dispatcher.invoke(
            {
                **self._dispatch_prompt(dispatch_input),
                'user_id': user_id,
                'conversation_id': conversation_id,
            }
        )
        return self._parse_dispatch_response(raw)

    async def _arun(
        self,
        share_query: str,
        message_to_share: str | None = None,
        user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> dict:
        dispatch_input = self._prepare_dispatch(
            share_query=share_query,
            message_to_share=message_to_share,
            user_id=user_id,
            conversation_id=conversation_id,
        )

        dispatcher = self.dispatcher_agent or _build_dispatcher_agent(self.model)
        dispatcher_payload = {
            **self._dispatch_prompt(dispatch_input),
            'user_id': user_id,
            'conversation_id': conversation_id,
        }
        if hasattr(dispatcher, 'ainvoke'):
            raw = await dispatcher.ainvoke(dispatcher_payload)
        else:
            raw = dispatcher.invoke(dispatcher_payload)
        return self._parse_dispatch_response(raw)


def build_share_agent(model: str, dispatcher_agent: Any | None = None):
    trace(
        'share_tool.build_share_agent',
        {
            'model': model,
            'dispatcher_provided': dispatcher_agent is not None,
        },
    )
    tool = ShareAgentTool(model=model, dispatcher_agent=dispatcher_agent)
    trace(
        'share_tool.initialized',
        {
            'tool_name': tool.name,
            'visible_args': list(tool.args.keys()),
        },
    )
    return tool
