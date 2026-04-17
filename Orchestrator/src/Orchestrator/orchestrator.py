from __future__ import annotations

from langchain.agents import create_agent
from langgraph.checkpoint.memory import MemorySaver

from Orchestrator.debug import trace
from Orchestrator.middleware import ToolCallLoggingMiddleware
from Orchestrator.prompts import ORCHESTRATOR_PROMPT
from Orchestrator.registry import ToolRegistry
from Orchestrator.schemas import FinalResponse, OrchestratorState


def build_orchestrator(model: str, registry: ToolRegistry):
    trace(
        'orchestrator.build.start',
        {
            'model': model,
            'tools': [contract.name for contract in registry.list_contracts()],
        },
    )
    agent = create_agent(
        model=model,
        tools=registry.get_tools(),
        system_prompt=ORCHESTRATOR_PROMPT,
        response_format=FinalResponse,
        state_schema=OrchestratorState,
        checkpointer=MemorySaver(),
        middleware=[
            # Legacy confirmation/resume middleware is intentionally disabled.
            ToolCallLoggingMiddleware(),
        ],
    )
    trace('orchestrator.build.end', {'agent_type': type(agent).__name__})
    return agent
