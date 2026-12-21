"""C34: members that were only detailed are not reported as designed or passing."""

from struct_core import BarLayout, BarSchedule, ElementDetailingResult

from aci318.adapters import design_from_core
from struct_agent.tools.design import inspect_design_results
from struct_agent.tools.model import create_frame_model


def test_detailing_only_members_are_not_listed_as_passing():
    res = create_frame_model(fc=30000.0, bays_x=1, bay_width_x=6.0, num_stories=1, story_height=3.5)
    assert res.ok, res.error
    project = res.data["project"]
    detailing = {
        e.id: ElementDetailingResult(element_id=e.id, member_type="beam", bar_layout=BarLayout(),
                                     bar_schedule=BarSchedule(items=[], total_weight=0.0))
        for e in project.model.elements
    }
    design, _ = design_from_core(project, detailing_result=detailing)
    project.design_results["D"] = design

    result = inspect_design_results(project, "D")
    assert result.ok, result.error
    assert result.data["elements"] == {}
    assert result.data["passed"] is False
    assert result.data["governing_dcr"] is None
