#!/usr/bin/env python3
"""Shared, deterministic helpers for evidence-bound graphical abstracts."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
PALETTE = ["#2563EB", "#F59E0B", "#0F766E", "#DC2626", "#7C3AED", "#475569"]


class DesignError(ValueError):
    """A design cannot be rendered without inventing or losing information."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def selected_claim(design: dict[str, Any]) -> dict[str, Any]:
    selected = [c for c in design.get("claims", []) if c.get("selected") is True]
    if len(selected) != 1:
        raise DesignError(f"Expected exactly one selected claim, found {len(selected)}")
    return selected[0]


def visual_evidence(claim: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    pairs = [(e, e.get("visual")) for e in claim.get("evidence", []) if isinstance(e.get("visual"), dict)]
    if len(pairs) != 1:
        return None, None
    return pairs[0][0], pairs[0][1]


def resolve_source_path(raw: str, design_dir: Path, input_dir: Path | None = None) -> Path:
    path = Path(raw)
    candidates = [path] if path.is_absolute() else [design_dir / path]
    if input_dir is not None and not path.is_absolute():
        candidates.append(input_dir / path)
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return candidates[0].resolve()


def validate_design(design: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if design.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    mode = design.get("mode", "generate")
    if mode not in {"generate", "edit_source"}:
        errors.append("mode must be generate or edit_source")

    claims = design.get("claims")
    if not isinstance(claims, list) or not claims:
        return errors + ["claims must be a non-empty list"]
    ids = [c.get("id") for c in claims if isinstance(c, dict)]
    if len(ids) != len(claims) or any(not isinstance(i, str) or not i for i in ids):
        errors.append("every claim needs a non-empty string id")
    if len(set(ids)) != len(ids):
        errors.append("claim ids must be unique")
    selected = [c for c in claims if c.get("selected") is True]
    if len(selected) != 1:
        errors.append("exactly one claim must have selected=true")

    source_ids = set()
    sources = design.get("sources", [])
    if not isinstance(sources, list):
        errors.append("sources must be a list")
        sources = []
    for source in sources:
        sid = source.get("id") if isinstance(source, dict) else None
        if not isinstance(sid, str) or not sid:
            errors.append("every source needs a non-empty id")
        elif sid in source_ids:
            errors.append(f"duplicate source id: {sid}")
        else:
            source_ids.add(sid)
        if not isinstance(source, dict) or not source.get("path"):
            errors.append(f"source {sid or '?'} needs path")

    for claim in claims:
        cid = claim.get("id", "?")
        for field in ("text", "relation", "selection_reason"):
            if not isinstance(claim.get(field), str) or not claim.get(field).strip():
                errors.append(f"claim {cid} needs {field}")
        if claim.get("relation") not in {"causal", "associational", "descriptive"}:
            errors.append(f"claim {cid} has invalid relation")
        if not isinstance(claim.get("limitations"), list):
            errors.append(f"claim {cid} needs a limitations list (empty is allowed only if justified)")
        if claim.get("selected") is not True and not claim.get("tradeoff_reason"):
            errors.append(f"unselected claim {cid} needs tradeoff_reason")
        for evidence in claim.get("evidence", []):
            if not evidence.get("source_id") or not evidence.get("locator"):
                errors.append(f"claim {cid} evidence needs source_id and locator")
            if evidence.get("source_id") not in source_ids:
                errors.append(f"claim {cid} references unknown source {evidence.get('source_id')}")

    question = design.get("question", {})
    if question.get("source_id") and question.get("source_id") not in source_ids:
        errors.append(f"question references unknown source {question.get('source_id')}")
    for index, method in enumerate(design.get("methods", []) if isinstance(design.get("methods"), list) else []):
        if method.get("source_id") and method.get("source_id") not in source_ids:
            errors.append(f"method {index} references unknown source {method.get('source_id')}")
    conclusion = design.get("conclusion", {})
    conclusion_claims = conclusion.get("claim_ids", [])
    if conclusion_claims and selected and selected[0].get("id") not in conclusion_claims:
        errors.append("conclusion.claim_ids must include the selected claim")
    for claim_id in conclusion_claims:
        if claim_id not in ids:
            errors.append(f"conclusion references unknown claim {claim_id}")

    if selected:
        claim = selected[0]
        status = claim.get("status", "supported")
        if status not in {"supported", "limited", "missing_evidence"}:
            errors.append("selected claim status must be supported, limited, or missing_evidence")
        if status != "missing_evidence" and not claim.get("evidence"):
            errors.append("supported/limited selected claim needs evidence; use missing_evidence to degrade")
        if status == "missing_evidence":
            if any("visual" in e for e in claim.get("evidence", [])):
                errors.append("missing_evidence claim must not carry a quantitative visual")
        primary = design.get("primary_visual", {})
        if primary and primary.get("claim_id") != claim.get("id"):
            errors.append("primary_visual.claim_id must identify the selected claim")
        if mode == "generate" and status != "missing_evidence":
            kind = primary.get("kind")
            if kind not in {"bar", "qualitative"}:
                errors.append("primary_visual.kind must be bar or qualitative")
            evidence, visual = visual_evidence(claim)
            if kind == "bar":
                if evidence is None or visual is None:
                    errors.append("bar visual requires exactly one evidence item with visual data")
                else:
                    errors.extend(validate_visual(visual))
            elif kind == "qualitative" and visual is not None:
                errors.append("qualitative primary visual must not contain quantitative visual data")

    if mode == "generate":
        canvas = design.get("canvas", {})
        if not finite_number(canvas.get("width")) or not finite_number(canvas.get("height")):
            errors.append("generate mode needs numeric canvas.width and canvas.height")
        elif not (400 <= canvas["width"] <= 6000 and 250 <= canvas["height"] <= 6000):
            errors.append("canvas dimensions must be within 400..6000 px wide and 250..6000 px high")
        if not design.get("question", {}).get("text"):
            errors.append("question.text is required")
        if not isinstance(design.get("methods"), list) or not design.get("methods"):
            errors.append("at least one methods item is required")
        if not design.get("conclusion", {}).get("text"):
            errors.append("conclusion.text is required")
    else:
        source_svg = design.get("source_svg", {})
        if not source_svg.get("path"):
            errors.append("edit_source mode needs source_svg.path")
        edits = source_svg.get("edits")
        if not isinstance(edits, list) or not edits:
            errors.append("edit_source mode needs at least one edit")
        else:
            for index, edit in enumerate(edits):
                for field in ("target_id", "operation", "reason", "claim_id", "source_id"):
                    if not edit.get(field):
                        errors.append(f"edit {index} needs {field}")
                if edit.get("operation") not in {"set_text", "set_attribute", "remove"}:
                    errors.append(f"edit {index} has unsupported operation")
                if edit.get("source_id") not in source_ids:
                    errors.append(f"edit {index} references unknown source")
                if edit.get("claim_id") not in ids:
                    errors.append(f"edit {index} references unknown claim")
    return errors


def validate_visual(visual: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("unit", "direction", "data_nature"):
        if not isinstance(visual.get(field), str) or not visual.get(field).strip():
            errors.append(f"visual needs {field}")
    if visual.get("data_nature") not in {"measured", "computed", "derived", "synthetic"}:
        errors.append("visual.data_nature must be measured, computed, derived, or synthetic")
    groups = visual.get("groups", [])
    if not isinstance(groups, list) or not groups:
        errors.append("bar visual needs groups")
        return errors
    group_ids = [g.get("id") for g in groups]
    if len(set(group_ids)) != len(group_ids) or any(not g for g in group_ids):
        errors.append("visual group ids must be unique and non-empty")
    scale = visual.get("scale", {})
    lo, hi = scale.get("min"), scale.get("max")
    if not finite_number(lo) or not finite_number(hi) or lo >= hi:
        errors.append("visual scale requires finite min < max")
    ticks = scale.get("ticks")
    if not isinstance(ticks, list) or len(ticks) < 2 or len(ticks) > 8 or any(not finite_number(t) for t in ticks):
        errors.append("visual scale needs 2..8 finite ticks")
    elif finite_number(lo) and finite_number(hi) and (min(ticks) < lo or max(ticks) > hi):
        errors.append("visual ticks must lie within scale")
    values = []
    for group in groups:
        gid = group.get("id", "?")
        if not group.get("label"):
            errors.append(f"group {gid} needs label")
        if not finite_number(group.get("value")):
            errors.append(f"group {gid} needs finite value")
        else:
            values.append(group["value"])
            if finite_number(lo) and finite_number(hi) and not lo <= group["value"] <= hi:
                errors.append(f"group {gid} value lies outside scale; update scale explicitly")
    if values and finite_number(lo) and finite_number(hi):
        if min(values) >= 0 and lo != 0:
            errors.append("non-negative bar values require a zero baseline (scale.min=0)")
        if max(values) <= 0 and hi != 0:
            errors.append("non-positive bar values require a zero baseline (scale.max=0)")
    return errors


def require_valid_design(design: dict[str, Any]) -> None:
    errors = validate_design(design)
    if errors:
        raise DesignError("\n".join(errors))


def build_source_audit(design: dict[str, Any], design_dir: Path, input_dir: Path | None = None) -> list[dict[str, Any]]:
    audit = []
    for source in design.get("sources", []):
        path = resolve_source_path(source["path"], design_dir, input_dir)
        item = {
            "source_id": source["id"],
            "declared_path": source["path"],
            "resolved_path": str(path),
            "exists": path.is_file(),
            "sha256": sha256_file(path) if path.is_file() else None,
            "media_type": source.get("media_type"),
            "note": source.get("note"),
        }
        audit.append(item)
    return audit
