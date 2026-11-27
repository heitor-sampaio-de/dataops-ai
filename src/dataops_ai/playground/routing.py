import re

from dataops_ai.agents.planner import ToolCall
from dataops_ai.llm.models import Message
from dataops_ai.playground.clients import DAGS, SCHEMAS

DAG = re.compile(r"\b(" + "|".join(DAGS) + r")\b")
SCHEMA = re.compile(r"\b(" + "|".join(SCHEMAS) + r")\b")
TABLE = re.compile(r"\b(" + "|".join(SCHEMAS) + r")\.([a-z_][a-z_0-9]{0,62})\b")
TASK = re.compile(r"\b(?:task|tarefa)\s+`?([a-z]+_[a-z_]+)\b")
RUN = re.compile(
    r"\b(?:run_id|run id|dag_run_id)\s*[:=]?\s*`?([a-zA-Z_0-9][a-zA-Z_0-9.+:-]{0,249})"
)
LOG = re.compile(r"\b(logs?|registros?|error|erro)\b")
TASKS = re.compile(r"\b(tasks?|tarefas?)\b")


def playground_call(question: str, history: tuple[Message, ...]) -> ToolCall | None:
    query = question.casefold()
    table = TABLE.search(query)
    schema = SCHEMA.search(query)
    if table and re.search(
        r"columns?|colunas?|describe|descri|stats|rows?|linhas|size", query
    ):
        name = (
            "postgres_table_stats"
            if re.search(r"stats|rows?|linhas|size", query)
            else "postgres_describe_table"
        )
        return ToolCall(
            name=name, arguments={"schema_name": table[1], "table": table[2]}
        )
    if schema and re.search(r"\b(tables|tabelas)\b", query):
        return ToolCall(
            name="postgres_list_tables", arguments={"schema_name": schema[1]}
        )
    if re.search(r"\b(schemas|esquemas|data zones)\b", query) and re.search(
        r"list|what|which|exist|quais|show|available", query
    ):
        return ToolCall(name="postgres_list_schemas")
    dag = DAG.search(query)
    if (
        dag is None
        and re.search(r"\b(dags|pipelines)\b", query)
        and re.search(r"available|exist|list|quais|show|what|which", query)
    ):
        return ToolCall(name="airflow_list_dags")
    if dag is None and (LOG.search(query) or TASKS.search(query)):
        for message in reversed(history):
            if message.role == "user" and (
                dag := DAG.search(message.content.casefold())
            ):
                break
    if dag is None:
        return None
    arguments: dict[str, object] = {"dag_id": dag[1]}
    run = RUN.search(question)
    if run:
        arguments["run_id"] = run[1]
    if LOG.search(query):
        task = TASK.search(query)
        if task:
            arguments["task_id"] = task[1]
        name = "airflow_get_task_logs"
    elif TASKS.search(query) or re.search(r"\b(why|por que)\b", query):
        name = "airflow_get_task_instances"
    elif re.search(r"\b(runs|execuções)\b", query) and not run:
        name = "airflow_list_dag_runs"
    elif re.search(
        r"\b(run|latest|succeed|success|sucesso|fail\w*|status|state|falh\w*|estado|execução)\b",
        query,
    ):
        name = "airflow_get_dag_run"
    elif re.search(r"\b(dag|describe|description|pipeline)\b", query):
        name = "airflow_get_dag"
    else:
        return None
    return ToolCall(name=name, arguments=arguments)
