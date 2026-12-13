#!/usr/bin/env python3
"""Discover /input materials, run the reviewed design, and write result.json."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Any

from ga_common import DesignError, read_json, selected_claim, sha256_file, utc_now, write_json

TEXT_SUFFIXES = {".txt", ".md", ".json", ".csv", ".tsv", ".xml", ".svg"}
MAX_TEXT_CHARS = 2_000_000


def inventory(input_dir: Path) -> list[dict[str, Any]]:
    records = []
    for path in sorted(input_dir.rglob("*")):
        if path.is_dir():
            continue
        relative = str(path.relative_to(input_dir))
        record: dict[str, Any] = {"path": relative, "name": path.name, "suffix": path.suffix.lower(),
                                  "is_symlink": path.is_symlink()}
        if path.is_symlink():
            record.update({"readable": False, "status": "skipped_symlink"})
        elif path.is_file():
            record.update({"bytes": path.stat().st_size, "sha256": sha256_file(path), "readable": True, "status": "discovered"})
        else:
            record.update({"readable": False, "status": "not_a_regular_file"})
        records.append(record)
    return records


def extract_materials(input_dir: Path, work: Path, records: list[dict[str, Any]]) -> dict[str, Any]:
    extracted: list[dict[str, Any]] = []
    pdftotext = shutil.which("pdftotext")
    for record in records:
        if not record.get("readable"):
            continue
        path = input_dir / record["path"]
        suffix = record["suffix"]
        if suffix in TEXT_SUFFIXES:
            try:
                text = path.read_text(encoding="utf-8-sig", errors="strict")
                truncated = len(text) > MAX_TEXT_CHARS
                extracted.append({"source_path": record["path"], "method": "utf-8 text",
                                  "text": text[:MAX_TEXT_CHARS], "truncated": truncated, "status": "extracted"})
            except (UnicodeError, OSError) as exc:
                extracted.append({"source_path": record["path"], "method": "utf-8 text", "text": "",
                                  "status": "extract_failed", "error": str(exc)})
        elif suffix == ".pdf":
            if not pdftotext:
                extracted.append({"source_path": record["path"], "method": "pdftotext", "text": "",
                                  "status": "tool_unavailable", "error": "Install Poppler pdftotext or inspect the PDF visually"})
                continue
            destination = work / "extracted" / (record["sha256"][:16] + ".txt")
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                process = subprocess.run([pdftotext, "-layout", str(path), str(destination)],
                                         capture_output=True, text=True, timeout=60, check=False)
                if process.returncode != 0:
                    raise RuntimeError(process.stderr.strip() or f"pdftotext exited {process.returncode}")
                text = destination.read_text(encoding="utf-8", errors="replace")
                extracted.append({"source_path": record["path"], "method": "pdftotext -layout",
                                  "text": text[:MAX_TEXT_CHARS], "truncated": len(text) > MAX_TEXT_CHARS,
                                  "status": "extracted", "extracted_path": str(destination)})
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                extracted.append({"source_path": record["path"], "method": "pdftotext", "text": "",
                                  "status": "extract_failed", "error": str(exc)})
        else:
            extracted.append({"source_path": record["path"], "method": "visual/structured inspection required",
                              "text": "", "status": "requires_model_inspection"})
    payload = {"generated_at": utc_now(), "materials": extracted,
               "note": "Extracted text supports locating evidence; figures and layout still require inspection of the actual materials."}
    write_json(work / "materials_text.json", payload)
    return payload


def base_result(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case.get("case_id"),
        "output_contract": case.get("output_contract"),
        "status": "in_progress",
        "artifacts": [],
        "sources": [],
        "limitations": [],
        "uncertainties": [],
        "version": {"schema_version": "1.0", "revision": 1, "updated_at": utc_now()},
        "changes": [],
        "human_confirmation": {"required": True, "items": ["claim/evidence fidelity", "target and thumbnail readability"]},
    }


def artifact_records(output: Path) -> list[dict[str, Any]]:
    records = []
    for path in sorted(output.iterdir()):
        if not path.is_file() or path.name == "result.json":
            continue
        records.append({"name": path.name, "path": str(path), "bytes": path.stat().st_size,
                        "sha256": sha256_file(path), "exists": True})
    return records


def find_design(case: dict[str, Any], work: Path, explicit: Path | None) -> Path | None:
    if explicit:
        return explicit.resolve() if explicit.is_file() else None
    default = work / "design.json"
    if default.is_file():
        return default
    for key in ("design_spec", "graphical_abstract"):
        if isinstance(case.get(key), dict):
            destination = work / f"design_from_case_{key}.json"
            write_json(destination, case[key])
            return destination
    return None


def run(input_dir: Path, work: Path, output: Path, explicit_design: Path | None) -> dict[str, Any]:
    input_dir, work, output = input_dir.resolve(), work.resolve(), output.resolve()
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    case_path = input_dir / "case.json"
    task_path = input_dir / "task.md"
    case: dict[str, Any] = read_json(case_path)
    if not isinstance(case, dict):
        raise DesignError("case.json must contain an object")
    result = base_result(case)
    write_json(output / "result.json", result)
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else ""
    records = inventory(input_dir)
    write_json(work / "case_inventory.json", {"generated_at": utc_now(), "input_dir": str(input_dir),
                                              "case_id": case.get("case_id"), "files": records})
    extracted = extract_materials(input_dir, work, records)
    checklist = {
        "case_id": case.get("case_id"), "output_contract": case.get("output_contract"),
        "task_md_present": task_path.is_file(), "task_md_sha256": sha256_file(task_path) if task_path.is_file() else None,
        "task_constraints_text": task_text,
        "target_canvas": "Read from task/output_contract; confirm before design",
        "reading_order": ["question", "methods", "primary_result", "conclusion"],
        "required_original_materials": [r["path"] for r in records],
        "edit_scope": "Must be stated in design.json for source edits",
        "forbidden_changes": "Unsourced values, causal upgrades, unapproved global redesign, dropped units/legend/scale",
        "extraction_statuses": {status: sum(1 for m in extracted["materials"] if m["status"] == status)
                                for status in sorted({m["status"] for m in extracted["materials"]})},
    }
    write_json(work / "material_checklist.json", checklist)
    result["sources"] = [{"path": r["path"], "sha256": r.get("sha256"), "status": r["status"]} for r in records]
    if not task_path.is_file():
        result["limitations"].append("task.md is missing; task constraints cannot be fully resolved")
    design_path = find_design(case, work, explicit_design)
    if design_path is None:
        result["status"] = "needs_input"
        result["limitations"].append("No reviewed design.json was supplied and no inline design_spec/graphical_abstract exists")
        result["human_confirmation"]["items"].append("Create design.json only from actual evidence, then rerun")
        result["artifacts"] = artifact_records(output)
        write_json(output / "result.json", result)
        return result

    from render_ga import run as render
    rendered = render(design_path, work, output, input_dir)
    validation = rendered["validation"]
    design = rendered["design"]
    claim = selected_claim(design)
    result["status"] = "completed" if validation["status"] == "passed" else validation["status"]
    result["sources"] = rendered["source_audit"]
    locators = []
    for candidate in design["claims"]:
        for evidence in candidate.get("evidence", []):
            locators.append({"claim_id": candidate["id"], "source_id": evidence["source_id"], "locator": evidence["locator"]})
    result["evidence_locators"] = locators
    result["limitations"] = list(dict.fromkeys((design.get("conclusion", {}).get("limitations", []) +
                                                claim.get("limitations", []) + result["limitations"])))
    result["uncertainties"] = design.get("uncertainties", [])
    result["changes"] = [{
        "type": "source_edit" if design.get("mode") == "edit_source" else "generated_from_reviewed_design",
        "design_path": str(design_path), "design_sha256": sha256_file(design_path),
        "selected_claim_id": claim["id"], "edit_count": len(design.get("source_svg", {}).get("edits", [])),
    }]
    result["validation"] = {"status": validation["status"], "errors": validation["errors"], "warnings": validation["warnings"]}
    result["version"]["design_schema_version"] = design.get("schema_version")
    result["version"]["updated_at"] = utc_now()
    result["artifacts"] = artifact_records(output)
    write_json(output / "result.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--design", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    case_id = None
    contract = None
    try:
        case_path = args.input.resolve() / "case.json"
        if case_path.is_file():
            case = read_json(case_path)
            case_id, contract = case.get("case_id"), case.get("output_contract")
        result = run(args.input, args.work, output, args.design)
    except Exception as exc:
        # A structured failure is more useful than a missing result; the full traceback stays in work.
        work = args.work.resolve()
        work.mkdir(parents=True, exist_ok=True)
        (work / "run_case_error.log").write_text(traceback.format_exc(), encoding="utf-8")
        result = base_result({"case_id": case_id, "output_contract": contract})
        result["status"] = "failed"
        result["limitations"].append(f"Execution failed: {type(exc).__name__}: {exc}")
        result["artifacts"] = artifact_records(output)
        write_json(output / "result.json", result)
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"case_id": result["case_id"], "status": result["status"],
                      "output": str(output), "limitations": result["limitations"]}, ensure_ascii=False))
    return 0 if result["status"] in {"completed", "degraded"} else 4 if result["status"] == "needs_input" else 2


if __name__ == "__main__":
    raise SystemExit(main())
