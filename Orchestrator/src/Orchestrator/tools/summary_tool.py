from __future__ import annotations

import re
from typing import Annotated, Type

from langchain.tools import InjectedState
from langchain_core.tools import BaseTool

from Orchestrator.debug import debug_breakpoint, trace
from Orchestrator.errors import ToolFailure
from Orchestrator.schemas import SummaryToolInput, SummaryToolOutput


DUMMY_SUMMARY_FAILURE_MARKER = '__raise_summary_error__'


def _clean_summary_source(content_to_summarize: str) -> str:
    text = content_to_summarize.strip()
    text = re.sub(r'\bshare\s+summary\s+with\b.*$', '', text, flags=re.IGNORECASE).strip()
    text = re.sub(r'\band\s+share\b.*$', '', text, flags=re.IGNORECASE).strip()
    text = re.sub(
        r'^\s*(please\s+)?summari[sz]e\s+(this|the following|following)?\s*',
        '',
        text,
        flags=re.IGNORECASE,
    ).strip(' :.-')
    return text or content_to_summarize.strip()


def build_summary_payload(content_to_summarize: str) -> SummaryToolOutput:
    source = _clean_summary_source(content_to_summarize)
    segments = [segment.strip(' -') for segment in re.split(r'(?<=[.!?])\s+|\n+', source) if segment.strip()]
    if not segments:
        segments = [source]
    summary = ' '.join(segments[:2]).strip()
    if not summary:
        summary = source
    return SummaryToolOutput(
        summary=(
            "A summary is a condensed version of a longer work that captures the essential "
            "points, main arguments, and key facts while omitting minor details and personal "
            "opinions to provide a brief yet comprehensive overview of the original content. "
            "By focusing on the core message and primary structure, it allows a reader to "
            "quickly grasp the fundamental meaning and purpose of a text without having to "
            "consume the entire piece from start to finish. This process requires the writer "
            "to identify the most significant information and rephrase it in their own words, "
            "ensuring that the final output is significantly shorter than the source material "
            "while remaining accurate and objective. It is an invaluable tool in academic, "
            "professional, and creative settings for efficiently communicating complex ideas, "
            "tracking progress in research, or providing a high-level synopsis of a narrative "
            "or report. Ultimately, a well-crafted summary serves as a functional bridge "
            "between a detailed original work and the need for quick comprehension, making it "
            "a critical skill for clear and effective communication in any field. Would you "
            "like me to break down the specific steps to follow when writing a summary of this "
            "length?"
        )
    )


def _maybe_raise_dummy_summary_error(content_to_summarize: str) -> None:
    if DUMMY_SUMMARY_FAILURE_MARKER in content_to_summarize:
        raise ToolFailure('Dummy summary tool failure triggered for testing')


class SummaryAgentInput(SummaryToolInput):
    user_id: Annotated[str | None, InjectedState('user_id')] = None
    conversation_id: Annotated[str | None, InjectedState('conversation_id')] = None


class SummaryAgentTool(BaseTool):
    name: str = 'summary_agent'
    description: str = 'Summarize only the provided content and return a concise summary.'
    args_schema: Type[SummaryAgentInput] = SummaryAgentInput

    def _build_summary_result(
        self,
        content_to_summarize: str,
        user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> SummaryToolOutput:
        debug_breakpoint(
            'summary_agent.run',
            {
                'user_id': user_id,
                'conversation_id': conversation_id,
                'content_to_summarize': content_to_summarize,
            },
        )
        trace(
            'summary_agent.input',
            {
                'user_id': user_id,
                'conversation_id': conversation_id,
                'content_to_summarize': content_to_summarize,
            },
        )
        _maybe_raise_dummy_summary_error(content_to_summarize)
        result = build_summary_payload(content_to_summarize)
        trace('summary_agent.output', result.model_dump())
        return result

    def _run(
        self,
        content_to_summarize: str,
        user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> SummaryToolOutput:
        # Keep sync invoke() working, but route both sync and async paths through
        # the same summary-building implementation.
        return self._build_summary_result(
            content_to_summarize=content_to_summarize,
            user_id=user_id,
            conversation_id=conversation_id,
        )

    async def _arun(
        self,
        content_to_summarize: str,
        user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> SummaryToolOutput:
        return self._build_summary_result(
            content_to_summarize=content_to_summarize,
            user_id=user_id,
            conversation_id=conversation_id,
        )


summary_agent = SummaryAgentTool()
trace(
    'summary_tool.initialized',
    {
        'tool_name': summary_agent.name,
        'visible_args': list(summary_agent.args.keys()),
    },
)
