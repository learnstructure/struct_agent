"""
Offline tests of frame edits (MODEL_EDITS_PLAN.md E2): sections, property modifiers, and end releases of frames
selected by names, a group, or a story, with the fake program of ``struct_agent.testing.edit_fakes`` (the probed behaviour of
SAP2000 27 and ETABS 23, §8).

Expected values are hand values: the fake two-story frame has columns C1, C2 (story 1, z 0 to 3 m), C3, C4 (story 2,
z 3 to 6 m), and beams B1 (z = 3 m) and B2 (z = 6 m). 1 kip·ft = 4.4482216152605 kN x 0.3048 m
= 1.35581794833140 kN·m, and 1 kip/in = 4.4482216152605 kN / 0.0254 m = 175.126835246476 kN/m.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from struct_core import (
    BeamElement,
    ConcreteMaterial,
    ModelReadReport,
    Node,
    ProgramObjectLabel,
    Project,
    RectangularSection,
    Story,
    StructuralModel,
    Support,
)
from struct_agent.edits import EditSession, load_log
from struct_agent.tools import propose_frame_edit, propose_undo

from struct_agent.testing.edit_fakes import FRAMES, FakeModel, install

KIP_FT = 4.4482216152605 * 0.3048
KIP_PER_IN = 4.4482216152605 / 0.0254
ONES = [1.0] * 8


def _model(stories: bool) -> StructuralModel:
    nodes = [Node(id=str(i + 1), x=x, y=0.0, z=z) for i, (x, z) in enumerate(
        [(0.0, 0.0), (6.0, 0.0), (0.0, 3.0), (6.0, 3.0), (0.0, 6.0), (6.0, 6.0)])]
    ends = {"C1": ("1", "3"), "C2": ("2", "4"), "C3": ("3", "5"), "C4": ("4", "6"), "B1": ("3", "4"), "B2": ("5", "6")}
    return StructuralModel(
        nodes=nodes, materials=[ConcreteMaterial(id="C30", name="C30", E=25e6, nu=0.2, unit_weight=24.0, fc=30000.0)],
        sections=[RectangularSection(id="R40", name="R40", material_id="C30", b=0.4, h=0.4)],
        elements=[BeamElement(id=n, start_node=i, end_node=j, section_id="R40") for n, (i, j) in ends.items()],
        supports=[Support.fixed("1"), Support.fixed("2")], base_elevation=0.0 if stories else None,
        stories=[Story(name="Z2", elevation=3.0), Story(name="Z3", elevation=6.0)] if stories else [],
    )


def _project(model: FakeModel, program: str = "SAP2000", stories: bool = True) -> Project:
    rr = ModelReadReport(program=program, units="kN, m, C", model_file=str(model.folder / model.name),
                         object_labels={"frame": {n: ProgramObjectLabel(label=n) for n in FRAMES}})
    project = Project(units="kN, m", model=_model(stories))
    project.read_report = rr
    return project


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: Any) -> FakeModel:
    model = FakeModel(tmp_path / "model", present=5)  # the engineer works in kN, mm; the model was read in kN, m
    install(monkeypatch, model)
    return model


@pytest.fixture
def etabs(tmp_path: Path, monkeypatch: Any) -> FakeModel:
    model = FakeModel(tmp_path / "etabs", name="frame.EDB", text_suffix=".$et", present=5)
    install(monkeypatch, model)
    return model


def _propose(fake: FakeModel, program: str = "SAP2000", **kwargs: Any) -> Any:
    result = propose_frame_edit(_project(fake, program), **kwargs)
    assert result.ok, result.error
    return result.data["change_list"]


def _refused(fake: FakeModel, program: str = "SAP2000", stories: bool = True, **kwargs: Any) -> str:
    result = propose_frame_edit(_project(fake, program, stories), **kwargs)
    assert not result.ok and result.error.error_type in ("edit_refused", "csi_attach_or_read_failure"), result
    return result.error.message


def _apply(session: EditSession, cl: Any) -> Any:
    cl = session.register(cl)
    session.confirm(cl.id, cl.digest, "gui")
    return session.apply(cl.id)


def _undo(fake: FakeModel, session: EditSession, program: str = "SAP2000") -> Any:
    result = propose_undo(_project(fake, program))
    assert result.ok, result.error
    return _apply(session, result.data["change_list"])


def _rows(cl: Any) -> List[tuple]:
    return [(r.edit_kind, r.target.name, r.old_value, r.new_value) for r in cl.rows]


# ── sections ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_section_of_a_group_on_a_locked_model_with_its_undo(fake: FakeModel) -> None:
    cl = _propose(fake, selection={"group": "G1"}, section="R50")
    plain = ("R40 (section R40: all 1; effective: all 1)", "R50 (section R50: all 1; effective: all 1)")
    assert _rows(cl) == [("frame_section", "C1", *plain), ("frame_section", "C2", *plain)]  # no point 5
    assert cl.rows[0].old_state == {"section": "R40", "auto_select": ""} and cl.units == "kN, m, C"
    assert cl.side_effects.unlock and sorted(cl.side_effects.results_deleted) == ["DEAD", "EQX", "MODAL", "RSX"]
    assert fake.changes == [] and fake.present == 5  # the proposal changed nothing
    session = EditSession()
    entry = _apply(session, cl)
    assert entry.status == "applied", entry.messages
    assert fake.changes == [("File.Save", ""), ("SetModelIsLocked", False), ("SetSection", "C1", "R50"),
                            ("SetSection", "C2", "R50")]
    assert [o.read_back for o in entry.rows] == [{"section": "R50", "auto_select": ""}] * 2
    undo = _undo(fake, session)
    assert undo.status == "applied" and [fake.frames[n]["section"] for n in ("C1", "C2")] == ["R40", "R40"]
    assert load_log(fake.folder / fake.name).entries[0].undone_by == undo.change_list.id


def test_section_refusals(fake: FakeModel) -> None:
    assert "no frame section 'R99'" in _refused(fake, selection={"group": "G1"}, section="R99")
    assert "no group 'G9'" in _refused(fake, selection={"group": "G9"}, section="R50")
    assert "has no frame objects" in _refused(fake, selection={"group": "EMPTY"}, section="R50")
    assert "No frame object named ['X9']" in _refused(fake, selection={"frames": ["C1", "X9"]}, section="R50")
    assert "hold these values already" in _refused(fake, selection={"frames": ["C1"]}, section="R40")
    fake.frames["C2"]["auto"] = "AUTO1"
    assert "auto select list 'AUTO1'" in _refused(fake, selection={"group": "G1"}, section="R50")
    assert "at least one of" in _refused(fake, selection={"group": "G1"})
    for bad in ({"frames": ["C1"], "group": "G1"}, {"group": "G1", "members": ["column"]}, {"story": "Z2"},
                {"story": "Z2", "members": ["girder"]}, {"frames": []}, {"names": ["C1"]}):
        assert "selection" in _refused(fake, selection=bad, section="R50") or "members" in _refused(
            fake, selection=bad, section="R50")
    assert fake.changes == []


# ── stories ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_etabs_story_with_the_column_and_beam_filter(etabs: FakeModel) -> None:
    cl = _propose(etabs, "ETABS", selection={"story": "Story1", "members": ["column"]}, section="R50")
    assert [(r.target.name, r.target.label, r.target.story) for r in cl.rows] == [("C1", "C1", "Story1"),
                                                                                ("C2", "C2", "Story1")]
    assert "orientation beam are left out" in cl.notes[0]
    cl = _propose(etabs, "ETABS", selection={"story": "Story2", "members": ["beam"]}, section="B35")
    assert [(r.target.name, r.target.label, r.target.story) for r in cl.rows] == [("B2", "B1", "Story2")]
    assert "no story 'Story9'" in _refused(etabs, "ETABS", selection={"story": "Story9", "members": ["beam"]},
                                           section="B35")


def test_sap2000_story_from_the_levels_of_the_read_model(fake: FakeModel) -> None:
    cl = _propose(fake, selection={"story": "Z2", "members": ["column", "beam"]}, modifiers={"i33": 0.35})
    assert [r.target.name for r in cl.rows] == ["C1", "C2", "B1"]  # columns from z = 0, the beam at z = 3
    assert "level at 3 of the read model" in cl.notes[0]
    cl = _propose(fake, selection={"story": "Z3", "members": ["column"]}, modifiers={"i33": 0.35})
    assert [r.target.name for r in cl.rows] == ["C3", "C4"]
    assert "no level 'Story1'" in _refused(fake, selection={"story": "Story1", "members": ["beam"]}, section="B35")
    assert _refused(fake, stories=False, selection={"story": "Z2", "members": ["beam"]}, section="B35") == (
        "SAP2000 has no stories; use a group or names.")


# ── modifiers ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_modifiers_rows_apply_and_the_all_ones_undo(fake: FakeModel) -> None:
    cracked = [1.0, 1.0, 1.0, 1.0, 0.7, 0.7, 1.0, 1.0]
    fake.frames["C3"]["mods"] = list(cracked)  # holds the new values already
    fake.frames["C4"]["mods"] = [1.0, 1.0, 1.0, 0.1, 1.0, 1.0, 1.0, 1.0]
    cl = _propose(fake, selection={"frames": ["C1", "C3", "C4"]}, modifiers={"i22": 0.7, "i33": 0.7})
    old, new = ("i22 1, i33 1 (section R40: i22 1, i33 1; effective: i22 1, i33 1)",
                "i22 0.7, i33 0.7 (section R40: i22 1, i33 1; effective: i22 0.7, i33 0.7)")
    assert _rows(cl) == [("frame_modifiers", "C1", old, new), ("frame_modifiers", "C4", old, new)]
    assert cl.rows[1].new_state == {"modifiers": [1.0, 1.0, 1.0, 0.1, 0.7, 0.7, 1.0, 1.0]}  # torsion kept
    assert "1 of the 3 selected frames hold the new values already" in cl.notes[1]
    session = EditSession()
    assert _apply(session, cl).status == "applied"
    assert fake.frames["C1"]["mods"] == cracked
    undo = _undo(fake, session)
    assert undo.status == "applied"
    # C1 had no assignment (all ones): deleted, not set to ones; C4 set back to its old values
    assert ("DeleteModifiers", "C1", None) in fake.changes and fake.frames["C1"]["mods"] is None
    assert fake.frames["C4"]["mods"] == [1.0, 1.0, 1.0, 0.1, 1.0, 1.0, 1.0, 1.0]


def test_modifier_refusals(fake: FakeModel) -> None:
    assert "finite number of zero or more" in _refused(fake, selection={"frames": ["C1"]}, modifiers={"i33": -0.35})
    assert "Unknown modifiers ['I3']" in _refused(fake, selection={"frames": ["C1"]}, modifiers={"I3": 0.35})


# ── releases ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_unstable_releases_refused_before_the_list_is_made(fake: FakeModel) -> None:
    message = _refused(fake, selection={"frames": ["B1"]}, releases={"i_end": ["R3", "U2"], "j_end": ["R3"]})
    assert "R3 released at both ends and U2" in message and "SetReleases_{Frame_Object}.htm" in message
    assert "springs apply only to released" in _refused(
        fake, selection={"frames": ["B1"]}, releases={"i_end": [], "j_end": ["R3"], "i_fixity": {"R3": 10.0}})
    assert "positive number" in _refused(
        fake, selection={"frames": ["B1"]}, releases={"i_end": ["R3"], "j_end": [], "i_fixity": {"R3": 0.0}})
    assert "needs 'j_end'" in _refused(fake, selection={"frames": ["B1"]}, releases={"i_end": ["R3"]})
    assert fake.changes == []


def test_releases_with_a_spring_in_other_units_apply_and_undo(fake: FakeModel) -> None:
    cl = _propose(fake, selection={"frames": ["B1"]},
                  releases={"i_end": ["R3", "U3"], "j_end": ["R3"], "i_fixity": {"R3": 1000.0, "U3": 2.0},
                            "force_unit": "kip", "length_unit": "in"})
    (row,) = cl.rows
    new = row.new_state
    assert new["i"] == [False, False, True, False, False, True] and new["j"] == [False] * 5 + [True]
    assert new["i_fixity"][5] == pytest.approx(1000.0 * 4.4482216152605 * 0.0254, rel=1e-12)  # kip·in -> kN·m
    assert new["i_fixity"][2] == pytest.approx(2.0 * KIP_PER_IN, rel=1e-12)  # kip/in -> kN/m
    assert row.unit == "kN/m for U, kN·m/rad for R" and row.old_value == "I: none; J: none"
    assert row.new_value.startswith("I: U3 (spring 350.3), R3 (spring 113)")
    session = EditSession()
    assert _apply(session, cl).status == "applied"
    assert fake.frames["B1"]["sv"][5] == pytest.approx(1000.0 * 4.4482216152605 * 0.0254, rel=1e-12)
    assert _undo(fake, session).status == "applied"
    assert fake.frames["B1"]["ii"] == [False] * 6 and fake.frames["B1"]["sv"] == [0.0] * 6
    cl = _propose(fake, selection={"frames": ["B2"]},
                  releases={"i_end": ["R3"], "j_end": [], "i_fixity": {"R3": 10.0}, "force_unit": "kip",
                            "length_unit": "ft"})
    assert cl.rows[0].new_state["i_fixity"][5] == pytest.approx(10.0 * KIP_FT, rel=1e-12)


# ── several kinds and many frames in one list ─────────────────────────────────────────────────────────────────────

def test_section_and_modifiers_rows_per_frame_and_a_failed_row_rolls_back(fake: FakeModel) -> None:
    fake.locked = False
    cl = _propose(fake, selection={"frames": ["C1", "C2"]}, section="R50", modifiers={"i33": 0.7})
    assert [(r.edit_kind, r.target.name) for r in cl.rows] == [
        ("frame_section", "C1"), ("frame_modifiers", "C1"), ("frame_section", "C2"), ("frame_modifiers", "C2")]
    assert not cl.side_effects.unlock
    fake.com_errors = {"SetSection": {2}}  # the program shows a dialog at the second section
    entry = _apply(EditSession(), cl)
    assert entry.status == "rolled_back"
    assert [o.status for o in entry.rows] == ["restored", "restored", "restored", "not_applied"]
    assert fake.frames["C1"]["section"] == "R40" and fake.frames["C1"]["mods"] is None


def test_apply_refused_when_a_frame_changed_after_the_proposal(fake: FakeModel) -> None:
    session = EditSession()
    cl = session.register(_propose(fake, selection={"group": "G1"}, section="R50"))
    session.confirm(cl.id, cl.digest, "gui")
    fake.frames["C2"]["section"] = "B30"  # the engineer changed it in the program
    with pytest.raises(Exception, match="changed after change list"):
        session.apply(cl.id)
    assert fake.changes == []


# ── section modifiers and refusals of the selection (E2 fixes, 2 December 2026) ───────────────────────────────────

def test_rows_show_the_section_modifiers_and_the_effective_product(fake: FakeModel) -> None:
    """SAP2000 and ETABS multiply object and section modifiers (CSI Analysis Reference Manual §7.8, p. 7-18): a section
    I33 modifier of 0.35 and an object I33 modifier of 0.35 give 0.35 x 0.35 = 0.1225."""
    fake.section_mods["R40"] = [1.0, 1.0, 1.0, 1.0, 1.0, 0.35, 1.0, 1.0]
    cl = _propose(fake, selection={"frames": ["C1"]}, modifiers={"i33": 0.35})
    (row,) = cl.rows
    assert row.old_value == "i33 1 (section R40: i33 0.35; effective: i33 0.35)"
    assert row.new_value == "i33 0.35 (section R40: i33 0.35; effective: i33 0.1225)"
    note = [n for n in cl.notes if "multiply" in n]
    assert len(note) == 1 and "p. 7-18" in note[0]
    assert "frame C1 with section R40: i33 0.35 (object) x 0.35 (section) = 0.1225 (effective)" in note[0]
    assert row.new_state == {"modifiers": [1.0] * 5 + [0.35, 1.0, 1.0]}  # the object value; the product is shown only
    assert _apply(EditSession(), cl).status == "applied" and fake.frames["C1"]["mods"][5] == 0.35
    cl = _propose(fake, selection={"frames": ["C1"]}, section="R50")  # object i33 0.35 now; R50 has no modifiers
    assert cl.rows[0].old_value == "R40 (section R40: i33 0.35; effective: i33 0.1225)"
    assert cl.rows[0].new_value == "R50 (section R50: i33 1; effective: i33 0.35)"
    # R50 has no modifier other than 1; the old section R40 has, so the note gives its example
    assert any("i33 0.35 (object) x 0.35 (section) = 0.1225 (effective)" in n for n in cl.notes)


def test_no_note_when_every_section_modifier_is_one(fake: FakeModel) -> None:
    cl = _propose(fake, selection={"frames": ["C1"]}, modifiers={"i33": 0.35})
    assert not any("multiply" in n for n in cl.notes)


def _edit_refused(model: FakeModel, program: str, selection: Dict[str, Any]) -> str:
    result = propose_frame_edit(_project(model, program), selection=selection, section="R50")
    assert not result.ok and result.error.error_type == "edit_refused", result.error
    return result.error.message


def test_unknown_group_is_an_edit_refusal(fake: FakeModel) -> None:
    assert "no group 'G9'" in _edit_refused(fake, "SAP2000", {"group": "G9"})


def test_unknown_etabs_story_is_an_edit_refusal(etabs: FakeModel) -> None:
    assert "no story 'Story9'" in _edit_refused(etabs, "ETABS", {"story": "Story9", "members": ["beam"]})
