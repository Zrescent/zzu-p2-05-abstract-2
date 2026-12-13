# Design and dependency guide

## Evidence-first workflow

1. Read `case.json`, `task.md` and every relevant material. Record the requested canvas and output contract without dropping fields.
2. Draft at least two candidate claims when the material supports alternatives. For each, record source locator, limitations and selection/tradeoff reasons. Select exactly one primary claim.
3. Use the source's own direction, units, group names and numerical precision. `display_value` preserves a source label while `value` controls geometry. `data_nature` distinguishes measured, computed, derived and synthetic values.
4. For a bar chart, put data in exactly one `claims[].evidence[].visual`. Non-negative bars require `scale.min=0`; non-positive bars require `scale.max=0`. Values and ticks must be inside the scale.
5. Keep the conclusion within the selected claim's population, conditions and relation. `relation=associational` must not be presented as a causal effect. Use `primary_visual.schematic=true` and an in-figure label for non-data illustrations.
6. Render, inspect both target PNG and thumbnail, then revise the design rather than editing exported pixels.

The JSON Schema documents field structure. `ga_common.py` adds cross-field rules that JSON Schema alone does not enforce.

## Source SVG edits

Set `mode=edit_source`; canvas dimensions are inherited from the original SVG. `claims`, `sources` and the selected claim remain mandatory so each edit has an evidence owner. `question`, `methods` and `conclusion` are not required for this mode.

Each edit has this shape:

```json
{
  "target_id": "value-B",
  "operation": "set_text",
  "value": "14",
  "reason": "Synchronize the label with the corrected source row",
  "claim_id": "C1",
  "source_id": "S1"
}
```

For `set_attribute`, add `"attribute": "height"` (or another whitelisted attribute) and `value`. For `remove`, omit attribute/value. Multiple edits are applied in order. If a numerical change affects a bar, label, axis, legend and conclusion, encode every authorized dependent change explicitly and verify the rendered result. The renderer checks non-target node attributes/text and writes actual before/after values to `edit_log.json`; it does not infer scientific corrections.

Safe export refuses script, event handlers and external HTTP(S) hrefs. Raster originals, missing targets and duplicate IDs require manual processing rather than coordinate guessing.

## Dependencies and conditions

- Python 3.10 or later; only the standard library is needed for design validation and SVG generation.
- `CairoSVG>=2.7,<3` converts the final SVG to real PNG and single-page PDF. CairoSVG also requires its normal system Cairo backend. Installation may need the platform's Cairo runtime.
- `Pillow>=10,<13` reopens PNG files and checks dimensions and nonblank content.
- `PyMuPDF>=1.24,<2` reopens PDF, checks page count and verifies selectable text. Without it, SVG/PNG/PDF can still be produced but the PDF check is explicitly unverified.
- Poppler `pdftotext` is optional and used only by `run_case.py` for textual PDF extraction. Figures still require visual inspection.

Install Python dependencies with `python -m pip install -r requirements.txt`. No network access is needed after installation. The renderer detects Microsoft YaHei/SimHei on Windows, PingFang SC on macOS, and an installed Chinese family through `fc-list :lang=zh` on other systems; the selected family is recorded in `render_manifest.json`. Cairo's text API does not reliably fall back across fonts, so a CJK design with only Arial/DejaVu Sans fails validation instead of silently accepting missing glyphs. Inspect the final PNG/PDF for font substitution. Very long labels, more than six groups and dense multi-panel figures are intentionally not auto-compressed: simplify the scientific message or choose a larger canvas.

## Checks and limits

`validation_report.json` separates errors, warnings and human review. Its overlap test uses conservative text bounding boxes, not glyph outlines; therefore a human must still inspect the target and thumbnail. A passed report establishes structural/export consistency only, not experimental validity or fidelity to an unread source. If the selected claim is `missing_evidence`, no quantitative visual is permitted and the final state remains degraded even when all files export correctly.
