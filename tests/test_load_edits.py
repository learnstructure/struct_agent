"""
Offline tests of load, case, and combination edits (MODEL_EDITS_PLAN.md E3) with the fake program of
``struct_agent.testing.edit_fakes`` and ``edit_fakes_loads`` (the behaviour probed in SAP2000 27.1.0 and ETABS 23.3.2).

The fake model has the load patterns DEAD and EQX, the linear static cases DEAD and EQX (each with its own pattern
times 1), the modal case MODAL, and the response spectrum case RSX. Hand values: 1 kip/ft = 4.4482216152605 kN /
0.3048 m = 14.59390293720636 kN/m, so 0.5 kip/ft = 7.29695146860318 kN/m; the realistic range of a line load is
0.001 to 100 kip/ft = 0.0145939 to 1459.39 kN/m.
"""

from __future__ import annotations

import typing
from pathlib import Path
from typing import Any, Callable, Dict

import pytest

from struct_core import EditTarget
from struct_core.model_edit import EditKind
from struct_agent.edits import EditRefused, EditSession, load_log
from struct_agent.edits.kinds import KINDS
from struct_agent.tools import propose_combination_edit, propose_load_edit, propose_undo

from struct_agent.testing.edit_fakes import FakeModel, install
from test_frame_edits import _apply, _project, _undo

KIP_PER_FT = 4.4482216152605 / 0.3048
NO_PATTERN = {"pattern": None, "linear_static_case": None}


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


def _load(model: FakeModel, program: str = "SAP2000", **kwargs: Any) -> Any:
    result = propose_load_edit(_project(model, program), **kwargs)
    assert result.ok, result.error
    return result.data["change_list"]


def _combo(model: FakeModel, program: str = "SAP2000", **kwargs: Any) -> Any:
    result = propose_combination_edit(_project(model, program), **kwargs)
    assert result.ok, result.error
    return result.data["change_list"]


def _refused(tool: Callable[..., Any], model: FakeModel, program: str = "SAP2000", **kwargs: Any) -> str:
    result = tool(_project(model, program), **kwargs)
    assert not result.ok and result.error.error_type == "edit_refused", result
    return result.error.message


def _undo_refused(model: FakeModel, program: str = "SAP2000") -> str:
    return _refused(propose_undo, model, program)


SDL = {"name": "SDL", "pattern_type": "Super Dead", "self_weight_multiplier": 0.0, "add_load_case": True}


def test_every_edit_kind_has_program_calls() -> None:
    assert set(KINDS) == set(typing.get_args(EditKind))


# ── load pattern ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_pattern_with_its_case_on_a_locked_model_and_the_undo(fake: FakeModel) -> None:
    cl = _load(fake, add_pattern=SDL)
    (row,) = cl.rows
    assert row.edit_kind == "load_pattern" and row.old_state == NO_PATTERN
    assert row.new_state == {"pattern": {"pattern_type": 2, "self_weight_multiplier": 0.0},
                             "linear_static_case": {"case_type": "LinearStatic", "loads": [
                                 {"load_type": "Load", "name": "SDL", "scale_factor": 1.0}]}}
    assert cl.side_effects.unlock and fake.changes == []
    session = EditSession()
    entry = _apply(session, cl)
    assert entry.status == "applied", entry.messages
    assert ("LoadPatterns.Add", "SDL", 2, 0.0, True) in fake.changes
    assert fake.patterns["SDL"] == (2, 0.0) and fake.static["SDL"] == [("Load", "SDL", 1.0)]
    undo = _undo(fake, session)
    assert undo.status == "applied", undo.messages
    assert "SDL" not in fake.patterns and "SDL" not in fake.case_types
    calls = [c[0] for c in fake.changes]
    assert calls.index("LoadCases.Delete") < calls.index("LoadPatterns.Delete")
    assert any("deleting it" in n for n in undo.change_list.notes)


def test_pattern_without_a_case_keeps_the_case_of_the_same_name(fake: FakeModel) -> None:
    cl = _load(fake, add_pattern={"name": "MODAL", "pattern_type": "Other", "self_weight_multiplier": 0.0,
                                  "add_load_case": False})
    case = {"case_type": "Modal", "loads": None}
    assert cl.rows[0].old_state == {"pattern": None, "linear_static_case": case}
    session = EditSession()
    assert _apply(session, cl).status == "applied" and ("LoadPatterns.Add", "MODAL", 8, 0.0, False) in fake.changes
    assert _undo(fake, session).status == "applied"
    assert "MODAL" not in fake.patterns and fake.case_types["MODAL"] == "Modal"


def test_pattern_refusals(fake: FakeModel) -> None:
    def refused(**pattern: Any) -> str:
        return _refused(propose_load_edit, fake, add_pattern={**SDL, **pattern})

    assert "load pattern 'DEAD' already" in refused(name="dead")
    assert "case or combination 'MODAL'" in refused(name="modal")
    assert "is not one of" in refused(pattern_type="Seismic")
    assert "zero or more" in refused(self_weight_multiplier=-1.0)
    assert "needs ['add_load_case']" in _refused(propose_load_edit, fake, add_pattern={
        k: v for k, v in SDL.items() if k != "add_load_case"})
    assert "exactly one of" in _refused(propose_load_edit, fake, add_pattern=SDL, case_loads={"case": "DEAD"})
    assert fake.changes == []


USERS: Dict[str, Callable[[FakeModel], Any]] = {
    "combination 'U'": lambda f: f.combos.update({"U": {"type": 0, "terms": [(0, "SDL", 1.0)]}}),
    "the loads of case 'DEAD'": lambda f: f.static["DEAD"].append(("Load", "SDL", 0.5)),
    "the loads of case 'MODAL'": lambda f: f.modal_loads.append("SDL"),
    "case 'TH1' of type LinearHistory, whose loads are not read": lambda f: (
        f.case_types.update({"TH1": "LinearHistory"}), f.status.update({"TH1": 1})),
    "table 'Frame Loads - Distributed' (1 object: C1)": lambda f: f.dist.append(
        {"frame": "C1", "pattern": "SDL", "type": 1, "csys": "GLOBAL", "dir": 10, "rd1": 0.0, "rd2": 1.0, "v1": 1.0,
         "v2": 1.0}),
    "table 'Frame Loads - Point' (1 object: B1)": lambda f: f.point_loads.append(("B1", "SDL")),
    "table 'Frame Loads - Gravity' (1 object: C1)": lambda f: f.frame_gravity.append(("C1", "SDL")),
    "table 'Joint Loads - Force' (1 object: 3)": lambda f: f.joint_loads.append(("3", "SDL")),
    "table 'Joint Loads - Ground Displacement' (1 object: 3)": lambda f: f.joint_displ.append(("3", "SDL")),
    "table 'Area Loads - Uniform' (1 object: A1)": lambda f: (f.areas.append("A1"), f.area_loads.append(("A1", "SDL"))),
    "table 'Area Loads - Uniform To Frame' (1 object: A1)": lambda f: (
        f.areas.append("A1"), f.area_to_frame.append(("A1", "SDL"))),
    "table 'Load Pattern Definitions' (1 object: NOT1)": lambda f: (
        f.patterns.update({"NOT1": (12, 0.0)}), f.notional.append(("NOT1", "SDL"))),
    "mass source 'MSSSRC1'": lambda f: f.mass_sources.update({"MSSSRC1": ["SDL"]}),
}


@pytest.mark.parametrize("user", sorted(USERS))
def test_undo_of_an_added_pattern_refused_while_something_names_it(fake: FakeModel, user: str) -> None:
    session = EditSession()
    assert _apply(session, _load(fake, add_pattern=SDL)).status == "applied"
    USERS[user](fake)
    before = list(fake.changes)
    message = _undo_refused(fake)
    assert user in message and "would delete load pattern 'SDL'" in message
    assert fake.changes == before
    assert fake.selected_patterns == ["DEAD"]


def test_etabs_tables_notional_load_sets_and_pdelta_name_the_pattern(etabs: FakeModel) -> None:
    session = EditSession()
    assert _apply(session, _load(etabs, "ETABS", add_pattern=SDL)).status == "applied"
    etabs.mass_sources["MsSrc1"] = ["SDL"]
    assert "mass source 'MsSrc1'" in _undo_refused(etabs, "ETABS")
    etabs.mass_sources["MsSrc1"] = []
    etabs.notional.append(("NL_SDL", "SDL"))
    assert "Load Pattern Definitions - Auto Notional Loads" in _undo_refused(etabs, "ETABS")
    etabs.notional.clear()
    etabs.shell_load_sets.append(("SET1", "SDL"))
    assert "Shell Uniform Load Sets" in _undo_refused(etabs, "ETABS") and "SET1" in _undo_refused(etabs, "ETABS")
    etabs.shell_load_sets.clear()
    etabs.pdelta_patterns.append("SDL")
    assert "P-Delta Option Definition" in _undo_refused(etabs, "ETABS")
    etabs.pdelta_patterns.clear()
    assert _undo(etabs, session, "ETABS").status == "applied" and "SDL" not in etabs.patterns


def test_unread_places_refuse_pattern_undo(fake: FakeModel) -> None:
    session = EditSession()
    assert _apply(session, _load(fake, add_pattern=SDL)).status == "applied"
    fake.extra_tables["Area Loads - Wind Pressure Coefficients"] = (["Area", "LoadPat"], [["A1", "DEAD"]])
    fake.unreadable_fields.add("Area Loads - Wind Pressure Coefficients")
    assert "Area Loads - Wind Pressure Coefficients', whose fields were not read" in _undo_refused(fake)
    fake.unreadable_fields.clear()

    fake.unreadable_rows.add("Area Loads - Wind Pressure Coefficients")
    assert "Area Loads - Wind Pressure Coefficients', whose rows were not read" in _undo_refused(fake)
    fake.unreadable_rows.clear()

    fake.omit_pattern_field.add("Area Loads - Wind Pressure Coefficients")
    assert "omit pattern field LoadPat" in _undo_refused(fake)
    fake.omit_pattern_field.clear()
    fake.extra_tables.clear()

    fake.fail_get_selected_patterns = True
    assert "GetLoadPatternsSelectedForDisplay failed" in _undo_refused(fake)
    assert fake.selected_patterns == ["DEAD"]
    fake.fail_get_selected_patterns = False

    fake.fail_select_patterns = True
    assert "SetLoadPatternsSelectedForDisplay failed" in _undo_refused(fake)
    assert fake.selected_patterns == ["DEAD"]
    fake.fail_select_patterns = False
    assert _undo(fake, session).status == "applied"


def test_a_user_added_after_the_undo_was_proposed_refuses_the_apply(fake: FakeModel) -> None:
    session = EditSession()
    assert _apply(session, _load(fake, add_pattern=SDL)).status == "applied"
    undo = propose_undo(_project(fake)).data["change_list"]
    undo = session.register(undo)
    session.confirm(undo.id, undo.digest, "gui")
    fake.combos["U"] = {"type": 0, "terms": [(0, "SDL", 1.0)]}
    before = list(fake.changes)
    with pytest.raises(EditRefused, match="combination 'U' name it now"):
        session.apply(undo.id)
    assert fake.changes == before and "SDL" in fake.patterns


# ── frame distributed loads ──────────────────────────────────────────────────────────────────────────────────────

def _dist(frame: str, pattern: str, rd1: float, rd2: float, v1: float, v2: float) -> Dict[str, Any]:
    return {"frame": frame, "pattern": pattern, "type": 1, "csys": "GLOBAL", "dir": 10, "rd1": rd1, "rd2": rd2,
            "v1": v1, "v2": v2}


def test_frame_loads_replace_those_of_the_pattern_and_the_undo_sets_them_again(fake: FakeModel) -> None:
    fake.dist = [_dist("C1", "DEAD", 0.0, 0.5, 5.0, 5.0), _dist("C1", "DEAD", 0.5, 1.0, 5.0, 8.0),
                 _dist("C1", "EQX", 0.0, 1.0, 2.0, 2.0)]
    cl = _load(fake, frame_loads={"selection": {"group": "G1"}, "pattern": "DEAD", "direction": "gravity",
                                  "value": 0.5, "force_unit": "kip", "length_unit": "ft"})
    assert [(r.target.name, r.target.load_pattern) for r in cl.rows] == [("C1", "DEAD"), ("C2", "DEAD")]
    old = cl.rows[0].old_state["loads"]  # in the list's units (kN, m), read while the engineer works in kN, mm
    assert [(x["rd1"], x["rd2"], x["val1"], x["val2"]) for x in old] == [(0.0, 0.5, 5.0, 5.0), (0.5, 1.0, 5.0, 8.0)]
    assert cl.rows[1].old_state == {"loads": []} and cl.rows[0].unit == "kN/m"
    (new,) = cl.rows[0].new_state["loads"]
    assert new["val1"] == new["val2"] == pytest.approx(0.5 * KIP_PER_FT, rel=1e-12)
    assert (new["csys"], new["direction"], new["rd1"], new["rd2"], new["load_type"]) == ("GLOBAL", 10, 0.0, 1.0, 1)
    assert cl.rows[0].old_value == ("force gravity 5 from 0 to 0.5 of the length; force gravity 5 to 8 from 0.5 to 1 "
                                    "of the length")
    session = EditSession()
    assert _apply(session, cl).status == "applied"
    assert [x["v1"] for x in fake.dist if x["frame"] == "C1" and x["pattern"] == "DEAD"] == [
        pytest.approx(0.5 * KIP_PER_FT, rel=1e-12)]
    assert _undo(fake, session).status == "applied"
    assert sorted((x["frame"], x["pattern"], x["rd1"], x["v2"]) for x in fake.dist) == [
        ("C1", "DEAD", 0.0, 5.0), ("C1", "DEAD", 0.5, 8.0), ("C1", "EQX", 0.0, 2.0)]


def test_etabs_frame_loads_read_back_in_the_global_system_as_etabs_names_it(etabs: FakeModel) -> None:
    cl = _load(etabs, "ETABS", frame_loads={"selection": {"frames": ["B1"]}, "pattern": "DEAD", "direction": "X",
                                            "values": [0.0, 3.0], "relative_distances": [0.25, 0.75]})
    (row,) = cl.rows
    assert row.new_state["loads"][0]["csys"] == "Global" and row.target.label == "B1"
    assert _apply(EditSession(), cl).status == "applied"


def test_frame_load_refusals(fake: FakeModel) -> None:
    def refused(**loads: Any) -> str:
        request = {"selection": {"frames": ["B1"]}, "pattern": "DEAD", "direction": "gravity", "value": 10.0}
        return _refused(propose_load_edit, fake, frame_loads={**request, **loads})

    assert "outside realistic bounds" in refused(value=2000.0)  # above 100 kip/ft = 1459 kN/m
    assert "outside realistic bounds" in refused(value=0.01)    # below 0.001 kip/ft = 0.0146 kN/m
    assert "Z and projected Z are left out" in refused(direction="Z")
    assert "no load pattern 'LIVE'" in refused(pattern="LIVE")
    assert "exactly one of 'value'" in refused(values=[1.0, 2.0])
    assert "needs 'relative_distances'" in _refused(propose_load_edit, fake, frame_loads={
        "selection": {"frames": ["B1"]}, "pattern": "DEAD", "direction": "gravity", "values": [1.0, 2.0]})
    assert "0 <= start < end <= 1" in _refused(propose_load_edit, fake, frame_loads={
        "selection": {"frames": ["B1"]}, "pattern": "DEAD", "direction": "gravity", "values": [1.0, 2.0],
        "relative_distances": [0.5, 0.2]})
    assert "not both zero" in refused(value=0.0)
    fake.dist = [{**_dist("B1", "DEAD", 0.0, 1.0, 10.0, 10.0)}]
    assert "hold this load of pattern 'DEAD' already" in refused()
    assert fake.changes == []


# ── static case loads ────────────────────────────────────────────────────────────────────────────────────────────

def test_case_loads_set_and_added_with_the_complete_list_and_the_undo(fake: FakeModel) -> None:
    cl = _load(fake, case_loads={"case": "DEAD", "loads": [{"pattern": "EQX", "scale_factor": 0.5},
                                                           {"pattern": "DEAD", "scale_factor": 1.1}]})
    (row,) = cl.rows
    assert row.old_value == "Load DEAD x 1" and row.new_value == "Load DEAD x 1.1, Load EQX x 0.5"
    session = EditSession()
    assert _apply(session, cl).status == "applied"
    assert ("StaticLinear.SetLoads", "DEAD", ["DEAD", "EQX"], [1.1, 0.5]) in fake.changes
    assert _undo(fake, session).status == "applied" and fake.static["DEAD"] == [("Load", "DEAD", 1.0)]


def test_case_load_refusals(fake: FakeModel) -> None:
    def refused(case: str = "DEAD", pattern: str = "EQX", sf: float = 0.5) -> str:
        return _refused(propose_load_edit, fake, case_loads={"case": case, "loads": [{"pattern": pattern,
                                                                                       "scale_factor": sf}]})

    assert "is ResponseSpectrum, not a linear static case" in refused(case="RSX")
    assert "no analysis case 'NOPE'" in refused(case="NOPE")
    assert "no load pattern 'NOPE'" in refused(pattern="NOPE")
    assert "other than zero" in refused(sf=0.0)
    assert "holds these loads already" in refused(pattern="DEAD", sf=1.0)
    fake.static["EQX"] = []
    assert "has no loads" in refused(case="EQX")
    assert fake.changes == []


# ── combinations ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_added_combination_and_its_undo(fake: FakeModel) -> None:
    cl = _combo(fake, combination="U1", combo_type="Linear Additive",
                terms=[{"kind": "case", "name": "DEAD", "scale_factor": 1.4}])
    (row,) = cl.rows
    assert row.old_state == {"combination": None} and row.new_value == "Linear Additive: 1.4 DEAD"
    session = EditSession()
    assert _apply(session, cl).status == "applied"
    assert fake.combos["U1"] == {"type": 0, "terms": [(0, "DEAD", 1.4)]}
    assert _undo(fake, session).status == "applied" and "U1" not in fake.combos


def test_changed_and_added_terms_and_their_undo(fake: FakeModel) -> None:
    fake.combos["U2"] = {"type": 0, "terms": [(0, "DEAD", 1.2), (0, "EQX", 1.0)]}
    cl = _combo(fake, combination="U2", terms=[{"kind": "case", "name": "EQX", "scale_factor": 1.6},
                                               {"kind": "case", "name": "RSX", "scale_factor": 1.0}])
    assert cl.rows[0].new_value == "Linear Additive: 1.2 DEAD + 1.6 EQX + 1 RSX"
    session = EditSession()
    assert _apply(session, cl).status == "applied"
    assert fake.combos["U2"]["terms"] == [(0, "DEAD", 1.2), (0, "EQX", 1.6), (0, "RSX", 1.0)]
    undo = _undo(fake, session)
    assert undo.status == "applied" and fake.combos["U2"]["terms"] == [(0, "DEAD", 1.2), (0, "EQX", 1.0)]
    assert ("RespCombo.DeleteCase", "U2", 0, "RSX") in fake.changes
    assert not any("deleting it" in n for n in undo.change_list.notes)  # a term change deletes no combination


@pytest.mark.parametrize("program", ["SAP2000", "ETABS"])
def test_undo_of_an_added_combination_refused_while_named(tmp_path: Path, monkeypatch: Any, program: str) -> None:
    model = FakeModel(tmp_path / "m", name="frame.sdb" if program == "SAP2000" else "frame.EDB",
                      text_suffix=".$2k" if program == "SAP2000" else ".$et", present=5)
    install(monkeypatch, model)
    session = EditSession()
    cl = _combo(model, program, combination="U1", combo_type="Envelope",
                terms=[{"kind": "case", "name": "DEAD", "scale_factor": 1.0}])
    assert _apply(session, cl).status == "applied"
    model.combos["U3"] = {"type": 0, "terms": [(1, "U1", 1.0)]}
    assert "combination 'U3'" in _undo_refused(model, program)
    del model.combos["U3"]
    design = "DesignConcrete.GetComboStrength" if program == "SAP2000" else "Concrete Frame Design Load Combination Data"
    model.design[design] = ["U1"]
    assert f"design combinations ({design})" in _undo_refused(model, program)
    model.design[design] = []
    assert _undo(model, session, program).status == "applied" and "U1" not in model.combos


def test_combination_refusals(fake: FakeModel) -> None:
    fake.combos["U2"] = {"type": 0, "terms": [(0, "DEAD", 1.2)]}
    dead = [{"kind": "case", "name": "DEAD", "scale_factor": 1.4}]

    def refused(**kwargs: Any) -> str:
        return _refused(propose_combination_edit, fake, **kwargs)

    assert "its type is not changed" in refused(combination="U2", combo_type="Envelope", terms=dead)
    assert "needs combo_type" in refused(combination="U9", terms=dead)
    assert "case or combination 'DEAD'" in refused(combination="dead", combo_type="SRSS", terms=dead)
    assert "no case 'NOPE'" in refused(combination="U9", combo_type="SRSS",
                                       terms=[{"kind": "case", "name": "NOPE", "scale_factor": 1.0}])
    assert "no combination 'U2' (another than 'U2')" in refused(
        combination="U2", terms=[{"kind": "combination", "name": "U2", "scale_factor": 1.0}])
    assert "Term kind 'pattern'" in refused(combination="U9", combo_type="SRSS",
                                            terms=[{"kind": "pattern", "name": "DEAD", "scale_factor": 1.0}])
    assert "other than zero" in refused(combination="U2", terms=[{"kind": "case", "name": "EQX", "scale_factor": 0}])
    assert "given twice" in refused(combination="U2", terms=dead + dead)
    assert "holds these terms already" in refused(combination="U2", terms=[
        {"kind": "case", "name": "DEAD", "scale_factor": 1.2}])
    assert fake.changes == []


def test_log_entry_of_a_frame_load_edit_names_the_pattern(fake: FakeModel) -> None:
    cl = _load(fake, frame_loads={"selection": {"frames": ["B1"]}, "pattern": "EQX", "direction": "X", "value": 3.0})
    assert _apply(EditSession(), cl).status == "applied"
    (entry,) = load_log(fake.folder / fake.name).entries
    assert entry.change_list.rows[0].target == EditTarget(kind="frame", name="B1", load_pattern="EQX")
