"""
Story forces and edge drifts of a SAP2000 model, computed from what the program reported (``RESULTS_QUESTIONS_PLAN.md``
R2b, Rule 2: the ecosystem computes only what the program does not report; SAP2000 has no stories).

- Story forces. The stories are the levels between which columns span (``struct_core.frame_stories``). At the top of
  a story, P is minus the sum of the vertical forces of the top joints on its columns (compression positive), and
  V_x, V_y are the sums of their horizontal forces (``Results.FrameJointForce``, global axes; read by struct_link).
  These are the story forces only where the columns carry all the load across the story: where a wall, a brace, a
  link, or any other object spans a story, or where frame or area objects were dropped from the read, the column
  forces are not the story forces and nothing is computed (not-read entry ``non_column_load_path``).
- Edge drifts (ASCE 7-22 Eq. 12.3-2). For a drift along X, the opposing edges of a story are its column lines of
  smallest and largest Y (and for Y, of X). The drift of an edge is the story drift (top minus bottom displacement,
  ``tools.frame_stability.story_drifts``) of largest magnitude among its columns, and the ratio is
  ``struct_load.evaluate_tir_from_edges``, with the drifts taken in the direction of their average. A story whose
  columns stand on one line has no opposing edges and is skipped with a message.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from struct_core import (
    AnalysisResult,
    FrameStory,
    ResultsColumnEndForce,
    ResultsMaxAvgDrift,
    ResultsNotRead,
    ResultsStoryForce,
    frame_stories,
    node_elevation,
    vertical_axis,
)

from ..tools.frame_stability import _column_ends, _horizontal, story_drifts

_TOL = 1e-6


def _spans_story(elevations: Sequence[float], story: FrameStory) -> bool:
    return min(elevations) < story.top - _TOL and max(elevations) > story.bottom + _TOL


def non_column_load_path(model: Any) -> bool:
    """Whether an object other than the story columns (a frame or a shell) spans the interior of a story."""
    stories = frame_stories(model)
    nodes = {n.id: n for n in model.nodes}
    columns = {cid for s in stories for cid in s.column_ids}
    spans: List[List[float]] = [
        [node_elevation(model, nodes[e.start_node]), node_elevation(model, nodes[e.end_node])]
        for e in model.elements if e.id not in columns]
    spans += [[node_elevation(model, nodes[n]) for n in sh.node_ids] for sh in model.shell_elements]
    return any(_spans_story(z, s) for z in spans for s in stories)


def computed_story_forces(
    model: Any, end_forces: Sequence[ResultsColumnEndForce], results: Dict[Any, AnalysisResult],
    dropped_objects: bool, messages: List[str],
) -> Tuple[List[ResultsStoryForce], List[ResultsNotRead]]:
    """Story forces at the top of each story of every linear static case in ``results``, from the column end forces
    ``end_forces``; ``dropped_objects`` is True when frame or area objects were dropped from the read."""
    stories = frame_stories(model)
    blocked = dropped_objects or non_column_load_path(model)
    by_key: Dict[Tuple[str, str, str], ResultsColumnEndForce] = {
        (f.name, f.frame_id, f.joint_id): f for f in end_forces}
    forces: List[ResultsStoryForce] = []
    not_read: List[ResultsNotRead] = []
    for key, res in results.items():
        name = str(key)
        if res.result_type == "rsa":
            not_read.append(ResultsNotRead(item="story_forces", name=name, reason_code="drift_of_envelope"))
        if res.result_type != "case":
            continue
        if not stories or blocked:
            not_read.append(ResultsNotRead(item="story_forces", name=name, reason_code=(
                "no_story_columns" if not stories else "non_column_load_path")))
            continue
        for story in stories:
            tops = [(str(cid), str(_column_ends(model, cid)[1])) for cid in story.column_ids]
            missing = [cid for cid, top in tops if (name, cid, top) not in by_key]
            if missing:
                messages.append(f"Story forces of case '{name}' from {story.bottom:g} to {story.top:g} are not "
                                f"computed: the program reported no end forces of columns {', '.join(missing)}.")
                continue
            rows = [by_key[(name, cid, top)] for cid, top in tops]
            forces.append(ResultsStoryForce(
                name=name, location="top", p=-sum(r.fz for r in rows), vx=sum(r.fx for r in rows),
                vy=sum(r.fy for r in rows), source="computed", bottom_elevation=story.bottom,
                top_elevation=story.top))
    return forces, not_read


def _edge_drift(story: FrameStory, values: List[float], coords: List[float],
                at: float) -> Tuple[float, str]:
    edge = [i for i, c in enumerate(coords) if abs(c - at) <= _TOL]
    idx = max(edge, key=lambda i: abs(values[i]))
    return values[idx], str(story.column_ids[idx])


def _across(model: Any, story: FrameStory, direction: str) -> List[float]:
    """Coordinates of the story's columns across ``direction`` (Y for a drift along X)."""
    nodes = {n.id: n for n in model.nodes}
    other = "y" if direction == "x" else "x"
    return [float(getattr(nodes[_column_ends(model, cid)[0]], other)) for cid in story.column_ids]


def _story_edges(model: Any, res: AnalysisResult, story: FrameStory, direction: str,
                 name: str, coords: List[float]) -> Optional[ResultsMaxAvgDrift]:
    """Edge drifts of a story whose columns do not stand on one line; None when the case gives no drift."""
    from struct_load import evaluate_tir_from_edges

    lo, hi = min(coords), max(coords)
    values = story_drifts(model, res, story, direction)
    d_lo, c_lo = _edge_drift(story, values, coords, lo)
    d_hi, c_hi = _edge_drift(story, values, coords, hi)
    if d_lo == 0.0 and d_hi == 0.0:
        return None
    sign = -1.0 if d_lo + d_hi < 0.0 else 1.0
    tir = evaluate_tir_from_edges(sign * d_lo, sign * d_hi)
    return ResultsMaxAvgDrift(
        name=name, direction=direction.upper(), max_drift=tir.drift_max, avg_drift=tir.drift_avg, ratio=tir.tir,
        source="computed", bottom_elevation=story.bottom, top_elevation=story.top, edge_columns=(c_lo, c_hi))


def computed_max_avg_drifts(
    model: Any, results: Dict[Any, AnalysisResult], messages: List[str],
) -> Tuple[List[ResultsMaxAvgDrift], List[ResultsNotRead]]:
    """Largest and average edge drift of each story and horizontal direction of every linear static case."""
    stories = frame_stories(model)
    directions = _horizontal(vertical_axis(model))
    out: List[ResultsMaxAvgDrift] = []
    not_read: List[ResultsNotRead] = []
    across = {(s.index, d): _across(model, s, d) for s in stories for d in directions}
    for s in stories:
        for d in directions:
            if max(across[(s.index, d)]) - min(across[(s.index, d)]) <= _TOL:
                messages.append(f"Edge drifts along {d.upper()} of the story from {s.bottom:g} to {s.top:g} are not "
                                f"computed: its columns stand on one line along {d.upper()}, so it has no opposing "
                                "edges.")
    for key, res in results.items():
        name = str(key)
        if res.result_type == "rsa":
            not_read.append(ResultsNotRead(item="max_avg_drifts", name=name, reason_code="drift_of_envelope"))
        if res.result_type != "case":
            continue
        if not stories:
            not_read.append(ResultsNotRead(item="max_avg_drifts", name=name, reason_code="no_story_columns"))
            continue
        for story in stories:
            for direction in directions:
                coords = across[(story.index, direction)]
                if max(coords) - min(coords) <= _TOL:
                    continue
                row = _story_edges(model, res, story, direction, name, coords)
                if row is not None:
                    out.append(row)
    return out, not_read
