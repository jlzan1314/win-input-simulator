from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from win_input_sim.core.errors import SchemaValidationError
from win_input_sim.core.models import Workflow


def parse_workflow_text(text: str, *, fmt: Literal["auto", "json", "yaml"] = "auto") -> Workflow:
    """Parse JSON or YAML text into a validated Workflow."""
    raw_text = text.strip()
    if not raw_text:
        raise SchemaValidationError("Workflow input is empty.")

    data = None
    if fmt == "json" or (fmt == "auto" and raw_text.startswith("{")):
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            if fmt == "json":
                raise SchemaValidationError(
                    f"Invalid JSON at line {exc.lineno}, col {exc.colno}: {exc.msg}",
                    details={"line": exc.lineno, "col": exc.colno},
                ) from exc
    if data is None:
        try:
            data = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise SchemaValidationError(f"Invalid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise SchemaValidationError("Workflow root document must be a JSON/YAML object.")

    try:
        return Workflow.model_validate(data)
    except ValidationError as exc:
        field_errors = [
            {
                "loc": ".".join(str(p) for p in err["loc"]),
                "msg": err["msg"],
                "type": err["type"],
            }
            for err in exc.errors()
        ]
        summary = "; ".join(f"{e['loc']}: {e['msg']}" for e in field_errors[:5])
        raise SchemaValidationError(
            f"Workflow schema validation failed: {summary}",
            details={"errors": field_errors},
        ) from exc


def load_workflow(path: Path | str) -> Workflow:
    p = Path(path)
    if not p.exists():
        raise SchemaValidationError(f"Workflow file not found: {p}")
    fmt: Literal["auto", "json", "yaml"] = (
        "yaml" if p.suffix.lower() in (".yaml", ".yml") else "auto"
    )
    return parse_workflow_text(p.read_text(encoding="utf-8"), fmt=fmt)


def dump_workflow_text(workflow: Workflow, *, fmt: Literal["json", "yaml"] = "json") -> str:
    data = workflow.model_dump(mode="json", exclude_none=True)
    if fmt == "yaml":
        return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    return json.dumps(data, ensure_ascii=False, indent=2)


def save_workflow(workflow: Workflow, path: Path | str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fmt: Literal["json", "yaml"] = "yaml" if p.suffix.lower() in (".yaml", ".yml") else "json"
    p.write_text(dump_workflow_text(workflow, fmt=fmt), encoding="utf-8")
    return p
