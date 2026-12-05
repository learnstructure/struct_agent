"""
Markdown and self-contained HTML report writers for ModelCheckReport (MODEL_CHECK_PLAN.md §5 & §8 Q2).

Both formats render the same content, in the same order, from one structured view (``_report_view``):
- read metadata (program, version, model file, units, read time) and counts
- findings by severity (error, warning, info), then check ID, then the natural order of the first object's name
- not-checked entries, those with the same item and reason grouped into one row that lists their objects
- dropped items by kind
- defaults applied (e.g. coincident_tolerance, combination_factor_tolerance)
- where results were read and checked (``RESULTS_QUESTIONS_PLAN.md`` R4, :mod:`.results_report`): the results read,
  the case status, what was not read, the findings and not-checked entries of RC01-RC06, and their applied defaults
  (drift_limit_structure_type, beta_stability)
- where the model has an edit log (``MODEL_EDITS_PLAN.md`` §7, E4, :mod:`.edits_report`): each confirmed change
  list with its rows, status, copy folder, and undo state
- an appendix with the full object list of every row whose list is cut at ``OBJECT_LIST_LIMIT`` names

Objects are named through ``ModelReadReport.format_object`` (``names.py``). Long text is wrapped at word or name
boundaries, so that no line of either format is very long.
"""

from __future__ import annotations

import html
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from struct_core import EditLog, ModelCheckFinding, ModelCheckReport, ModelReadReport, object_kind_nouns

from .edits_report import edits_view
from .names import OBJECT_LIST_LIMIT, name_list_text, natural_key, objects_by_kind, program_names
from .results_report import ResultsPart, case_status_rows, combination_names, not_read_rows, results_metadata

VALID_REPORT_FORMATS: Tuple[str, ...] = ("markdown", "html")

_SEVERITY_ORDER: Tuple[Tuple[str, str], ...] = (
    ("error", "Errors"),
    ("warning", "Warnings"),
    ("info", "Info"),
)
_SEVERITY_RANK: Dict[str, int] = {sev: rank for rank, (sev, _title) in enumerate(_SEVERITY_ORDER)}

# Width of wrapped text lines in both formats (presentation only).
_WRAP_WIDTH = 160

# The object kind of the IDs of each dropped-item kind (closed mapping). The kinds left out ('load', 'design_data',
# 'unclassified') hold IDs of mixed or no object kind; their names are shown as the reader recorded them.
_DROPPED_OBJECT_KINDS: Dict[str, str] = {
    "joint": "joint",
    "frame": "frame",
    "area": "area",
    "restraint": "joint",
    "joint_mass": "joint",
    "frame_mesh": "frame",
    "area_mesh": "area",
    "frame_property": "frame",
    "area_property": "area",
    "material": "material",
    "section": "section",
    "load_pattern": "load_pattern",
    "analysis_case": "analysis_case",
    "combination": "combination",
    "mass_source": "mass_source",
    "diaphragm": "diaphragm",
}

_HTML_CSS = """
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 2rem auto;
  max-width: 1080px; color: #1b2430; line-height: 1.5; padding: 0 1rem; }
h1 { font-size: 1.65rem; border-bottom: 2px solid #2c3e50; padding-bottom: 0.4rem; }
h2 { font-size: 1.25rem; margin-top: 2rem; color: #2c3e50; border-bottom: 1px solid #d5dce4; padding-bottom: 0.25rem; }
h3 { font-size: 1.05rem; margin-top: 1.25rem; }
table { border-collapse: collapse; width: 100%; margin: 0.75rem 0 1.25rem; font-size: 0.92rem; }
th, td { border: 1px solid #d0d7de; padding: 0.45rem 0.65rem; text-align: left; vertical-align: top; }
th { background: #f3f6f9; font-weight: 600; }
.meta td:first-child { width: 160px; font-weight: 600; background: #f8fafc; }
.summary { display: flex; flex-wrap: wrap; gap: 0.75rem; margin: 1rem 0; }
.badge { padding: 0.35rem 0.7rem; border-radius: 4px; border: 1px solid #d0d7de; background: #f8fafc;
  font-weight: 600; font-size: 0.9rem; }
.sev-error { border-left: 4px solid #c62828; padding-left: 0.6rem; color: #8e1c1c; }
.sev-warning { border-left: 4px solid #d97706; padding-left: 0.6rem; color: #92400e; }
.sev-info { border-left: 4px solid #1d4ed8; padding-left: 0.6rem; color: #1e3a8a; }
.muted { color: #52606d; }
code { background: #f1f5f9; padding: 0.1rem 0.3rem; border-radius: 3px; font-size: 0.88em; }
"""

# One list of names: its nouns ('frame', 'frames'), or None for names shown without a noun.
_NameGroup = Tuple[Optional[Tuple[str, str]], List[str]]


def _text_or_dash(value: Any) -> str:
    if value is None:
        return "Not reported"
    s = str(value).strip()
    return s if s else "Not reported"


def _wrap(text: str, width: int = _WRAP_WIDTH) -> List[str]:
    """Lines of ``text`` broken at spaces only (names and numbers are never split inside a word)."""
    return textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False) or [""]


def _wrap_names(names: Sequence[str], width: int = _WRAP_WIDTH) -> List[str]:
    """Comma-separated lines of ``names``, each name kept whole on one line."""
    lines: List[str] = []
    current = ""
    for idx, name in enumerate(names):
        piece = name + ("," if idx < len(names) - 1 else "")
        if current and len(current) + 1 + len(piece) > width:
            lines.append(current)
            current = piece
        else:
            current = f"{current} {piece}" if current else piece
    if current:
        lines.append(current)
    return lines


class _Appendix:
    """Full object lists of the rows whose lists are cut in the report body, numbered A1, A2, ..."""

    def __init__(self) -> None:
        self.entries: List[Dict[str, Any]] = []

    def cell(self, groups: Sequence[_NameGroup], heading: str) -> Tuple[str, Optional[str]]:
        """The object cell of a row ('' if it has no objects) and its appendix ID if a list is cut."""
        groups = [(nouns, names) for nouns, names in groups if names]
        text = "; ".join(name_list_text(names, nouns) for nouns, names in groups)
        if all(len(names) <= OBJECT_LIST_LIMIT for _nouns, names in groups):
            return text, None
        app_id = f"A{len(self.entries) + 1}"
        lists = [(f"{len(names)} {nouns[1] if nouns else 'items'}", names) for nouns, names in groups]
        self.entries.append({"id": app_id, "heading": f"{app_id}. {heading}", "lists": lists})
        return text, app_id


def _finding_groups(rr: ModelReadReport, finding: ModelCheckFinding) -> List[_NameGroup]:
    return [(object_kind_nouns(kind), names) for kind, names in objects_by_kind(rr, finding.objects)]


def _finding_sort_key(rr: ModelReadReport, finding: ModelCheckFinding) -> Tuple[Any, ...]:
    groups = _finding_groups(rr, finding)
    first = groups[0][1][0] if groups else ""
    return (_SEVERITY_RANK[finding.severity], natural_key(finding.check_id), natural_key(first))


def _findings_view(report: ModelCheckReport, appendix: _Appendix) -> List[Dict[str, Any]]:
    rr = report.read_report
    ordered = sorted(report.findings, key=lambda f: _finding_sort_key(rr, f))
    sections: List[Dict[str, Any]] = []
    for sev_key, sev_title in _SEVERITY_ORDER:
        rows: List[Dict[str, Any]] = []
        for f in (f for f in ordered if f.severity == sev_key):
            heading = f"{sev_title}, item {len(rows) + 1} ({f.check_id})"
            objects, app_id = appendix.cell(_finding_groups(rr, f), heading)
            rows.append(
                {
                    "title": f.check_id,
                    "clause": f.clause if f.clause else "—",
                    "objects": objects,
                    "appendix": app_id,
                    "text": f.message,
                }
            )
        sections.append({"severity": sev_key, "title": sev_title, "items": rows})
    return sections


def _not_checked_view(report: ModelCheckReport, appendix: _Appendix) -> List[Dict[str, Any]]:
    """One row per (item, reason); the objects of the grouped entries are listed together."""
    rr = report.read_report
    grouped: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
    for nc in report.not_checked:
        grouped.setdefault((nc.item, nc.reason), []).extend(nc.objects)
    rows: List[Dict[str, Any]] = []
    for (item, reason), objects in grouped.items():
        groups = [(object_kind_nouns(kind), names) for kind, names in objects_by_kind(rr, objects)]
        cell, app_id = appendix.cell(groups, f"Not checked, item {len(rows) + 1} ({item})")
        rows.append({"title": item, "objects": cell, "appendix": app_id, "text": reason})
    return rows


def _entries_in_rows(n_entries: int, n_rows: int) -> str:
    return f"{n_entries} entries in {n_rows} row{'' if n_rows == 1 else 's'}"


def _dropped_view(rr: ModelReadReport, appendix: _Appendix) -> List[Dict[str, Any]]:
    """Dropped items by kind; items of one kind with the same reason are one row that lists their objects."""
    by_kind: Dict[str, Dict[str, List[Any]]] = {}
    for item in rr.dropped_items:
        by_kind.setdefault(str(item.kind), {}).setdefault(item.reason, []).append(item)
    groups_out: List[Dict[str, Any]] = []
    for kind in sorted(by_kind):
        plural = object_kind_nouns(kind)[1]
        rows: List[Dict[str, Any]] = []
        for reason, items in by_kind[kind].items():
            ids = [oid for item in items for oid in item.object_ids]
            if kind in _DROPPED_OBJECT_KINDS:
                obj_kind = _DROPPED_OBJECT_KINDS[kind]
                group: _NameGroup = (object_kind_nouns(obj_kind), program_names(rr, obj_kind, ids))
            else:
                group = (None, sorted(dict.fromkeys(ids), key=natural_key))
            title = items[0].label if len(items) == 1 else f"{len(items)} dropped {plural}"
            cell, app_id = appendix.cell([group], f"Dropped items: {title}")
            rows.append({"title": title, "objects": cell, "appendix": app_id, "text": reason})
        n_items = sum(len(items) for items in by_kind[kind].values())
        heading = plural[:1].upper() + plural[1:]
        count = f"{n_items}" if n_items == len(rows) else _entries_in_rows(n_items, len(rows))
        groups_out.append({"kind": kind, "title": f"{heading} ({count})", "items": rows})
    return groups_out


def _default_rows(defaults: Sequence[Any]) -> List[Dict[str, str]]:
    return [
        {
            "name": d.name,
            "value": f"{d.value:g}" if isinstance(d.value, float) else str(d.value),
            "unit": d.unit if d.unit else "—",
            "applies_to": d.applies_to if d.applies_to else "—",
            "source": d.source,
        }
        for d in defaults
    ]


def _results_view(results: ResultsPart, appendix: _Appendix) -> Dict[str, Any]:
    """Case status, what was not read, and the results checks (findings, not checked, defaults applied)."""
    checks = results.checks
    combo_rows: List[Dict[str, Any]] = []
    for title, names in zip(("Results read", "Results not read"), combination_names(results.results)):
        if names:
            cell, app_id = appendix.cell([(object_kind_nouns("combination"), names)], f"Results: combinations, {title}")
            combo_rows.append({"title": title, "objects": cell, "appendix": app_id,
                               "text": f"{len(names)} combination{'' if len(names) == 1 else 's'}."})
    return {
        "metadata": results_metadata(results.results),
        "cases": case_status_rows(results.results),
        "combinations": combo_rows,
        "combination_count": len(results.results.combinations),
        "not_read": not_read_rows(results.results),
        "counts": {"errors": checks.error_count, "warnings": checks.warning_count, "info": checks.info_count,
                   "not_checked": len(checks.not_checked)},
        "findings_by_severity": _findings_view(checks, appendix),
        "not_checked": _not_checked_view(checks, appendix),
        "defaults_applied": _default_rows(checks.defaults_applied),
    }


def dropped_item_rows(rr: ModelReadReport) -> List[Dict[str, Any]]:
    """One row per item the read could not import, by kind (kinds in order): the kind, the item's label, its objects
    by program name, and the reason. The rows of the "not imported" list of a host (struct_gui)."""
    rows: List[Dict[str, Any]] = []
    for item in sorted(rr.dropped_items, key=lambda d: natural_key(str(d.kind))):
        kind = str(item.kind)
        if kind in _DROPPED_OBJECT_KINDS:
            objects = program_names(rr, _DROPPED_OBJECT_KINDS[kind], item.object_ids)
        else:
            objects = sorted(dict.fromkeys(item.object_ids), key=natural_key)
        rows.append({"kind": kind, "item": item.label, "objects": objects, "reason": item.reason})
    return rows


def _report_view(report: Optional[ModelCheckReport], results: Optional[ResultsPart],
                 edits: Optional[EditLog] = None) -> Dict[str, Any]:
    """The view of the model checks (``report``, None when check_model was not run), results checks, and edits."""
    if report is None and results is None:
        raise ValueError("A model check report needs the model checks, the results checks, or both.")
    rr = report.read_report if report is not None else results.checks.read_report
    metadata = [
        ("Program", _text_or_dash(rr.program)),
        ("Version", _text_or_dash(rr.version)),
        ("Model File", _text_or_dash(rr.model_file)),
        ("Units", _text_or_dash(rr.units)),
        ("Read Time", _text_or_dash(rr.read_time)),
    ]
    note = rr.saved_state_note()
    if note is not None:  # a read of the last save (live ETABS read of an attached model)
        metadata.append(("Saved State", note))
    counts = {
        "errors": report.error_count if report is not None else None,
        "warnings": report.warning_count if report is not None else None,
        "info": report.info_count if report is not None else None,
        "not_checked": len(report.not_checked) if report is not None else None,
        "dropped_items": len(rr.dropped_items),
    }
    appendix = _Appendix()
    findings = _findings_view(report, appendix) if report is not None else None
    not_checked = _not_checked_view(report, appendix) if report is not None else None
    dropped = _dropped_view(rr, appendix)
    results_view = _results_view(results, appendix) if results is not None else None
    edits_data = edits_view(edits, _default_rows) if edits is not None else None
    return {
        "metadata": metadata,
        "counts": counts,
        "findings_by_severity": findings,
        "not_checked": not_checked,
        "results": results_view,
        "edits": edits_data,
        "dropped_groups": dropped,
        "defaults_applied": _default_rows(report.defaults_applied) if report is not None else [],
        "appendix": appendix.entries,
    }


# ── Markdown ──────────────────────────────────────────────────────────────────

def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _md_bullet(indent: str, text: str) -> List[str]:
    """A sub-item of a numbered item; ``indent`` is the width of the item's marker ('1. ', '10. ')."""
    lines = _wrap(text)
    return [f"{indent}- {lines[0]}"] + [f"{indent}  {ln}" for ln in lines[1:]]


def _md_rows(rows: Sequence[Dict[str, Any]], *, clause: bool) -> List[str]:
    """Numbered blocks: title (and clause), then the objects and the message or reason as sub-items."""
    out: List[str] = []
    for n, row in enumerate(rows, start=1):
        marker = f"{n}. "
        indent = " " * len(marker)
        head = f"{marker}**{row['title']}**" + (f" ({row['clause']})" if clause and row["clause"] != "—" else "")
        out.extend(_wrap(head))
        if row["objects"]:
            ref = f" (full list in Appendix {row['appendix']})" if row["appendix"] else ""
            out.extend(_md_bullet(indent, f"Objects: {row['objects']}{ref}"))
        out.extend(_md_bullet(indent, row["text"]))
    return out


def _md_findings(groups: Sequence[Dict[str, Any]], level: str) -> List[str]:
    lines: List[str] = []
    for group in groups:
        lines.extend(["", f"{level} {group['title']} ({len(group['items'])})", ""])
        lines.extend(_md_rows(group["items"], clause=True) if group["items"] else ["None."])
    return lines


def _md_table(heads: Sequence[str], rows: Sequence[Sequence[Any]]) -> List[str]:
    lines = ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
    return lines + ["| " + " | ".join(_md_cell(str(v)) for v in row) + " |" for row in rows]


def _md_defaults(rows: Sequence[Dict[str, str]]) -> List[str]:
    if not rows:
        return ["None."]
    return _md_table(("Name", "Value", "Unit", "Applies To", "Source"),
                     [(r["name"], r["value"], r["unit"], r["applies_to"], r["source"]) for r in rows])


def _md_body(view: Dict[str, Any]) -> List[str]:
    c = view["counts"]
    lines: List[str] = ["## Findings"]
    if view["findings_by_severity"] is None:
        lines.extend(["", "The model checks (check_model) were not run."])
    else:
        lines.extend(_md_findings(view["findings_by_severity"], "###"))
        lines.extend(["", f"## Not Checked ({_entries_in_rows(c['not_checked'], len(view['not_checked']))})", ""])
        lines.extend(_md_rows(view["not_checked"], clause=False) if view["not_checked"] else ["None."])
    lines.extend(["", f"## Dropped Items by Kind ({c['dropped_items']})", ""])
    if not view["dropped_groups"]:
        lines.append("None.")
    for grp in view["dropped_groups"]:
        lines.extend([f"### {grp['title']}", ""])
        lines.extend(_md_rows(grp["items"], clause=False))
        lines.append("")
    return lines


def _md_results(rv: Dict[str, Any]) -> List[str]:
    c = rv["counts"]
    lines = ["", "## Results Checks", "", "### Results Read", ""]
    lines.extend(_md_table(("Field", "Value"), rv["metadata"]))
    lines.extend(["", f"### Case Status ({len(rv['cases'])} cases, {rv['combination_count']} combinations)", ""])
    lines.extend(_md_table(("Case", "Type", "Status", "Results Read"),
                           [(r["name"], r["case_type"], r["status"], r["read"]) for r in rv["cases"]])
                 if rv["cases"] else ["No analysis cases."])
    if rv["combinations"]:
        lines.extend(["", "Combinations:", ""])
        lines.extend(_md_rows(rv["combinations"], clause=False))
    lines.extend(["", f"### Results Not Read ({len(rv['not_read'])})", ""])
    lines.extend(_md_rows(rv["not_read"], clause=False) if rv["not_read"] else ["None."])
    lines.extend(["", "### Results Findings"])
    lines.extend(_md_findings(rv["findings_by_severity"], "####"))
    lines.extend(["", f"### Results Not Checked ({_entries_in_rows(c['not_checked'], len(rv['not_checked']))})", ""])
    lines.extend(_md_rows(rv["not_checked"], clause=False) if rv["not_checked"] else ["None."])
    lines.extend(["", f"### Results Defaults Applied ({len(rv['defaults_applied'])})", ""])
    lines.extend(_md_defaults(rv["defaults_applied"]))
    return lines


def _md_edits(ev: Dict[str, Any]) -> List[str]:
    lines = ["", "## Edits", ""]
    lines.extend(_md_table(("Field", "Value"), ev["metadata"]))
    if not ev["entries"]:
        return lines + ["", "None."]
    for entry in ev["entries"]:
        lines.extend(["", f"### {entry['heading']}", ""])
        lines.extend(_md_table(("Field", "Value"), entry["metadata"]))
        lines.extend(["", "Change list rows:", ""])
        lines.extend(_md_table(("#", "Object", "Field", "Old Value", "New Value", "Status"),
                               [(r["index"], r["object"], r["field"], r["old_value"], r["new_value"], r["status"])
                                for r in entry["rows"]]))
        if entry["messages"]:
            lines.extend(["", "Messages:", ""] + [f"- {ln}" for m in entry["messages"] for ln in _wrap(m)])
        if entry["defaults_applied"]:
            lines.extend(["", f"Defaults applied ({len(entry['defaults_applied'])}):", ""])
            lines.extend(_md_defaults(entry["defaults_applied"]))
    return lines


def _md_tail(view: Dict[str, Any]) -> List[str]:
    lines = ["", f"## Defaults Applied ({len(view['defaults_applied'])})", ""]
    lines.extend(_md_defaults(view["defaults_applied"]))
    if view["results"] is not None:
        lines.extend(_md_results(view["results"]))
    if view["edits"] is not None:
        lines.extend(_md_edits(view["edits"]))
    if view["appendix"]:
        lines.extend(["", "## Appendix: Full Object Lists"])
        for entry in view["appendix"]:
            lines.extend(["", f"### {entry['heading']}"])
            for title, names in entry["lists"]:
                lines.extend(["", f"{title}:", ""])
                lines.extend(_wrap_names(names))
    return lines


def _summary_lines(view: Dict[str, Any]) -> List[str]:
    """The summary counts: the model checks (or that they were not run), the results checks, the dropped items."""
    c = view["counts"]
    if c["errors"] is None:
        lines = ["Model checks: not run"]
    else:
        lines = [f"Errors: {c['errors']}", f"Warnings: {c['warnings']}", f"Info: {c['info']}",
                 f"Not checked: {c['not_checked']}"]
    if view["results"] is not None:
        r = view["results"]["counts"]
        lines.append(f"Results checks: {r['errors']} errors, {r['warnings']} warnings, {r['info']} info, "
                     f"{r['not_checked']} not checked")
    if view["edits"] is not None:
        e = view["edits"]["counts"]
        lines.append(f"Edits: {e['total']} entries ({e['applied']} applied, {e['undone']} undone, "
                     f"{e['rolled_back']} rolled back, {e['failed']} failed)")
    return lines + [f"Dropped items: {c['dropped_items']}"]


def render_markdown(report: Optional[ModelCheckReport], results: Optional[ResultsPart] = None,
                    edits: Optional[EditLog] = None) -> str:
    """Render ``report`` (the model checks; None when they were not run), ``results`` (when run), and ``edits``
    (the edit log, when present) as a structured Markdown document."""
    view = _report_view(report, results, edits)
    lines: List[str] = ["# Model Check Report", "", "## Model Metadata", ""]
    lines.extend(["| Field | Value |", "|---|---|"])
    for key, val in view["metadata"]:
        lines.append(f"| {_md_cell(key)} | {_md_cell(val)} |")
    lines.extend(["", "## Summary", ""] + [f"- {ln}" for ln in _summary_lines(view)] + [""])
    lines.extend(_md_body(view))
    lines.extend(_md_tail(view))
    return "\n".join(lines).rstrip() + "\n"


# ── HTML ──────────────────────────────────────────────────────────────────────

def _h(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _html_text(text: str) -> str:
    return "\n".join(_h(ln) for ln in _wrap(text))


def _html_objects(row: Dict[str, Any]) -> str:
    if not row["objects"]:
        return "—"
    out = _html_text(row["objects"])
    if row["appendix"]:
        out += f'\n(full list in <a href="#appendix-{row["appendix"].lower()}">Appendix {_h(row["appendix"])}</a>)'
    return out


def _html_table(rows: Sequence[Dict[str, Any]], first_col: str, *, clause: bool) -> List[str]:
    heads = ["#", first_col, "Objects"] + (["Clause"] if clause else []) + ["Message" if clause else "Reason"]
    out = ["<table><thead><tr>" + "".join(f"<th>{h}</th>" for h in heads) + "</tr></thead><tbody>"]
    for n, row in enumerate(rows, start=1):
        out.extend(["<tr>", f"<td>{n}</td>", f"<td><code>{_h(row['title'])}</code></td>" if clause
                    else f"<td>{_html_text(row['title'])}</td>", f"<td>{_html_objects(row)}</td>"])
        if clause:
            out.append(f"<td>{_html_text(row['clause'])}</td>")
        out.extend([f"<td>{_html_text(row['text'])}</td>", "</tr>"])
    out.append("</tbody></table>")
    return out


def _html_plain_table(heads: Sequence[str], rows: Sequence[Sequence[Any]], css: str) -> List[str]:
    cls = f' class="{css}"' if css else ""
    out = [f"<table{cls}><thead><tr>" + "".join(f"<th>{_h(h)}</th>" for h in heads) + "</tr></thead><tbody>"]
    out.extend("<tr>" + "".join(f"<td>{_h(v)}</td>" for v in row) + "</tr>" for row in rows)
    return out + ["</tbody></table>"]


def _html_findings(groups: Sequence[Dict[str, Any]], tag: str) -> List[str]:
    out: List[str] = []
    for group in groups:
        out.append(f'<{tag} class="sev-{_h(group["severity"])}">{_h(group["title"])} ({len(group["items"])})</{tag}>')
        out.extend(_html_table(group["items"], "Check", clause=True) if group["items"]
                   else ['<p class="muted">None.</p>'])
    return out


def _html_defaults(rows: Sequence[Dict[str, str]]) -> List[str]:
    if not rows:
        return ['<p class="muted">None.</p>']
    out = ["<table><thead><tr><th>Name</th><th>Value</th><th>Unit</th><th>Applies To</th><th>Source</th>"
           "</tr></thead><tbody>"]
    for row in rows:
        out.append(
            f"<tr><td><code>{_h(row['name'])}</code></td><td>{_h(row['value'])}</td>"
            f"<td>{_h(row['unit'])}</td><td>{_h(row['applies_to'])}</td><td>{_h(row['source'])}</td></tr>"
        )
    return out + ["</tbody></table>"]


def _html_body(view: Dict[str, Any]) -> List[str]:
    c = view["counts"]
    out = ["<h2>Findings</h2>"]
    if view["findings_by_severity"] is None:
        out.append('<p class="muted">The model checks (check_model) were not run.</p>')
    else:
        out.extend(_html_findings(view["findings_by_severity"], "h3"))
        out.append(f"<h2>Not Checked ({_entries_in_rows(c['not_checked'], len(view['not_checked']))})</h2>")
        out.extend(_html_table(view["not_checked"], "Item", clause=False) if view["not_checked"]
                   else ['<p class="muted">None.</p>'])
    out.append(f"<h2>Dropped Items by Kind ({c['dropped_items']})</h2>")
    if not view["dropped_groups"]:
        out.append('<p class="muted">None.</p>')
    for grp in view["dropped_groups"]:
        out.append(f"<h3>{_h(grp['title'])}</h3>")
        out.extend(_html_table(grp["items"], "Label", clause=False))
    return out


def _html_results(rv: Dict[str, Any]) -> List[str]:
    c = rv["counts"]
    out = ["<h2>Results Checks</h2>", "<h3>Results Read</h3>"]
    out.extend(_html_plain_table(("Field", "Value"), rv["metadata"], "meta"))
    out.append(f"<h3>Case Status ({len(rv['cases'])} cases, {rv['combination_count']} combinations)</h3>")
    out.extend(_html_plain_table(("Case", "Type", "Status", "Results Read"),
                                 [(r["name"], r["case_type"], r["status"], r["read"]) for r in rv["cases"]], "")
               if rv["cases"] else ['<p class="muted">No analysis cases.</p>'])
    if rv["combinations"]:
        out.extend(_html_table(rv["combinations"], "Combinations", clause=False))
    out.append(f"<h3>Results Not Read ({len(rv['not_read'])})</h3>")
    out.extend(_html_table(rv["not_read"], "Item", clause=False) if rv["not_read"] else ['<p class="muted">None.</p>'])
    out.append("<h3>Results Findings</h3>")
    out.extend(_html_findings(rv["findings_by_severity"], "h4"))
    out.append(f"<h3>Results Not Checked ({_entries_in_rows(c['not_checked'], len(rv['not_checked']))})</h3>")
    out.extend(_html_table(rv["not_checked"], "Item", clause=False) if rv["not_checked"]
               else ['<p class="muted">None.</p>'])
    out.append(f"<h3>Results Defaults Applied ({len(rv['defaults_applied'])})</h3>")
    return out + _html_defaults(rv["defaults_applied"])


def _html_edits(ev: Dict[str, Any]) -> List[str]:
    out = ["<h2>Edits</h2>"]
    out.extend(_html_plain_table(("Field", "Value"), ev["metadata"], "meta"))
    if not ev["entries"]:
        return out + ['<p class="muted">None.</p>']
    for entry in ev["entries"]:
        out.append(f"<h3>{_h(entry['heading'])}</h3>")
        out.extend(_html_plain_table(("Field", "Value"), entry["metadata"], "meta"))
        out.extend(_html_plain_table(
            ("#", "Object", "Field", "Old Value", "New Value", "Status"),
            [(r["index"], r["object"], r["field"], r["old_value"], r["new_value"], r["status"]) for r in entry["rows"]],
            "",
        ))
        if entry["messages"]:
            out.extend(["<ul>"] + [f"<li>{_html_text(m)}</li>" for m in entry["messages"]] + ["</ul>"])
        if entry["defaults_applied"]:
            out.append(f"<h4>Defaults Applied ({len(entry['defaults_applied'])})</h4>")
            out.extend(_html_defaults(entry["defaults_applied"]))
    return out


def _html_tail(view: Dict[str, Any]) -> List[str]:
    out = [f"<h2>Defaults Applied ({len(view['defaults_applied'])})</h2>"]
    out.extend(_html_defaults(view["defaults_applied"]))
    if view["results"] is not None:
        out.extend(_html_results(view["results"]))
    if view["edits"] is not None:
        out.extend(_html_edits(view["edits"]))
    if view["appendix"]:
        out.append("<h2>Appendix: Full Object Lists</h2>")
        for entry in view["appendix"]:
            out.append(f'<h3 id="appendix-{entry["id"].lower()}">{_h(entry["heading"])}</h3>')
            for title, names in entry["lists"]:
                out.extend([f"<p><strong>{_h(title)}:</strong>"] + [_h(ln) for ln in _wrap_names(names)] + ["</p>"])
    return out


def render_html(report: Optional[ModelCheckReport], results: Optional[ResultsPart] = None,
                edits: Optional[EditLog] = None) -> str:
    """Render ``report``, ``results``, and ``edits`` (as :func:`render_markdown`) as a single self-contained HTML5
    document (no external files or scripts)."""
    view = _report_view(report, results, edits)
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
    parts.extend(["</tbody></table>", "<h2>Summary</h2>", '<div class="summary">']
                 + [f'<span class="badge">{_h(ln)}</span>' for ln in _summary_lines(view)] + ["</div>"])
    parts.extend(_html_body(view))
    parts.extend(_html_tail(view))
    parts.extend(["</body>", "</html>", ""])
    return "\n".join(parts)


def write_report(report: Optional[ModelCheckReport], path: Union[str, Path], fmt: str,
                 results: Optional[ResultsPart] = None, edits: Optional[EditLog] = None) -> Path:
    """Write ``report``, ``results``, and ``edits`` (as :func:`render_markdown`) to ``path`` in ``fmt``
    (``'markdown'`` or ``'html'``; required, no default)."""
    if not isinstance(fmt, str) or not fmt.strip():
        raise ValueError(f"Report format must be one of {list(VALID_REPORT_FORMATS)}, got {fmt!r}.")
    fmt_key = fmt.strip().lower()
    if fmt_key == "markdown":
        content = render_markdown(report, results, edits)
    elif fmt_key == "html":
        content = render_html(report, results, edits)
    else:
        raise ValueError(f"Unsupported report format {fmt!r}; expected 'markdown' or 'html'.")

    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    return out_path
