"""
Tests of ``define_rigid_diaphragms`` (studio Phase 2 core step C1, ``ROADMAP.md`` §2): rigid diaphragms on named
stories, the other stories' diaphragms kept, refusals, and the ASCE 7-22 §12.3.1.2 report per story (p. 117;
Table 12.3-1, p. 118). Expected joints come from the node coordinates and expected ratios from the bay widths.
"""

from __future__ import annotations

import pytest
from struct_core import Diaphragm, Node, Story, Support

from struct_agent.llm import AgentRunner, BaseLLMProvider
from struct_agent.tools import create_frame_model, define_rigid_diaphragms

_FRAME = dict(fc=30000.0, bays_x=2, bays_y=2, bay_width_x=6.0, bay_width_y=5.0, story_height=3.5, dimension="3d")


def _frame(num_stories: int, **kwargs):
    res = create_frame_model(num_stories=num_stories, **{**_FRAME, **kwargs})
    assert res.ok, res.error
    return res


def _joints_at(model, z: float) -> list:
    return [n.id for n in model.nodes if abs(n.z - z) < 1e-9]


def _status(record: dict) -> dict:
    return {c["condition"]: c["status"] for c in record["conditions"]}


def test_two_of_three_stories_redefined_keep_the_third_storys_diaphragm():
    project = _frame(3).data["project"]  # no slab_type: create_frame_model defines no diaphragm
    model = project.model
    assert model.diaphragms == []
    roof = Diaphragm(id="D_Roof", name="Roof slab", node_ids=_joints_at(model, 10.5), axis="Z", dimension_x=13.0)
    model.diaphragms = [roof]

    res = define_rigid_diaphragms(project, ["Story2", "Story1"], slab_type="concrete_slab")

    assert res.ok, res.error
    assert res.data["story_ids"] == ["Story1", "Story2"]  # bottom to top
    assert res.data["diaphragm_ids"] == ["D1", "D2"]
    assert res.data["kept_diaphragm_ids"] == ["D_Roof"] and res.data["replaced_diaphragm_ids"] == []
    assert model.get_diaphragm("D_Roof") == roof  # unchanged, with its plan dimension override
    for did, z in (("D1", 3.5), ("D2", 7.0)):
        d = model.get_diaphragm(did)
        assert sorted(d.node_ids) == sorted(_joints_at(model, z)) and len(d.node_ids) == 9
        assert (d.axis, d.rigidity) == ("Z", "rigid")
    assert res.data["n_diaphragms"] == 3

    # Redefining Story3 replaces D_Roof, and only it
    again = define_rigid_diaphragms(project, ["Story3"], slab_type="concrete_slab")
    assert again.ok, again.error
    assert again.data["replaced_diaphragm_ids"] == ["D_Roof"] and again.data["kept_diaphragm_ids"] == ["D1", "D2"]
    assert [d.id for d in model.diaphragms] == ["D1", "D2", "D3"]


def _story2_defined_then_story1_added():
    """Story2 defined alone (its order is 1: D1), then Story1 added below it, which makes Story2's order 2."""
    project = _frame(2).data["project"]
    model = project.model
    story1, story2 = model.stories
    model.stories = [story2]
    first = define_rigid_diaphragms(project, ["Story2"], slab_type="concrete_slab")
    assert first.ok, first.error
    assert first.data["diaphragm_ids"] == ["D1"]
    model.stories = [story1, story2]
    return project


def test_a_story_whose_order_id_is_kept_takes_the_smallest_free_id():
    # D{order} of Story1 is D1, the ID of Story2's kept diaphragm: Story1 takes the smallest free ID, D2, and D1 stays
    project = _story2_defined_then_story1_added()
    model = project.model
    kept = model.get_diaphragm("D1")
    res = define_rigid_diaphragms(project, ["Story1"], slab_type="concrete_slab")
    assert res.ok, res.error
    assert res.data["diaphragm_ids"] == ["D2"] and res.data["stories"][0]["diaphragm_id"] == "D2"
    assert res.data["kept_diaphragm_ids"] == ["D1"] and res.data["replaced_diaphragm_ids"] == []
    assert model.get_diaphragm("D1") == kept and sorted(kept.node_ids) == sorted(_joints_at(model, 7.0))
    d2 = model.get_diaphragm("D2")
    assert sorted(d2.node_ids) == sorted(_joints_at(model, 3.5)) and d2.name == "Diaphragm Story1"
    assert "Story 'Story1' takes D2: D1 is the ID of a kept diaphragm." in res.data["messages"]


def test_a_full_redefinition_with_all_gives_d1_to_dn():
    project = _story2_defined_then_story1_added()
    assert define_rigid_diaphragms(project, ["Story1"], slab_type="concrete_slab").ok  # Story1 D2, Story2 D1
    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert res.ok, res.error
    model = project.model
    assert res.data["diaphragm_ids"] == ["D1", "D2"] and sorted(res.data["replaced_diaphragm_ids"]) == ["D1", "D2"]
    assert [(d.id, d.name) for d in model.diaphragms] == [("D1", "Diaphragm Story1"), ("D2", "Diaphragm Story2")]
    assert sorted(model.get_diaphragm("D1").node_ids) == sorted(_joints_at(model, 3.5))
    assert not any("takes D" in m for m in res.data["messages"])


def test_unknown_story_and_a_model_without_stories_are_refused():
    project = _frame(2).data["project"]
    unknown = define_rigid_diaphragms(project, ["Story1", "Roof"])
    assert not unknown.ok
    assert unknown.error.error_type == "invalid_input"
    assert "['Roof']" in unknown.error.message and "['Story1', 'Story2']" in unknown.error.message
    assert project.model.diaphragms == []

    bad_word = define_rigid_diaphragms(project, "every")
    assert not bad_word.ok and "'all'" in bad_word.error.message

    project.model.stories = []
    no_stories = define_rigid_diaphragms(project, "all")
    assert not no_stories.ok
    msg = no_stories.error.message
    assert "no named stories" in msg
    assert "create_frame_model" in msg and "Story1" in msg and "ETABS imports" in msg and "stories editor" in msg
    assert project.model.diaphragms == []


def test_a_story_restrained_in_plane_is_refused_when_listed_and_skipped_by_all():
    project = _frame(2).data["project"]
    model = project.model
    braced = _joints_at(model, 3.5)[0]
    model.supports.append(Support(node_id=braced, ux=True))  # a fixed in-plane restraint at Story1

    listed = define_rigid_diaphragms(project, ["Story1", "Story2"], slab_type="concrete_slab")
    assert not listed.ok
    assert "['Story1']" in listed.error.message and "restrained in plane" in listed.error.message
    assert f"{braced!r}: ['ux']" in listed.error.message
    assert model.diaphragms == []

    every = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert every.ok, every.error
    assert every.data["story_ids"] == ["Story2"] and every.data["diaphragm_ids"] == ["D2"]
    [skip] = every.data["skipped_stories"]
    assert skip["story"] == "Story1" and "restrained in plane" in skip["reason"]
    assert every.data["messages"][0] == f"Story 'Story1' skipped: {skip['reason']}."
    assert [d.id for d in model.diaphragms] == ["D2"]



def test_the_in_plane_dofs_come_from_the_vertical_axis_of_the_model():
    # Z vertical: struct_core.in_plane_support_dofs("Z") = ux, uy, rz; a fixed uz is out of plane
    project = _frame(2).data["project"]
    model = project.model
    joint = _joints_at(model, 3.5)[0]
    model.supports.append(Support(node_id=joint, uz=True))
    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert res.ok, res.error
    assert res.data["skipped_stories"] == [] and res.data["diaphragm_ids"] == ["D1", "D2"]

    model.supports[-1] = Support(node_id=joint, uz=True, rz=True)
    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert res.ok, res.error
    [skip] = res.data["skipped_stories"]
    assert skip["story"] == "Story1" and f"{{{joint!r}: ['rz']}}" in skip["reason"]


def test_a_3d_model_with_a_vertical_y_axis_is_refused():
    # The §12.3.1.2 checker and the diaphragms assume a horizontal X-Y plan (axis 'Z')
    project = _frame(2).data["project"]
    model = project.model
    for n in model.nodes:
        n.y, n.z = n.z, n.y
    model.vertical_axis = "Y"
    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert not res.ok and "vertical Z axis" in res.error.message
    assert model.diaphragms == []

def _imported_style(project, *extra):
    """No base_elevation (the base is the lowest support, z = 0), a story named at the base, and extra stories."""
    model = project.model
    model.base_elevation = None
    model.stories = [Story(name="Base", elevation=0.0)] + list(model.stories) + list(extra)
    return model


def test_all_skips_the_base_level_with_fixed_supports_and_defines_the_others():
    project = _frame(2).data["project"]
    model = _imported_style(project)
    assert len(_joints_at(model, 0.0)) == 9 and len(model.supports) == 9  # fixed supports at the base level

    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")

    assert res.ok, res.error
    assert res.data["story_ids"] == ["Story1", "Story2"]
    # D{i}: i is the story's position among all stories of the model, from the bottom (Base is 1)
    assert res.data["diaphragm_ids"] == ["D2", "D3"]
    [skip] = res.data["skipped_stories"]
    assert skip["story"] == "Base" and "fewer than two joints above the base" in skip["reason"]
    assert "Story 'Base' skipped: fewer than two joints above the base" in res.data["messages"][0]
    for did, z in (("D2", 3.5), ("D3", 7.0)):
        assert sorted(model.get_diaphragm(did).node_ids) == sorted(_joints_at(model, z))

    listed = define_rigid_diaphragms(project, ["Base"])
    assert not listed.ok and "['Base']" in listed.error.message


def test_all_skips_a_story_with_one_joint_and_reports_it():
    project = _frame(2).data["project"]
    model = _imported_style(project, Story(name="Penthouse", elevation=10.0))
    model.nodes.append(Node(id=999, x=6.0, y=5.0, z=10.0))  # one joint at the Penthouse level

    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")

    assert res.ok, res.error
    assert res.data["story_ids"] == ["Story1", "Story2"]
    assert [s["story"] for s in res.data["skipped_stories"]] == ["Base", "Penthouse"]
    assert "Story 'Penthouse' skipped: fewer than two joints above the base at its elevation" in res.data["messages"][1]
    assert [d.id for d in model.diaphragms] == ["D2", "D3"]


def test_all_is_refused_when_no_story_can_take_a_diaphragm():
    project = _frame(1).data["project"]
    model = _imported_style(project)  # stories: Base (z = 0) and Story1 (z = 3.5)
    braced = _joints_at(model, 3.5)[0]
    model.supports.append(Support(node_id=braced, uy=True))

    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")

    assert not res.ok
    msg = res.error.message
    assert msg.startswith("No named story can take a rigid diaphragm")
    assert "'Base': fewer than two joints above the base" in msg and "'Story1': joint(s) restrained in plane" in msg
    assert model.diaphragms == []


def test_2d_frame_is_refused():
    res2d = create_frame_model(fc=30000.0, num_bays=2, bay_width=5.0, num_stories=2, story_height=3.5, dimension="2d")
    assert res2d.ok
    res = define_rigid_diaphragms(res2d.data["project"], "all")
    assert not res.ok and "3D" in res.error.message


def test_report_of_a_regular_concrete_slab_frame_meets_every_condition():
    project = _frame(2).data["project"]
    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert res.ok, res.error
    assert res.data["conditions_met"] is True and res.data["messages"] == []
    assert [r["story"] for r in res.data["stories"]] == ["Story1", "Story2"]
    for rec in res.data["stories"]:
        assert rec["all_met"] is True
        assert _status(rec) == {
            "diaphragm_construction": "met",
            "span_to_depth_ratio": "met",
            "type_2_reentrant_corner": "met",
            "type_3_diaphragm_discontinuity": "met",
            "type_4_out_of_plane_offset": "met",
            "type_5_nonparallel_system": "met",
        }
        span = next(c for c in rec["conditions"] if c["condition"] == "span_to_depth_ratio")
        assert span["detail"] == "Span-to-depth ratio 1.2 <= 3."  # (2 x 6 m) / (2 x 5 m)
        assert span["scope"] == "story" and span["clause"] == "ASCE 7-22 §12.3.1.2 (p. 117)"
        t2 = next(c for c in rec["conditions"] if c["condition"] == "type_2_reentrant_corner")
        assert t2["scope"] == "structure" and "Table 12.3-1 Type 2 (p. 118)" in t2["clause"]


def test_a_condition_not_met_is_stated_and_the_diaphragm_is_still_defined():
    # Plan 20 m x 5 m: span-to-depth 4.0 > 3 (§12.3.1.2); create_frame_model therefore defines no diaphragm
    res_model = _frame(2, bay_widths_x=[10.0, 10.0], bay_widths_y=[5.0], bays_x=None, bays_y=None,
                       bay_width_x=None, bay_width_y=None, slab_type="concrete_slab")
    project = res_model.data["project"]
    assert project.model.diaphragms == []

    res = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert res.ok, res.error
    assert res.data["diaphragm_ids"] == ["D1", "D2"] and len(project.model.diaphragms) == 2
    assert res.data["conditions_met"] is False
    for rec in res.data["stories"]:
        assert _status(rec)["span_to_depth_ratio"] == "not_met"
        span = next(c for c in rec["conditions"] if c["condition"] == "span_to_depth_ratio")
        assert span["detail"] == "Span-to-depth ratio 4 > 3."
        assert rec["all_met"] is False
    msgs = res.data["messages"]
    assert "Story 'Story1': §12.3.1.2 condition(s) not met: ['span_to_depth_ratio']." in msgs
    assert any("defined as asked" in m and "§12.3.1" in m and "semirigid" in m for m in msgs)


def test_a_condition_not_checked_carries_its_reason():
    project = _frame(2).data["project"]
    res = define_rigid_diaphragms(project, ["Story1"])  # slab construction not stated
    assert res.ok, res.error
    rec = res.data["stories"][0]
    construction = next(c for c in rec["conditions"] if c["condition"] == "diaphragm_construction")
    assert construction["status"] == "not_checked" and "slab_type" in construction["reason"]
    assert "detail" not in construction
    assert any("not checked" in m and "diaphragm_construction" in m for m in res.data["messages"])
    assert res.data["diaphragm_ids"] == ["D1"]


def test_create_frame_model_diaphragms_equal_the_tools_on_its_own_models():
    # create_frame_model defines its diaphragms through the tool's core: D{i} on Story{i}, joining every joint at
    # the story elevation; define_rigid_diaphragms(project, 'all') on the same model gives the same diaphragms
    res = _frame(3, slab_type="concrete_slab")
    model = res.data["project"].model
    expected = [
        Diaphragm(id=f"D{i}", name=f"Diaphragm Story{i}", node_ids=_joints_at(model, 3.5 * i), axis="Z")
        for i in (1, 2, 3)
    ]
    assert model.diaphragms == expected
    da = res.data["diaphragm_assumption"]
    assert (da["applied"], da["mode"], da["eligible"], da["diaphragm_ids"]) == (True, "auto", True, ["D1", "D2", "D3"])

    project = res.data["project"]
    tool = define_rigid_diaphragms(project, "all", slab_type="concrete_slab")
    assert tool.ok, tool.error
    assert project.model.diaphragms == expected
    assert tool.data["replaced_diaphragm_ids"] == ["D1", "D2", "D3"] and tool.data["kept_diaphragm_ids"] == []


class _NoModel(BaseLLMProvider):
    def __init__(self) -> None:
        super().__init__(model="none")

    def generate(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")

    def generate_stream(self, *args, **kwargs):
        raise RuntimeError("no language model in this test")


def test_the_runner_dispatches_the_tool_on_its_project():
    runner = AgentRunner(provider=_NoModel())
    assert runner.apply_tool_call("create_frame_model", {**_FRAME, "num_stories": 2}).ok
    res = runner.apply_tool_call("define_rigid_diaphragms", {"story_ids": ["Story2"], "slab_type": "concrete_slab"})
    assert res.ok, res.error
    assert [d.id for d in runner.project.model.diaphragms] == ["D2"]
