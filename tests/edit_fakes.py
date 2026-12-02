"""
A fake SAP2000/ETABS ``SapModel`` and live session for the offline tests of the edit pipeline (MODEL_EDITS_PLAN.md
E1). Its behaviour is the one probed in SAP2000 27.1.0 and ETABS 23.3.2 (MODEL_EDITS_PLAN.md §8), not the code under
test:

- ``File.Save()`` writes the model file and keeps the name, the lock, and the results (P2a); ``File.Save(path)`` is a
  Save As that makes the copy the open model (P1).
- A response spectrum ``SetLoads`` on a locked model is accepted, keeps the lock, and deletes that case's results
  (P3a). ``SetModelIsLocked(False)`` deletes every result and the analysis files (P3b).
- The scale factor is an acceleration in the present length unit (P4a): 9.81 m/s² reads 9810 in kN, mm.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

LENGTH_PER_M = {6: 1.0, 5: 1000.0}  # present units code (kN, m and kN, mm) -> length unit per metre
FINISHED, NOT_RUN = 4, 1


class _Obj:
    pass


class FakeModel:
    """The open model: one response spectrum case RSX (one U1 load) and the linear static case EQX."""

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
        self._build_api()

    # ── general ──
    def GetModelFilename(self, include_path: bool = True) -> str:
        return str(self.named_file) if include_path else self.name

    def GetModelFilepath(self) -> str:
        return str(self.folder) + "\\"

    def GetModelIsLocked(self) -> bool:
        return self.locked

    def SetModelIsLocked(self, lock: bool) -> int:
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

    def _get_loads(self, case: str) -> List[Any]:
        loads = self.rsa[case]
        k = LENGTH_PER_M[self.present]
        return [len(loads), [x["direction"] for x in loads], [x["function"] for x in loads],
                [x["sf_m"] * k for x in loads], [x["csys"] for x in loads], [x["ang"] for x in loads], 0]

    def _set_loads(self, case: str, dirs: Any, funcs: Any, sfs: Any, csys: Any, angs: Any) -> int:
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
    def sap_model(self) -> FakeModel:
        assert self.connected, "the pipeline used the session before attaching"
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
