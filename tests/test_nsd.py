"""
Natural Scenes Dataset (`bx nsd`): harvest, roast and info against a
local fake of s3://natural-scenes-dataset (laid out like the real
bucket: the raw BIDS dataset in `nsddata_rawdata/`, the experiment
files in `nsddata/`, the stimuli in `nsddata_stimuli/`).
"""

import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from cli_utils import bx
from fake_s3 import bucket_app, serve

from brainspresso.bids.layout import Layout
from brainspresso.datasets.catalog import load
from brainspresso.datasets.nsd import harvest as nsd
from brainspresso.sources.s3 import S3Bucket

R = "nsddata_rawdata"


def blob(key: str) -> bytes:
    if key.endswith(".json"):
        return json.dumps({"EchoTime": 0.003, "Key": key[-20:]}).encode()
    if key.endswith(".tsv"):
        return tsv(["onset", "duration"], ["0", "3"])
    data = hashlib.sha256(key.encode()).digest() * 4
    # (a `.gz` object is a gzip stream: harvest checks it ends)
    return gzip.compress(data, mtime=0) if key.endswith(".gz") else data


def tsv(*rows) -> bytes:
    return "".join("\t".join(r) + "\n" for r in rows).encode()


def session(sub: str, ses: str, kinds: dict[str, list[str]]) -> dict:
    """Objects of a session: {datatype: [name without sub-/ses-]}"""
    out = {}
    for datatype, names in kinds.items():
        for name in names:
            folder = f"{R}/sub-{sub}/ses-{ses}/{datatype}"
            key = f"{folder}/sub-{sub}_ses-{ses}_{name}"
            out[key] = blob(key)
    return out


OBJECTS = {
    "index.html": b"<html></html>",
    f"{R}/": b"",
    f"{R}/README": b"# Natural Scenes dataset\n",
    f"{R}/dataset_description.json": json.dumps(
        {"Name": "Natural Scenes Dataset", "BIDSVersion": "1.5.0"}
    ).encode(),
    f"{R}/participants.json": b'{"age": {"Description": "age"}}',
    f"{R}/participants.tsv": tsv(
        ["participant_id", "age", "sex"],
        ["sub-01", "30", "M"],
        ["sub-02", "28", "F"],
    ),
    # (as on the bucket: no `TaskName`)
    f"{R}/task-nsdcore_bold.json": b'{"RepetitionTime": "1.6"}',
    f"{R}/task-nsdcore_events.json": b'{"onset": {"Units": "s"}}',
    # an upper-level `TaskName` (not the label): inherited, never filled
    f"{R}/task-rest_bold.json": b'{"TaskName": "resting state"}',
    # physiology of some sessions only
    f"{R}/recording-cardiac_physio.json": b'{"SamplingFrequency": 50}',
}
for _sub in ("01", "02"):
    OBJECTS.update(
        session(
            _sub,
            "nsdanat",
            {"anat": ["run-01_T1w.json", "run-01_T1w.nii.gz"]},
        )
    )
    OBJECTS.update(
        session(
            _sub,
            "nsd01",
            {
                "func": [
                    "task-nsdcore_run-01_bold.json",
                    "task-nsdcore_run-01_bold.nii.gz",
                    "task-nsdcore_run-01_events.tsv",
                ],
                "fmap": [
                    "run-01_phasediff.json",
                    "run-01_phasediff.nii.gz",
                ],
            },
        )
    )
OBJECTS.update(
    session(
        "01",
        "nsd01",
        {
            "func": [
                "task-nsdcore_run-01_sbref.json",
                "task-nsdcore_run-01_sbref.nii.gz",
                "task-nsdcore_run-01_recording-cardiac_physio.tsv.gz",
            ]
        },
    )
)
OBJECTS.update(
    session(
        "01",
        "prffloc",
        {
            "func": [
                "task-rest_run-01_bold.json",
                "task-rest_run-01_bold.nii.gz",
            ]
        },
    )
)
OBJECTS.update(
    {
        # --folders sourcedata
        "nsddata/information/nsddemographics.xlsx": b"xlsx",
        "nsddata/experiments/nsd/nsd_expdesign.mat": b"mat",
        "nsddata/experiments/nsd/nsd_stim_info_merged.csv": b"a,b\n1,2\n",
        # --folders stimuli (two folders of the bucket)
        "nsddata/stimuli/nsd/shared1000.tsv": b"1\n",
        "nsddata_stimuli/stimuli/nsd/nsd_stimuli.hdf5": b"hdf5",
        # never listed
        "nsddata/ppdata/subj01/func1pt8mm/mean.nii.gz": blob("mean.nii.gz"),
        "nsddata_betas/ppdata/subj01/betas_session01.nii.gz": blob("b.gz"),
    }
)

REQUESTS = Counter()


@pytest.fixture(scope="module")
def bucket_url():
    url, stop = serve(bucket_app(nsd.BUCKET, OBJECTS, REQUESTS))
    yield url
    stop()


@pytest.fixture(autouse=True)
def fake_bucket(bucket_url, monkeypatch):
    monkeypatch.setattr(
        nsd, "get_bucket", lambda: S3Bucket(nsd.BUCKET, endpoint=bucket_url)
    )
    REQUESTS.clear()


def files(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in Path(root).rglob("*")
        if p.is_file() and ".brainspresso" not in p.parts
    }


def raw(root: Path) -> Path:
    return Layout.detect(root / "NSD").raw


def test_declarations():
    ds = load("nsd")
    assert ds.folder == "NSD"
    assert ds.hosted and ds.has_sessions
    assert ds.folder_choices == ("sourcedata", "stimuli")
    # `--sub 1` is `sub-01`
    assert ds.labels(["1", "sub-2", "03"]) == {"01", "02", "03"}
    # the real bucket is in us-east-2 (no redirect)
    bucket = S3Bucket(nsd.BUCKET, region=nsd.REGION)
    assert bucket.url("x").startswith(
        "https://s3.us-east-2.amazonaws.com/natural-scenes-dataset/"
    )


@pytest.mark.parametrize("layout", ["study", "flat"])
def test_harvest_subset(tmp_path, layout):
    bx(
        "nsd",
        "harvest",
        tmp_path,
        "--sub",
        "1",
        "--ses",
        "nsdanat",
        "--layout",
        layout,
    )
    bids = raw(tmp_path)
    assert Layout.detect(tmp_path / "NSD").kind == layout
    data = {p for p in files(bids) if p.startswith("sub-")}
    assert data == {
        "sub-01/ses-nsdanat/anat/sub-01_ses-nsdanat_run-01_T1w.json",
        "sub-01/ses-nsdanat/anat/sub-01_ses-nsdanat_run-01_T1w.nii.gz",
    }
    image = "sub-01/ses-nsdanat/anat/sub-01_ses-nsdanat_run-01_T1w.nii.gz"
    assert (bids / image).read_bytes() == OBJECTS[f"{R}/{image}"]
    # dataset files, the table trimmed to the subject on disk
    for name in ("README", "dataset_description.json", "participants.json"):
        assert (bids / name).is_file(), name
    rows = (bids / "participants.tsv").read_text().splitlines()
    assert rows == ["participant_id\tage\tsex", "sub-01\t30\tM"]
    # pristine copies of the metadata, under their path on the bucket
    pristine = Layout.detect(tmp_path / "NSD").source / nsd.FOLDER
    assert (pristine / "participants.tsv").read_bytes() == (
        OBJECTS[f"{R}/participants.tsv"]
    )
    # Listing pruned: neither the other subject nor the other session,
    # nor the optional folders, nor the derivatives
    assert REQUESTS[f"{R}/sub-01/"] == 1
    assert REQUESTS[f"{R}/sub-01/ses-nsdanat/"] == 1
    assert not REQUESTS[f"{R}/sub-02/"]
    assert not REQUESTS[f"{R}/sub-01/ses-nsd01/"]
    assert not [
        k
        for k in REQUESTS
        if k.startswith(("nsddata/", "nsddata_")) and not k.startswith(R)
    ]
    assert not [k for k in REQUESTS if k.startswith("GET nsddata_betas")]


def test_harvest_folders(tmp_path):
    bx(
        "nsd",
        "harvest",
        tmp_path,
        "--sub",
        "02",
        "--datatype",
        "func",
        "--folders",
        "sourcedata",
        "stimuli",
        "--layout",
        "flat",
    )
    root = tmp_path / "NSD"
    got = files(root)
    assert {
        "sourcedata/nsddata/information/nsddemographics.xlsx",
        "sourcedata/nsddata/experiments/nsd/nsd_expdesign.mat",
        "sourcedata/nsddata/experiments/nsd/nsd_stim_info_merged.csv",
        "stimuli/nsd/shared1000.tsv",
        "stimuli/nsd/nsd_stimuli.hdf5",
    } <= got
    assert (root / "stimuli/nsd/nsd_stimuli.hdf5").read_bytes() == b"hdf5"
    data = {p for p in got if p.startswith("sub-")}
    func = "sub-02/ses-nsd01/func/sub-02_ses-nsd01_task-nsdcore_run-01"
    assert data == {
        f"{func}_bold.nii.gz",
        f"{func}_bold.json",
        f"{func}_events.tsv",
    }
    # the top-level sidecar of the task, roasted (repaired: a number)
    sidecar = json.loads((root / "task-nsdcore_bold.json").read_text())
    assert sidecar["RepetitionTime"] == 1.6
    # nothing of the prepared data or the derivatives
    assert not [p for p in got if "ppdata" in p or "betas" in p]


def test_harvest_where(tmp_path):
    bx("nsd", "harvest", tmp_path, "--where", "sex==F", "--ses", "nsdanat")
    bids = raw(tmp_path)
    assert {p.split("/")[0] for p in files(bids) if p.startswith("sub-")} == {
        "sub-02"
    }
    assert not REQUESTS[f"{R}/sub-01/"]


def test_harvest_unknown_subject(tmp_path):
    bx("nsd", "harvest", tmp_path, "--sub", "9", "--dry-run", fails=True)


def test_roast_restores_metadata(tmp_path):
    bx("nsd", "harvest", tmp_path, "--sub", "1", "--ses", "nsdanat")
    bids = raw(tmp_path)
    sidecar = (
        bids / "sub-01/ses-nsdanat/anat/sub-01_ses-nsdanat_run-01_T1w.json"
    )
    expected = sidecar.read_bytes()
    sidecar.unlink()
    (bids / "participants.tsv").unlink()
    REQUESTS.clear()
    bx("nsd", "roast", tmp_path)
    # from the pristine copies, without the network
    assert sidecar.read_bytes() == expected
    assert (bids / "participants.tsv").is_file()
    assert not REQUESTS


def test_info(capsys):
    bx("nsd", "info")
    out = capsys.readouterr().out
    assert "Natural Scenes Dataset (NSD)" in out
    assert "subjects: 2" in out


FUNC = "sub-01/ses-nsd01/func/sub-01_ses-nsd01_task-nsdcore_run-01"
REST = "sub-01/ses-prffloc/func/sub-01_ses-prffloc_task-rest_run-01_bold.json"


def test_roast_fills_task_name(tmp_path):
    bx("nsd", "harvest", tmp_path, "--sub", "1", "--datatype", "func")
    bids = raw(tmp_path)
    for name in (f"{FUNC}_bold.json", f"{FUNC}_sbref.json"):
        meta = json.loads((bids / name).read_text())
        assert meta["TaskName"] == "nsdcore", name
        assert meta["EchoTime"] == 0.003
    top = json.loads((bids / "task-nsdcore_bold.json").read_text())
    assert top == {"RepetitionTime": 1.6, "TaskName": "nsdcore"}
    # an inherited `TaskName` is not overridden
    assert "TaskName" not in json.loads((bids / REST).read_text())
    # the pristine copies are left as they are
    pristine = Layout.detect(tmp_path / "NSD").source / nsd.FOLDER
    assert "TaskName" not in json.loads(
        (pristine / f"{FUNC}_bold.json").read_text()
    )


def test_no_repair_leaves_task_name_out(tmp_path):
    bx(
        "nsd",
        "harvest",
        tmp_path,
        "--sub",
        "1",
        "--ses",
        "nsd01",
        "--datatype",
        "func",
        "--no-repair",
    )
    bids = raw(tmp_path)
    for name in (f"{FUNC}_bold.json", f"{FUNC}_sbref.json"):
        assert "TaskName" not in json.loads((bids / name).read_text())
    # a roast with the default repairs fills it
    bx("nsd", "roast", tmp_path, "--if-exists", "update")
    meta = json.loads((bids / f"{FUNC}_bold.json").read_text())
    assert meta["TaskName"] == "nsdcore"


@pytest.mark.parametrize("sidecars", ["yes", "only"])
def test_physio_sidecar_follows_physio_data(tmp_path, sidecars):
    # sub-01 has physiology in ses-nsd01, sub-02 has none: the top-level
    # sidecar is written only where a recording is selected (on disk,
    # or not fetched under `--sidecars only`)
    for sub in ("2", "1"):
        bx(
            "nsd",
            "harvest",
            tmp_path / sub,
            "--sub",
            sub,
            "--ses",
            "nsd01",
            "--sidecars",
            sidecars,
        )
    top = "recording-cardiac_physio.json"
    assert not (raw(tmp_path / "2") / top).exists()
    assert (raw(tmp_path / "1") / top).exists()
    # without its recordings, a roast removes it
    physio = f"{FUNC}_recording-cardiac_physio.tsv.gz"
    if sidecars == "yes":
        (raw(tmp_path / "1") / physio).unlink()
        bx("nsd", "roast", tmp_path / "1", "--if-exists", "update")
        assert not (raw(tmp_path / "1") / top).exists()
