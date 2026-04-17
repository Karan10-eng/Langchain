from __future__ import annotations

from typing import Any, Type
from pydantic import BaseModel

from Orchestrator.contracts import CapabilityContract
from Orchestrator.debug import trace
from Orchestrator.tools.outcome_adapters import NormalizedToolAdapter


class ToolRegistry:
    def __init__(self) -> None:
        self._contracts: dict[str, CapabilityContract] = {}

    def register(self, contract: CapabilityContract) -> None:
        trace('registry.register', {'tool_name': contract.name, 'tags': contract.tags})
        if contract.name in self._contracts:
            raise ValueError(f"Capability '{contract.name}' is already registered")
        self._contracts[contract.name] = contract

    def list_contracts(self) -> list[CapabilityContract]:
        return list(self._contracts.values())

    def get_tools(self) -> list[Any]:
        tools = [contract.tool for contract in self._contracts.values() if contract.tool is not None]
        trace(
            'registry.get_tools',
            {
                'tool_names': [getattr(tool, 'name', type(tool).__name__) for tool in tools],
            },
        )
        return tools

    def register_tool(
        self,
        tool: Any,
        *,
        name: str | None = None,
        description: str | None = None,
        input_schema: Type[BaseModel] | None = None,
        intent: str | None = None,
        success_message: str | None = None,
        failure_message: str | None = None,
        tags: list[str] | None = None,
    ) -> CapabilityContract:
        trace(
            'registry.register_tool.start',
            {
                'tool': getattr(tool, 'name', getattr(tool, '__name__', type(tool).__name__)),
                'intent': intent,
            },
        )
        raw_tool = tool
        if not hasattr(raw_tool, 'invoke') or not hasattr(raw_tool, 'args_schema'):
            raise ValueError(
                'Tool registration requires a LangChain-compatible tool with invoke and args_schema'
            )
        resolved_name = name or getattr(raw_tool, 'name', None) or getattr(raw_tool, '__name__', None)
        resolved_description = (
            description or getattr(raw_tool, 'description', None) or getattr(raw_tool, '__doc__', None)
        )
        resolved_input_schema = input_schema or getattr(raw_tool, 'args_schema', None)

        if not resolved_name:
            raise ValueError('Tool registration requires a name or a tool with a name attribute')
        if not resolved_description:
            raise ValueError(
                f"Tool '{resolved_name}' registration requires a description or a tool with a description"
            )
        if (
            resolved_input_schema is None
            or not isinstance(resolved_input_schema, type)
            or not issubclass(resolved_input_schema, BaseModel)
        ):
            raise ValueError(f"Tool '{resolved_name}' registration requires a Pydantic input schema")

        resolved_intent = intent or resolved_name
        resolved_success_message = success_message or f'{resolved_name} completed successfully'
        resolved_failure_message = failure_message or f'{resolved_name} failed during execution'
        resolved_tool = NormalizedToolAdapter(
            name=resolved_name,
            description=resolved_description,
            args_schema=resolved_input_schema,
            wrapped_tool=raw_tool,
            intent=resolved_intent,
            success_message=resolved_success_message,
            failure_message=resolved_failure_message,
        )

        contract = CapabilityContract(
            name=resolved_name,
            description=resolved_description,
            input_schema=resolved_input_schema,
            tags=tags or [],
            tool=resolved_tool,
        )
        self.register(contract)
        trace(
            'registry.register_tool.end',
            {
                'resolved_name': resolved_name,
                'intent': resolved_intent,
                'tool_type': type(resolved_tool).__name__,
            },
        )
        return contract
