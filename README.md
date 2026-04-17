# Orchestrator

`Orchestrator` is a small FastAPI + LangChain + LangGraph demo that shows a complete orchestration loop:

- a top-level agent created with `create_agent(...)`
- two top-level tools: `summary_agent` and `share_agent`
- normalized tool results through `NormalizedToolAdapter`
- request-scoped execution traces collected by middleware
- API responses assembled from tool execution records

## Current Behavior

The current runtime is intentionally simple:

1. `summary_agent` accepts `content_to_summarize` and returns a `SummaryToolOutput`.
2. `share_agent` accepts `share_query` plus optional `message_to_share`.
3. `share_agent` pauses with a LangGraph interrupt before delivery so the user can confirm, cancel, or edit the message.
4. After approval, `share_agent` dispatches through an internal agent that can call exactly one of:
   - `send_email`
   - `send_slack`
5. `OrchestrationService` resumes the same `conversation_id` thread when the next user turn answers that confirmation.
6. Middleware captures normalized tool outputs into an in-memory execution log.
7. `ResponseAssembler` turns those records into the final API response.

## Important Caveats

- `summary_agent` currently returns a simple deterministic extractive summary, not a model-generated abstractive summary.
- `send_email` and `send_slack` are mock delivery tools. They return a fake `delivery_id` and `status='sent'`.
- LangGraph `MemorySaver()` is used for thread state and pending interrupts, but execution records are still collected in a simple module-level list during each request.

## Project Layout

- [main.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/main.py:1): bootstrap FastAPI app, model, registry, and orchestrator
- [dependencies.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/dependencies.py:1): model resolution and tool registration
- [orchestrator.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/orchestrator.py:1): top-level LangChain agent wiring
- [middleware.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/middleware.py:1): tool-call trace logging and execution record capture
- [service.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/service.py:1): request payload creation and response assembly
- [response_assembler.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/response_assembler.py:1): builds `UserResponse` from `ExecutionRecord` items
- [summary_tool.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/tools/summary_tool.py:1): deterministic summary tool
- [share_tool.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/tools/share_tool.py:1): share confirmation interrupt plus internal delivery agent
- [outcome_adapters.py](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator/src/Orchestrator/tools/outcome_adapters.py:1): tool normalization helpers

## Request Flow

```text
POST /chat
  -> api.chat
  -> OrchestrationService.handle_async(...)
  -> reset_execution_log()
  -> compiled top-level agent .ainvoke(...)
  -> ToolCallLoggingMiddleware
  -> summary_agent / share_agent
  -> consume_execution_log()
  -> ResponseAssembler.build_response(...)
  -> UserResponse
```

For a chained request like:

```text
Summarize quantum computing and share the summary with abc@gmail.com.
```

the normal flow is:

```text
top-level LLM
  -> summary_agent(content_to_summarize=...)
  -> normalized success ToolMessage
  -> top-level LLM reads summary output
  -> share_agent(share_query=..., message_to_share=<summary>)
  -> interrupt(payload asking for confirmation)
  -> next user turn resumes with approve / cancel / edit
  -> internal dispatcher agent
  -> send_email(...)
  -> normalized success ToolMessage
  -> ResponseAssembler returns both tool results
```

## Running The Project

```bash
cd /Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator
source venv/bin/activate
set -a
source ../.env
set +a
PYTHONPATH=src python -m uvicorn Orchestrator.main:app --reload --host 127.0.0.1 --port 8010
```

Open:

- `http://127.0.0.1:8010/docs`

## Example Request

```json
{
  "message": "Summarize quantum computing and share the summary with abc@gmail.com.",
  "user_id": "user-1",
  "conversation_id": "conv-demo-1"
}
```

## Running Tests

```bash
cd /Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator
source venv/bin/activate
PYTHONPATH=src python -m pytest -q
```

## Trace Labels

The most useful trace labels in the current flow are:

- `main.bootstrap.*`
- `dependencies.*`
- `registry.*`
- `service.*`
- `middleware.tool_call.*`
- `orchestrator.tool_call.*`
- `summary_agent.*`
- `share_agent.*`
- `share_tool.build_dispatcher_agent.*`
- `response_assembler.*`

## Related Docs

- [Orchestrator_ARCHITECTURE.md](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/Orchestrator_ARCHITECTURE.md:1)
- [ORCHESTRATOR_ARCHITECTURE_ASCII.txt](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/ORCHESTRATOR_ARCHITECTURE_ASCII.txt:1)
- [ORCHESTRATOR_ARCHITECTURE_DIAGRAM.md](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/ORCHESTRATOR_ARCHITECTURE_DIAGRAM.md:1)
- [ORCHESTRATOR_SEQUENCE_DIAGRAM.md](/Users/karan/Desktop/Cognos_multi_agent/multi_agent_orchestrator/Langchain/ORCHESTRATOR_SEQUENCE_DIAGRAM.md:1)
