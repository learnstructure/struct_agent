"""
Splitting a section into several with the same properties, so that members of one section can be resized apart
(plan D26: the section is the group of members, as in SAP2000 and ETABS).

``plan_section_split`` states the new sections and their members without changing the project, for the tool and for a preview;
``apply_section_split`` makes that split; ``split_section`` is the tool.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple, get_args

from struct_core import classify_frame_members

from ..model_check._query_helpers import _StoryResolver
from .base import AgentError, ToolResult
from .result_filters import member_index

SplitBy = Literal["story", "beam_line", "members"]
SPLIT_WAYS: Tuple[SplitBy, ...] = get_args(SplitBy)
NO_STORY = "Unassigned"     # of ``member_index``


@dataclass(frozen=True)
class SectionGroup:
    """A section and its members, in the order of the model."""

    section_id: str
    element_ids: Tuple[Any, ...]


@dataclass(frozen=True)
class SectionSplit:
    """What a split makes of one section."""

    section_id: str
    new_sections: Tuple[SectionGroup, ...]
    kept: Tuple[Any, ...]     # members that keep the old section; empty: the section is removed
    # Continuous beam lines of the split members that then have more than one section: their beams and their sections
    mixed_beam_lines: Tuple[Tuple[Tuple[Any, ...], Tuple[str, ...]], ...]


def plan_section_split(
    project: Any, *, section_id: str, by: SplitBy, stories: Optional[Sequence[Sequence[str]]] = None,
    element_ids: Optional[Sequence[Any]] = None, new_section_id: Optional[str] = None,
) -> SectionSplit:
    """
    The split of ``section_id`` by ``'story'``, ``'beam_line'`` or ``'members'``; ``ValueError`` states why it is refused.

    ``'story'``: one section per story, or per list of ``stories``; members of the stories that no list names keep the old
    section. ``'beam_line'``: one section per continuous beam line, in the order of ``aci318.adapters.model_beam_lines``.
    ``'members'``: ``element_ids`` get the section ``new_section_id``, and the others keep the old one.
    """
    from aci318.adapters import model_beam_lines

    model = project.model
    section = next((s for s in model.sections if str(s.id) == str(section_id)), None)
    if section is None:
        raise ValueError(f"The model has no section {section_id!r}; its sections are {[str(s.id) for s in model.sections]}.")
    _refuse_foreign_arguments(by, stories, element_ids, new_section_id)
    users = [e.id for e in model.elements if getattr(e, "section_id", None) == section.id]
    if not users:
        raise ValueError(f"No member uses section {section_id!r}: there is nothing to split.")
    lines = model_beam_lines(model)
    if by == "story":
        groups = _by_story(project, str(section.id), users, stories)
    elif by == "beam_line":
        groups = _by_beam_line(model, str(section.id), users, lines)
    else:
        groups = _by_members(str(section.id), users, {str(e.id) for e in model.elements}, element_ids or [], new_section_id)
    moved = {i for g in groups for i in g.element_ids}
    kept = tuple(i for i in users if i not in moved)
    if len(groups) + bool(kept) < 2:
        raise ValueError(f"Splitting section {section_id!r} by {by} gives only one group of {len(users)} member(s): nothing "
                         "would change but the name.")
    taken = {str(s.id) for s in [*model.sections, *model.shell_sections]}
    existing = [g.section_id for g in groups if g.section_id in taken]
    if existing:
        raise ValueError(f"The model already has section(s) {existing}: rename them, or split by members with another name.")
    return SectionSplit(str(section.id), tuple(groups), kept, _mixed_lines(model, lines, users, groups))


def _refuse_foreign_arguments(
    by: str, stories: Optional[Sequence[Any]], element_ids: Optional[Sequence[Any]], new_section_id: Optional[str]
) -> None:
    if by not in SPLIT_WAYS:
        raise ValueError(f"by must be one of {list(SPLIT_WAYS)}, got {by!r}.")
    if by != "story" and stories is not None:
        raise ValueError(f"stories belongs to by='story', not to by={by!r}.")
    if by != "members" and (element_ids is not None or new_section_id is not None):
        raise ValueError(f"element_ids and new_section_id belong to by='members', not to by={by!r}.")
    if by == "members" and not (element_ids and str(new_section_id or "").strip()):
        raise ValueError("by='members' needs element_ids, the members of the new section, and new_section_id, its name.")


def section_stories(project: Any, section_id: str) -> List[str]:
    """The stories of the members of ``section_id`` (the story of the upper end), lowest first; ``ValueError`` where a member
    has none."""
    users = [e.id for e in project.model.elements if str(getattr(e, "section_id", None)) == str(section_id)]
    story_of = _stories_of_members(project, section_id, users)
    return _StoryResolver.from_model(project.model, None).ordered_story_names(list(story_of.values()))


def _stories_of_members(project: Any, section_id: str, users: List[Any]) -> Dict[Any, str]:
    index = member_index(project, [str(i) for i in users])
    without = [str(i) for i in users if index[str(i)][1] == NO_STORY]
    if without:
        raise ValueError(f"Member(s) {without[:10]} of section {section_id!r} belong to no story.")
    return {i: index[str(i)][1] for i in users}


def _by_story(
    project: Any, section_id: str, users: List[Any], stories: Optional[Sequence[Sequence[str]]]
) -> List[SectionGroup]:
    story_of = _stories_of_members(project, section_id, users)
    resolver = _StoryResolver.from_model(project.model, None)
    if stories is None:
        lists = [[story] for story in resolver.ordered_story_names(list(story_of.values()))]
    else:
        lists = [resolver.ordered_story_names(group) for group in stories]
    known = [name for name, _ in resolver.levels]
    named = [story for group in lists for story in group]
    unknown = [s for s in named if s not in known]
    if unknown:
        raise ValueError(f"The model has no story {unknown}; its stories are {known}.")
    twice = sorted({s for s in named if named.count(s) > 1})
    if twice:
        raise ValueError(f"Story {twice} is in two lists: a member can have one section only.")
    groups = []
    for group in lists:
        members = tuple(i for i in users if story_of[i] in group)
        if not members:
            raise ValueError(f"No member of section {section_id!r} is in the stories {list(group)}.")
        name = group[0] if len(group) == 1 else f"{group[0]}-{group[-1]}"
        groups.append(SectionGroup(f"{section_id}_{name}", members))
    return groups


def _by_beam_line(model: Any, section_id: str, users: List[Any], lines: List[List[Any]]) -> List[SectionGroup]:
    roles = classify_frame_members(model)
    others = [str(i) for i in users if roles.get(i) != "beam"]
    if others:
        raise ValueError(f"Section {section_id!r} is also used by {others[:10]}, which are not beams: only a section of beams is "
                         "split by beam line. Split it by members first.")
    using = set(users)
    members = [tuple(i for i in line if i in using) for line in lines]
    return [SectionGroup(f"{section_id}_L{number}", line) for number, line in enumerate((m for m in members if m), start=1)]


def _by_members(
    section_id: str, users: List[Any], known: set, element_ids: Sequence[Any], new_section_id: Optional[str]
) -> List[SectionGroup]:
    wanted = {str(i) for i in element_ids}
    unknown = sorted(wanted - known)
    if unknown:
        raise ValueError(f"The model has no member(s) {unknown[:10]}.")
    foreign = sorted(wanted - {str(i) for i in users})
    if foreign:
        raise ValueError(f"Member(s) {foreign[:10]} do not use section {section_id!r}.")
    return [SectionGroup(str(new_section_id).strip(), tuple(i for i in users if str(i) in wanted))]


def _mixed_lines(
    model: Any, lines: List[List[Any]], users: List[Any], groups: List[SectionGroup]
) -> Tuple[Tuple[Tuple[Any, ...], Tuple[str, ...]], ...]:
    """The beam lines with a member of the split section whose beams then have more than one section."""
    sections = {e.id: str(e.section_id) for e in model.elements if getattr(e, "section_id", None) is not None}
    sections.update({i: g.section_id for g in groups for i in g.element_ids})
    using, mixed = set(users), []
    for line in lines:
        names = tuple(dict.fromkeys(sections[i] for i in line))
        if len(names) > 1 and using & set(line):
            mixed.append((tuple(line), names))
    return tuple(mixed)


def apply_section_split(project: Any, split: SectionSplit) -> None:
    """Make ``split`` in the project: copy the section with every property, and the records of its defaults, for each new one;
    reassign the members; remove the old section where no member keeps it."""
    model = project.model
    position, old = next((n, s) for n, s in enumerate(model.sections) if str(s.id) == split.section_id)
    copies = [old.model_copy(deep=True, update={"id": g.section_id}) for g in split.new_sections]
    records = _records_of(project, split.section_id)
    copied = [r.model_copy(update={"applies_to": g.section_id + r.applies_to[len(split.section_id):]})
              for g in split.new_sections for r in records]
    new_id = {i: g.section_id for g in split.new_sections for i in g.element_ids}
    model.sections[position:position + 1] = ([old] if split.kept else []) + copies
    for element in model.elements:
        if element.id in new_id:
            element.section_id = new_id[element.id]
    dropped = [] if split.kept else records
    project.defaults_applied = [r for r in project.defaults_applied if r not in dropped] + copied


def _records_of(project: Any, section_id: str) -> List[Any]:
    """The records of defaults that name the section, or one of its dimensions ('COL.col_b')."""
    other_ids = {str(x.id) for x in [*project.model.sections, *project.model.materials]} - {section_id}
    return [r for r in project.defaults_applied if r.applies_to is not None
            and (r.applies_to == section_id or (r.applies_to.startswith(f"{section_id}.") and r.applies_to not in other_ids))]


def split_section(
    project: Any, *, section_id: str, by: SplitBy, stories: Optional[List[List[str]]] = None,
    element_ids: Optional[List[str]] = None, new_section_id: Optional[str] = None,
) -> ToolResult:
    """Split a section into several with the same properties (``plan_section_split``), so that a later change of one
    section does not change the members of the others. No property of a member changes. A refused split changes nothing.
    The analysis results become stale, because the sections of the model changed."""
    if project is None or getattr(project, "model", None) is None:
        return ToolResult.failure(
            "split_section", AgentError(error_type="missing_input", message="No Project provided to split_section."))
    try:
        split = plan_section_split(project, section_id=section_id, by=by, stories=stories, element_ids=element_ids,
                                   new_section_id=new_section_id)
    except ValueError as exc:
        return ToolResult.failure("split_section", AgentError(error_type="invalid_input", message=str(exc)))
    apply_section_split(project, split)
    data: Dict[str, Any] = {
        "project": project,
        "section_id": split.section_id,
        "new_sections": [{"section_id": g.section_id, "element_ids": [str(i) for i in g.element_ids]} for g in split.new_sections],
        "old_section": {"removed": not split.kept, "element_ids": [str(i) for i in split.kept]},
        "beam_lines_with_several_sections": [
            {"element_ids": [str(i) for i in line], "section_ids": list(names)} for line, names in split.mixed_beam_lines],
        "note": "The new sections are copies: no member changed its size, material or cover. Run the analysis and the design "
                "again before the next check." + (" A resize of one section of a beam line gives the line a step in depth or "
                                                  "width." if split.mixed_beam_lines else ""),
    }
    return ToolResult.success("split_section", data=data, next_suggested_stage="MODEL_CREATED")
