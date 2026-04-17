# Orchestrator Architecture

This document describes the current architecture of `Orchestrator` as it exists in the repo today.

## Core Runtime

The current app is built around four layers:

1. FastAPI request handling
2. A top-level LangChain orchestrator agent
3. Wrapped tools with normalized outputs
4. Response assembly from execution records

The main entry point is [main.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/main.py:1).

Startup sequence:

1. `get_model()` resolves `SUMMARY_SHARE_POC_MODEL`, then `APP_MODEL`, then falls back to `openai:gpt-5.4-mini`.
2. `build_registry()` registers `summary_agent` and `share_agent`.
3. `build_orchestrator()` creates the compiled top-level agent.
4. `OrchestrationService` wraps that compiled agent.
5. FastAPI exposes `/health` and `/chat`.

## Top-Level Agent

The orchestrator is defined in [orchestrator.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/orchestrator.py:1).

It uses:

- `create_agent(...)`
- `tools=registry.get_tools()`
- `system_prompt=ORCHESTRATOR_PROMPT`
- `response_format=FinalResponse`
- `state_schema=OrchestratorState`
- `checkpointer=MemorySaver()`
- `middleware=[ToolCallLoggingMiddleware()]`

`MemorySaver()` keeps LangGraph thread state keyed by `conversation_id` through the service’s `thread_id` config.

## Registry

The registry lives in [registry.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/registry.py:1).

Its job is to:

- validate LangChain-compatible tools
- infer name, description, and `args_schema`
- wrap each tool in `NormalizedToolAdapter`
- store lightweight `CapabilityContract` metadata

The current `CapabilityContract` in [contracts.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/contracts.py:1) contains:

- `name`
- `description`
- `input_schema`
- `tags`
- `tool`

The registry no longer stores presenters. Presentation now happens centrally in `ResponseAssembler.default_presenter(...)`.

## Tool Normalization

Normalization happens in [outcome_adapters.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/tools/outcome_adapters.py:1).

`NormalizedToolAdapter`:

- invokes the wrapped tool via `invoke` / `ainvoke`
- catches `ToolFailure` and normal exceptions
- normalizes results into `ToolOutcome`
- returns the normalized payload as a tool-facing dict

The orchestrator-facing shape is `ToolOutcome`:

- `kind`
- `intent`
- `message`
- `output`
- `questions`
- `details`
- `error`

`ExecutionRecord` is derived from that normalized outcome and is what the UI-facing response builder consumes.

## Summary Tool

`summary_agent` lives in [summary_tool.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/tools/summary_tool.py:1).

Current behavior:

1. accepts `content_to_summarize`
2. reads `user_id` and `conversation_id` via injected state
3. cleans the source text
4. returns `SummaryToolOutput`
5. raises `ToolFailure` only for the explicit test marker path

Important current caveat:

- the summary payload is deterministic and extractive, not a model-generated abstractive summary

So the orchestration flow is valid, but the current content quality is intentionally not production-ready.

## Share Tool

`share_agent` lives in [share_tool.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/tools/share_tool.py:1).

Current top-level behavior:

1. parse recipient from `share_query`
2. choose `email` or `slack`
3. derive `prepared_message` from `message_to_share` or the raw share request
4. interrupt before delivery and surface a confirmation payload
5. resume on the next user turn with `approve`, `cancel`, or `edit`
6. dispatch through an internal agent only after approval

### Internal Dispatcher

The share tool creates a second agent with:

- `tools=[send_email, send_slack]`
- `response_format=ShareToolOutput`
- `state_schema=ShareDispatchState`
- `ToolCallLimitMiddleware(run_limit=1, exit_behavior='end')`

The dispatcher chooses exactly one delivery tool.

The delivery tools are mock implementations:

- `send_email(...)`
- `send_slack(...)`

They return `ShareToolOutput` with:

- `channel`
- `recipient`
- `prepared_message`
- `delivery_id`
- `status='sent'`

## Middleware and Execution Records

Middleware is implemented in [middleware.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/middleware.py:1).

`ToolCallLoggingMiddleware`:

- logs before and after each tool call
- logs orchestrator tool-call start/end previews
- parses returned `ToolMessage` content back into `ToolOutcome`
- builds `ExecutionRecord` objects

Execution records are collected in the module-level `_EXECUTION_LOG` list:

- `reset_execution_log()` clears it before each request
- middleware appends records during tool execution
- `consume_execution_log()` returns and clears it after the invoke completes

So execution records are currently request-scoped middleware state, not a field persisted in LangGraph state.

## Service Layer

The service layer lives in [service.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/service.py:1).

It does the following:

1. converts `UserRequest` into the orchestrator payload
2. sends only the latest user message for the current turn
3. maps `conversation_id` to LangGraph `thread_id`
4. checks for pending interrupts in LangGraph state
5. resumes the graph with `Command(resume=...)` when the current turn is answering a confirmation
6. calls `ainvoke(...)` when available
7. consumes execution records after the run
8. builds either an interrupt response or the final `UserResponse`

Response precedence is currently:

1. execution records
2. structured response
3. final assistant message

If the orchestrator returns `__interrupt__`, the service builds a follow-up response from the interrupt payload and any partial tool results collected before the pause.

## Response Assembly

`ResponseAssembler` lives in [response_assembler.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/response_assembler.py:1).

It uses a default presenter:

- success -> `record.output`
- failure -> `record.error` or `record.message`
- interrupt -> first question or fallback text

Final `UserResponse` shape:

- `answer`
- `result.tool_results`
- optional `result.final` from `structured_response.result`
- `needs_followup`
- `followup_questions`

When multiple tools run in one turn, `answer` becomes an array of `tool_name` / `answer` pairs.

## Example Current Flow

For:

```text
Summarize quantum computing and share the summary with abc@gmail.com.
```

the runtime normally looks like:

```text
POST /chat
  -> service.handle_async(...)
  -> reset_execution_log()
  -> top-level agent .ainvoke(...)
  -> summary_agent
  -> middleware captures summary ExecutionRecord
  -> top-level agent reads summary output
  -> share_agent(message_to_share=<summary>)
  -> interrupt(payload asking for confirmation)
  -> first response returns summary result + follow-up question
  -> next user turn resumes same thread with Command(resume=...)
  -> internal dispatcher
  -> send_email(...)
  -> middleware captures share ExecutionRecord
  -> consume_execution_log()
  -> ResponseAssembler.build_response(...)
  -> UserResponse
```

## Known Gaps

- `summary_agent` output is deterministic and simple
- delivery is mock only
- execution records are in-process only
- `MemorySaver()` is not durable storage
