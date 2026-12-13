#!/usr/bin/env python3
"""Render an evidence-reviewed design into editable SVG and real exports."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from ga_common import (
    PALETTE,
    DesignError,
    build_source_audit,
    read_json,
    require_valid_design,
    resolve_source_path,
    selected_claim,
    sha256_file,
    utc_now,
    visual_evidence,
    write_json,
)

SVG_NS = "http://www.w3.org/2000/svg"


def choose_font() -> str:
    """Choose one installed CJK family; Cairo's toy text API does not reliably fallback."""
    if sys.platform.startswith("win"):
        fonts_dir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
        for family, filename in (("Microsoft YaHei", "msyh.ttc"), ("SimHei", "simhei.ttf"), ("Arial", "arial.ttf")):
            if (fonts_dir / filename).is_file():
                return family
    if sys.platform == "darwin" and Path("/System/Library/Fonts/PingFang.ttc").is_file():
        return "PingFang SC"
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            process = subprocess.run([fc_list, ":lang=zh", "family"], capture_output=True, text=True, timeout=5, check=False)
            families = [line.strip().split(",")[0] for line in process.stdout.splitlines() if line.strip()]
            if families:
                return sorted(set(families))[0]
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "DejaVu Sans"


FONT = choose_font()
INK = "#172033"
MUTED = "#526075"
ACCENT = "#175CD3"
PANEL = "#FFFFFF"
BG = "#F4F7FB"


def eid(prefix: str, raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", raw).strip("-") or "item"
    if cleaned != raw:
        import hashlib
        cleaned += "-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}-{cleaned}"


def attrs(**values: Any) -> dict[str, str]:
    answer = {}
    for key, value in values.items():
        if value is None:
            continue
        key = key.rstrip("_").replace("__", ":").replace("_", "-")
        answer[key] = str(value)
    return answer


def element(parent: ET.Element, tag: str, **values: Any) -> ET.Element:
    return ET.SubElement(parent, tag, attrs(**values))


def char_units(char: str) -> float:
    if char.isspace():
        return 0.32
    return 1.0 if unicodedata.east_asian_width(char) in {"W", "F"} else 0.56


def text_units(text: str) -> float:
    return sum(char_units(c) for c in text)


def split_long_token(token: str, maximum: float) -> list[str]:
    lines, current, width = [], "", 0.0
    for char in token:
        cw = char_units(char)
        if current and width + cw > maximum:
            lines.append(current)
            current, width = char, cw
        else:
            current += char
            width += cw
    if current:
        lines.append(current)
    return lines


def wrap_text(text: str, maximum: float) -> list[str]:
    if maximum <= 0:
        raise DesignError("Text wrapping width must be positive")
    output: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_+./%±=<>-]*|\s+|.", paragraph)
        line, width = "", 0.0
        for token in tokens:
            tw = text_units(token)
            if tw > maximum:
                if line.strip():
                    output.append(line.strip())
                    line, width = "", 0.0
                pieces = split_long_token(token, maximum)
                output.extend(pieces[:-1])
                line = pieces[-1]
                width = text_units(line)
            elif line and width + tw > maximum:
                output.append(line.strip())
                line, width = "", 0.0
                if not token.isspace():
                    line, width = token, tw
            else:
                line += token
                width += tw
        output.append(line.strip())
    return output or [""]


def fmt_number(value: float) -> str:
    if value == 0:
        return "0"
    if abs(value) >= 1000 or abs(value) < 0.01:
        return f"{value:.3g}"
    return f"{value:.6f}".rstrip("0").rstrip(".")


class Renderer:
    def __init__(self, design: dict[str, Any], design_path: Path, input_dir: Path | None = None):
        self.design = design
        self.design_path = design_path
        self.design_dir = design_path.parent
        self.input_dir = input_dir
        self.claim = selected_claim(design)
        self.manifest: dict[str, Any] = {
            "schema_version": "1.0",
            "mode": design.get("mode", "generate"),
            "text_boxes": [],
            "critical_text_ids": [],
            "claim_elements": {},
            "legend": [],
            "layers": [],
            "data_nature": None,
            "font_family": FONT,
            "removed_element_ids": [],
        }
        self.root: ET.Element | None = None
        self.edit_log: list[dict[str, Any]] = []

    def layer(self, layer_id: str) -> ET.Element:
        assert self.root is not None
        group = element(self.root, "g", id=layer_id, data_layer="true")
        self.manifest["layers"].append(layer_id)
        return group

    def text(
        self,
        parent: ET.Element,
        object_id: str,
        text: str,
        x: float,
        y: float,
        width: float,
        font_size: float,
        *,
        fill: str = INK,
        weight: int = 400,
        anchor: str = "start",
        max_lines: int | None = None,
        critical: bool = False,
        line_height: float = 1.25,
    ) -> ET.Element:
        lines = wrap_text(text, width / font_size)
        if max_lines is not None and len(lines) > max_lines:
            raise DesignError(f"{object_id} needs {len(lines)} lines; maximum is {max_lines}. Shorten text or enlarge its panel.")
        node = element(
            parent,
            "text",
            id=object_id,
            x=x,
            y=y + font_size,
            fill=fill,
            font_size=font_size,
            font_family=FONT,
            font_weight=weight,
            text_anchor=anchor,
        )
        for index, line in enumerate(lines):
            tspan = element(node, "tspan", x=x, dy=None if index == 0 else font_size * line_height)
            tspan.text = line
        actual_width = max((text_units(line) for line in lines), default=0) * font_size
        left = x if anchor == "start" else x - actual_width / 2 if anchor == "middle" else x - actual_width
        height = len(lines) * font_size * line_height
        self.manifest["text_boxes"].append({
            "id": object_id,
            "x": left,
            "y": y,
            "width": actual_width,
            "height": height,
            "font_size": font_size,
            "fill": fill,
            "line_count": len(lines),
        })
        if critical:
            self.manifest["critical_text_ids"].append(object_id)
        return node

    def panel(self, parent: ET.Element, object_id: str, x: float, y: float, w: float, h: float, accent: bool = False) -> None:
        element(parent, "rect", id=object_id, x=x, y=y, width=w, height=h, rx=18 * min(w / 500, h / 200),
                fill=PANEL, stroke=ACCENT if accent else "#D9E2EF", stroke_width=3 if accent else 1.5)

    def step_badge(self, parent: ET.Element, number: int, x: float, y: float, size: float) -> None:
        element(parent, "circle", id=f"step-{number}-circle", cx=x, cy=y, r=size / 2, fill=ACCENT)
        self.text(parent, f"step-{number}-label", str(number), x, y - size * 0.34, size, size * 0.62,
                  fill="#FFFFFF", weight=700, anchor="middle", max_lines=1)

    def generate(self) -> ET.Element:
        canvas = self.design["canvas"]
        w, h = float(canvas["width"]), float(canvas["height"])
        u = min(w / 1600.0, h / 900.0)
        self.manifest.update({"canvas": {"width": w, "height": h}, "unit_scale": u})
        self.root = ET.Element("svg", {
            "xmlns": SVG_NS, "width": fmt_number(w), "height": fmt_number(h),
            "viewBox": f"0 0 {fmt_number(w)} {fmt_number(h)}", "role": "img",
            "aria-labelledby": "ga-title ga-desc",
        })
        title = element(self.root, "title", id="ga-title")
        title.text = self.design.get("title", "Graphical abstract")
        desc = element(self.root, "desc", id="ga-desc")
        desc.text = "研究问题、方法、核心结果与结论；证据映射见随附 claim_map.json。"
        defs = element(self.root, "defs")
        marker = element(defs, "marker", id="arrowhead", markerWidth=10, markerHeight=10, refX=8, refY=3,
                         orient="auto", markerUnits="strokeWidth")
        element(marker, "path", d="M0,0 L0,6 L9,3 z", fill=ACCENT)

        background = self.layer("layer-background")
        structure = self.layer("layer-structure")
        methods_layer = self.layer("layer-methods")
        evidence_layer = self.layer("layer-evidence")
        conclusion_layer = self.layer("layer-conclusion")
        annotations = self.layer("layer-annotations")
        element(background, "rect", id="canvas-background", x=0, y=0, width=w, height=h, fill=canvas.get("background", BG))

        margin = 0.04 * w
        self.text(annotations, "title-text", self.design.get("title", "Graphical abstract"), margin, 0.025 * h,
                  0.92 * w, 48 * u, weight=700, max_lines=2, critical=True)

        qx, qy, qw, qh = margin, 0.14 * h, 0.92 * w, 0.115 * h
        self.panel(structure, "question-panel", qx, qy, qw, qh)
        self.step_badge(structure, 1, qx + 32 * u, qy + 31 * u, 38 * u)
        self.text(annotations, "question-label", "研究问题", qx + 62 * u, qy + 12 * u, 140 * u, 22 * u,
                  fill=ACCENT, weight=700, max_lines=1)
        self.text(annotations, "question-text", self.design["question"]["text"], qx + 205 * u, qy + 12 * u,
                  qw - 235 * u, 27 * u, weight=600, max_lines=2, critical=True)

        main_y, main_h = 0.285 * h, 0.465 * h
        mx, mw = margin, 0.265 * w
        rx, rw = 0.325 * w, 0.635 * w
        self.panel(structure, "methods-panel", mx, main_y, mw, main_h)
        self.panel(structure, "evidence-panel", rx, main_y, rw, main_h, accent=True)
        self.step_badge(structure, 2, mx + 32 * u, main_y + 31 * u, 38 * u)
        self.text(methods_layer, "methods-heading", "方法", mx + 62 * u, main_y + 14 * u, mw - 90 * u, 25 * u,
                  fill=ACCENT, weight=700, max_lines=1)
        self.step_badge(structure, 3, rx + 32 * u, main_y + 31 * u, 38 * u)
        self.text(evidence_layer, "evidence-heading", "核心结果", rx + 62 * u, main_y + 14 * u, rw - 90 * u, 25 * u,
                  fill=ACCENT, weight=700, max_lines=1)

        method_top = main_y + 78 * u
        available = main_h - 100 * u
        methods = self.design["methods"]
        slot = available / max(len(methods), 1)
        if slot < 42 * u:
            raise DesignError("Too many methods for the panel; retain only steps needed to interpret the main result")
        for index, method in enumerate(methods):
            mid = method.get("id", f"M{index + 1}")
            y = method_top + index * slot
            element(methods_layer, "circle", id=eid("method-marker", mid), cx=mx + 29 * u, cy=y + 13 * u,
                    r=10 * u, fill="#DCEAFF")
            self.text(methods_layer, eid("method-text", mid), method["text"], mx + 50 * u, y,
                      mw - 75 * u, min(22 * u, slot / 2.8), max_lines=max(1, int(slot / (25 * u))),
                      fill=INK, weight=500)
            self.manifest["claim_elements"].setdefault(self.claim["id"], []).append(eid("method-text", mid))

        element(structure, "line", id="reading-arrow-methods-result", x1=mx + mw + 5 * u, y1=main_y + main_h / 2,
                x2=rx - 8 * u, y2=main_y + main_h / 2, stroke=ACCENT, stroke_width=3 * u,
                marker_end="url(#arrowhead)")

        self.text(evidence_layer, "primary-claim-text", self.claim["text"], rx + 30 * u, main_y + 66 * u,
                  rw - 60 * u, 32 * u, weight=700, max_lines=2, critical=True)
        self.manifest["claim_elements"].setdefault(self.claim["id"], []).append("primary-claim-text")
        if self.claim.get("status", "supported") == "missing_evidence":
            self.draw_missing(evidence_layer, rx, main_y, rw, main_h, u)
        else:
            kind = self.design.get("primary_visual", {}).get("kind")
            if kind == "bar":
                evidence, visual = visual_evidence(self.claim)
                assert evidence is not None and visual is not None
                self.draw_bars(evidence_layer, evidence, visual, rx, main_y, rw, main_h, u)
            else:
                self.draw_qualitative(evidence_layer, rx, main_y, rw, main_h, u)

        cx, cy, cw, ch = margin, 0.785 * h, 0.92 * w, 0.17 * h
        self.panel(structure, "conclusion-panel", cx, cy, cw, ch)
        self.step_badge(structure, 4, cx + 32 * u, cy + 31 * u, 38 * u)
        self.text(conclusion_layer, "conclusion-heading", "结论与边界", cx + 62 * u, cy + 14 * u,
                  cw - 90 * u, 24 * u, fill=ACCENT, weight=700, max_lines=1)
        self.text(conclusion_layer, "conclusion-text", self.design["conclusion"]["text"], cx + 30 * u, cy + 61 * u,
                  cw - 60 * u, 27 * u, weight=600, max_lines=2, critical=True)
        limitations = self.design["conclusion"].get("limitations") or self.claim.get("limitations", [])
        limitation_text = "限定：" + "；".join(limitations) if limitations else "限定：见来源与主张映射"
        self.text(conclusion_layer, "limitations-text", limitation_text, cx + 30 * u, cy + 122 * u,
                  cw - 60 * u, 18 * u, fill=MUTED, max_lines=2)
        self.manifest["claim_elements"].setdefault(self.claim["id"], []).extend(["conclusion-text", "limitations-text"])

        metadata = element(annotations, "metadata", id="evidence-metadata")
        metadata.text = json.dumps({"claim_id": self.claim["id"], "relation": self.claim["relation"]}, ensure_ascii=False)
        self.manifest["status"] = "degraded" if self.claim.get("status") == "missing_evidence" else "rendered"
        return self.root

    def draw_missing(self, parent: ET.Element, x: float, y: float, w: float, h: float, u: float) -> None:
        box = element(parent, "rect", id="missing-evidence-box", x=x + 35 * u, y=y + 155 * u,
                      width=w - 70 * u, height=h - 230 * u, rx=14 * u, fill="#F8FAFC",
                      stroke="#94A3B8", stroke_width=2 * u, stroke_dasharray=f"{9*u},{7*u}")
        box.set("data-claim-id", self.claim["id"])
        self.text(parent, "missing-evidence-message", "证据不足，不展示数值或方向", x + w / 2, y + 195 * u,
                  w - 100 * u, 34 * u, fill=MUTED, weight=700, anchor="middle", max_lines=2, critical=True)
        reason = self.claim.get("missing_reason") or "需补充可定位的原始结果后再绘制。"
        self.text(parent, "missing-evidence-reason", reason, x + 60 * u, y + 275 * u, w - 120 * u, 21 * u,
                  fill=MUTED, anchor="start", max_lines=2)
        self.manifest["claim_elements"].setdefault(self.claim["id"], []).extend(
            ["missing-evidence-box", "missing-evidence-message", "missing-evidence-reason"])

    def draw_qualitative(self, parent: ET.Element, x: float, y: float, w: float, h: float, u: float) -> None:
        summaries = [e.get("summary", e["locator"]) for e in self.claim.get("evidence", [])]
        self.text(parent, "qualitative-evidence", "证据定位：" + "；".join(summaries), x + 45 * u, y + 175 * u,
                  w - 90 * u, 25 * u, fill=MUTED, max_lines=4)
        if self.design.get("primary_visual", {}).get("schematic"):
            self.text(parent, "schematic-label", "示意：不构成定量证据", x + 45 * u, y + 285 * u,
                      w - 90 * u, 20 * u, fill="#9A3412", weight=700, max_lines=1)

    def draw_bars(self, parent: ET.Element, evidence: dict[str, Any], visual: dict[str, Any],
                  x: float, y: float, w: float, h: float, u: float) -> None:
        groups = visual["groups"]
        scale = visual["scale"]
        lo, hi = float(scale["min"]), float(scale["max"])
        unit, direction = visual["unit"], visual["direction"]
        self.manifest["data_nature"] = visual["data_nature"]
        self.manifest["scale"] = {"min": lo, "max": hi, "ticks": scale["ticks"], "unit": unit, "direction": direction}
        self.text(parent, "axis-unit", f"单位：{unit} · 方向：{direction}", x + 42 * u, y + 132 * u,
                  w * 0.55, 18 * u, fill=MUTED, max_lines=1)
        if visual["data_nature"] == "synthetic":
            self.text(parent, "synthetic-badge", "合成示例 · 非真实研究数据", x + w - 42 * u, y + 132 * u,
                      w * 0.35, 17 * u, fill="#9A3412", weight=700, anchor="end", max_lines=1)

        legend_x, legend_y = x + 42 * u, y + 164 * u
        cursor = legend_x
        for index, group in enumerate(groups):
            color = group.get("color") or PALETTE[index % len(PALETTE)]
            label = group.get("legend_label", group["label"])
            gid = group["id"]
            item_w = (text_units(label) * 16 + 42) * u
            if cursor + item_w > x + w - 35 * u:
                raise DesignError("Legend does not fit; shorten labels or reduce the number of groups")
            element(parent, "rect", id=eid("legend-swatch", gid), x=cursor, y=legend_y, width=18 * u, height=18 * u,
                    rx=3 * u, fill=color)
            self.text(parent, eid("legend-label", gid), label, cursor + 25 * u, legend_y - 2 * u,
                      item_w - 25 * u, 16 * u, fill=MUTED, max_lines=1)
            self.manifest["legend"].append({"group_id": gid, "label": label, "color": color,
                                            "swatch_id": eid("legend-swatch", gid)})
            cursor += item_w + 20 * u

        plot_x, plot_y = x + 75 * u, y + 215 * u
        plot_w, plot_h = w - 120 * u, h - 285 * u
        if plot_w <= 0 or plot_h <= 0:
            raise DesignError("Evidence panel is too small for a scaled chart")

        def py(value: float) -> float:
            return plot_y + plot_h - (value - lo) / (hi - lo) * plot_h

        baseline = 0.0 if lo <= 0 <= hi else lo
        for tick_index, tick in enumerate(scale["ticks"]):
            ty = py(float(tick))
            element(parent, "line", id=f"axis-grid-{tick_index}", x1=plot_x, y1=ty, x2=plot_x + plot_w, y2=ty,
                    stroke="#D9E2EF" if tick != baseline else "#64748B", stroke_width=1.2 * u)
            self.text(parent, f"axis-tick-{tick_index}", fmt_number(float(tick)), plot_x - 10 * u, ty - 9 * u,
                      55 * u, 15 * u, fill=MUTED, anchor="end", max_lines=1)
        element(parent, "line", id="axis-y", x1=plot_x, y1=plot_y, x2=plot_x, y2=plot_y + plot_h,
                stroke="#64748B", stroke_width=1.5 * u)
        slot = plot_w / len(groups)
        bar_w = min(100 * u, slot * 0.52)
        for index, group in enumerate(groups):
            gid = group["id"]
            value = float(group["value"])
            color = group.get("color") or PALETTE[index % len(PALETTE)]
            center = plot_x + slot * (index + 0.5)
            top, base = py(value), py(baseline)
            rect_y, rect_h = min(top, base), max(abs(base - top), 0.6 * u)
            bar = element(parent, "rect", id=eid("bar", gid), x=center - bar_w / 2, y=rect_y,
                          width=bar_w, height=rect_h, rx=4 * u, fill=color,
                          data_claim_id=self.claim["id"], data_source_id=evidence["source_id"], data_group_id=gid,
                          data_value=fmt_number(value), data_unit=unit)
            bar.set("aria-label", f"{group['label']}: {group.get('display_value', fmt_number(value))} {unit}")
            label = group.get("display_value", fmt_number(value))
            value_y = top - 30 * u if value >= baseline else top + 8 * u
            self.text(parent, eid("value", gid), label, center, value_y, slot * 0.9, 22 * u,
                      fill=INK, weight=700, anchor="middle", max_lines=1)
            self.text(parent, eid("group-label", gid), group["label"], center, plot_y + plot_h + 14 * u,
                      slot * 0.92, 17 * u, fill=MUTED, anchor="middle", max_lines=1)
            self.manifest["claim_elements"].setdefault(self.claim["id"], []).extend(
                [eid("bar", gid), eid("value", gid), eid("group-label", gid), eid("legend-swatch", gid)])
        source_note = f"来源：{evidence['source_id']} · {evidence['locator']}"
        self.text(parent, "evidence-source-note", source_note, x + 40 * u, y + h - 30 * u,
                  w - 80 * u, 15 * u, fill=MUTED, max_lines=1)

    def edit_source(self) -> ET.Element:
        source_spec = self.design["source_svg"]
        source_path = resolve_source_path(source_spec["path"], self.design_dir, self.input_dir)
        if not source_path.is_file():
            raise DesignError(f"Source SVG not found: {source_path}")
        tree = ET.parse(source_path)
        root = tree.getroot()
        if any(node.tag.lower().endswith("script") for node in root.iter()):
            raise DesignError("Source SVG contains script; safe export refused")
        for node in root.iter():
            for key, value in node.attrib.items():
                if key.lower().startswith("on") or (key.lower().endswith("href") and value.strip().lower().startswith(("http:", "https:"))):
                    raise DesignError("Source SVG contains event handlers or external href; safe export refused")
        self.root = root
        nodes = list(root.iter())
        snapshots = [(node, node.tag, dict(node.attrib), node.text, node.tail) for node in nodes]
        affected: set[int] = set()

        def locate(target_id: str) -> ET.Element:
            matches = [n for n in root.iter() if n.attrib.get("id") == target_id]
            if len(matches) != 1:
                raise DesignError(f"Edit target {target_id!r} occurs {len(matches)} times; exactly one required")
            return matches[0]

        allowed_attributes = {"fill", "stroke", "stroke-width", "opacity", "x", "y", "x1", "x2", "y1", "y2",
                              "cx", "cy", "r", "width", "height", "d", "transform", "font-size", "font-family",
                              "text-anchor", "visibility"}
        for index, edit in enumerate(source_spec["edits"]):
            target = locate(edit["target_id"])
            target_subtree = set(id(n) for n in target.iter())
            affected.update(target_subtree)
            before = ET.tostring(target, encoding="unicode")
            operation = edit["operation"]
            if operation == "set_text":
                if "value" not in edit:
                    raise DesignError(f"edit {index} set_text needs value")
                old_value = "".join(target.itertext())
                for child in list(target):
                    target.remove(child)
                target.text = str(edit["value"])
                after_value = str(edit["value"])
            elif operation == "set_attribute":
                name = edit.get("attribute")
                if name not in allowed_attributes or "value" not in edit:
                    raise DesignError(f"edit {index} needs a whitelisted attribute and value")
                old_value = target.attrib.get(name)
                target.set(name, str(edit["value"]))
                after_value = str(edit["value"])
            else:
                parent = next((p for p in root.iter() if target in list(p)), None)
                if parent is None:
                    raise DesignError("Cannot remove the SVG root")
                old_value = before
                parent.remove(target)
                self.manifest["removed_element_ids"].append(edit["target_id"])
                after_value = None
            self.edit_log.append({
                "edit_index": index, "target_id": edit["target_id"], "operation": operation,
                "attribute": edit.get("attribute"), "before": old_value, "after": after_value,
                "before_svg": before if operation != "remove" else None,
                "reason": edit["reason"], "claim_id": edit["claim_id"], "source_id": edit["source_id"],
                "rollback": "Restore original_source.svg or reverse the recorded operation on a copy.",
            })
            self.manifest["claim_elements"].setdefault(edit["claim_id"], []).append(edit["target_id"])

        changed_unintended = []
        for node, tag, attributes, text, tail in snapshots:
            if id(node) in affected:
                continue
            if (node.tag != tag or node.attrib != attributes or node.text != text or node.tail != tail):
                changed_unintended.append(node.attrib.get("id", node.tag))
        if changed_unintended:
            raise DesignError("Unintended source changes detected: " + ", ".join(changed_unintended))
        self.manifest["preservation_check"] = {"unchanged_nodes_checked": len(snapshots) - len(affected),
                                               "unintended_changes": changed_unintended}
        self.manifest["layers"] = [n.attrib["id"] for n in root.iter()
                                   if n.tag.lower().endswith("g") and n.attrib.get("id")]
        self.manifest["canvas"] = source_canvas(root)
        self.manifest["status"] = "edited"
        self.manifest["source_sha256"] = sha256_file(source_path)
        self.manifest["original_source_path"] = str(source_path)
        return root

    def claim_map(self) -> dict[str, Any]:
        claims = []
        for claim in self.design["claims"]:
            claims.append({
                "claim_id": claim["id"], "text": claim["text"], "selected": claim.get("selected") is True,
                "status": claim.get("status", "supported"), "relation": claim["relation"],
                "evidence": claim.get("evidence", []), "limitations": claim.get("limitations", []),
                "selection_reason": claim["selection_reason"], "tradeoff_reason": claim.get("tradeoff_reason"),
                "svg_element_ids": self.manifest["claim_elements"].get(claim["id"], []),
            })
        return {"schema_version": "1.0", "generated_at": utc_now(), "reading_order": ["question", "methods", "primary_result", "conclusion"],
                "selected_claim_id": self.claim["id"], "claims": claims, "legend": self.manifest["legend"],
                "removed_svg_element_ids": self.manifest["removed_element_ids"],
                "scale": self.manifest.get("scale"), "data_nature": self.manifest.get("data_nature")}


def source_canvas(root: ET.Element) -> dict[str, float]:
    def number(raw: str | None) -> float | None:
        if not raw:
            return None
        match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(?:px)?\s*", raw)
        return float(match.group(1)) if match else None
    w, h = number(root.attrib.get("width")), number(root.attrib.get("height"))
    if w is None or h is None:
        viewbox = root.attrib.get("viewBox", "").replace(",", " ").split()
        if len(viewbox) == 4:
            w = w or float(viewbox[2])
            h = h or float(viewbox[3])
    if not w or not h:
        raise DesignError("Cannot determine source SVG canvas; provide numeric width/height or viewBox")
    return {"width": w, "height": h}


def export_svg(root: ET.Element, svg_path: Path, png_path: Path, pdf_path: Path, thumbnail_path: Path,
               canvas: dict[str, float]) -> dict[str, Any]:
    svg_path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    report = {"svg": {"path": str(svg_path), "written": True, "sha256": sha256_file(svg_path)},
              "png": {"written": False}, "pdf": {"written": False}, "thumbnail": {"written": False}, "errors": []}
    try:
        import cairosvg
    except ImportError as exc:
        report["errors"].append(f"CairoSVG unavailable: {exc}")
        return report
    w, h = int(round(canvas["width"])), int(round(canvas["height"]))
    try:
        cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), output_width=w, output_height=h)
        report["png"] = {"path": str(png_path), "written": True, "width": w, "height": h, "sha256": sha256_file(png_path)}
        scale = min(400.0 / w, 400.0 / h, 1.0)
        tw, th = max(1, round(w * scale)), max(1, round(h * scale))
        cairosvg.svg2png(url=str(svg_path), write_to=str(thumbnail_path), output_width=tw, output_height=th)
        report["thumbnail"] = {"path": str(thumbnail_path), "written": True, "width": tw, "height": th,
                               "sha256": sha256_file(thumbnail_path)}
    except Exception as exc:
        report["errors"].append(f"PNG export failed: {type(exc).__name__}: {exc}")
    try:
        cairosvg.svg2pdf(url=str(svg_path), write_to=str(pdf_path), output_width=w, output_height=h)
        report["pdf"] = {"path": str(pdf_path), "written": True, "sha256": sha256_file(pdf_path)}
    except Exception as exc:
        report["errors"].append(f"PDF export failed: {type(exc).__name__}: {exc}")
    return report


def run(design_path: Path, work: Path, output: Path, input_dir: Path | None = None) -> dict[str, Any]:
    design = read_json(design_path)
    require_valid_design(design)
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    renderer = Renderer(design, design_path, input_dir)
    root = renderer.generate() if design.get("mode", "generate") == "generate" else renderer.edit_source()
    if design.get("mode") == "edit_source":
        original = resolve_source_path(design["source_svg"]["path"], design_path.parent, input_dir)
        shutil.copyfile(original, output / "original_source.svg")
    exports = export_svg(root, output / "graphical_abstract.svg", output / "graphical_abstract.png",
                         output / "graphical_abstract.pdf", output / "graphical_abstract_thumbnail.png",
                         renderer.manifest["canvas"])
    renderer.manifest["exports"] = exports
    write_json(output / "render_manifest.json", renderer.manifest)
    write_json(output / "claim_map.json", renderer.claim_map())
    write_json(output / "edit_log.json", {"mode": design.get("mode", "generate"), "generated_at": utc_now(),
                                          "design_sha256": sha256_file(design_path), "changes": renderer.edit_log,
                                          "unchanged": renderer.manifest.get("preservation_check")})
    audit = build_source_audit(design, design_path.parent, input_dir)
    write_json(output / "source_audit.json", {"generated_at": utc_now(), "sources": audit})
    missing_sources = [s["source_id"] for s in audit if not s["exists"]]
    if missing_sources:
        raise DesignError("Declared source files are missing: " + ", ".join(missing_sources))
    from check_outputs import check_outputs
    validation = check_outputs(design_path, output)
    write_json(output / "validation_report.json", validation)
    return {"design": design, "manifest": renderer.manifest, "validation": validation, "source_audit": audit}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input-dir", type=Path)
    args = parser.parse_args()
    try:
        result = run(args.design.resolve(), args.work.resolve(), args.output.resolve(),
                     args.input_dir.resolve() if args.input_dir else None)
    except (DesignError, OSError, ET.ParseError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": result["validation"]["status"], "output": str(args.output.resolve()),
                      "errors": result["validation"]["errors"], "warnings": result["validation"]["warnings"]}, ensure_ascii=False))
    return 0 if result["validation"]["status"] in {"passed", "degraded"} else 3


if __name__ == "__main__":
    raise SystemExit(main())
