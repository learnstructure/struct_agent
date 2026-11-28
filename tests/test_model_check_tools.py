"""Tests for struct_agent model_check tools (import_open_model offline contracts + live CSI attach)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from struct_core import (
    BeamElement,
    ConcreteMaterial,
    DroppedItem,
    LoadCase,
    Metadata,
    ModelReadReport,
    Node,
    ProgramInventory,
    ProgramLoadPattern,
    ProgramObjectLabel,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
    parse_units,
)
from struct_agent import AgentRunner, import_open_model
from struct_agent.llm.providers import BaseLLMProvider, LLMResponse
from struct_agent.llm.runner import _serialize_for_llm


def _sample_project(title: str = "open_demo") -> Project:
    mat = ConcreteMaterial(id="C4", E=518400.0, nu=0.2, fc=576.0, rho=0.004658)
    sec = RectangularSection(id="COL1", material_id="C4", b=1.5, h=1.5)
    model = StructuralModel(
        dimension="3D",
        nodes=[Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=0.0, y=0.0, z=12.0)],
        elements=[BeamElement(id="F1", start_node=1, end_node=2, section_id="COL1")],
        materials=[mat],
        sections=[sec],
        supports=[Support(node_id=1, ux=True, uy=True, uz=True, rx=True, ry=True, rz=True)],
        load_cases=[LoadCase(id="DEAD", name="DEAD", load_type="dead", include_self_weight=True)],
    )
    return Project(
        metadata=Metadata(title=title, units=parse_units("kip, ft")),
        model=model,
    )


def test_import_open_model_validation_failures():
    r1 = import_open_model("")
    assert not r1.ok and r1.error.error_type == "invalid_input"

    r2 = import_open_model("ansys")
    assert not r2.ok and r2.error.error_type == "invalid_input"

    r3 = import_open_model("sap2000", process_id=-5)
    assert not r3.ok and r3.error.error_type == "invalid_input"

    r4 = import_open_model("etabs", process_id=True)
    assert not r4.ok and r4.error.error_type == "invalid_input"


def test_import_open_model_mocked_attach_read_detach_and_runner(monkeypatch):
    calls = []
    sample_proj = _sample_project("etabs_open")
    sample_report = ModelReadReport(
        program="ETABS",
        version="23.3.2",
        units="kip, ft",
        dropped_items=[
            DroppedItem(
                kind="load",
                label="Auto seismic pattern EQ16",
                object_ids=["EQ16"],
                reason="Auto seismic pattern 'EQ16' (ASCE 7-16) was not imported.",
            )
        ],
        messages=["Auto seismic pattern 'EQ16' (ASCE 7-16) was not imported."],
        object_labels={"frame": {"F1": ProgramObjectLabel(label="C1", story="Story1")}},
        inventory=ProgramInventory(
            load_patterns=[ProgramLoadPattern(name="DEAD", program_type="Dead", self_weight_multiplier=1.0)]
        ),
    )

    class _FakeSession:
        def __init__(self):
            self.connected = False
            self.dropped_items = list(sample_report.dropped_items)
            self.messages = list(sample_report.messages)
            self.ignored_tables = []
            self.read_report = sample_report

        def attach(self, pid=None):
            calls.append(("attach", pid))
            self.connected = True

        def is_connected(self):
            return self.connected

        def read_model(self, allow_partial_import=False):
            calls.append(("read_model", allow_partial_import))
            return sample_proj

        def close(self):
            calls.append(("close", None))
            self.connected = False

    fake_sess = _FakeSession()
    monkeypatch.setattr("struct_link.registry.get_live_session", lambda prog: fake_sess)

    class _DummyProvider(BaseLLMProvider):
        def __init__(self):
            super().__init__(model="dummy")

        def generate(self, messages, tools=None, temperature=0.0):
            return LLMResponse(content="")

        def generate_stream(self, messages, tools=None, temperature=0.0):
            yield self.generate(messages)

    runner = AgentRunner(provider=_DummyProvider())
    res = runner.apply_tool_call("import_open_model", {"program": "ETABS", "process_id": 4321})
    assert res.ok
    assert calls == [("attach", 4321), ("read_model", True), ("close", None)]
    assert runner.project is sample_proj
    assert runner.read_report is sample_report
    assert res.data["n_dropped_items"] == 1
    serialized = _serialize_for_llm(res.data)
    assert serialized["read_report"]["object_label_counts"] == {"frame": 1}
    assert serialized["read_report"]["inventory_counts"]["load_patterns"] == 1
    assert serialized["read_report"]["dropped_counts_by_kind"] == {"load": 1}


@pytest.mark.live
def test_import_open_model_live_sap2000_leaves_program_running(tmp_path: Path):
    from struct_link.backends.csi.live_session import program_pids
    from struct_link.backends.csi.sap2000.live_com import Sap2000LiveSession

    owner = Sap2000LiveSession(model_dir=tmp_path / "sap_agent_live")
    owner.start()
    try:
        owner.push_project(_sample_project("sap_agent_open"))
        pid = owner._pid
        pts_before = owner._model.PointObj.Count()
        frms_before = owner._model.FrameObj.Count()

        res = import_open_model("sap2000", process_id=pid)
        assert res.ok, res.error
        assert pid in program_pids(owner.IMAGE_NAME)
        assert owner._model.PointObj.Count() == pts_before
        assert owner._model.FrameObj.Count() == frms_before
        assert isinstance(res.data["read_report"], ModelReadReport)
        assert res.data["read_report"].program == "SAP2000"
    finally:
        owner.close()


@pytest.mark.live
def test_import_open_model_live_etabs_leaves_program_running(tmp_path: Path):
    from struct_link.backends.csi.etabs.live_com import EtabsLiveSession
    from struct_link.backends.csi.live_session import program_pids

    etabs_dir = tmp_path / "etabs_agent_live"
    etabs_dir.mkdir(parents=True, exist_ok=True)
    owner = EtabsLiveSession(model_dir=etabs_dir)
    owner.start()
    try:
        proj = _sample_project("etabs_agent_open")
        proj.model.elements[0] = BeamElement(id="1", start_node=1, end_node=2, section_id="COL1")
        owner.push_project(proj)
        assert owner._model.File.Save(str(etabs_dir / "open.edb")) == 0
        pid = owner._pid
        pts_before = owner._model.PointObj.Count()
        frms_before = owner._model.FrameObj.Count()

        res = import_open_model("etabs", process_id=pid)
        assert res.ok, res.error
        assert pid in program_pids(owner.IMAGE_NAME)
        assert owner._model.PointObj.Count() == pts_before
        assert owner._model.FrameObj.Count() == frms_before
        report = res.data["read_report"]
        assert isinstance(report, ModelReadReport)
        assert report.program == "ETABS"
        assert report.object_labels["frame"]
    finally:
        owner.close()
