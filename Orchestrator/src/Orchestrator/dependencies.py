from __future__ import annotations

import os

from Orchestrator.debug import trace
from Orchestrator.registry import ToolRegistry
from Orchestrator.tools.share_tool import build_share_agent
from Orchestrator.tools.summary_tool import summary_agent


def get_model() -> str:
    model = os.getenv('SUMMARY_SHARE_POC_MODEL') or os.getenv('APP_MODEL') or 'openai:gpt-5.4-mini'
    trace('dependencies.get_model', {'model': model})
    return model


def build_registry(model: str | None = None) -> ToolRegistry:
    resolved_model = model or get_model()
    trace('dependencies.build_registry.start', {'model': resolved_model})
    registry = ToolRegistry()
    registry.register_tool(
        summary_agent,
        tags=['summary'],
        intent='summarize_content',
        success_message='summary_agent completed successfully',
        failure_message='summary_agent failed during execution',
    )
    registry.register_tool(
        build_share_agent(model=resolved_model),
        tags=['share'],
        intent='share_message',
        success_message='share_agent completed successfully',
        failure_message='share_agent failed during execution',
    )
    trace(
        'dependencies.build_registry.end',
        {'tools': [contract.name for contract in registry.list_contracts()]},
    )
    return registry
