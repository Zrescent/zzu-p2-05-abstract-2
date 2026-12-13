#!/usr/bin/env python3
"""Reopen and validate final graphical-abstract artifacts."""
from __future__ import annotations

import argparse
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from ga_common import PALETTE, read_json, selected_claim, utc_now, visual_evidence, write_json


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def luminance(hex_color: str) -> float | None:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return None
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_on_white(hex_color: str) -> float | None:
    lum = luminance(hex_color)
    return None if lum is None else 1.05 / (lum + 0.05)


def overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
    x = max(0.0, min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]))
    y = max(0.0, min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"]))
    return x * y


def check_outputs(design_path: Path, output: Path) -> dict[str, Any]:
    design = read_json(design_path)
    manifest_path = output / "render_manifest.json"
    manifest = read_json(manifest_path)
    claim = selected_claim(design)
    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}

    svg_path = output / "graphical_abstract.svg"
    root = None
    ids: dict[str, ET.Element] = {}
    if not svg_path.is_file():
        errors.append("graphical_abstract.svg is missing")
    else:
        try:
            root = ET.parse(svg_path).getroot()
            all_ids = [n.attrib["id"] for n in root.iter() if n.attrib.get("id")]
            duplicates = sorted({i for i in all_ids if all_ids.count(i) > 1})
            if duplicates:
                errors.append("Duplicate SVG ids: " + ", ".join(duplicates))
            ids = {n.attrib["id"]: n for n in root.iter() if n.attrib.get("id")}
            checks["svg_unique_ids"] = not duplicates
            checks["svg_element_count"] = sum(1 for _ in root.iter())
            checks["svg_text_count"] = sum(1 for n in root.iter() if local(n.tag) == "text")
            if design.get("mode", "generate") == "generate":
                required_layers = {"layer-background", "layer-structure", "layer-methods", "layer-evidence",
                                   "layer-conclusion", "layer-annotations"}
                missing_layers = sorted(required_layers - set(ids))
                if missing_layers:
                    errors.append("Missing SVG layers: " + ", ".join(missing_layers))
                if any(local(n.tag) == "image" for n in root.iter()):
                    errors.append("Generated SVG must not contain a flattened raster image")
                if checks["svg_text_count"] < 5:
                    errors.append("Generated SVG does not retain enough editable text")
            for node in root.iter():
                if local(node.tag) == "script":
                    errors.append("SVG contains script")
        except ET.ParseError as exc:
            errors.append(f"SVG cannot be parsed: {exc}")
    checks["svg_reopened"] = root is not None
    design_text = json.dumps(design, ensure_ascii=False)
    cjk_present = any("\u3400" <= char <= "\u9fff" for char in design_text)
    if cjk_present and manifest.get("font_family") in {"Arial", "DejaVu Sans"}:
        errors.append(f"CJK text is present but no CJK-capable font was detected (selected {manifest.get('font_family')})")
    checks["font_family"] = manifest.get("font_family")

    canvas = manifest.get("canvas", {})
    boxes = manifest.get("text_boxes", [])
    for box in boxes:
        if box["x"] < -1 or box["y"] < -1 or box["x"] + box["width"] > canvas.get("width", 0) + 1 or box["y"] + box["height"] > canvas.get("height", 0) + 1:
            errors.append(f"Text box clipped by canvas: {box['id']}")
        if box["font_size"] < 8:
            warnings.append(f"Text smaller than 8 px at target size: {box['id']}")
    collisions = []
    for i, first in enumerate(boxes):
        for second in boxes[i + 1:]:
            area = overlap(first, second)
            if area > 4 and area > 0.12 * min(first["width"] * first["height"], second["width"] * second["height"]):
                collisions.append([first["id"], second["id"]])
    if collisions:
        errors.append("Text bounding boxes overlap: " + json.dumps(collisions, ensure_ascii=False))
    checks["text_overlap_pairs"] = collisions
    checks["text_boxes_checked"] = len(boxes)

    if root is not None and design.get("mode", "generate") == "generate":
        if claim.get("status") == "missing_evidence":
            numeric_nodes = [n for n in root.iter() if n.attrib.get("data-value") is not None]
            if numeric_nodes or any(key.startswith("bar-") for key in ids):
                errors.append("Missing-evidence output contains quantitative bars")
            if "missing-evidence-message" not in ids:
                errors.append("Missing-evidence output lacks an explicit degradation message")
            checks["degraded_without_invented_values"] = not numeric_nodes
        else:
            evidence, visual = visual_evidence(claim)
            if visual is not None and evidence is not None:
                for index, group in enumerate(visual["groups"]):
                    gid = group["id"]
                    # Resolve by data-group-id so non-ASCII ids remain stable.
                    matches = [n for n in root.iter() if n.attrib.get("data-group-id") == gid and local(n.tag) == "rect"]
                    if len(matches) != 1:
                        errors.append(f"Expected one data bar for group {gid}, found {len(matches)}")
                        continue
                    bar = matches[0]
                    if not math.isclose(float(bar.attrib["data-value"]), float(group["value"]), rel_tol=0, abs_tol=1e-9):
                        errors.append(f"Bar value differs from evidence for group {gid}")
                    if bar.attrib.get("data-unit") != visual["unit"]:
                        errors.append(f"Bar unit differs from evidence for group {gid}")
                    expected_color = group.get("color") or PALETTE[index % len(PALETTE)]
                    if bar.attrib.get("fill") != expected_color:
                        errors.append(f"Bar/legend color mapping differs for group {gid}")
                    swatches = [n for n in root.iter() if n.attrib.get("id", "").startswith("legend-swatch-") and n.attrib.get("fill") == expected_color]
                    if not swatches:
                        errors.append(f"No matching legend swatch for group {gid}")
                checks["data_legend_mapping_checked"] = len(visual["groups"])
                if manifest.get("scale", {}).get("ticks") != visual["scale"]["ticks"]:
                    errors.append("Rendered scale ticks differ from evidence")

    for export_name in ("png", "pdf", "thumbnail"):
        export = manifest.get("exports", {}).get(export_name, {})
        if not export.get("written"):
            warnings.append(f"{export_name} was not exported; SVG and diagnostics remain available")
    for message in manifest.get("exports", {}).get("errors", []):
        warnings.append(message)

    png_path = output / "graphical_abstract.png"
    if png_path.is_file():
        try:
            from PIL import Image, ImageStat
            with Image.open(png_path) as image:
                image.load()
                actual = image.size
                expected = (round(canvas["width"]), round(canvas["height"]))
                if actual != expected:
                    errors.append(f"PNG dimensions {actual} differ from target {expected}")
                stat = ImageStat.Stat(image.convert("L"))
                if stat.stddev[0] < 2:
                    errors.append("PNG appears blank or nearly uniform")
                checks["png"] = {"format": image.format, "dimensions": actual, "luminance_stddev": stat.stddev[0]}
        except ImportError:
            warnings.append("Pillow unavailable; PNG structure not independently reopened")
        except Exception as exc:
            errors.append(f"PNG reopen failed: {exc}")

    thumb_path = output / "graphical_abstract_thumbnail.png"
    thumb_scale = None
    if thumb_path.is_file():
        try:
            from PIL import Image
            with Image.open(thumb_path) as thumb:
                thumb.load()
                if max(thumb.size) > 400 or min(thumb.size) < 1:
                    errors.append(f"Unexpected thumbnail dimensions: {thumb.size}")
                thumb_scale = thumb.size[0] / canvas["width"]
                checks["thumbnail"] = {"dimensions": thumb.size, "scale": thumb_scale}
        except ImportError:
            warnings.append("Pillow unavailable; thumbnail not independently reopened")
        except Exception as exc:
            errors.append(f"Thumbnail reopen failed: {exc}")

    pdf_path = output / "graphical_abstract.pdf"
    if pdf_path.is_file():
        try:
            import pymupdf as fitz
            with fitz.open(pdf_path) as pdf:
                if pdf.page_count != 1:
                    errors.append(f"PDF must have one page, found {pdf.page_count}")
                text = pdf[0].get_text().strip() if pdf.page_count else ""
                if design.get("mode", "generate") == "generate" and len(text) < 10:
                    errors.append("PDF text is absent or too short; text may have been rasterized")
                checks["pdf"] = {"pages": pdf.page_count, "text_characters": len(text)}
        except ImportError:
            warnings.append("PyMuPDF unavailable; PDF page/text checks not run")
        except Exception as exc:
            errors.append(f"PDF reopen failed: {exc}")

    if thumb_scale:
        critical = []
        for box in boxes:
            if box["id"] in manifest.get("critical_text_ids", []):
                thumb_px = box["font_size"] * thumb_scale
                ratio = contrast_on_white(box["fill"])
                critical.append({"id": box["id"], "thumbnail_font_px": thumb_px, "contrast_on_white": ratio})
                if thumb_px < 6:
                    errors.append(f"Critical text below 6 px in thumbnail: {box['id']} ({thumb_px:.2f})")
                if ratio is not None and ratio < 4.5:
                    errors.append(f"Critical text contrast below 4.5:1: {box['id']}")
        checks["thumbnail_critical_text"] = critical

    for source in design.get("sources", []):
        if not source.get("id") or not source.get("path"):
            errors.append("Source audit entry is incomplete")
    removed_ids = set(manifest.get("removed_element_ids", []))
    for object_id in removed_ids:
        if object_id in ids:
            errors.append(f"Removed SVG object is still present: {object_id}")
    for cid, element_ids in manifest.get("claim_elements", {}).items():
        if root is not None:
            missing = [object_id for object_id in element_ids if object_id not in ids and object_id not in removed_ids]
            if missing:
                errors.append(f"Claim {cid} maps to missing SVG objects: {missing}")
    checks["claim_element_mappings"] = sum(len(v) for v in manifest.get("claim_elements", {}).values())

    degraded = claim.get("status") == "missing_evidence" or any(
        not manifest.get("exports", {}).get(name, {}).get("written") for name in ("png", "pdf", "thumbnail"))
    status = "failed" if errors else "degraded" if degraded else "passed"
    return {
        "schema_version": "1.0", "checked_at": utc_now(), "status": status,
        "errors": errors, "warnings": sorted(set(warnings)), "checks": checks,
        "human_review_required": True,
        "human_review_scope": ["科学主张与原文一致性", "目标 PNG 阅读顺序", "缩略图关键信息", "因果措辞与限定条件"],
        "note": "Automatic rendering checks do not establish scientific correctness.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = check_outputs(args.design.resolve(), args.output.resolve())
    except (OSError, json.JSONDecodeError, ET.ParseError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    write_json(args.output.resolve() / "validation_report.json", report)
    print(json.dumps({"status": report["status"], "errors": report["errors"], "warnings": report["warnings"]}, ensure_ascii=False))
    return 0 if report["status"] in {"passed", "degraded"} else 3


if __name__ == "__main__":
    raise SystemExit(main())
