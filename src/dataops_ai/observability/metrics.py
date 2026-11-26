from prometheus_client import Counter, Histogram

AGENT_REQUESTS = Counter("agent_requests_total", "Agent requests", ["outcome"])
AGENT_DURATION = Histogram("agent_request_duration_seconds", "Agent request latency")
LLM_REQUESTS = Counter("llm_requests_total", "LLM requests", ["provider", "outcome"])
LLM_DURATION = Histogram("llm_request_duration_seconds", "LLM latency", ["provider"])
TOOL_EXECUTIONS = Counter("tool_executions_total", "Tool executions", ["tool"])
TOOL_ERRORS = Counter("tool_execution_errors_total", "Tool execution errors", ["tool"])
