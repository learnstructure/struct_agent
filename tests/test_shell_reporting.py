"""The agent's model summary and validation report shell elements: they neither fail on them nor ignore them, and
frame-model outputs stay unchanged."""

from struct_core import Node, ShellElement, ShellSection

from struct_agent.tools.analysis import run_analysis
from struct_agent.tools.loads import apply_gravity_loads, generate_load_combinations
from struct_agent.tools.model import create_frame_model, inspect_project
from struct_agent.validation.model import validate_model
from rsa_helpers import run_design_rsa


def _portal():
    return create_frame_model(fc=27580.0, num_bays=1, num_stories=1, bay_width=6.0, story_height=3.5, col_b=0.3,
                              col_h=0.3, beam_b=0.25, beam_h=0.35, dimension="3d", bays_y=1).data["project"]


def _add_roof_slab(project, skew=0.0):
    model = project.model
    z_top = max(n.z for n in model.nodes)
    top = {(n.x, n.y): n for n in model.nodes if n.z == z_top}
    (x0, y0), (x1, y1) = min(top), max(top)
    corners = [top[(x0, y0)], top[(x1, y0)], top[(x1, y1)], top[(x0, y1)]]
    if skew:  # a separate, skewed roof panel on its own nodes
        model.nodes += [Node(id="K1", x=x0, y=y1 + 1.0, z=z_top), Node(id="K2", x=x1, y=y1 + 1.0, z=z_top),
                        Node(id="K3", x=x1 + skew, y=y1 + 3.0, z=z_top), Node(id="K4", x=x0 + skew, y=y1 + 3.0, z=z_top)]
        corners = [n for n in model.nodes if n.id in ("K1", "K2", "K3", "K4")]
    mat = model.sections[0].material_id
    model.shell_sections.append(ShellSection(id="ROOF", material_id=mat, thickness=0.15))
    model.shell_elements.append(ShellElement(id="R1", node_ids=[n.id for n in corners], section_id="ROOF"))


def test_frame_summary_has_no_shell_keys():
    project = _portal()
    assert not any("shell" in k for k in inspect_project(project).data)
    assert not any("shell" in k for k in validate_model(project).data)


def test_summary_and_validation_report_shells():
    project = _portal()
    _add_roof_slab(project, skew=3.5)  # an inside angle of about 30 degrees: a warning, not an error
    summary = inspect_project(project).data
    assert summary["n_shell_elements"] == 1 and summary["n_shell_sections"] == 1
    assert summary["shell_analysis_supported"] is False
    res = validate_model(project)
    assert res.ok and res.data["n_shell_elements"] == 1
    assert any("R1" in w and "§10.2.1" in w for w in res.data["shell_warnings"])


def test_analysis_tools_refuse_a_model_with_shells_clearly():
    """fem3d analyzes shells (M5), but the agent's load, result, and design tools are frame-only until the shell
    tools are added; the analysis tools refuse instead of computing shell results that nothing would report."""
    from struct_agent.tools.dynamics import run_response_spectrum, run_time_history

    project = _portal()
    assert apply_gravity_loads(project, superimposed_dead=5.1, custom_live_load=3.12, occupancy="office").ok
    assert generate_load_combinations(project).ok
    _add_roof_slab(project)
    for res in (
        run_analysis(project),
        run_response_spectrum(project, mass_source="MS_ASCE7", analysis_case_id="RS1", spectrum_curve=[[0.0, 1.0]]),
        run_time_history(project, mass_source="MS_ASCE7", analysis_case_id="TH1", ground_motion="elcentro"),
    ):
        assert not res.ok
        assert res.error.error_type == "unsupported_model"
        assert "shell" in res.error.message.lower()
