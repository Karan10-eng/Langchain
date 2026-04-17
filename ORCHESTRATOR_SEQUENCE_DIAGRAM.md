# Orchestrator Sequence Diagram

Open this file in Markdown preview to render the current Mermaid sequence diagram.

```mermaid
sequenceDiagram
    autonumber

    participant U as User
    participant API as api.py
    participant SVC as service.py
    participant MEM as MemorySaver
    participant ORCH as Top-Level Orchestrator
    participant REG as ToolRegistry
    participant MW as ToolCallLoggingMiddleware
    participant ADAPT as NormalizedToolAdapter
    participant SHARE as ShareAgentTool
    participant OA as outcome_adapters.py
    participant DISP as Internal Dispatcher Agent
    participant EMAIL as send_email
    participant ASM as ResponseAssembler

    Note over U,ASM: Example request: "Use share_agent to share message Hello team, launch is next week with abc@gmail.com."

    U->>API: POST /chat\nUserRequest(message, user_id, conversation_id)
    API->>SVC: handle(request)
    SVC->>SVC: _messages_for_request()\nmessages=[{role:'user', content: message}]
    SVC->>SVC: _config_for_request()\nconfig={configurable:{thread_id: conversation_id}}
    SVC->>MEM: get_state(config)
    MEM-->>SVC: snapshot / no pending interrupts
    SVC->>SVC: previous_execution_log_count = len(_execution_log_for_config(config))
    SVC->>ORCH: invoke(payload, config)

    Note over SVC,ORCH: payload = {messages, request_id, user_id, conversation_id, metadata}

    ORCH->>REG: get_tools()
    REG-->>ORCH: [summary_agent_adapter, share_agent_adapter]
    ORCH->>MW: wrap_tool_call(share_agent)
    MW->>ADAPT: _run(...)
    ADAPT->>SHARE: _run(share_query, message_to_share, user_id, conversation_id)
    SHARE->>SHARE: _prepare_share_request()
    SHARE-->>SHARE: recipient=abc@gmail.com\npreferred_channel=email\nprepared_message="Hello team, launch is next week"
    SHARE->>SHARE: interrupt(payload)

    Note over SHARE: interrupt payload contains:\nkind\nintent\nquestion\nrecipient\npreferred_channel\nprepared_message\nallowed_responses

    SHARE-->>ADAPT: GraphInterrupt
    ADAPT-->>MW: re-raise GraphInterrupt
    MW-->>ORCH: GraphInterrupt / __interrupt__
    ORCH-->>SVC: result with __interrupt__
    SVC->>OA: build_interrupt_outcome(interrupts)
    OA-->>SVC: ToolOutcome(kind='interrupt', intent='share_message', ...)
    SVC-->>API: UserResponse(answer=question,\nresult.kind='interrupt',\nneeds_followup=true)
    API-->>U: "Please confirm that I should share this via email..."

    Note over U,ASM: Resume request on same conversation_id

    U->>API: POST /chat\nmessage="approve"
    API->>SVC: handle(request)
    SVC->>MEM: get_state(config)
    MEM-->>SVC: pending interrupt exists
    SVC->>SVC: _resume_value_for_request()\n{'decision':'approve'}
    SVC->>ORCH: invoke(Command(resume={'decision':'approve'}), config)
    ORCH->>MW: wrap_tool_call(share_agent)
    MW->>ADAPT: _run(...)
    ADAPT->>SHARE: _run(...)
    SHARE->>SHARE: interrupt(...) returns {'decision':'approve'}
    SHARE->>SHARE: _resolve_share_approval()\nstatus=approved
    SHARE->>DISP: dispatcher.invoke({recipient,message,user_id,conversation_id})
    DISP->>EMAIL: send_email(recipient, message, runtime.state)
    EMAIL-->>DISP: ShareToolOutput(channel, recipient, prepared_message, delivery_id, status)
    DISP-->>SHARE: ShareToolOutput
    SHARE-->>ADAPT: raw ShareToolOutput
    ADAPT->>OA: normalize_tool_output(raw, intent='share_message')
    OA-->>ADAPT: ToolOutcome(kind='success', output={...})
    ADAPT-->>MW: ToolMessage(JSON ToolOutcome)
    MW->>OA: tool_message_to_outcome(tool_message)
    OA-->>MW: ToolOutcome(kind='success', ...)
    MW->>OA: build_execution_record(tool_name, tool_call_id, outcome)
    OA-->>MW: ExecutionRecord(kind='success', intent='share_message', ...)
    MW-->>ORCH: Command(update={messages:[ToolMessage], execution_log:[ExecutionRecord]})
    ORCH->>ORCH: LLM reads ToolMessage\nmay create structured_response = FinalResponse
    ORCH-->>SVC: result

    SVC->>MEM: get_state(config)
    MEM-->>SVC: state includes execution_log
    SVC->>SVC: execution_records = _execution_log_for_config(config)[previous_count:]
    SVC->>ASM: build_response(execution_records, structured_response)
    ASM->>REG: get_contract('share_agent')
    REG-->>ASM: CapabilityContract(presenter=share_presenter)
    ASM->>ASM: share_presenter(record)\nanswer = record.output
    ASM-->>SVC: UserResponse(answer=delivery payload,\nresult.tool_results=[...],\nneeds_followup=false)
    SVC-->>API: UserResponse
    API-->>U: {"channel":"email","recipient":"abc@gmail.com",...}

    Note over ADAPT,ASM: Failure path:\nexception OR ToolExecutionResult(status='failure')\n-> ToolOutcome(kind='failure')\n-> ToolMessage\n-> ExecutionRecord\n-> default_presenter(record)\n-> UserResponse

    Note over ORCH,ASM: For tool-based responses, structured_response is secondary.\nThe final API answer/result come from execution_log + ResponseAssembler.
```
