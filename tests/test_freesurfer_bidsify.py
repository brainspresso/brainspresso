"""FreeSurfer subjects to BIDS (`freesurfer.bidsify`): names, sidecars and
lookup tables, without converting any file (`json="only"`)."""

from pathlib import Path

import pytest

from brainspresso.actions import WriteJSON
from brainspresso.freesurfer import bidsify as fs
from brainspresso.freesurfer import lookup

T1W = "bids::sub-01/anat/sub-01_T1w.nii.gz"


def sidecars(dst, missing=(), source=T1W) -> dict:
    """The sidecars of a subject whose tree has every file but `missing`,
    by their path relative to the derivative."""
    root = dst.parents[1] if dst.name.startswith("ses") else dst.parent

    def exists(path):
        return path.name not in missing

    out = {}
    for action in fs.bidsify("/fs/sub-01", dst, source, "only", exists):
        assert isinstance(action, WriteJSON)
        rel = Path(action.dst).relative_to(root).as_posix()
        assert rel not in out, f"{rel} written twice"
        out[rel] = action.json
    return out


def images(sidecar_paths) -> set:
    """The files that go with the sidecars (any extension)."""
    return {p.rsplit(".", 1)[0] for p in sidecar_paths}


@pytest.mark.parametrize("session", [False, True])
def test_sources_name_written_files(tmp_path, session):
    """Every BIDS URI of a sidecar names a file of the derivative, in the
    subject's folder (`sub-01/ses-01/anat/`, not `sub-01_ses-01/anat/`)."""
    dst = tmp_path / "fs" / "sub-01"
    folder, prefix = "sub-01/anat/", "sub-01_"
    if session:
        dst = dst / "ses-01"
        folder, prefix = "sub-01/ses-01/anat/", "sub-01_ses-01_"
    side = sidecars(dst)
    written = images(side)
    for rel, json in side.items():
        assert rel.startswith(folder + prefix), rel
        for uri in json["Sources"]:
            if uri == T1W:  # (the raw dataset's)
                continue
            path = uri.removeprefix("bids::")
            assert path.startswith(folder + prefix), (rel, uri)
            assert path.split(".", 1)[0] in {
                w.split(".", 1)[0] for w in written
            }, (rel, uri)


def test_destrieux_atlases_have_their_own_names(tmp_path):
    """`aparc.a2005s` and `aparc.a2009s`, when a tree has both (FreeSurfer
    4.x, fsaverage)."""
    side = sidecars(tmp_path / "fs" / "sub-01")
    for hemi in "LR":
        for atlas in ("Destrieux", "Destrieux2005"):
            name = f"sub-01_hemi-{hemi}_atlas-{atlas}_dseg.json"
            assert f"sub-01/anat/{name}" in side


@pytest.mark.parametrize("rawavg", [True, False])
def test_norm_comes_from_orig(tmp_path, rawavg):
    """`norm.mgz` is made from `orig.mgz`: `res-1mm` when there is a
    `rawavg.mgz` (the native-resolution average)."""
    missing = () if rawavg else ("rawavg.mgz",)
    side = sidecars(tmp_path / "fs" / "sub-01", missing)
    res = "_res-1mm" if rawavg else ""
    norm = side[f"sub-01/anat/sub-01{res}_desc-norm_T1w.json"]
    assert norm["Sources"] == [
        f"bids::sub-01/anat/sub-01{res}_desc-orig_T1w.nii.gz"
    ]


def test_without_source_t1w(tmp_path):
    """No raw T1w to point to: empty `Sources`, not a crash."""
    side = sidecars(tmp_path / "fs" / "sub-01", source=None)
    assert side["sub-01/anat/sub-01_desc-orig_T1w.json"]["Sources"] == []


@pytest.mark.parametrize(
    "version, tables",
    [
        ((4, 0), {"Destrieux2005"}),
        ((4, 5), {"Destrieux", "Destrieux2005"}),
        ((5, 3), {"Destrieux"}),
        ((7, 1), {"Destrieux"}),
        ((), {"Destrieux", "Destrieux2005"}),
    ],
)
def test_toplevel_destrieux_tables(tmp_path, monkeypatch, version, tables):
    """A table for each Destrieux atlas that the version may have."""
    monkeypatch.setattr(fs, "missing_luts", lambda: None)
    names = {Path(a.dst).name for a in fs.bidsify_toplevel(tmp_path, version)}
    destrieux = {
        n.removeprefix("atlas-").removesuffix("_dseg.tsv")
        for n in names
        if "Destrieux" in n
    }
    assert destrieux == tables
    assert {
        "atlas-Aseg_dseg.tsv",
        "atlas-AsegDesikanKilliany_dseg.tsv",
        "atlas-DesikanKilliany_dseg.tsv",
    } <= names


def test_desikan_killiany_table_is_cortical(tmp_path, monkeypatch):
    """`atlas-DesikanKilliany_dseg.tsv`: the cortical rows of FreeSurfer's
    table (the ids of the label files, offset by 1000 / 2000), not the
    whole table."""
    lut = tmp_path / "FreeSurferColorLUT.txt"
    lut.write_text(
        "0 Unknown 0 0 0 0\n"
        "2 Left-Cerebral-White-Matter 245 245 245 0\n"
        "1000 ctx-lh-unknown 25 5 25 0\n"
        "1001 ctx-lh-bankssts 25 100 40 0\n"
        "2001 ctx-rh-bankssts 25 100 40 0\n"
        "3001 wm-lh-bankssts 230 155 215 0\n"
    )
    monkeypatch.setattr(lookup, "_lut", lambda name: lut)
    out = tmp_path / "atlas-DesikanKilliany_dseg.tsv"
    lookup.write_lookup(out, mode="aparc")
    rows = [line.split("\t") for line in out.read_text().splitlines()[1:]]
    assert [int(row[0]) for row in rows] == [1000, 1001, 2001]
