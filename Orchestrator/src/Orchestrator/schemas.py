from __future__ import annotations

import operator
from typing import Annotated, Any, Literal

from langchain.agents.middleware.types import AgentState
from pydantic import BaseModel, Field


class UserRequest(BaseModel):
    message: str
    user_id: str | None = None
    conversation_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class UserResponse(BaseModel):
    answer: Any
    result: dict[str, Any] = Field(default_factory=dict)
    needs_followup: bool = False
    followup_questions: list[str] = Field(default_factory=list)


class ToolAnswerItem(BaseModel):
    tool_name: str
    answer: Any


class ExecutionRecord(BaseModel):
    tool_name: str
    tool_call_id: str | None = None
    kind: Literal['success', 'failure', 'interrupt']
    intent: str | None = None
    message: str
    output: dict[str, Any] = Field(default_factory=dict)
    questions: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class ToolResultItem(BaseModel):
    tool_name: str
    kind: Literal['success', 'failure', 'interrupt']
    intent: str | None = None
    answer: Any = None
    message: str
    output: dict[str, Any] = Field(default_factory=dict)
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class ToolOutcome(BaseModel):
    kind: Literal['success', 'failure', 'interrupt']
    intent: str | None = None
    message: str
    output: dict[str, Any] = Field(default_factory=dict)
    questions: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class ToolInstrumentation(BaseModel):
    success: bool = True
    billable: bool = True
    credits_to_charge: int | None = None
    validation_messages: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class InstrumentedToolResult(BaseModel):
    output: Any = None
    instrumentation: ToolInstrumentation
    message: str | None = None
    error: str | None = None


class SummaryToolInput(BaseModel):
    content_to_summarize: str = Field(
        description='Only the content that should be summarized, without sharing instructions'
    )


class SummaryToolOutput(BaseModel):
    summary: str = Field(description='A concise summary of the user request or content')


class ShareToolInput(BaseModel):
    share_query: str = Field(
        description='Only the sharing request, such as the recipient or delivery instructions'
    )
    message_to_share: str | None = Field(
        default=None,
        description='Optional message content prepared by a previous capability, such as a summary',
    )


class ChannelDispatchInput(BaseModel):
    recipient: str = Field(description='Email address or Slack destination')
    message: str = Field(description='The message that should be delivered')


class ShareToolOutput(BaseModel):
    channel: Literal['email', 'slack'] = Field(description='The channel used for delivery')
    recipient: str = Field(description='The final recipient or destination')
    prepared_message: str = Field(description='The message content that was prepared for sharing')
    delivery_id: str = Field(description='A mock delivery identifier')
    status: Literal['sent'] = Field(description='The delivery status')


class FinalResponse(BaseModel):
    answer: str
    actions_taken: list[str] = Field(description='Actions performed to answer the request')
    result: dict[str, Any] = Field(description='Structured result payload, or an empty object')
    needs_followup: bool = Field(description='Whether the user needs to provide more information')
    followup_questions: list[str] = Field(description='Questions for the user, or an empty list')


class OrchestratorState(AgentState[FinalResponse], total=False):
    request_id: str
    user_id: str | None
    conversation_id: str | None
    metadata: dict[str, Any]
    execution_log: Annotated[list[ExecutionRecord], operator.add]


class ShareDispatchState(AgentState[ShareToolOutput], total=False):
    user_id: str | None
    conversation_id: str | None
