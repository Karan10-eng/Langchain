# Orchestrator Architecture Diagram

Open this file in Markdown preview to see the current Mermaid flowchart.

```mermaid
flowchart TD

    subgraph STARTUP["Startup / Wiring"]
        A1["main.py<br/>bootstrap app"]
        A2["dependencies.get_model()<br/>SUMMARY_SHARE_POC_MODEL -> APP_MODEL -> gpt-5.4-mini"]
        A3["dependencies.build_registry(model)"]
        A4["ToolRegistry<br/>register_tool(summary_agent)<br/>register_tool(share_agent)"]
        A5["registry.get_tools()<br/>returns NormalizedToolAdapter-wrapped tools"]
        A6["build_orchestrator()<br/>create_agent(...)"]
        A7["Top-level agent config<br/>response_format=FinalResponse<br/>state_schema=OrchestratorState<br/>checkpointer=MemorySaver()<br/>middleware=ToolCallLoggingMiddleware()"]
        A8["OrchestrationService"]
        A9["api.build_router(service)<br/>GET /health<br/>POST /chat"]

        A1 --> A2 --> A3 --> A4 --> A5 --> A6 --> A7 --> A8 --> A9
    end

    subgraph REQUEST["Request Lifecycle"]
        B1["POST /chat"]
        B2["api.chat(request)"]
        B3["service.handle_async(...)"]
        B4["_messages_for_request()<br/>latest user message only"]
        B5["_config_for_request()<br/>conversation_id -> thread_id"]
        B6["_pending_interrupts()<br/>resume existing thread when needed"]
        B7["reset_execution_log()"]
        B8["compiled agent.ainvoke(payload or Command(resume), config)"]

        B1 --> B2 --> B3 --> B4 --> B5 --> B6 --> B7 --> B8
    end

    subgraph RUNTIME["Top-Level Agent Runtime"]
        C1["LLM reads messages + prompt + tool schemas"]
        C2["LLM calls summary_agent and/or share_agent"]
        C3["ToolCallLoggingMiddleware<br/>logs before/start/end/after"]
        C1 --> C2 --> C3
    end

    subgraph SUMMARY["summary_agent"]
        D1["SummaryAgentTool._run/_arun"]
        D2["_clean_summary_source(...)"]
        D3["build_summary_payload(...)"]
        D4["SummaryToolOutput<br/>deterministic extractive summary"]

        D1 --> D2 --> D3 --> D4
    end

    subgraph SHARE["share_agent"]
        E1["ShareAgentTool._prepare_dispatch(...)"]
        E2["_extract_recipient(...)"]
        E3["_extract_share_message(...)"]
        E4["interrupt(...)<br/>confirm / cancel / edit"]
        E5["ChannelDispatchInput<br/>recipient + message"]
        E6["internal dispatcher agent<br/>create_agent(...)"]
        E7["ToolCallLimitMiddleware(run_limit=1)"]
        E8["send_email(...)"]
        E9["send_slack(...)"]
        E10["ShareToolOutput<br/>channel, recipient, prepared_message, delivery_id, status='sent'"]

        E1 --> E2
        E1 --> E3
        E2 --> E4
        E3 --> E4
        E4 --> E5 --> E6 --> E7
        E7 --> E8 --> E10
        E7 --> E9 --> E10
    end

    subgraph NORMALIZATION["Normalization + Recording"]
        F1["raw tool output"]
        F2["normalize_tool_output(...)"]
        F3["ToolOutcome"]
        F4["ToolMessage"]
        F5["build_execution_record(...)"]
        F6["_EXECUTION_LOG<br/>module-level request-scoped collector"]

        F1 --> F2 --> F3 --> F4 --> F5 --> F6
    end

    subgraph RESPONSE["Response Assembly"]
        G1["service.consume_execution_log()"]
        G2["interrupt-aware response builder"]
        G3["ResponseAssembler.build_response(...)"]
        G4["default_presenter(record)"]
        G5["UserResponse<br/>answer<br/>result.tool_results<br/>optional result.final"]

        G1 --> G2 --> G3 --> G4 --> G5
    end

    subgraph CAVEATS["Current Caveats"]
        H1["summary_agent output is deterministic and simple"]
        H2["share delivery is mock only"]
        H3["execution log is in-memory only"]
    end

    A9 --> B1
    B8 --> C1
    C3 --> D1
    D4 --> F1
    C3 --> E1
    E10 --> F1
    F6 --> G1
    H1 -. affects .-> D4
    H2 -. affects .-> E10
    H3 -. affects .-> F6
```
