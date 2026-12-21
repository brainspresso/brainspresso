"""
Repair common defects of BIDS metadata, after download.

Hosted copies of older datasets often have metadata that the BIDS
validator rejects. These repairs are conservative: they only rewrite
values whose meaning is unambiguous, and they never touch images.

JSON files
----------
* Invalid JSON: control characters in strings, non-breaking spaces,
  trailing commas, empty values (`"FlipAngle" :, 7.0`), single quotes,
  missing commas between lines.
* Numbers stored as strings: `"3T"` -> 3, `"6/8"` -> 0.75, `"6:00"`
  (mm:ss durations) -> 360, and fractions mangled into dates by
  spreadsheets (`"8-Jul"` -> 7/8). Other text values of numeric
  fields (`"EchoTime": "Min Full"`) are moved to `<Field>Text`.
* `SliceTiming` in milliseconds (all larger than `RepetitionTime` in
  seconds) -> seconds.
* `dataset_description.json`: string fields given as lists are joined,
  list fields (`Authors`, `Funding`...) given as a string become lists.
* `*_mt-on_*.json`/`*_mt-off_*.json` without `MTState`: true/false.
* `*_MP2RAGE.json` with `RepetitionTime` but no
  `RepetitionTimePreparation`: the former is the latter.
* `*_phasediff.json` without `EchoTime1`/`EchoTime2` (dcm2niix output):
  taken from `EchoTime` of the sibling `magnitude1` and of the phase
  difference image itself.

Archive repairs
---------------
Not applied by `repair_json`/`repair_tsv` (hosted trees are unchanged):
the roasters of archives (PRIME-DE) call them on the files they read.
A hosted dataset may opt in to `task_name` (`bids.hosted.TaskNames`,
e.g. NSD, whose sidecars lack `TaskName`): its metadata roast applies
it, with the other repairs, to sidecars that inherit no `TaskName`.

* `rename_keys`: misspelt keys (`MagneticFieldStrenth`,
  `ManufacturesModelName`) take their BIDS name when it is absent
  (`KEY_TYPOS`); the abbreviations `TE` and `TI` become `EchoTime` and
  `InversionTime` when absent and their value is a number in seconds
  (below 1 s and 10 s: a larger one may be in milliseconds, and is left
  as it is).
* `task_name`: sidecars of task data (`*_task-<label>_bold.json`,
  `cbv`, `phase`) without `TaskName` (REQUIRED) take the label of the
  task entity (an upper-level sidecar of a hosted tree may give another
  `TaskName`, which a lower-level one would override).
* `unquote`: cells quoted as in a CSV file (`"participant_id"`).

File names
----------
* `repair_name`: entities written with an underscore (`run_1`,
  `acq_mp2rage`) take their dash, then the entities are put in the BIDS
  order (`reorder_entities`).

Field maps
----------
* `IntendedFor` given as a free-text tag instead of paths (`"fMRI"`,
  `"dwi"`): replaced with the subject's (and session's) local images of
  that datatype, or removed if there are none.
* With `trim`, targets that are not present locally are removed (as
  for tables, so that a subset is self-consistent).

TSV files
---------
* Windows line endings, header cells separated by spaces.
* Missing values (`N/A`, `NA`, `NaN`, empty) -> `n/a`.
* `participants.tsv`: `sub-` prefix added to `participant_id`.
* `*_sessions.tsv`: a `session`/`session_id` column is moved first, as
  `session_id` with a `ses-` prefix; rows that repeat a session (one
  row per scan) are merged, dropping the columns that differ.
"""

from __future__ import annotations

import fnmatch
import json
import math
import re
from logging import getLogger
from pathlib import Path
from typing import Callable, Iterable

lg = getLogger(__name__)

NUMERIC_KEYS = frozenset(
    {
        "MagneticFieldStrength",
        "RepetitionTime",
        "EchoTime",
        "EchoTime1",
        "EchoTime2",
        "FlipAngle",
        "InversionTime",
        "EffectiveEchoSpacing",
        "TotalReadoutTime",
        "SliceThickness",
        "SpacingBetweenSlices",
        "PartialFourier",
        "ParallelReductionFactorInPlane",
        "MultibandAccelerationFactor",
        "DwellTime",
        "PixelBandwidth",
        "AcquisitionDuration",
        "DelayTime",
        "NumberOfVolumesDiscardedByScanner",
        "NumberOfVolumesDiscardedByUser",
        "PhaseResolution",
        "PercentPhaseFieldOfView",
        "PercentSampling",
    }
)
LIST_KEYS = frozenset(
    {
        "Authors",
        "Funding",
        "ReferencesAndLinks",
        "EthicsApprovals",
    }
)
STRING_KEYS = frozenset(
    {
        "Acknowledgements",
        "HowToAcknowledge",
        "License",
        "DatasetDOI",
        "Name",
        "BIDSVersion",
    }
)
MISSING = frozenset({"", "N/A", "NA", "NaN", "nan", "NULL", "null", "None"})
#: Misspelt keys -> their BIDS name (taken when the BIDS name is absent)
KEY_TYPOS = {
    "MagneticFieldStrenth": "MagneticFieldStrength",
    "ManufacturesModelName": "ManufacturersModelName",
}
#: Abbreviated keys -> (BIDS name, largest value that is unambiguously in
#: seconds): renamed when the BIDS name is absent
KEY_ABBREVIATIONS = {
    "TE": ("EchoTime", 1.0),
    "TI": ("InversionTime", 10.0),
}
#: Suffixes of task data, whose sidecars REQUIRE `TaskName`
TASK_SUFFIXES = frozenset({"bold", "cbv", "phase"})
#: Order of the entities in BIDS file names
ENTITY_ORDER = (
    "sub",
    "ses",
    "sample",
    "task",
    "tracksys",
    "acq",
    "nuc",
    "voi",
    "ce",
    "trc",
    "stain",
    "rec",
    "dir",
    "run",
    "mod",
    "echo",
    "flip",
    "inv",
    "mt",
    "part",
    "proc",
    "hemi",
    "space",
    "split",
    "recording",
    "chunk",
    "seg",
    "res",
    "den",
    "label",
    "desc",
)
MONTHS = {
    m: i + 1
    for i, m in enumerate(
        "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    )
}


# ----------------------------------------------------------------------
#   JSON
# ----------------------------------------------------------------------


def loads(text: str):
    """Parse JSON, repairing common syntax errors if needed."""
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError:
        pass
    fixed = text.replace("\xa0", " ")
    try:
        return json.loads(fixed, strict=False)
    except json.JSONDecodeError:
        pass
    fixed = re.sub(r":\s*,", ":", fixed)  # "a" :, 7
    fixed = re.sub(r",(\s*[}\]])", r"\1", fixed)  # trailing comma
    fixed = re.sub(r"'([^'\"\n]*)'", r'"\1"', fixed)  # 'single'
    # missing comma at the end of a line: `"a": 1\n "b": 2`
    fixed = re.sub(r'([0-9"\]}]|true|false|null)(\s*\n\s*")', r"\1,\2", fixed)
    return json.loads(fixed, strict=False)


def to_number(value, key: str = ""):
    """Convert a string holding a number to a number (or return None)."""
    if isinstance(value, (int, float)) or not isinstance(value, str):
        return None
    text = value.strip()
    try:
        number = float(text)
        if not math.isfinite(number):
            return None  # ("NaN", "inf": no JSON number)
        return int(number) if number.is_integer() else number
    except ValueError:
        pass
    m = re.fullmatch(r"([0-9.]+)\s*/\s*([0-9.]+)", text)  # 6/8
    if m:
        return round(float(m.group(1)) / float(m.group(2)), 10)
    m = re.fullmatch(r"(\d+)-([A-Z][a-z]{2})", text)  # 8-Jul
    if m and m.group(2) in MONTHS and key == "PartialFourier":
        return MONTHS[m.group(2)] / int(m.group(1))
    m = re.fullmatch(r"(\d+):(\d{2})", text)  # 6:00
    if m and key == "AcquisitionDuration":
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.fullmatch(r"([0-9.]+)\s*T", text)  # 3T
    if m and key == "MagneticFieldStrength":
        return float(m.group(1)) if "." in m.group(1) else int(m.group(1))
    return None


def fix_sidecar(meta: dict, name: str = "") -> dict:
    """Coerce values of a sidecar or dataset description."""
    out = {}
    for key, value in meta.items():
        if isinstance(value, str):
            value = value.replace("\t", " ")
        if key in NUMERIC_KEYS and isinstance(value, str):
            number = to_number(value, key)
            if number is None:
                out[f"{key}Text"] = value
                continue
            value = number
        if name == "dataset_description.json":
            if key in STRING_KEYS and isinstance(value, list):
                value = "; ".join(str(v) for v in value)
            if key in LIST_KEYS and isinstance(value, str):
                value = [value]
            if key == "Authors" and isinstance(value, list):
                value = [re.sub(r"\s+", " ", str(v)).strip() for v in value]
        out[key] = value
    tr = out.get("RepetitionTime")
    timing = out.get("SliceTiming")
    if (
        isinstance(tr, (int, float))
        and isinstance(timing, list)
        and timing
        and all(isinstance(t, (int, float)) for t in timing)
    ):
        if max(timing) > tr and max(timing) / 1000 < tr:
            out["SliceTiming"] = [round(t / 1000, 6) for t in timing]
    return out


def _read_utf8(path: Path) -> str | None:
    """
    Text of a file to repair in place (None: not valid UTF-8).

    Decoded strictly: a file that is not valid UTF-8 is left as it is,
    with a warning, as text decoded with replacement characters must
    never be written back (it would lose the original bytes).
    """
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        lg.warning(f"{path}: not valid UTF-8, not repaired ({e})")
        return None


def repair_sidecar(
    meta: dict,
    name: str = "",
    sibling: Callable[[str], dict | None] | None = None,
) -> dict:
    """
    Repair the content of a sidecar (or dataset description).

    The pure part of `repair_json`: `fix_sidecar`, then the rules that
    depend on the name of the file (`MTState`, `MP2RAGE`, `phasediff`).
    Neither `rename_keys` nor `task_name` (archive repairs) is applied
    (a hosted roast applies `task_name` where a dataset opts in to it,
    `bids.hosted.render`).

    Parameters
    ----------
    meta : dict
        Content of the sidecar
    name : str
        Its file name
    sibling : callable(name) -> dict | None, optional
        Content of a sibling sidecar (same folder), by file name: the
        phase difference reads `EchoTime` of its `magnitude1`

    Returns
    -------
    dict
        The repaired content (a new dictionary)
    """
    fixed = fix_sidecar(meta, name)
    mt = re.search(r"_mt-(on|off)_", name)
    if mt and "MTState" not in fixed:
        fixed["MTState"] = mt.group(1) == "on"
    if (
        name.endswith("_MP2RAGE.json")
        and "RepetitionTimePreparation" not in fixed
        and isinstance(fixed.get("RepetitionTime"), (int, float))
    ):
        fixed["RepetitionTimePreparation"] = fixed.pop("RepetitionTime")
    if name.endswith("_phasediff.json"):
        fixed = _phasediff(name, fixed, sibling)
    return fixed


def task_name(
    meta: dict, name: str, suffixes: Iterable[str] = TASK_SUFFIXES
) -> dict:
    """
    Add the `TaskName` of a sidecar of task data from its task entity.

    Not part of `repair_sidecar`: a sidecar of a hosted tree may inherit
    a `TaskName` (another text than the label) that it would override.

    Parameters
    ----------
    meta : dict
        Content of a sidecar
    name : str
        Its file name (`*_task-<label>_[...]_<suffix>.json`, `suffix` in
        `suffixes`)
    suffixes : iterable of str
        Suffixes of task data (default: `TASK_SUFFIXES`)

    Returns
    -------
    dict
        `meta`, or a copy with `TaskName` when it lacks one
    """
    match = re.search(
        r"(?:^|_)task-([A-Za-z0-9]+)_(?:[^_]+_)*?"
        r"([A-Za-z0-9]+)\.json$",
        name,
    )
    if match and match.group(2) in set(suffixes) and "TaskName" not in meta:
        return {**meta, "TaskName": match.group(1)}
    return meta


def _plain_number(value) -> float | int | None:
    """Read a number written as text (`"0.9"`; not a fraction), or None."""
    if not isinstance(value, str):
        return None
    try:
        number = float(value.strip())
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def rename_keys(meta: dict) -> dict:
    """
    Give misspelt and abbreviated keys their BIDS name.

    A key is renamed only when its BIDS name is absent (`KEY_TYPOS`);
    `TE` and `TI` only when their value is a number in seconds
    (`KEY_ABBREVIATIONS`: smaller than 1 s and 10 s), else they are kept.
    The order of the keys is kept.

    Parameters
    ----------
    meta : dict
        Content of a sidecar

    Returns
    -------
    dict
        A new dictionary
    """
    out = {}
    for key, value in meta.items():
        name = KEY_TYPOS.get(key)
        if key in KEY_ABBREVIATIONS:
            bids, largest = KEY_ABBREVIATIONS[key]
            number = (
                value
                if isinstance(value, (int, float))
                and not isinstance(value, bool)
                else _plain_number(value)
            )
            if number is not None and 0 < number < largest:
                name, value = bids, number
        if name is not None and name not in meta and name not in out:
            key = name
        out[key] = value
    return out


def dumps(meta: dict) -> str:
    """Format a sidecar as the repairs write it (2-space indent, UTF-8)."""
    return json.dumps(meta, indent=2, ensure_ascii=False) + "\n"


def read_sibling(path: Path) -> dict | None:
    """
    Read a sibling sidecar, for `repair_sidecar` (None if unreadable).

    A sidecar that is not valid UTF-8 is read with replacement
    characters: only numbers are used from it (`EchoTime`), and it is
    never written back.

    Parameters
    ----------
    path : Path
        The sibling

    Returns
    -------
    dict | None
    """
    try:
        meta = loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    except (ValueError, OSError):
        return None
    return meta if isinstance(meta, dict) else None


def repair_json(path: Path) -> bool:
    """Repair a JSON file in place. Returns whether it was changed."""
    path = Path(path)
    text = _read_utf8(path)
    if text is None:
        return False
    try:
        meta = loads(text)
    except json.JSONDecodeError as e:
        lg.warning(f"{path}: invalid JSON, not repaired ({e})")
        return False
    if not isinstance(meta, dict):
        return False
    fixed = repair_sidecar(
        meta, path.name, lambda name: read_sibling(path.with_name(name))
    )
    try:
        unchanged = json.loads(text) == fixed
    except json.JSONDecodeError:
        unchanged = False
    if unchanged:
        return False
    path.write_text(dumps(fixed), encoding="utf-8", newline="\n")
    return True


def _phasediff(name: str, meta: dict, sibling) -> dict:
    if "EchoTime1" in meta and "EchoTime2" in meta:
        return meta
    if "EchoTime" not in meta or sibling is None:
        return meta
    magnitude = sibling(name.replace("_phasediff.json", "_magnitude1.json"))
    te1 = magnitude.get("EchoTime") if isinstance(magnitude, dict) else None
    te2 = meta["EchoTime"]
    if (
        isinstance(te1, (int, float))
        and isinstance(te2, (int, float))
        and te1 < te2
    ):
        meta = dict(meta)
        meta["EchoTime1"], meta["EchoTime2"] = te1, te2
    return meta


# ----------------------------------------------------------------------
#   File names
# ----------------------------------------------------------------------


def reorder_entities(path: str) -> str:
    """
    Put the entities of a BIDS file name in the standard order.

    Parameters
    ----------
    path : str
        A POSIX path (only its file name changes)

    Returns
    -------
    str
        The path, its entities in the order of `ENTITY_ORDER`; as it is
        if a part of the name is not a known entity
    """
    folder, _, name = path.rpartition("/")
    stem, dot, ext = name.partition(".")
    parts = stem.split("_")
    if len(parts) < 2 or "-" in parts[-1]:
        return path
    pairs = [p.split("-", 1) for p in parts[:-1]]
    if any(len(p) != 2 or p[0] not in ENTITY_ORDER for p in pairs):
        return path
    pairs.sort(key=lambda p: ENTITY_ORDER.index(p[0]))
    name = "_".join(["-".join(p) for p in pairs] + [parts[-1]]) + dot + ext
    return f"{folder}/{name}" if folder else name


def repair_name(path: str) -> str:
    """
    Repair the entities of a BIDS file name.

    An entity written with an underscore (`run_1`, `acq_mp2rage`: a
    known entity name, then an alphanumeric label that is not the
    suffix) takes its dash; then the entities are put in the BIDS order
    (`reorder_entities`).

    ```python
    repair_name("sub-1/anat/sub-1_ses-1_run_1_ce-mion_T1w.nii.gz")
    # "sub-1/anat/sub-1_ses-1_ce-mion_run-1_T1w.nii.gz"
    ```

    Parameters
    ----------
    path : str
        A POSIX path (only its file name changes)

    Returns
    -------
    str
        The repaired path
    """
    folder, _, name = path.rpartition("/")
    stem, dot, ext = name.partition(".")
    tokens = stem.split("_")
    out, i = [], 0
    while i < len(tokens):
        token = tokens[i]
        if (
            token in ENTITY_ORDER
            and i + 2 < len(tokens)
            and re.fullmatch(r"[A-Za-z0-9]+", tokens[i + 1])
        ):
            out.append(f"{token}-{tokens[i + 1]}")
            i += 2
            continue
        out.append(token)
        i += 1
    name = "_".join(out) + dot + ext
    return reorder_entities(f"{folder}/{name}" if folder else name)


# ----------------------------------------------------------------------
#   TSV
# ----------------------------------------------------------------------


def read_rows(text: str) -> list[list[str]]:
    """Parse TSV text into rows (blank lines dropped)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    rows = [line.split("\t") for line in text.split("\n")]
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return rows
    header, width = rows[0], max((len(r) for r in rows[1:]), default=0)
    if len(header) < width:
        # header cells separated by spaces instead of tabs
        split = [c for cell in header for c in cell.split()]
        if len(split) == width:
            rows[0] = split
    return rows


def unquote(cell: str) -> str:
    """
    Unquote a cell quoted as in a CSV file (`"a"` -> `a`).

    Inner quotes are doubled in such a cell (`""`), and undoubled.

    Parameters
    ----------
    cell : str
        A cell of a TSV table

    Returns
    -------
    str
        The cell without its quotes (others: as they are)
    """
    text = cell.strip()
    if (
        len(text) >= 2
        and text[0] == text[-1] == '"'
        and '"' not in text[1:-1].replace('""', "")
    ):
        return text[1:-1].replace('""', '"')
    return cell


def repair_table(text: str, name: str = "") -> str | None:
    """
    Repair the text of a TSV table (the pure part of `repair_tsv`).

    Parameters
    ----------
    text : str
        Content of the table
    name : str
        Its file name (`participants.tsv`, `*_sessions.tsv` have their
        own rules)

    Returns
    -------
    str | None
        The repaired text (None: empty table)
    """
    rows = read_rows(text)
    if not rows:
        return None
    header = [c.strip() for c in rows[0]]
    body = [
        [("n/a" if c.strip() in MISSING else c.strip()) for c in r]
        for r in rows[1:]
    ]
    body = [r + ["n/a"] * (len(header) - len(r)) for r in body]
    if name == "participants.tsv" and header[0] == "participant_id":
        for r in body:
            if not r[0].startswith("sub-"):
                r[0] = "sub-" + r[0]
    if name.endswith("_sessions.tsv"):
        header, body = _sessions(header, body)
    return "".join("\t".join(r) + "\n" for r in [header, *body])


def repair_tsv(path: Path) -> bool:
    """Repair a TSV file in place. Returns whether it was changed."""
    path = Path(path)
    text = _read_utf8(path)
    if text is None:
        return False
    out = repair_table(text, path.name)
    if out is None or out == text:
        return False
    path.write_text(out, encoding="utf-8", newline="\n")
    return True


def _sessions(header: list[str], body: list[list[str]]):
    for name in ("session_id", "session"):
        if name in header:
            break
    else:
        return header, body
    i = header.index(name)
    order = [i] + [j for j in range(len(header)) if j != i]
    header = ["session_id"] + [header[j] for j in order[1:]]
    body = [[r[j] for j in order] for r in body]
    for r in body:
        if r[0] != "n/a" and not r[0].startswith("ses-"):
            r[0] = "ses-" + r[0]
    # one row per session: drop columns that vary within a session
    groups: dict[str, list[list[str]]] = {}
    for r in body:
        groups.setdefault(r[0], []).append(r)
    if all(len(g) == 1 for g in groups.values()):
        return header, body
    varying = {
        j
        for g in groups.values()
        for j in range(len(header))
        if len({r[j] for r in g}) > 1
    }
    keep = [j for j in range(len(header)) if j not in varying]
    return [header[j] for j in keep], [
        [g[0][j] for j in keep] for g in groups.values()
    ]


# ----------------------------------------------------------------------
#   Field maps
# ----------------------------------------------------------------------

# free-text tags found in `IntendedFor` -> datatype
INTENDED_TAGS = {
    "fmri": "func",
    "func": "func",
    "bold": "func",
    "rest": "func",
    "dwi": "dwi",
    "dti": "dwi",
    "diffusion": "dwi",
    "asl": "perf",
    "perf": "perf",
    "anat": "anat",
}
IMAGE_EXTENSIONS = (".nii.gz", ".nii")


def intended_for(
    meta: dict,
    path: str | Path,
    root: Path,
    trim: bool = False,
    present: Iterable[str] = (),
) -> dict:
    """
    Repair (and trim) `IntendedFor` of a field map sidecar's content.

    The pure part of `fix_intended_for`: it reads the tree of the BIDS
    dataset (local images, `.bidsignore`), never the sidecar itself.

    Parameters
    ----------
    meta : dict
        Content of the sidecar
    path : str | Path
        Path of the sidecar (absolute, or relative to `root`)
    root : Path
        BIDS dataset that contains it
    trim : bool
        Drop targets that are not present locally
    present : iterable of str
        Files (relative to `root`, POSIX) that count as present although
        they are not on disk (selected, not fetched: `--sidecars only`)

    Returns
    -------
    dict
        The new content (`meta` itself if nothing changed)
    """
    present = {str(p) for p in present}
    root = Path(root)
    path = Path(path)
    try:
        rel = path.relative_to(root) if path.is_absolute() else path
    except ValueError:
        return meta
    if not rel.parts or not rel.parts[0].startswith("sub-"):
        return meta
    if not isinstance(meta, dict) or "IntendedFor" not in meta:
        return meta
    subject = root / rel.parts[0]
    rel_subject = rel.parts[0]
    session = (
        subject / rel.parts[1]
        if len(rel.parts) > 2 and rel.parts[1].startswith("ses-")
        else None
    )
    targets = meta["IntendedFor"]
    targets = [targets] if isinstance(targets, str) else list(targets or [])

    ignore = _bidsignore(root)
    out = []
    for target in targets:
        if not isinstance(target, str):
            continue
        datatype = INTENDED_TAGS.get(target.strip().lower())
        if datatype and "/" not in target:
            folder = (session or subject) / datatype
            prefix = folder.relative_to(root).as_posix() + "/"
            names = {p.name for p in folder.glob("*")} | {
                p[len(prefix) :]
                for p in present
                if p.startswith(prefix) and "/" not in p[len(prefix) :]
            }
            out += sorted(
                (folder / name).relative_to(subject).as_posix()
                for name in names
                if name.endswith(IMAGE_EXTENSIONS)
                and not any(fnmatch.fnmatch(name, pat) for pat in ignore)
            )
            continue
        if trim:
            if target.startswith("bids::"):
                rel = target[len("bids::") :]
            else:
                rel = f"{rel_subject}/{target}"
            exists = (root / rel).exists() or rel in present
            if not exists:
                continue
        out.append(target)

    fixed = dict(meta)
    if out:
        fixed["IntendedFor"] = out
    else:
        fixed.pop("IntendedFor")
    return meta if fixed == meta else fixed


def fix_intended_for(path: Path, root: Path, trim: bool = False) -> bool:
    """Repair (and trim) `IntendedFor` of a field map sidecar in place."""
    path, root = Path(path), Path(root)
    try:
        path.relative_to(root)
    except ValueError:
        return False
    try:
        meta = loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as e:
        # (not rewritten: replacement characters would be lossy)
        lg.warning(f"{path}: not valid UTF-8, IntendedFor not repaired ({e})")
        return False
    except (json.JSONDecodeError, OSError):
        return False
    fixed = intended_for(meta, path, root, trim)
    if fixed is meta:
        return False
    path.write_text(dumps(fixed), encoding="utf-8", newline="\n")
    return True


def _bidsignore(root: Path) -> list[str]:
    path = Path(root) / ".bidsignore"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return [
        line.strip().lstrip("/")
        for line in lines
        if line.strip() and not line.startswith("#")
    ]


# ----------------------------------------------------------------------


def repair(paths: Iterable[Path]) -> list[Path]:
    """Repair JSON and TSV files (others are ignored)."""
    changed = []
    paths = sorted(Path(p) for p in paths)
    # phase difference maps need their magnitude sidecar: do them last
    paths.sort(key=lambda p: p.name.endswith("_phasediff.json"))
    for path in paths:
        if not path.exists():
            continue
        try:
            if path.suffix == ".json":
                done = repair_json(path)
            elif path.suffix == ".tsv":
                done = repair_tsv(path)
            else:
                continue
        except (OSError, UnicodeError, ValueError) as e:
            lg.warning(f"{path}: not repaired ({e})")
            continue
        if done:
            changed.append(path)
    return changed
