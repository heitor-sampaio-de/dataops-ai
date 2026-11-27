import json
import re

SIGNALS = {
    "SCHEMA_DRIFT": r"schema drift|unexpected column|schema mismatch",
    "UNEXPECTED_NULL": r"unexpected null|notnullviolation|required .*field is missing",
    "DUPLICATE_KEY": r"duplicate|uniqueviolation",
    "MISSING_SOURCE_DATA": r"source batch is missing|source data is missing",
    "BAD_SQL": r"undefinedcolumn|undefinedtable|syntaxerror|column .* does not exist",
    "API_FAILURE": r"http(?: error)? [45]\d\d",
    "TIMEOUT": r"timed out|timeout|querycanceled",
    "DATA_QUALITY_FAILURE": r"reconciliation failed|quality validation",
}
ERROR = re.compile("|".join(SIGNALS.values()) + r"|error|exception", re.I)
SENSITIVE = re.compile(
    r"(?i)\b\w+://[^\s\"']+|\b(?:password|token|secret|authorization|api[_-]?key)"
    r"\s*[:=]\s*[^\s,;]+|\bBearer\s+[\w.-]+"
)
SQL = re.compile(r"(?i)\b(?:SELECT|INSERT INTO|UPDATE|DELETE FROM|ALTER TABLE)\b.*")


def excerpts(log: str, limit: int) -> list[str]:
    lines: list[str] = []
    for line in log.encode()[:limit].decode(errors="ignore").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if isinstance(record, dict):
            timestamp = record.get("timestamp", "")
            event = str(record.get("event", ""))
            error = record.get("error_detail", [])
            if isinstance(error, list):
                event += " " + " ".join(
                    f"{item.get('exc_type', '')}: {item.get('exc_value', '')}"
                    for item in error
                    if isinstance(item, dict)
                )
            line = f"{timestamp} {event}".strip()
        if ERROR.search(line) and not line.lstrip().startswith(('File "', "Traceback")):
            cleaned = SQL.sub("[SQL omitted]", SENSITIVE.sub("[redacted]", line))[:700]
            if cleaned not in lines:
                lines.append(cleaned)
    return lines[-4:]


def classifications(text: str) -> list[str]:
    return [name for name, pattern in SIGNALS.items() if re.search(pattern, text, re.I)]


def schema_agrees(log: str, columns: set[str]) -> bool | None:
    match = re.search(r"observed (\[[^\]]+\])", log)
    if not match:
        return None
    names = set(re.findall(r"['\"]([a-z_][a-z0-9_]*)['\"]", match[1]))
    return names == columns if names else None
