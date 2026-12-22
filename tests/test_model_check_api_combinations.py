"""
Offline tests of the load combinations that the live ETABS read takes from the API (``ROADMAP.md`` §1c, P1 item of 5
December 2026; ``struct_link.backends.csi.etabs.api_combinations``), with the ``struct_agent.testing`` fake.

The fake's ``RespCombo`` and its table 'Load Combination Definitions' behave as ETABS 23.3.2 did in the probe of 5
December 2026 cited in that module: a combination the design generated (IsAuto = Yes) is listed by the API but is
absent from the model's text file. The text file here is the ``.e2k`` that ``EtabsFileWriter`` writes for a one-story
frame with the load patterns DEAD and LIVE, parsed by ``parse_dollar_e2k`` as the live read does. The expected
combinations are those of ASCE 7-22 §2.3.1 (1.4D; 1.2D + 1.6L), which the fake states as ETABS does (DConS1, DConS2).
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from struct_agent.model_check import check_mc08, query_combinations
from struct_agent.testing.edit_fakes import FakeModel
from struct_core import (
    BeamElement,
    ConcreteMaterial,
    DistributedLoad,
    LoadPattern,
    CombinationFactor,
    LoadCombination,
    Node,
    Project,
    RectangularSection,
    Story,
    StructuralModel,
    Support,
)
from struct_link import EtabsFileReader, EtabsFileWriter
from struct_link.backends.csi.etabs.api_combinations import read_api_combinations
from struct_link.backends.csi.etabs.file_reader import parse_dollar_e2k
from struct_link.backends.csi.rsa_exchange import IMPORT_DAMPING_RATIO

# ETABS names its generated concrete strength combinations DConS1, DConS2, ... (the user's model, 5 December 2026)
GENERATED = {"DConS1": [("DEAD", 1.4)], "DConS2": [("DEAD", 1.2), ("LIVE", 1.6)]}


def _frame(combinations: List[LoadCombination]) -> Project:
    corners = ((0.0, 0.0), (6.0, 0.0), (6.0, 5.0), (0.0, 5.0))
    nodes = [Node(id=f"N{lv}{k}", x=x, y=y, z=3.5 * lv) for lv in (0, 1) for k, (x, y) in enumerate(corners)]
    columns = [BeamElement(id=f"C{k}", start_node=f"N0{k}", end_node=f"N1{k}", section_id="C40") for k in range(4)]
    beams = [BeamElement(id=f"B{k}", start_node=f"N1{k}", end_node=f"N1{(k + 1) % 4}", section_id="B30")
             for k in range(4)]
    model = StructuralModel(
        nodes=nodes,
        materials=[ConcreteMaterial(id="C28", E=24.9e6, nu=0.2, fc=28.0e3, unit_weight=23.6)],
        sections=[RectangularSection(id="C40", material_id="C28", b=0.4, h=0.4),
                  RectangularSection(id="B30", material_id="C28", b=0.3, h=0.5)],
        elements=columns + beams,
        supports=[Support.fixed_3d(f"N0{k}") for k in range(4)],
        base_elevation=0.0,
        stories=[Story(name="Story1", elevation=3.5)],
        load_patterns=[
            LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0,
                     element_loads=[DistributedLoad(element_id=f"B{k}", wz=-10.0) for k in range(4)]),
            LoadPattern(id="LIVE", load_type="live",
                     element_loads=[DistributedLoad(element_id=f"B{k}", wz=-5.0) for k in range(4)]),
        ],
        load_combinations=combinations,
    )
    project = Project(units="kN, m", model=model)
    project.units = "kN, m"
    return project


def _text(tmp_path: Path, combinations: List[LoadCombination]) -> str:
    path = tmp_path / "frame.e2k"
    EtabsFileWriter().write_model(_frame(combinations), path)
    return path.read_text(encoding="utf-8")


def _fake(tmp_path: Path, combos: Dict[str, List[Tuple[str, float]]], auto: set) -> FakeModel:
    fake = FakeModel(tmp_path / "program", name="frame.EDB", text_suffix=".$et")
    fake.combos = {name: {"type": 0, "terms": [(0, case, sf) for case, sf in terms]} for name, terms in combos.items()}
    fake.auto_combos = set(auto)
    return fake


def _read(text: str, fake: Optional[FakeModel], partial: bool = True):
    """parse_dollar_e2k as the live read calls it (``fake``) or as the .e2k file read does (``None``)."""
    reader = EtabsFileReader()
    reader.messages, reader.ignored_tables, reader.dropped_items = [], [], []
    live_messages: List[str] = []
    api = read_api_combinations(fake, live_messages) if fake is not None else None
    project = parse_dollar_e2k(reader, text, title="frame", allow_partial_import=partial,
                               damping_ratio=IMPORT_DAMPING_RATIO, program_combinations=api)
    assert live_messages == []
    return project, reader.read_report


def _user_combo(factor_live: float = 1.6) -> LoadCombination:
    return LoadCombination(id="ULT", factors=[CombinationFactor(case_id="DEAD", factor=1.2),
                                              CombinationFactor(case_id="LIVE", factor=factor_live)])


def _mc08_messages(project: Project, report) -> Tuple[List[str], List[str]]:
    findings, not_checked = check_mc08(project, report)
    return [f.message for f in findings], [f"{n.item}: {n.reason}" for n in not_checked]


def test_generated_combinations_only_in_the_api_are_read_and_marked(tmp_path: Path) -> None:
    # The reported case: the text holds no combination, the program lists the two it generated for design
    project, report = _read(_text(tmp_path, []), _fake(tmp_path, GENERATED, auto=set(GENERATED)))
    inv = {c.name: c for c in report.inventory.combinations}
    assert list(inv) == ["DConS1", "DConS2"]
    assert all(c.generated_by_design is True and c.combo_type == "LINEAR ADD" for c in inv.values())
    assert [(t.case_name, t.scale_factor) for t in inv["DConS2"].terms] == [("DEAD", 1.2), ("LIVE", 1.6)]
    model_combos = {c.id: {f.case_id: f.factor for f in c.factors} for c in project.model.load_combinations}
    assert model_combos == {"DConS1": {"DEAD": 1.4}, "DConS2": {"DEAD": 1.2, "LIVE": 1.6}}
    assert not [d for d in report.dropped_items if d.kind == "combination"]
    assert any("['DConS1', 'DConS2'] are not in the text file" in m and "generated 2 of them" in m
               for m in report.messages)
    # describe_model lists them as generated; MC08 checks them and finds both ASCE 7-22 combinations present
    described = query_combinations(project, report)
    assert [(c["name"], c["generated_by_design"], c["imported"]) for c in described["combinations"]] == [
        ("DConS1", True, True), ("DConS2", True, True)]
    findings, not_checked = _mc08_messages(project, report)
    assert not any(m.startswith("No load combinations") for m in findings)
    assert not any(m.startswith("Missing ASCE 7-22 combination") for m in findings)
    assert not any("MC08 (missing combinations)" in n for n in not_checked)


def test_combination_in_text_and_api_agrees_and_is_not_generated(tmp_path: Path) -> None:
    project, report = _read(_text(tmp_path, [_user_combo()]),
                            _fake(tmp_path, {"ULT": [("DEAD", 1.2), ("LIVE", 1.6)], **GENERATED}, set(GENERATED)))
    flags = {c.name: c.generated_by_design for c in report.inventory.combinations}
    assert flags == {"ULT": False, "DConS1": True, "DConS2": True}
    assert {c.id for c in project.model.load_combinations} == {"ULT", "DConS1", "DConS2"}
    assert not [d for d in report.dropped_items if d.kind == "combination"]


def test_combination_that_differs_is_dropped_and_listed_or_refused(tmp_path: Path) -> None:
    # The engineer changed the live factor to 1.0 in the program and has not saved: the .$et still states 1.6
    text = _text(tmp_path, [_user_combo(1.6)])
    fake = _fake(tmp_path, {"ULT": [("DEAD", 1.2), ("LIVE", 1.0)]}, auto=set())
    project, report = _read(text, fake)
    dropped = [d for d in report.dropped_items if d.kind == "combination"]
    assert [d.object_ids for d in dropped] == [["ULT"]]
    assert "text file Linear Add 1.2*DEAD + 1.6*LIVE; program Linear Add 1.2*DEAD + 1*LIVE" in dropped[0].reason
    assert "ULT" not in {c.id for c in project.model.load_combinations}
    # the inventory keeps the text's definition, as every other item of the read (the model as last saved)
    assert [t.scale_factor for t in report.inventory.combinations[0].terms] == [1.2, 1.6]
    with pytest.raises(ValueError, match="Combination 'ULT' differs between the text file and the program"):
        _read(text, fake, partial=False)


def test_combination_only_in_the_text_is_dropped_and_listed(tmp_path: Path) -> None:
    # Deleted in the program since the last save
    project, report = _read(_text(tmp_path, [_user_combo()]), _fake(tmp_path, {}, auto=set()))
    dropped = [d for d in report.dropped_items if d.kind == "combination"]
    assert [(d.object_ids, d.reason) for d in dropped] == [
        (["ULT"], "Combination 'ULT' is in the text file, but the program lists no such combination. "
                  "It was not imported.")]
    assert project.model.load_combinations == []


def test_e2k_read_without_the_program_lists_generated_combinations_as_not_imported(tmp_path: Path) -> None:
    project, report = _read(_text(tmp_path, []), None)
    item = [d for d in report.dropped_items if d.kind == "combination"]
    assert [(d.label, d.object_ids) for d in item] == [("Combinations generated by the design", [])]
    assert "holds no combination that the program generates for design" in item[0].reason
    assert [c.generated_by_design for c in report.inventory.combinations] == []
    # MC08: not "no combinations are defined", but not checked, because the file cannot show them
    findings, not_checked = _mc08_messages(project, report)
    assert findings == []
    assert not_checked == [f"MC08: Load combinations were dropped on import and were not checked "
                           f"(Combinations generated by the design)."]


def test_e2k_read_with_user_combinations_does_not_report_missing_ones(tmp_path: Path) -> None:
    # Only 1.2D + 1.6L is in the file; 1.4D may be a generated combination the file cannot show (rule 8)
    project, report = _read(_text(tmp_path, [_user_combo()]), None)
    assert [c.generated_by_design for c in report.inventory.combinations] == [False]
    findings, not_checked = _mc08_messages(project, report)
    assert not any(m.startswith("Missing ASCE 7-22 combination") for m in findings)
    assert any(n.startswith("MC08 (missing combinations): The read could not see every combination")
               for n in not_checked)
    # The same text read with the program, which lists no generated combination: 1.4D is reported missing
    project, report = _read(_text(tmp_path, [_user_combo()]),
                            _fake(tmp_path, {"ULT": [("DEAD", 1.2), ("LIVE", 1.6)]}, auto=set()))
    findings, not_checked = _mc08_messages(project, report)
    assert any(m.startswith("Missing ASCE 7-22 combination") and "1.4 DEAD" in m for m in findings)
    assert not any("MC08 (missing combinations)" in n for n in not_checked)
