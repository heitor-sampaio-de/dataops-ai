import json
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from dataops_ai.investigations.models import Confidence, InvestigationResult, Status

Language = Literal["pt", "en"]
PORTUGUESE = re.compile(
    r"\b(por que|por quê|caiu|quebrou|aconteceu|execução|última|qual|mostra|"
    r"evidências|recomenda|falhou|investigue|investigação)\b",
    re.I,
)
CAUSES = {
    "SCHEMA_DRIFT": ("incompatibilidade de esquema", "schema drift"),
    "UNEXPECTED_NULL": ("valor nulo inesperado", "unexpected null"),
    "DUPLICATE_KEY": ("chave duplicada", "duplicate key"),
    "MISSING_SOURCE_DATA": ("dados de origem ausentes", "missing source data"),
    "BAD_SQL": ("erro na consulta da tarefa", "task query error"),
    "API_FAILURE": ("falha na API de origem", "source API failure"),
    "TIMEOUT": ("limite de tempo excedido", "timeout"),
    "DATA_QUALITY_FAILURE": ("falha na validação dos dados", "data validation failure"),
}
CONFIDENCE = {
    "HIGH": ("Alta", "High"),
    "MEDIUM": ("Média", "Medium"),
    "LOW": ("Baixa", "Low"),
}


class InvestigationPresentation(BaseModel):
    type: Literal["investigation"] = "investigation"
    language: Language = "en"
    investigation_id: UUID
    status: Status
    summary: str
    failed_tasks: list[str]
    root_cause: str | None
    evidence_summary: list[str]
    confidence: Confidence
    recommendation: str
    limitations: list[str]
    historical_matches: int = 0
    answer: str


def present(
    report: InvestigationResult, question: str = ""
) -> InvestigationPresentation:
    pt = bool(PORTUGUESE.search(question))

    def tr(portuguese: str, english: str) -> str:
        return portuguese if pt else english

    facts: list[str] = []
    run_state = report.run_state
    retries: int | None = None
    columns: set[str] = set()
    added: list[str] = []
    logs = ""
    for item in report.evidence:
        if item.tool == "airflow_get_task_logs":
            logs += "\n" + item.summary
            continue
        if item.reliability != "DIRECT":
            continue
        try:
            value = json.loads(item.summary)
        except ValueError:
            continue
        if item.tool in {"airflow_get_dag_run", "airflow_list_dag_runs"}:
            run_state = run_state or value.get("state")
        if item.tool == "airflow_get_task_instances" and isinstance(
            value.get("try_number"), int
        ):
            retries = max(0, value["try_number"] - 1)
        if item.tool == "postgres_describe_table":
            columns.update(row["column"] for row in value if "column" in row)
    task_names = ", ".join(report.failed_tasks)
    target = report.dag_id
    cause = report.root_cause
    signal = cause or (
        report.hypotheses[0].classification if len(report.hypotheses) == 1 else None
    )
    title = (
        tr(
            f"A execução de {target} falhou na tarefa {task_names}.",
            f"The {target} run failed at {task_names}.",
        )
        if task_names
        else tr(f"A execução de {target} falhou.", f"The {target} run failed.")
    )
    recommendation = tr(
        "Revise as evidências antes de decidir se deve reprocessar a execução.",
        "Review the evidence before deciding whether to reprocess the run.",
    )
    if run_state == "success":
        title = tr(
            f"A execução de {target} terminou com sucesso.",
            f"The selected {target} run succeeded.",
        )
        recommendation = tr(
            "Posso investigar uma execução anterior com falha.",
            "I can investigate an earlier failed run.",
        )
    elif run_state and run_state != "failed":
        title = tr(
            f"O Airflow registrou o estado {run_state} para {target}.",
            f"Airflow reports {target} as {run_state}.",
        )
    elif not run_state:
        unavailable = any(
            s.outcome == "UNAVAILABLE" and s.tool.startswith("airflow")
            for s in report.steps
        )
        title = (
            tr(
                "Não consegui concluir a investigação. A consulta ao Airflow falhou.",
                "I couldn't complete the investigation. The Airflow lookup failed.",
            )
            if unavailable
            else tr(
                "Não consegui confirmar uma execução para investigar.",
                "I couldn't verify a run to investigate.",
            )
        )

    if signal == "SCHEMA_DRIFT":
        facts.append(
            tr(
                "O log registrou uma incompatibilidade de esquema.",
                "The task log reported a schema mismatch.",
            )
        )
        match = re.search(r"expected (\[[^\]]+\]), observed (\[[^\]]+\])", logs)
        if match:

            def names(text: str) -> set[str]:
                return set(re.findall(r"['\"]([a-z_][a-z0-9_]*)['\"]", text))

            added = sorted(names(match[2]) - names(match[1]))
            if added:
                listed = ", ".join(added)
                facts.append(
                    tr(
                        f"Colunas fora do contrato esperado no log: {listed}.",
                        f"Columns outside the contract in the log: {listed}.",
                    )
                )
                if set(added) <= columns:
                    relation = next(
                        e.entity
                        for e in report.evidence
                        if e.tool == "postgres_describe_table"
                        and e.reliability == "DIRECT"
                    )
                    facts.append(
                        tr(
                            f"O PostgreSQL confirmou {listed} em {relation}.",
                            f"PostgreSQL confirmed {listed} in {relation}.",
                        )
                    )
        recommendation = tr(
            "Revise o contrato de esquema antes de autorizar o reprocessamento.",
            "Review the schema contract before approving reprocessing.",
        )
    elif signal == "UNEXPECTED_NULL":
        field = re.search(r"required field ([a-z_][a-z0-9_]*)\b", logs, re.I)
        facts.append(
            tr(
                f"O log registrou um valor nulo no campo obrigatório {field[1]}.",
                f"The log recorded a null value in required field {field[1]}.",
            )
            if field
            else tr(
                "A validação registrou um valor nulo inesperado.",
                "Validation reported an unexpected null.",
            )
        )
    elif signal == "API_FAILURE":
        code = re.search(r"HTTP(?: Error)? ([45]\d\d)\b", logs, re.I)
        if code:
            facts.append(
                tr(
                    f"O log registrou HTTP {code[1]} na API de origem.",
                    f"The task log recorded HTTP {code[1]} from the source API.",
                )
            )
        if retries is not None:
            facts.append(
                tr(
                    f"Tentativas adicionais registradas: {retries}.",
                    f"Recorded retries: {retries}.",
                )
            )
    elif signal in CAUSES and logs:
        portuguese, english = CAUSES[signal]
        facts.append(
            tr(f"O log registrou {portuguese}.", f"The task log reported {english}.")
        )

    limitations: list[str] = []
    if report.status == "PARTIAL":
        unavailable_tools = {s.tool for s in report.steps if s.outcome == "UNAVAILABLE"}
        if any(tool.startswith("postgres_") for tool in unavailable_tools):
            limitations.append(
                tr(
                    "Não consegui consultar os metadados atuais do PostgreSQL.",
                    "I couldn't retrieve current PostgreSQL metadata.",
                )
            )
        if any(tool.startswith("airflow_") for tool in unavailable_tools):
            limitations.append(
                tr(
                    "Algumas evidências do Airflow ficaram indisponíveis.",
                    "Some Airflow evidence was unavailable.",
                )
            )
        if any("differs from the logged schema" in item for item in report.limitations):
            limitations.append(
                tr(
                    "O esquema atual difere do registrado no log.",
                    "The current schema differs from the schema in the log.",
                )
            )
        if not limitations:
            limitations.append(
                tr(
                    "Faltam evidências para fechar a investigação.",
                    "The investigation is missing evidence.",
                )
            )
    parts = [title]
    if cause in CAUSES:
        portuguese, english = CAUSES[cause]
        parts.append(tr(f"Causa provável: {portuguese}.", f"Likely cause: {english}."))
    elif run_state == "failed":
        parts.append(
            tr("A causa ainda não foi confirmada.", "The cause remains unconfirmed.")
        )
    if facts:
        parts.append(
            tr("Evidências", "Evidence") + "\n" + "\n".join(f"• {s}" for s in facts)
        )
    if report.historical_incidents:
        related = len(report.historical_incidents)
        parts.append(
            tr(
                f"Histórico: {related} incidente(s) relacionado(s).",
                f"History: {related} related incident(s). See the historical details.",
            )
        )
        if cause and any(
            entry.confirmed_cause and entry.confirmed_cause != cause
            for entry in report.historical_incidents
        ):
            parts.append(
                tr(
                    "A causa confirmada no histórico difere da conclusão atual.",
                    "A confirmed historical cause differs from the current conclusion.",
                )
            )
    parts.extend(limitations)
    if run_state == "failed":
        labels = CONFIDENCE[report.confidence]
        parts.append(tr(f"Confiança: {labels[0]}.", f"Confidence: {labels[1]}."))
    if run_state:
        parts.append(
            tr("Próxima ação recomendada", "Recommended next action")
            + "\n"
            + recommendation
        )

    answer = "\n\n".join(parts)
    if re.search(r"which task|qual (?:task|tarefa)", question, re.I):
        answer = title
    elif re.search(
        r"what evidence|show.*evidence|(?:mostr\w*|quais) as? evidências",
        question,
        re.I,
    ):
        answer = "\n".join(facts) or tr(
            "Veja os detalhes da investigação.", "See the investigation details."
        )
    elif re.search(
        r"qual (?:era a |foi a )?coluna|which column|what changed|o que mudou",
        question,
        re.I,
    ):
        answer = (
            tr(
                f"O log aponta {', '.join(added)}.",
                f"The log identifies {', '.join(added)}.",
            )
            if added
            else tr(
                "As evidências não identificam uma coluna alterada.",
                "The evidence doesn't identify a changed column.",
            )
        )
    elif re.search(r"what should|o que devo|recomenda", question, re.I):
        answer = recommendation
    return InvestigationPresentation(
        investigation_id=report.investigation_id,
        language="pt" if pt else "en",
        status=report.status,
        summary=title,
        failed_tasks=report.failed_tasks,
        root_cause=cause,
        evidence_summary=facts,
        confidence=report.confidence,
        recommendation=recommendation,
        limitations=limitations,
        historical_matches=len(report.historical_incidents),
        answer=answer,
    )
