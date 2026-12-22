"""
struct_agent/vision/schemas.py
══════════════════════════════
Intermediate semantic drafting schemas for vision-extracted architectural
and structural plans, elevations, and grid layouts.
"""

from __future__ import annotations

from typing import List, Literal, Optional, Tuple, Union
from pydantic import BaseModel, ConfigDict, Field

from .. import defaults as D
from ..defaults import UNITS
from ..unit_text import value_text


class GridLineDraft(BaseModel):
    """
    Represents a grid axis along X or Y dimension.
    """
    model_config = ConfigDict(extra="ignore")

    label: str = Field(description="Grid mark label, e.g. '1', '2', '3' or 'A', 'B', 'C'")
    direction: Literal["x", "y"] = Field(description="Global direction of the grid line, or of the axis perpendicular to it (lower case)")
    spacing_to_next: float = Field(default=0.0, description="Span distance to the next adjacent grid line in the draft's length unit")
    coordinate: Optional[float] = Field(default=None, description="Explicit coordinate offset along axis (optional)")


class StoryDraft(BaseModel):
    """
    Represents a vertical story level or elevation datum.
    """
    model_config = ConfigDict(extra="ignore")

    name: str = Field(description="Story name, e.g. 'Ground Floor', 'Story 1', 'Roof'")
    height: float = Field(description="Floor-to-floor vertical height in the draft's length unit")
    elevation: Optional[float] = Field(default=None, description="Absolute elevation Z in the draft's length unit (optional)")


class ColumnDraft(BaseModel):
    """
    Represents a column location at a grid intersection.
    """
    model_config = ConfigDict(extra="ignore")

    grid: Tuple[str, str] = Field(description="Grid intersection identifier, e.g. ['A', '1'] or ['1', 'A']")
    section: Optional[str] = Field(default=None, description="Section mark or name, e.g. 'C450x450'")
    b: Optional[float] = Field(default=None, description="Column width b in model length units (None = draft default)")
    h: Optional[float] = Field(default=None, description="Column depth h in model length units (None = draft default)")
    stories: Optional[List[str]] = Field(default=None, description="List of story names where this column exists (None = all)")


class BeamDraft(BaseModel):
    """
    Represents a horizontal framing beam spanning between grid intersections.
    """
    model_config = ConfigDict(extra="ignore")

    from_grid: Tuple[str, str] = Field(description="Start grid intersection, e.g. ['A', '1']")
    to_grid: Tuple[str, str] = Field(description="End grid intersection, e.g. ['A', '2']")
    section: Optional[str] = Field(default=None, description="Section mark or name, e.g. 'B300x500'")
    b: Optional[float] = Field(default=None, description="Beam width b in model length units (None = draft default)")
    h: Optional[float] = Field(default=None, description="Beam depth h in model length units (None = draft default)")
    stories: Optional[List[str]] = Field(default=None, description="List of story names where this beam exists (None = all floor levels)")


class FloorPlanDraft(BaseModel):
    """
    Composite semantic layout representation extracted from drawings.
    """
    model_config = ConfigDict(extra="ignore")

    title: str = Field(default="Architectural Plan Model", description="Project title")
    units: str = Field(default=UNITS.value, description="Engineering unit system")
    grids_x: List[GridLineDraft] = Field(default_factory=list, description="Grid lines along X axis (e.g. 1, 2, 3...)")
    grids_y: List[GridLineDraft] = Field(default_factory=list, description="Grid lines along Y axis (e.g. A, B, C...)")
    stories: List[StoryDraft] = Field(default_factory=list, description="Vertical story levels (from ground up)")
    columns: List[ColumnDraft] = Field(default_factory=list, description="Explicit column placements (empty = auto-populate all grid intersections)")
    beams: List[BeamDraft] = Field(default_factory=list, description="Explicit beam lines (empty = auto-connect grid lines)")
    support_type: Literal["Fixed", "Pinned"] = Field(default="Fixed", description="Base boundary restraint type")
    default_col_b: Optional[float] = Field(default=None, description=f"Section of columns without b (model length units; None = {value_text(D.TRIAL_COLUMN_SIZE)})")
    default_col_h: Optional[float] = Field(default=None, description=f"Section of columns without h (model length units; None = {value_text(D.TRIAL_COLUMN_SIZE)})")
    default_beam_b: Optional[float] = Field(default=None, description=f"Section of beams without b (model length units; None = {value_text(D.TRIAL_BEAM_WIDTH)})")
    default_beam_h: Optional[float] = Field(default=None, description=f"Section of beams without h (model length units; None = {value_text(D.TRIAL_BEAM_DEPTH)})")
    fc: Optional[float] = Field(default=None, description="Concrete f'c in the draft's stress unit; required to build the model")
    fy: Optional[float] = Field(default=None, description=f"Longitudinal reinforcement fy in draft units (default {value_text(D.REBAR_FY)}, {D.REBAR_FY.source})")
    fyt: Optional[float] = Field(default=None, description="Transverse reinforcement fyt in draft units (default fy)")
    unit_weight: Optional[float] = Field(default=None, description=f"Concrete unit weight in the draft's weight-density unit (default {value_text(D.CONCRETE_UNIT_WEIGHT)})")
    cover: Optional[float] = Field(default=None, description=f"Clear cover in model length units (default {value_text(D.COVER)})")
    dead_load: float = Field(default=0.0, description="Line dead load on every beam (force/length; 0 = none, use apply_gravity_loads)")
    live_load: float = Field(default=0.0, description="Line live load on every beam (force/length; 0 = none, use apply_gravity_loads)")
    dead_case: str = Field(default="DEAD", description="Dead load pattern name")
    live_case: str = Field(default="LIVE", description="Live load pattern name")
    rigid_diaphragm: Optional[Union[bool, str]] = Field(
        default=None,
        description="Rigid floor diaphragm option (None/'auto' checks ASCE 7-22 §12.3.1.2, False opts out, True forces rigid Z diaphragms)",
    )
    slab_type: Optional[str] = Field(
        default=None,
        description="Floor slab construction type for ASCE 7-22 §12.3.1.2 eligibility ('concrete_slab', 'concrete_filled_metal_deck', 'untopped_metal_deck', 'wood')",
    )
    diaphragm_opening_ratio: Optional[float] = Field(
        default=None,
        description="Largest floor diaphragm cutout/opening ratio in [0.0, 1.0] for ASCE 7-22 Table 12.3-1 Type 3 check",
    )
    missing_information: List[str] = Field(default_factory=list, description="List of missing parameters requiring user clarification (e.g. story heights)")


def normalize_floor_plan_dict(raw: dict) -> FloorPlanDraft:
    """
    Tolerantly convert arbitrary LLM function calling arguments or raw dictionary
    into a validated FloorPlanDraft.
    """
    raw = dict(raw)

    # 1. Grids X
    gx_raw = raw.get("x_grids") or raw.get("grids_x") or []
    grids_x: List[GridLineDraft] = []
    for item in gx_raw:
        if isinstance(item, GridLineDraft):
            grids_x.append(item)
        elif isinstance(item, dict):
            grids_x.append(
                GridLineDraft(
                    label=str(item.get("name") or item.get("label") or ""),
                    direction="x",
                    spacing_to_next=float(item.get("spacing_to_next") or item.get("spacing") or 0.0),
                    coordinate=float(item["coordinate"]) if ("coordinate" in item and item["coordinate"] is not None) else None,
                )
            )

    # 2. Grids Y
    gy_raw = raw.get("y_grids") or raw.get("grids_y") or []
    grids_y: List[GridLineDraft] = []
    for item in gy_raw:
        if isinstance(item, GridLineDraft):
            grids_y.append(item)
        elif isinstance(item, dict):
            grids_y.append(
                GridLineDraft(
                    label=str(item.get("name") or item.get("label") or ""),
                    direction="y",
                    spacing_to_next=float(item.get("spacing_to_next") or item.get("spacing") or 0.0),
                    coordinate=float(item["coordinate"]) if ("coordinate" in item and item["coordinate"] is not None) else None,
                )
            )

    # 3. Stories
    s_raw = raw.get("stories") or []
    stories: List[StoryDraft] = []
    for item in s_raw:
        if isinstance(item, StoryDraft):
            stories.append(item)
        elif isinstance(item, dict):
            stories.append(
                StoryDraft(
                    name=str(item.get("name") or f"Story {len(stories)+1}"),
                    height=float(item.get("height") or 3.0),
                    elevation=float(item["elevation"]) if ("elevation" in item and item["elevation"] is not None) else None,
                )
            )

    # 4. Columns
    col_raw = raw.get("columns") or []
    cols: List[ColumnDraft] = []

    def _opt(key: str, *alts: str) -> Optional[float]:
        for k in (key, *alts):
            if raw.get(k) is not None:
                return float(raw[k])
        return None

    for item in col_raw:
        if isinstance(item, ColumnDraft):
            cols.append(item)
        elif isinstance(item, dict):
            if "grid" in item:
                g = tuple(item["grid"])
            else:
                gx = str(item.get("grid_x", ""))
                gy = str(item.get("grid_y", ""))
                g = (gx, gy)
            cols.append(
                ColumnDraft(
                    grid=g,
                    section=item.get("section"),
                    b=item.get("section_b") or item.get("b"),
                    h=item.get("section_h") or item.get("h"),
                )
            )

    # 5. Beams
    beam_raw = raw.get("beams") or []
    beams: List[BeamDraft] = []
    for item in beam_raw:
        if isinstance(item, BeamDraft):
            beams.append(item)
        elif isinstance(item, dict):
            if "from_grid" in item and "to_grid" in item:
                fg = tuple(item["from_grid"])
                tg = tuple(item["to_grid"])
            else:
                fg = (str(item.get("start_grid_x", "")), str(item.get("start_grid_y", "")))
                tg = (str(item.get("end_grid_x", "")), str(item.get("end_grid_y", "")))
            beams.append(
                BeamDraft(
                    from_grid=fg,
                    to_grid=tg,
                    section=item.get("section"),
                    b=item.get("section_b") or item.get("b"),
                    h=item.get("section_h") or item.get("h"),
                )
            )

    # Support & Units
    sup = str(raw.get("support_type") or raw.get("base_support") or "Fixed").capitalize()
    if sup not in ("Fixed", "Pinned"):
        sup = "Fixed"

    units = raw.get("units") or UNITS.value

    return FloorPlanDraft(
        title=str(raw.get("title") or "Architectural Plan Model"),
        units=units,
        grids_x=grids_x,
        grids_y=grids_y,
        stories=stories,
        columns=cols,
        beams=beams,
        support_type=sup,
        default_col_b=_opt("default_col_b"),
        default_col_h=_opt("default_col_h"),
        default_beam_b=_opt("default_beam_b"),
        default_beam_h=_opt("default_beam_h"),
        fc=_opt("fc"),
        fy=_opt("fy"),
        fyt=_opt("fyt"),
        unit_weight=_opt("unit_weight"),
        cover=_opt("cover"),
        dead_load=_opt("dead_load") or 0.0,
        live_load=_opt("live_load") or 0.0,
        rigid_diaphragm=raw.get("rigid_diaphragm"),
        slab_type=raw.get("slab_type"),
        diaphragm_opening_ratio=_opt("diaphragm_opening_ratio"),
    )
