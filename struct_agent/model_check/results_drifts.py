"""
Story drifts of a SAP2000 model computed from the joint displacements the program reported
(``RESULTS_QUESTIONS_PLAN.md`` R1, Rule 2: the ecosystem computes only what the program does not report).

SAP2000 has no stories. The stories are the levels between which columns span (``struct_core.frame_stories``), and
the drift of a story is the relative lateral displacement, top minus bottom, of its column lines
(``tools.frame_stability.story_drifts``). The value of largest magnitude is reported, with its column, and divided by
the story height for the drift ratio. These are the elastic drifts of the case (delta_xe). The design drift of
ASCE 7-22 §12.8.6 (Cd and Ie) is the subject of the results checks (R2), not of this read.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from struct_core import AnalysisResult, ResultsNotRead, ResultsStoryDrift, frame_stories, vertical_axis

from ..tools.frame_stability import _horizontal, story_drifts


def computed_story_drifts(
    model: Any, results: Dict[Any, AnalysisResult]
) -> Tuple[List[ResultsStoryDrift], List[ResultsNotRead]]:
    """Story drifts of every linear static case and combination in ``results`` (``pull_results`` of a read model).

    Modal cases have no drift. Response spectrum cases are listed as not computed: the program reports envelope
    (absolute) joint displacements for them, and the difference of two envelopes is not the drift envelope.
    """
    stories = frame_stories(model)
    directions = _horizontal(vertical_axis(model))
    drifts: List[ResultsStoryDrift] = []
    not_read: List[ResultsNotRead] = []
    for key, res in results.items():
        name = str(key)
        if res.result_type == "modal":
            continue
        if res.result_type == "rsa":
            not_read.append(ResultsNotRead(item="story_drifts", name=name, reason_code="drift_of_envelope"))
            continue
        if not stories:
            not_read.append(ResultsNotRead(item="story_drifts", name=name, reason_code="no_story_columns"))
            continue
        for story in stories:
            for direction in directions:
                values = story_drifts(model, res, story, direction)
                idx = max(range(len(values)), key=lambda i: abs(values[i]))
                drifts.append(ResultsStoryDrift(
                    name=name, direction=direction.upper(), drift_ratio=abs(values[idx]) / story.height,
                    source="computed", bottom_elevation=story.bottom, top_elevation=story.top,
                    drift=values[idx], column_id=str(story.column_ids[idx]),
                ))
    return drifts, not_read
