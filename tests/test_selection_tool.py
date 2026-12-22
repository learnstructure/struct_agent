"""
Offline tests of the ``select_objects`` tool (struct_gui IMPLEMENTATION_PLAN.md Phase A, item 5) on the fake program
of ``struct_agent.testing.edit_fakes``, which records every call made through the attached session. The tool may make
the model-identity reads of the edit tools (the open model must be the one read), the selection calls of
``struct_link.backends.csi.selection``, and its display call (``View.RefreshWindow`` in SAP2000, ``View.RefreshView``
in ETABS), and nothing else; the model is not changed.

Names: the SAP2000 name is the read report's label; the ETABS name is its unique name (``ProgramObjectLabel``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from struct_core import ModelReadReport, Project, ProgramObjectLabel, StructuralModel
from struct_agent.llm import AgentRunner
from struct_agent.llm.schemas import get_tool_schemas
from struct_agent.testing.edit_fakes import FakeModel, install
from struct_agent.tools import select_objects

IDENTITY_READS = {"GetModelFilename", "GetModelFilepath", "GetModelIsLocked"}
SELECTION_CALLS = {"SelectObj.ClearSelection", "SelectObj.GetSelected", "PointObj.SetSelected",
                   "FrameObj.SetSelected", "AreaObj.SetSelected"}
DISPLAY_CALLS = {"View.RefreshWindow", "View.RefreshView"}


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: Any) -> FakeModel:
    model = FakeModel(tmp_path / "model")
    model.api_calls = []
    install(monkeypatch, model)
    return model


def _project(model: FakeModel, program: str = "SAP2000", unique: bool = True) -> Project:
    if program == "SAP2000":
        labels = {"joint": {"1": ProgramObjectLabel(label="1")}, "frame": {"C1": ProgramObjectLabel(label="C1")}}
    else:
        labels = {"joint": {"1": ProgramObjectLabel(label="J1", story="Story1", unique_name="1" if unique else None)},
                  "frame": {"C3": ProgramObjectLabel(label="C1", story="Story2", unique_name="C3")}}
    rr = ModelReadReport(program=program, units="kN, m, C", model_file=str(model.folder / model.name),
                         object_labels=labels)
    project = Project(units="kN, m", model=StructuralModel())
    project.read_report = rr
    return project


def _objects(*pairs: str) -> List[Dict[str, str]]:
    return [{"kind": k, "id": i} for k, i in (p.split(":") for p in pairs)]


def test_selects_joints_and_frames_with_selection_calls_only(fake: FakeModel) -> None:
    result = select_objects(_project(fake), _objects("frame:C1", "joint:1", "load_pattern:DEAD"))
    assert result.ok, result.error
    assert fake.program_selection == [(2, "C1"), (1, "1")]
    assert result.data["selected"] == {"frame": ["C1"], "joint": ["1"]}
    assert result.data["not_selectable"] == [{"kind": "load_pattern", "id": "DEAD", "object": "load pattern DEAD"}]
    assert result.data["summary"] == ("Selected in SAP2000 (process 4242): frame C1; joint 1. Not objects that can be "
                                      "selected: load pattern DEAD.")
    assert set(fake.api_calls) <= IDENTITY_READS | SELECTION_CALLS | DISPLAY_CALLS
    assert [c for c in fake.api_calls if c in SELECTION_CALLS | DISPLAY_CALLS] == [
        "SelectObj.ClearSelection", "FrameObj.SetSelected", "PointObj.SetSelected", "View.RefreshWindow",
        "SelectObj.GetSelected"]
    assert fake.refreshed_selections == [("RefreshWindow", [(2, "C1"), (1, "1")])]  # redrawn after the selection
    assert fake.changes == [] and fake.locked  # the model, its lock, and its results are untouched


def test_etabs_objects_are_selected_by_unique_name(fake: FakeModel) -> None:
    result = select_objects(_project(fake, "ETABS"), _objects("frame:C3", "joint:1"))
    assert result.ok, result.error
    assert fake.program_selection == [(2, "C3"), (1, "1")]
    assert fake.refreshed_selections == [("RefreshView", [(2, "C3"), (1, "1")])]  # ETABS refuses RefreshWindow
    assert result.data["summary"] == ("Selected in ETABS (process 4242): frame C1 at Story2 (unique name C3); joint J1 "
                                      "at Story1 (unique name 1).")


@pytest.mark.parametrize("objects, message", [
    (_objects("load_pattern:DEAD"), "None of the objects is of a kind that can be selected (joint, frame, area); nothing was selected (load pattern DEAD)"),
    (_objects("frame:C9"), "The read model has no frame C9"),
    ([{"kind": "frame"}], "Each object is {kind, id}"),
    ([], "objects must be a non-empty list"),
])
def test_refusals_before_any_program_call(fake: FakeModel, objects: Any, message: str) -> None:
    result = select_objects(_project(fake), objects)
    assert not result.ok and result.error.error_type == "selection_refused"
    assert message in result.error.message
    assert fake.api_calls == [] and fake.program_selection == []


def test_an_etabs_object_without_unique_name_and_a_project_not_read_are_refused(fake: FakeModel) -> None:
    result = select_objects(_project(fake, "ETABS", unique=False), _objects("joint:1"))
    assert not result.ok and "no ETABS unique name for joint J1 at Story1" in result.error.message
    unread = select_objects(Project(units="kN, m", model=StructuralModel()), _objects("joint:1"))
    assert not unread.ok and "needs the model read from the program first" in unread.error.message
    assert fake.api_calls == []


def test_another_open_model_is_refused_without_selecting(fake: FakeModel) -> None:
    project = _project(fake)
    fake.name = "other.sdb"
    result = select_objects(project, _objects("joint:1"))
    assert not result.ok and "read the open model again" in result.error.message
    assert not [c for c in fake.api_calls if c in SELECTION_CALLS]


def test_the_tool_is_offered_to_the_language_model_through_the_runner(fake: FakeModel) -> None:
    (schema,) = [t["function"] for t in get_tool_schemas() if t["function"]["name"] == "select_objects"]
    assert schema["parameters"]["required"] == ["objects"]
    assert "Changes only the selection" in schema["description"]
    runner = AgentRunner()
    runner.project = _project(fake)
    result = runner.apply_tool_call("select_objects", {"objects": _objects("joint:1"), "process_id": 4242})
    assert result.ok and fake.program_selection == [(1, "1")]
    assert "`select_objects`" in runner.messages[0]["content"]
