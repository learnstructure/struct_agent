"""
A fake SAP2000/ETABS ``SapModel`` and live session for the offline tests of the edit pipeline (MODEL_EDITS_PLAN.md
E1) and of the hosts on it (``struct_gui``). Its behaviour is the one probed in SAP2000 27.1.0 and ETABS 23.3.2
(MODEL_EDITS_PLAN.md §8), not the code under test:

- ``File.Save()`` writes the model file and keeps the name, the lock, and the results (P2a); ``File.Save(path)`` is a
  Save As that makes the copy the open model (P1).
- A response spectrum ``SetLoads`` on a locked model is accepted, keeps the lock, and deletes that case's results
  (P3a). ``SetModelIsLocked(False)`` deletes every result and the analysis files (P3b).
- The scale factor is an acceleration in the present length unit (P4a): 9.81 m/s² reads 9810 in kN, mm.
- Frames (E2): a frame assignment on a locked model is refused with return code 1 (P3a-1). ``GetModifiers`` with an
  array that is not of 8 returns 1 (SAP2000 27, P6 run 3), and a frame without an assignment reads all ones.
  ``GetNameListOnStory`` lists the columns below the level and the beams at it (P6). Partial fixity springs follow
  the present units ([F/L] and [FL/rad]). ``SetReleases`` refuses the unstable sets of its API page.
- ``com_errors``: call name -> the numbers (1 for the first call after it is set) of the calls that raise a COM
  error (the program busy or showing a dialog) instead of running.
- Loads, cases, and combinations (E3): ``edit_fakes_loads.py``.
- The selection (``struct_gui`` Phase A, item 5): ``SelectObj.ClearSelection`` deselects all objects;
  ``PointObj``, ``FrameObj``, and ``AreaObj.SetSelected(name, True, 0)`` select one existing object (else 1);
  ``SelectObj.GetSelected`` lists the selection with the object types 1 (point), 2 (frame), and 5 (area) (the API
  pages cited in ``struct_link.backends.csi.selection``). ``program_selection`` holds it. ``View.RefreshWindow(0)``
  and ``View.RefreshView(0, zoom)`` redraw all windows and return zero, except ``RefreshWindow`` of an ETABS fake,
  which returns -99 as ETABS 23 did (probe cited in ``struct_link.backends.csi.selection``). ``refreshed_selections``
  holds the call and the selection at each redraw.
- ``api_calls``: set to a list, and every call made through the session's ``sap_model`` is recorded in it by its
  dotted path (``CallRecorder``), e.g. ``"FrameObj.SetSelected"``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from struct_link.backends.csi.com import COMError

from .edit_fakes_loads import _LoadApi

LENGTH_PER_M = {6: 1.0, 5: 1000.0}  # present units code (kN, m and kN, mm) -> length unit per metre
FINISHED, NOT_RUN = 4, 1


class _Obj:
    pass


# ── frames (E2) ──────────────────────────────────────────────────────────────────────────────────────────────────
# Two-story frame of 6 m bay and 3 m stories: columns C1, C2 (story 1), C3, C4 (story 2), beams B1 (z = 3), B2
# (z = 6). ETABS unique names are the SAP2000 names; their labels are given below.
FRAMES = ("C1", "C2", "C3", "C4", "B1", "B2")
ETABS_LABELS = {"C1": ("C1", "Story1"), "C2": ("C2", "Story1"), "C3": ("C1", "Story2"), "C4": ("C2", "Story2"),
                "B1": ("B1", "Story1"), "B2": ("B1", "Story2")}


class _FrameApi:
    """The frame calls of the fake model (E2)."""

    def _init_frames(self) -> None:
        self.frames = {n: {"section": "R40" if n.startswith("C") else "B30", "auto": "", "mods": None,
                           "ii": [False] * 6, "jj": [False] * 6, "sv": [0.0] * 6, "ev": [0.0] * 6} for n in FRAMES}
        self.props = ["R40", "R50", "B30", "B35", "AUTO1"]
        self.groups = {"G1": [(2, "C1"), (2, "C2"), (1, "5")], "EMPTY": [(1, "5")]}
        self.stories = {"Story1": ["C1", "C2", "B1"], "Story2": ["C3", "C4", "B2"]}

    def _build_frame_api(self) -> None:
        fake = self
        fo = self.FrameObj = _Obj()
        fo.GetNameList = lambda n, names: [len(fake.frames), list(fake.frames), 0]
        fo.GetSection = lambda name, p, a: [fake.frames[name]["section"], fake.frames[name]["auto"], 0]
        fo.SetSection = lambda name, prop, item=0, *a: fake._frame_set(name, "SetSection", section=prop)
        fo.GetModifiers = lambda name, values: fake._get_mods(name, values)
        fo.SetModifiers = lambda name, values, item=0: fake._frame_set(name, "SetModifiers", mods=list(values))
        fo.DeleteModifiers = lambda name, item=0: fake._frame_set(name, "DeleteModifiers", mods=None)
        fo.GetReleases = lambda name, *a: fake._get_releases(name)
        fo.SetReleases = lambda name, ii, jj, sv, ev, item=0: fake._set_releases(name, ii, jj, sv, ev)
        fo.GetLabelFromName = lambda name, l, s: [*ETABS_LABELS[name], 0]
        fo.GetNameListOnStory = lambda story, n, names: [len(fake.stories[story]), list(fake.stories[story]), 0]
        fo.GetDesignOrientation = lambda name, o: [1 if name.startswith("C") else 2, 0]
        self.PropFrame = _Obj()
        self.PropFrame.GetNameList = lambda n, names: [len(fake.props), list(fake.props), 0]
        self.GroupDef = _Obj()
        self.GroupDef.GetNameList = lambda n, names: [len(fake.groups), list(fake.groups), 0]
        self.GroupDef.GetAssignments = lambda g, n, t, names: [len(fake.groups[g]), [x[0] for x in fake.groups[g]],
                                                               [x[1] for x in fake.groups[g]], 0]
        self.Story = _Obj()
        self.Story.GetNameList = lambda n, names: [len(fake.stories), list(fake.stories), 0]

    def _frame_set(self, name: str, call: str, **values: Any) -> int:
        self._com(call)
        if self.locked:
            return 1  # P3a-1: a frame assignment on a locked model is refused
        if "section" in values and values["section"] not in self.props:
            return 1
        self.changes.append((call, name, *values.values()))
        self.frames[name].update(values)
        if call == "SetSection":
            self.frames[name]["auto"] = ""  # a section replaces an auto select list
        return 0

    def _get_mods(self, name: str, values: Any) -> List[Any]:
        self._com("GetModifiers")
        if len(values) != 8:
            return [list(values), 1]  # SAP2000 27 refuses an array that is not of 8 (P6 run 3)
        mods = self.frames[name]["mods"]
        return [[1.0] * 8 if mods is None else list(mods), 0]

    def _spring_factors(self) -> List[float]:
        """Present-unit value per kN, m value: [F/L] x3 then [FL/rad] x3."""
        k = LENGTH_PER_M[self.present]
        return [1.0 / k] * 3 + [k] * 3

    def _get_releases(self, name: str) -> List[Any]:
        f, fr = self._spring_factors(), self.frames[name]
        springs = [[v * c for v, c in zip(fr[end], f)] for end in ("sv", "ev")]
        return [list(fr["ii"]), list(fr["jj"]), *springs, 0]

    def _set_releases(self, name: str, ii: Any, jj: Any, sv: Any, ev: Any) -> int:
        both = [a and b for a, b in zip(ii, jj)]
        if any(both[:4]) or (both[4] and (ii[2] or jj[2])) or (both[5] and (ii[1] or jj[1])):
            return 1  # unstable (SetReleases_{Frame_Object}.htm, Remarks)
        f = self._spring_factors()
        return self._frame_set(name, "SetReleases", ii=list(ii), jj=list(jj), sv=[v / c for v, c in zip(sv, f)],
                               ev=[v / c for v, c in zip(ev, f)])


class FakeModel(_FrameApi, _LoadApi):
    """The open model: one response spectrum case RSX (one U1 load), the linear static cases DEAD and EQX, and the
    modal case MODAL; the load patterns DEAD and EQX (E3: ``edit_fakes_loads.py``)."""

    def __init__(self, folder: Path, name: str = "frame.sdb", text_suffix: str = ".$2k", locked: bool = True,
                 present: int = 6) -> None:
        self.folder, self.name = Path(folder), name
        self.text_file = self.folder / (Path(name).stem + text_suffix)
        self.named_file = self.folder / name if text_suffix == ".$2k" else self.text_file  # ETABS names the .$et
        self.folder.mkdir(parents=True, exist_ok=True)
        stem = Path(name).stem
        for suffix, content in ((Path(name).suffix, b"model"), (text_suffix, b"text"), (".Y00", b"results"),
                                (".K_0", b"stiffness")):
            (self.folder / (stem + suffix)).write_bytes(content)
        self.locked, self.present = locked, present
        self.status: Dict[str, int] = {"DEAD": FINISHED, "MODAL": FINISHED, "EQX": FINISHED, "RSX": FINISHED}
        self.rsa: Dict[str, List[Dict[str, Any]]] = {
            "RSX": [{"direction": "U1", "function": "RSF", "sf_m": 9.81, "csys": "GLOBAL", "ang": 0.0}]}
        self.base: Dict[str, Tuple[float, float]] = {"RSX": (800.0, 12.0), "EQX": (1000.0, 0.0)}
        self.changes: List[Tuple[Any, ...]] = []   # every call that changes the model or its files
        self.units_log: List[int] = []             # present units of each SetLoads
        self.store_factor = 1.0                    # != 1: SetLoads stores another value (a failed read-back)
        self.selected: set = set()
        self.com_errors: Dict[str, set] = {}
        self.call_counts: Dict[str, int] = {}
        self.program_selection: List[Tuple[int, str]] = []  # (object type, name) selected in the program
        self.refreshed_selections: List[Tuple[str, List[Tuple[int, str]]]] = []  # View call, selection at redraw
        self.api_calls: Optional[List[str]] = None          # a list: the calls through FakeSession.sap_model
        self._init_frames()
        self._init_loads()
        self._build_api()
        self._build_frame_api()
        self._build_load_api()
        self._build_selection_api()

    # ── general ──
    def GetModelFilename(self, include_path: bool = True) -> str:
        return str(self.named_file) if include_path else self.name

    def GetModelFilepath(self) -> str:
        return str(self.folder) + "\\"

    def GetModelIsLocked(self) -> bool:
        return self.locked

    def SetModelIsLocked(self, lock: bool) -> int:
        self._com("SetModelIsLocked")
        self.changes.append(("SetModelIsLocked", lock))
        if not lock:
            self.locked = False
            self.status = {k: NOT_RUN for k in self.status}
            for p in self.folder.glob(Path(self.name).stem + ".[YK]*"):
                p.unlink()
        else:
            self.locked = True
        return 0

    def GetPresentUnits(self) -> int:
        return self.present

    def SetPresentUnits(self, code: int) -> int:
        self._com("SetPresentUnits")
        self.present = code
        return 0

    def GetVersion(self, version: str, number: float) -> List[Any]:
        return ["27.1.0", 27.1, 0]

    # ── API objects ──
    def _build_api(self) -> None:
        fake = self
        self.LoadCases = _Obj()
        self.LoadCases.ResponseSpectrum = _Obj()
        self.LoadCases.ResponseSpectrum.GetLoads = lambda case, *a: fake._get_loads(case)
        self.LoadCases.ResponseSpectrum.SetLoads = lambda case, n, d, f, sf, cs, an: fake._set_loads(case, d, f, sf, cs, an)
        self.LoadCases.GetTypeOAPI = lambda name, a, b: [4 if name == "RSX" else 1, 0, 0]
        self.Analyze = _Obj()
        self.Analyze.GetCaseStatus = lambda *a: [len(fake.status), list(fake.status), list(fake.status.values()), 0]
        self.RespCombo = _Obj()
        self.RespCombo.GetNameList = lambda *a: [0, [], 0]
        self.Results = _Obj()
        self.Results.BaseReact = lambda *a: fake._base_react()
        setup = self.Results.Setup = _Obj()
        setup.GetCaseSelectedForOutput = lambda c, *a: [c in fake.selected, 0]
        setup.GetComboSelectedForOutput = lambda c, *a: [False, 0]
        setup.GetOptionModeShape = lambda *a: [1, 1, False, 0]
        setup.SetOptionModeShape = lambda *a: 0
        setup.DeselectAllCasesAndCombosForOutput = lambda: (fake.selected.clear(), 0)[1]
        setup.SetCaseSelectedForOutput = lambda name: (fake.selected.add(name), 0)[1]
        setup.SetComboSelectedForOutput = lambda name: 0
        self.File = _Obj()
        self.File.Save = lambda path="": fake._save(path)

    def _build_selection_api(self) -> None:
        fake = self
        self.SelectObj = _Obj()
        self.SelectObj.ClearSelection = lambda: (fake.program_selection.clear(), 0)[1]
        self.SelectObj.GetSelected = lambda n, types, names: [
            len(fake.program_selection), [c for c, _ in fake.program_selection],
            [x for _, x in fake.program_selection], 0]
        existing = {1: lambda: [str(k) for k in range(1, 7)], 2: lambda: list(fake.frames), 5: lambda: fake.areas}
        for api, code in (("PointObj", 1), ("FrameObj", 2), ("AreaObj", 5)):
            getattr(self, api).SetSelected = lambda name, sel, item=0, code=code: fake._select(
                code, name, sel, item, existing[code]())
        etabs = self.named_file == self.text_file  # an ETABS fake names its .$et file
        self.View = _Obj()
        self.View.RefreshWindow = lambda window=0: -99 if etabs else fake._refresh("RefreshWindow", window)
        self.View.RefreshView = lambda window=0, zoom=True: fake._refresh("RefreshView", window)

    def _refresh(self, call: str, window: int) -> int:
        if window != 0:  # the fake has one window, number 0 is all windows
            return 1
        self.refreshed_selections.append((call, list(self.program_selection)))
        return 0

    def _select(self, code: int, name: str, selected: bool, item: int, existing: List[str]) -> int:
        if name not in existing or item != 0 or selected is not True:
            return 1
        if (code, name) not in self.program_selection:
            self.program_selection.append((code, name))
        return 0

    def _com(self, call: str) -> None:
        if call not in self.com_errors:
            return
        self.call_counts[call] = self.call_counts[call] + 1 if call in self.call_counts else 1
        if self.call_counts[call] in self.com_errors[call]:
            raise COMError(-2147418111, "Call was rejected by callee.", None)

    def _get_loads(self, case: str) -> List[Any]:
        self._com("GetLoads")
        loads = self.rsa[case]
        k = LENGTH_PER_M[self.present]
        return [len(loads), [x["direction"] for x in loads], [x["function"] for x in loads],
                [x["sf_m"] * k for x in loads], [x["csys"] for x in loads], [x["ang"] for x in loads], 0]

    def _set_loads(self, case: str, dirs: Any, funcs: Any, sfs: Any, csys: Any, angs: Any) -> int:
        self._com("SetLoads")
        self.changes.append(("SetLoads", case, list(sfs)))
        self.units_log.append(self.present)
        k, factor = LENGTH_PER_M[self.present], self.store_factor
        self.store_factor = 1.0  # only the next call stores another value
        self.rsa[case] = [{"direction": d, "function": f, "sf_m": s * factor / k, "csys": c, "ang": a}
                          for d, f, s, c, a in zip(dirs, funcs, sfs, csys, angs)]
        if self.locked:
            self.status[case] = NOT_RUN  # P3a: accepted on a locked model; the case's results are deleted
        return 0

    def _base_react(self) -> List[Any]:
        rows = [c for c in self.selected if c in self.base and self.status[c] == FINISHED]
        fx = [self.base[c][0] for c in rows]
        fy = [self.base[c][1] for c in rows]
        zeros = [0.0] * len(rows)
        return [len(rows), rows, ["Max"] * len(rows), zeros, fx, fy, zeros, zeros, zeros, zeros, 0.0, 0.0, 0.0, 0]

    def _save(self, path: str) -> int:
        self.changes.append(("File.Save", path))
        if path:  # P1: Save As makes the copy the open model
            self.folder, self.name = Path(path).parent, Path(path).name
        (self.folder / self.name).write_bytes((self.folder / self.name).read_bytes() + b"+saved")
        self.text_file.write_bytes(b"text+saved")
        return 0


class CallRecorder:
    """Forwards to a fake API object and records the dotted path of every call made through it."""

    def __init__(self, target: Any, calls: List[str], path: str = "") -> None:
        self._target, self._calls, self._path = target, calls, path

    def __getattr__(self, name: str) -> Any:
        return CallRecorder(getattr(self._target, name), self._calls, f"{self._path}.{name}" if self._path else name)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self._calls.append(self._path)
        return self._target(*args, **kwargs)


class FakeSession:
    """The part of ``CsiLiveSession`` the edit pipeline uses."""

    PROGRAM = "SAP2000"
    IMAGE_NAME = "SAP2000.exe"

    def __init__(self, model: FakeModel) -> None:
        self._fake = model
        self.attached_pid = None
        self.connected = False

    def attach(self, pid: Any = None) -> None:
        self.attached_pid, self.connected = pid, True

    @property
    def sap_model(self) -> Any:
        assert self.connected, "the pipeline used the session before attaching"
        if self._fake.api_calls is not None:
            return CallRecorder(self._fake, self._fake.api_calls)
        return self._fake

    @property
    def version(self) -> str:
        return "27.1.0"

    def is_connected(self) -> bool:
        return self.connected

    def close(self) -> None:
        self.connected = False


def install(monkeypatch: Any, model: FakeModel, pids: Any = (4242,)) -> List[FakeSession]:
    """Route the edit pipeline's attach to ``model`` (process IDs ``pids``); returns the sessions it opens."""
    import struct_agent.edits.attach as attach_module

    sessions: List[FakeSession] = []

    def factory(key: str) -> FakeSession:
        sessions.append(FakeSession(model))
        return sessions[-1]

    monkeypatch.setattr(attach_module, "get_live_session", factory)
    monkeypatch.setattr(attach_module, "program_pids", lambda image: set(pids))
    return sessions
