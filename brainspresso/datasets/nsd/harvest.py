"""
Listing of the Natural Scenes Dataset on `s3://natural-scenes-dataset`.

The bucket (AWS Open Data, us-east-2) is public: it is listed and read
anonymously. Its folders:

* `nsddata_rawdata/`: the raw data, as a BIDS dataset (`sub-01` to
  `sub-08`, about 40 sessions each). It is the dataset that `bx nsd`
  harvests, under the paths it has on the bucket.
* `nsddata/information/`, `nsddata/experiments/`: tables and files of
  the experiments (design, stimulus information, session logs), in
  `sourcedata/nsddata/` with `--folders sourcedata`.
* `nsddata/stimuli/`, `nsddata_stimuli/stimuli/`: the stimuli (the NSD
  images are one 40 GB HDF5 file), in `stimuli/` with `--folders
  stimuli`.
* `nsddata/ppdata/`, `nsddata/freesurfer/`, `nsddata_betas/`,
  `nsddata_timeseries/`, `nsddata_diffusion/`, `nsddata_other/`: the
  prepared data and derivatives of the NSD team (tens of TB, in their own
  layout, `subj01`...), not harvested.

The listing is pruned: only the subjects and sessions that are selected
are listed (`Selection.keeps_subject`, `--ses`), and only the optional
folders that are asked for.
"""

from __future__ import annotations

import asyncio
import copy
from logging import getLogger
from typing import Iterable

from brainspresso.bids.harvest import (
    check_selected_subjects,
    resolve_participants,
)
from brainspresso.bids.select import OPTIONAL_FOLDERS, Selection, match_labels
from brainspresso.download.session import new_session
from brainspresso.sources.base import RemoteEntry
from brainspresso.sources.s3 import S3Bucket, S3Object

lg = getLogger(__name__)

#: The bucket, and its region (no redirect from the global endpoint)
BUCKET = "natural-scenes-dataset"
REGION = "us-east-2"
#: Folder of the BIDS dataset of the raw data in the bucket
RAW = "nsddata_rawdata/"
#: Sub-folder of `sourcedata/` for the pristine metadata of the bucket
FOLDER = "natural-scenes-dataset"
#: Concurrent listing requests
CONCURRENCY = 16
#: Optional folder (`--folders`) -> (bucket prefix, local folder) pairs
EXTRAS: dict[str, tuple[tuple[str, str], ...]] = {
    "sourcedata": (
        ("nsddata/information/", "sourcedata/nsddata/information/"),
        ("nsddata/experiments/", "sourcedata/nsddata/experiments/"),
    ),
    "stimuli": (
        ("nsddata/stimuli/", "stimuli/"),
        ("nsddata_stimuli/stimuli/", "stimuli/"),
    ),
}


def get_bucket() -> S3Bucket:
    """Return the NSD bucket (a function, so that tests can patch it)."""
    return S3Bucket(BUCKET, region=REGION)


def _entry(bucket: S3Bucket, obj: S3Object, path: str) -> RemoteEntry:
    return obj.entry(bucket.url(obj.key), path)


def _keeps_session(selection: Selection, label: str) -> bool:
    return not selection.ses or bool(match_labels({label}, selection.ses))


async def _list_top(bucket: S3Bucket) -> tuple[list[RemoteEntry], list]:
    """Files at the root of the raw dataset, and its folders."""
    async with new_session() as session:
        bucket.session = session
        objects, dirs = await bucket.ls(RAW)
    files = [
        _entry(bucket, o, o.key[len(RAW) :])
        for o in objects
        if not o.key.endswith("/")
    ]
    return files, [d[len(RAW) :].rstrip("/") for d in dirs]


async def _list_rest(
    bucket: S3Bucket, folders: Iterable[str], selection: Selection
) -> list[RemoteEntry]:
    """
    Files of the selected subjects and sessions, and of the optional
    folders asked for (`selection.folders`).
    """
    sem = asyncio.Semaphore(CONCURRENCY)
    async with new_session() as session:
        bucket.session = session

        async def ls(prefix):
            async with sem:
                return await bucket.ls(prefix)

        async def full(prefix):
            async with sem:
                return [o async for o in bucket.list(prefix)]

        async def subject(prefix):
            objects, dirs = await ls(prefix)
            kept = [
                d
                for d in dirs
                if not d[len(prefix) :].startswith("ses-")
                or _keeps_session(selection, d[len(prefix) + 4 :].rstrip("/"))
            ]
            listed = await asyncio.gather(*(full(d) for d in kept))
            return objects + [o for res in listed for o in res]

        raw = []
        for name in folders:
            if name.startswith("."):
                continue
            if name.startswith("sub-"):
                if selection.keeps_subject(name[4:]):
                    raw.append(subject(f"{RAW}{name}/"))
            elif name not in OPTIONAL_FOLDERS or name in selection.folders:
                raw.append(full(f"{RAW}{name}/"))
        extras = [
            (prefix, local)
            for folder in sorted(set(selection.folders) & set(EXTRAS))
            for prefix, local in EXTRAS[folder]
        ]
        results = await asyncio.gather(
            *raw, *(full(prefix) for prefix, _ in extras)
        )
    out = [
        _entry(bucket, o, o.key[len(RAW) :])
        for res in results[: len(raw)]
        for o in res
        if not o.key.endswith("/")
    ]
    seen = {e.path for e in out}
    for (prefix, local), res in zip(extras, results[len(raw) :]):
        for o in res:
            if o.key.endswith("/"):
                continue
            path = local + o.key[len(prefix) :]
            if path in seen:
                lg.warning(f"nsd: {o.key} skipped ({path} already listed)")
                continue
            seen.add(path)
            out.append(_entry(bucket, o, path))
    return out


def collect(
    selection: Selection | None = None,
    where: Iterable[str] = (),
    *,
    check: bool = True,
) -> tuple[list[RemoteEntry], Selection]:
    """
    List the bucket, pruned to the selection.

    Parameters
    ----------
    selection : Selection, optional
        Subjects, sessions and optional folders (the other filters are
        applied by the harvest)
    where : list[str]
        Queries on the columns of `participants.tsv` (`age>25`)
    check : bool
        Refuse a selection of subjects that matches none (`UsageError`)
        and warn about those that match nothing

    Returns
    -------
    entries : list[RemoteEntry]
        Local listing (flat BIDS view): the raw dataset at the root,
        the optional folders in `sourcedata/` and `stimuli/`
    selection : Selection
        The selection, with participant queries applied
    """
    selection = copy.copy(selection or Selection())
    asked = copy.copy(selection)
    bucket = get_bucket()
    top, folders = asyncio.run(_list_top(bucket))
    selection = resolve_participants(top, selection, where)
    entries = top + asyncio.run(_list_rest(bucket, folders, selection))
    entries.sort(key=lambda e: e.path)
    if check:
        check_selected_subjects(asked, entries)
    return entries, selection
