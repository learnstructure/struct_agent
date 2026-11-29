"""
Markdown and self-contained HTML report writers for ModelCheckReport (MODEL_CHECK_PLAN.md §5 & §8 Q2).

Both formats render the exact same content from one shared structured projection:
- read metadata (program, version, model file, units, read time)
- findings grouped by severity (error, warning, info) with program-labeled objects, clause, and message
- not-checked list with reasons
- dropped items grouped by kind
- defaults applied (e.g. coincident_tolerance, combination_factor_tolerance)
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union

from struct_core import ModelCheckReport

VALID_REPORT_FORMATS: Tuple[str, ...] = ("markdown", "html")

_SEVERITY_ORDER: Tuple[Tuple[str, str], ...] = (
    ("error", "Errors"),
    ("warning", "Warnings"),
    ("info", "Info"),
)

_HTML_CSS = """
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 2rem auto; max-width: 1080px; color: #1b2430; line-height: 1.5; padding: 0 1rem; }
h1 { font-size: 1.65rem; border-bottom: 2px solid #2c3e50; padding-bottom: 0.4rem; }
h2 { font-size: 1.25rem; margin-top: 2rem; color: #2c3e50; border-bottom: 1px solid #d5dce4; padding-bottom: 0.25rem; }
h3 { font-size: 1.05rem; margin-top: 1.25rem; }
table { border-collapse: collapse; width: 100%; margin: 0.75rem 0 1.25rem; font-size: 0.92rem; }
th, td { border: 1px solid #d0d7de; padding: 0.45rem 0.65rem; text-align: left; vertical-align: top; }
th { background: #f3f6f9; font-weight: 600; }
.meta td:first-child { width: 160px; font-weight: 600; background: #f8fafc; }
.summary { display: flex; flex-wrap: wrap; gap: 0.75rem; margin: 1rem 0; }
.badge { padding: 0.35rem 0.7rem; border-radius: 4px; border: 1px solid #d0d7de; background: #f8fafc; font-weight: 600; font-size: 0.9rem; }
.sev-error { border-left: 4px solid #c62828; padding-left: 0.6rem; color: #8e1c1c; }
.sev-warning { border-left: 4px solid #d97706; padding-left: 0.6rem; color: #92400e; }
.sev-info { border-left: 4px solid #1d4ed8; padding-left: 0.6rem; color: #1e3a8a; }
.muted { color: #52606d; }
code { background: #f1f5f9; padding: 0.1rem 0.3rem; border-radius: 3px; font-size: 0.88em; }
"""


def _text_or_dash(value: Any) -> str:
    if value is None:
        return "Not reported"
    s = str(value).strip()
    return s if s else "Not reported"


def _report_view(report: ModelCheckReport) -> Dict[str, Any]:
    rr = report.read_report
    metadata = [
        ("Program", _text_or_dash(rr.program)),
        ("Version", _text_or_dash(rr.version)),
        ("Model File", _text_or_dash(rr.model_file)),
        ("Units", _text_or_dash(rr.units)),
        ("Read Time", _text_or_dash(rr.read_time)),
    ]
    counts = {
        "errors": report.error_count,
        "warnings": report.warning_count,
        "info": report.info_count,
        "not_checked": len(report.not_checked),
        "dropped_items": len(rr.dropped_items),
    }

    findings_by_severity: List[Dict[str, Any]] = []
    for sev_key, sev_title in _SEVERITY_ORDER:
        rows: List[Dict[str, Any]] = []
        for f in report.findings:
            if f.severity != sev_key:
                continue
            rows.append(
                {
                    "check_id": f.check_id,
                    "objects": f.formatted_objects(rr),
                    "clause": f.clause if f.clause else "—",
                    "message": f.message,
                }
            )
        findings_by_severity.append({"severity": sev_key, "title": sev_title, "items": rows})

    dropped_map: Dict[str, List[Dict[str, Any]]] = {}
    for item in rr.dropped_items:
        obj_texts = [
            rr.format_object(item.kind, oid) if item.kind in ("joint", "frame", "area") else str(oid)
            for oid in item.object_ids
        ]
        dropped_map.setdefault(str(item.kind), []).append(
            {
                "label": item.label,
                "objects": obj_texts,
                "reason": item.reason,
            }
        )
    dropped_groups = [
        {"kind": kind, "items": dropped_map[kind]}
        for kind in sorted(dropped_map.keys())
    ]

    not_checked_rows = [{"item": nc.item, "reason": nc.reason} for nc in report.not_checked]
    default_rows = [
        {
            "name": d.name,
            "value": f"{d.value:g}" if isinstance(d.value, float) else str(d.value),
            "unit": d.unit if d.unit else "—",
            "applies_to": d.applies_to if d.applies_to else "—",
            "source": d.source,
        }
        for d in report.defaults_applied
    ]
    return {
        "metadata": metadata,
        "counts": counts,
        "findings_by_severity": findings_by_severity,
        "not_checked": not_checked_rows,
        "dropped_groups": dropped_groups,
        "defaults_applied": default_rows,
    }


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(report: ModelCheckReport) -> str:
    """Render ``report`` as a structured Markdown document."""
    view = _report_view(report)
    lines: List[str] = ["# Model Check Report", "", "## Model Metadata", ""]
    lines.extend(["| Field | Value |", "|---|---|"])
    for key, val in view["metadata"]:
        lines.append(f"| {_md_escape(key)} | {_md_escape(val)} |")

    c = view["counts"]
    lines.extend(
        [
            "",
            "## Summary",
            "",
            f"- Errors: {c['errors']}",
            f"- Warnings: {c['warnings']}",
            f"- Info: {c['info']}",
            f"- Not checked: {c['not_checked']}",
            f"- Dropped items: {c['dropped_items']}",
            "",
            "## Findings",
        ]
    )
    for group in view["findings_by_severity"]:
        lines.extend(["", f"### {group['title']} ({len(group['items'])})", ""])
        if not group["items"]:
            lines.append("None.")
            continue
        lines.extend(["| Check | Objects | Clause | Message |", "|---|---|---|---|"])
        for row in group["items"]:
            objs = ", ".join(row["objects"]) if row["objects"] else "—"
            lines.append(
                f"| {_md_escape(row['check_id'])} | {_md_escape(objs)} | "
                f"{_md_escape(row['clause'])} | {_md_escape(row['message'])} |"
            )

    lines.extend(["", f"## Not Checked ({len(view['not_checked'])})", ""])
    if not view["not_checked"]:
        lines.append("None.")
    else:
        lines.extend(["| Item | Reason |", "|---|---|"])
        for row in view["not_checked"]:
            lines.append(f"| {_md_escape(row['item'])} | {_md_escape(row['reason'])} |")

    lines.extend(["", f"## Dropped Items by Kind ({c['dropped_items']})", ""])
    if not view["dropped_groups"]:
        lines.append("None.")
    else:
        for grp in view["dropped_groups"]:
            lines.extend([f"### {grp['kind']} ({len(grp['items'])})", ""])
            lines.extend(["| Label | Objects | Reason |", "|---|---|---|"])
            for item in grp["items"]:
                objs = ", ".join(item["objects"]) if item["objects"] else "—"
                lines.append(
                    f"| {_md_escape(item['label'])} | {_md_escape(objs)} | {_md_escape(item['reason'])} |"
                )
            lines.append("")

    lines.extend(["", f"## Defaults Applied ({len(view['defaults_applied'])})", ""])
    if not view["defaults_applied"]:
        lines.append("None.")
    else:
        lines.extend(["| Name | Value | Unit | Applies To | Source |", "|---|---|---|---|---|"])
        for row in view["defaults_applied"]:
            lines.append(
                f"| {_md_escape(row['name'])} | {_md_escape(row['value'])} | {_md_escape(row['unit'])} | "
                f"{_md_escape(row['applies_to'])} | {_md_escape(row['source'])} |"
            )
    return "\n".join(lines).rstrip() + "\n"


def _h(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _html_findings_section(groups: Sequence[Dict[str, Any]]) -> List[str]:
    out = ["<h2>Findings</h2>"]
    for group in groups:
        sev = group["severity"]
        items = group["items"]
        out.append(f'<h3 class="sev-{_h(sev)}">{_h(group["title"])} ({len(items)})</h3>')
        if not items:
            out.append('<p class="muted">None.</p>')
            continue
        out.append("<table><thead><tr><th>Check</th><th>Objects</th><th>Clause</th><th>Message</th></tr></thead><tbody>")
        for row in items:
            objs = ", ".join(row["objects"]) if row["objects"] else "—"
            out.append(
                f"<tr><td><code>{_h(row['check_id'])}</code></td><td>{_h(objs)}</td>"
                f"<td>{_h(row['clause'])}</td><td>{_h(row['message'])}</td></tr>"
            )
        out.append("</tbody></table>")
    return out


def _html_dropped_and_defaults_sections(view: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    c = view["counts"]
    out.append(f"<h2>Dropped Items by Kind ({c['dropped_items']})</h2>")
    if not view["dropped_groups"]:
        out.append('<p class="muted">None.</p>')
    else:
        for grp in view["dropped_groups"]:
            out.append(f"<h3><code>{_h(grp['kind'])}</code> ({len(grp['items'])})</h3>")
            out.append("<table><thead><tr><th>Label</th><th>Objects</th><th>Reason</th></tr></thead><tbody>")
            for item in grp["items"]:
                objs = ", ".join(item["objects"]) if item["objects"] else "—"
                out.append(
                    f"<tr><td>{_h(item['label'])}</td><td>{_h(objs)}</td><td>{_h(item['reason'])}</td></tr>"
                )
            out.append("</tbody></table>")

    out.append(f"<h2>Defaults Applied ({len(view['defaults_applied'])})</h2>")
    if not view["defaults_applied"]:
        out.append('<p class="muted">None.</p>')
    else:
        out.append("<table><thead><tr><th>Name</th><th>Value</th><th>Unit</th><th>Applies To</th><th>Source</th></tr></thead><tbody>")
        for row in view["defaults_applied"]:
            out.append(
                f"<tr><td><code>{_h(row['name'])}</code></td><td>{_h(row['value'])}</td>"
                f"<td>{_h(row['unit'])}</td><td>{_h(row['applies_to'])}</td><td>{_h(row['source'])}</td></tr>"
            )
        out.append("</tbody></table>")
    return out


def render_html(report: ModelCheckReport) -> str:
    """Render ``report`` as a single self-contained HTML5 document (no external files or scripts)."""
    view = _report_view(report)
    c = view["counts"]
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>Model Check Report</title>",
        f"<style>{_HTML_CSS}</style>",
        "</head>",
        "<body>",
        "<h1>Model Check Report</h1>",
        "<h2>Model Metadata</h2>",
        '<table class="meta"><tbody>',
    ]
    for key, val in view["metadata"]:
        parts.append(f"<tr><td>{_h(key)}</td><td>{_h(val)}</td></tr>")
    parts.extend(
        [
            "</tbody></table>",
            "<h2>Summary</h2>",
            '<div class="summary">',
            f'<span class="badge">Errors: {c["errors"]}</span>',
            f'<span class="badge">Warnings: {c["warnings"]}</span>',
            f'<span class="badge">Info: {c["info"]}</span>',
            f'<span class="badge">Not checked: {c["not_checked"]}</span>',
            f'<span class="badge">Dropped items: {c["dropped_items"]}</span>',
            "</div>",
        ]
    )
    parts.extend(_html_findings_section(view["findings_by_severity"]))
    parts.append(f"<h2>Not Checked ({len(view['not_checked'])})</h2>")
    if not view["not_checked"]:
        parts.append('<p class="muted">None.</p>')
    else:
        parts.append("<table><thead><tr><th>Item</th><th>Reason</th></tr></thead><tbody>")
        for row in view["not_checked"]:
            parts.append(f"<tr><td>{_h(row['item'])}</td><td>{_h(row['reason'])}</td></tr>")
        parts.append("</tbody></table>")
    parts.extend(_html_dropped_and_defaults_sections(view))
    parts.extend(["</body>", "</html>", ""])
    return "\n".join(parts)


def write_report(report: ModelCheckReport, path: Union[str, Path], fmt: str) -> Path:
    """Write ``report`` to ``path`` in ``fmt`` (``'markdown'`` or ``'html'``; required, no default)."""
    if not isinstance(fmt, str) or not fmt.strip():
        raise ValueError(f"Report format must be one of {list(VALID_REPORT_FORMATS)}, got {fmt!r}.")
    fmt_key = fmt.strip().lower()
    if fmt_key == "markdown":
        content = render_markdown(report)
    elif fmt_key == "html":
        content = render_html(report)
    else:
        raise ValueError(f"Unsupported report format {fmt!r}; expected 'markdown' or 'html'.")

    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    return out_path
