"""
Offline tests for the Edits part of the model check report (``MODEL_EDITS_PLAN.md`` §7, E4):
``edits_report.edits_view``, ``render_markdown``, ``render_html``, and ``export_model_check_report``.
"""

from __future__ import annotations

from pathlib import Path

from struct_core import (
    AppliedDefault,
    BeamElement,
    ChangeList,
    ChangeRow,
    ConcreteMaterial,
    CopiedFile,
    EditCopy,
    EditLog,
    EditLogEntry,
    EditSideEffects,
    EditTarget,
    LoadPattern,
    Metadata,
    ModelCheckReport,
    ModelReadReport,
    Node,
    Project,
    RectangularSection,
    RowOutcome,
    StructuralModel,
    Support,
    parse_units,
)
from struct_agent import check_model, export_model_check_report
from struct_agent.edits.log import log_path, write_log
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.model_check import render_html, render_markdown


def _project(model_file: Path) -> Project:
    mat = ConcreteMaterial(id="C4", E=518400.0, nu=0.2, fc=576.0, rho=0.004658)
    sec = RectangularSection(id="COL1", material_id="C4", b=1.5, h=1.5)
    model = StructuralModel(
        dimension="3D",
        nodes=[Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=0.0, y=0.0, z=12.0)],
        elements=[BeamElement(id="F1", start_node=1, end_node=2, section_id="COL1")],
        materials=[mat],
        sections=[sec],
        supports=[Support(node_id=1, ux=True, uy=True, uz=True, rx=True, ry=True, rz=True)],
        load_patterns=[LoadPattern(id="DEAD", name="DEAD", load_type="dead", self_weight_multiplier=1.0)],
    )
    project = Project(units=parse_units("kip, ft"), metadata=Metadata(title="edits_report_demo", ), model=model)
    project.read_report = ModelReadReport(program="ETABS", version="23.3.2", model_file=str(model_file),
                                          units="kip, ft")
    return project


def _sample_log(model_file: Path) -> EditLog:
    copy_dir = model_file.parent / "struct_agent_edits" / "demo_20261202-120000"
    copy = EditCopy(
        folder=str(copy_dir),
        files=[CopiedFile(name=model_file.name, size=1024, sha256="a" * 64)],
    )
    cl1 = ChangeList(
        id="CL-0001", purpose="edit", created_time="2026-12-02T12:00:00-08:00", program="ETABS", version="23.3.2",
        process_id=1111, model_file=str(model_file), units="kip, ft", model_locked=True,
        rows=[ChangeRow(
            edit_kind="rsa_scale_factor", target=EditTarget(kind="analysis_case", name="RSX"),
            field="scale factor of load U1 (function 'RSF')", old_value=9.81, new_value=12.27, unit="ft/s²",
            old_state={"loads": [{"scale_factor": 9.81}]}, new_state={"loads": [{"scale_factor": 12.27}]},
        )],
        side_effects=EditSideEffects(
            save_and_copy=True, copy_folder=str(copy_dir), copy_files=[model_file.name], copy_bytes=1024,
            unlock=True, results_deleted=["DEAD", "RSX"],
        ),
        source="RC02 finding: RSX below ELF",
        defaults_applied=[AppliedDefault(name="scale_factor_significant_figures", value=4, unit=None,
                                         applies_to="RSX", source="MODEL_EDITS_PLAN.md §9 Q5")],
    ).with_digest()
    cl2 = ChangeList(
        id="CL-0002", purpose="undo", undo_of="CL-0001", created_time="2026-12-02T12:01:00-08:00", program="ETABS",
        version="23.3.2", process_id=1111, model_file=str(model_file), units="kip, ft", model_locked=False,
        rows=[ChangeRow(
            edit_kind="rsa_scale_factor", target=EditTarget(kind="analysis_case", name="RSX"),
            field="scale factor of load U1 (function 'RSF')", old_value=12.27, new_value=9.81, unit="ft/s²",
            old_state={"loads": [{"scale_factor": 12.27}]}, new_state={"loads": [{"scale_factor": 9.81}]},
        )],
        side_effects=EditSideEffects(save_and_copy=False, unlock=False),
        source="undo of change list CL-0001",
    ).with_digest()
    cl3 = ChangeList(
        id="CL-0003", purpose="edit", created_time="2026-12-02T12:02:00-08:00", program="ETABS", version="23.3.2",
        process_id=1111, model_file=str(model_file), units="kip, ft", model_locked=False,
        rows=[ChangeRow(
            edit_kind="frame_section", target=EditTarget(kind="frame", name="14", label="C1", story="Story1"),
            field="section", old_value="C40", new_value="C50",
            old_state={"section": "C40", "auto_select": ""}, new_state={"section": "C50", "auto_select": ""},
        )],
        side_effects=EditSideEffects(save_and_copy=False, unlock=False),
        source="propose_frame_edit: story Story1",
    ).with_digest()
    cl4 = ChangeList(
        id="CL-0004", purpose="edit", created_time="2026-12-02T12:03:00-08:00", program="ETABS", version="23.3.2",
        process_id=1111, model_file=str(model_file), units="kip, ft", model_locked=False,
        rows=[ChangeRow(
            edit_kind="frame_section", target=EditTarget(kind="frame", name="15", label="C2", story="Story1"),
            field="section", old_value="C40", new_value="C50",
            old_state={"section": "C40", "auto_select": ""}, new_state={"section": "C50", "auto_select": ""},
        )],
        side_effects=EditSideEffects(save_and_copy=False, unlock=False),
    ).with_digest()
    return EditLog(model_file=str(model_file), entries=[
        EditLogEntry(
            change_list=cl1, confirmed_by="cli", confirmed_time="2026-12-02T12:00:05-08:00", status="applied",
            copy_made=copy, locked_before=True, locked_after=False,
            rows=[RowOutcome(index=0, status="applied", read_back={"loads": [{"scale_factor": 12.27}]})],
            finished_time="2026-12-02T12:00:08-08:00", undone_by="CL-0002",
            messages=["Unlocked: the results of 2 cases were deleted by the program."],
        ),
        EditLogEntry(
            change_list=cl2, confirmed_by="cli", confirmed_time="2026-12-02T12:01:05-08:00", status="applied",
            locked_before=False, locked_after=False,
            rows=[RowOutcome(index=0, status="applied", read_back={"loads": [{"scale_factor": 9.81}]})],
            finished_time="2026-12-02T12:01:07-08:00",
        ),
        EditLogEntry(
            change_list=cl3, confirmed_by="gui", confirmed_time="2026-12-02T12:02:05-08:00", status="applied",
            locked_before=False, locked_after=False,
            rows=[RowOutcome(index=0, status="applied", read_back={"section": "C50", "auto_select": ""})],
            finished_time="2026-12-02T12:02:07-08:00",
        ),
        EditLogEntry(
            change_list=cl4, confirmed_by="cli", confirmed_time="2026-12-02T12:03:05-08:00", status="rolled_back",
            locked_before=False, locked_after=False,
            rows=[RowOutcome(index=0, status="restored", message="SetSection failed")],
            finished_time="2026-12-02T12:03:07-08:00",
            messages=["Row 0 rolled back."],
        ),
    ])


def test_edits_part_renders_in_markdown_and_html(tmp_path: Path) -> None:
    model_file = tmp_path / "demo.EDB"
    project = _project(model_file)
    report = ModelCheckReport(read_report=project.read_report)
    log = _sample_log(model_file)

    md = render_markdown(report, edits=log)
    html = render_html(report, edits=log)

    assert "- Edits: 4 entries (3 applied, 1 undone, 1 rolled back, 0 failed)" in md
    assert '<span class="badge">Edits: 4 entries (3 applied, 1 undone, 1 rolled back, 0 failed)</span>' in html
    for text in (md, html):
        assert "CL-0001" in text and "CL-0002" in text and "CL-0003" in text and "CL-0004" in text
        assert "Undone by CL-0002" in text
        assert "Undoes CL-0001" in text
        assert "Active (not undone)" in text
        assert "Not applied" in text
        assert "demo_20261202-120000 (1 files)" in text
        assert "analysis case RSX" in text and "9.81 ft/s²" in text and "12.27 ft/s²" in text
        assert "frame C1 at Story1 (unique name 14)" in text and "C40" in text and "C50" in text
        assert "restored (SetSection failed)" in text
        assert "scale_factor_significant_figures" in text
        assert not any(tok in text for tok in ("['", "']", "{'", "'}"))
    assert "<h2>Edits</h2>" in html and "<script" not in html.lower()


def test_edits_part_with_empty_log_renders_none(tmp_path: Path) -> None:
    model_file = tmp_path / "empty.sdb"
    project = _project(model_file)
    report = ModelCheckReport(read_report=project.read_report)
    empty = EditLog(model_file=str(model_file))
    md = render_markdown(report, edits=empty)
    html = render_html(report, edits=empty)
    assert "## Edits" in md and "\nNone.\n" in md
    assert "<h2>Edits</h2>" in html and '<p class="muted">None.</p>' in html


def test_export_model_check_report_includes_edits_when_log_exists(tmp_path: Path) -> None:
    model_file = tmp_path / "demo.EDB"
    model_file.write_bytes(b"edb")
    project = _project(model_file)
    assert check_model(project).ok

    out_no_log = tmp_path / "no_log.md"
    res0 = export_model_check_report(project, out_no_log, "markdown")
    assert res0.ok and res0.data["edit_entries"] == 0
    assert "## Edits" not in out_no_log.read_text(encoding="utf-8")

    write_log(_sample_log(model_file))
    out_md = tmp_path / "with_log.md"
    out_html = tmp_path / "with_log.html"
    res1 = export_model_check_report(project, out_md, "markdown")
    res2 = export_model_check_report(project, out_html, "html")
    assert res1.ok and res1.data["edit_entries"] == 4
    assert res2.ok and res2.data["edit_entries"] == 4
    assert "## Edits" in out_md.read_text(encoding="utf-8")
    assert "<h2>Edits</h2>" in out_html.read_text(encoding="utf-8")

    # Malformed or mismatched edit log fails cleanly as export_failure
    log_path(model_file).write_text("{not valid json", encoding="utf-8")
    bad = export_model_check_report(project, out_md, "markdown")
    assert not bad.ok and bad.error.error_type == "export_failure"

    schemas = {t["function"]["name"]: t["function"] for t in get_tool_schemas()}
    assert "edit log" in schemas["export_model_check_report"]["description"]
