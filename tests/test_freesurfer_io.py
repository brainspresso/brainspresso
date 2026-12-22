"""FreeSurfer surfaces and annotations to GIfTI (`freesurfer.io`)."""

import logging

import nibabel as nib
import numpy as np
import pytest
from nibabel.freesurfer import write_annot, write_geometry

from brainspresso.freesurfer.bidsify import bidsify
from brainspresso.freesurfer.io import nibabel_fs2gii

VERTICES = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], "float32")
FACES = np.array([[0, 1, 2], [0, 1, 3]], "int32")
NAMES = ["unknown", "bankssts", "cuneus"]
COLORS = np.array([[25, 5, 25, 0], [25, 100, 40, 0], [220, 20, 100, 0]])
LABELS = np.array([2, 0, 1, -1])


def annot(path):
    """Write an annotation (its last vertex has no label)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    write_annot(path, LABELS, COLORS, NAMES, fill_ctab=True)


@pytest.mark.parametrize("offset", [0, 1000])
def test_annotation(tmp_path, offset):
    """One label per vertex, and the names and colours of the table"""
    annot(tmp_path / "lh.aparc.annot")
    dst = tmp_path / "x_dseg.label.gii"
    nibabel_fs2gii(tmp_path / "lh.aparc.annot", dst, offset=offset)
    gii = nib.load(dst)
    (data,) = gii.darrays
    assert data.intent == nib.nifti1.intent_codes["label"]
    assert data.data.dtype == "int32"
    assert data.data.tolist() == [2 + offset, offset, 1 + offset, 0]
    table = gii.labeltable.get_labels_as_dict()
    assert {k: table[k + offset] for k in range(3)} == dict(enumerate(NAMES))
    assert set(data.data.tolist()) <= set(table)
    label = next(x for x in gii.labeltable.labels if x.key == 1 + offset)
    assert np.allclose(label.rgba, [25 / 255, 100 / 255, 40 / 255, 1])


def test_surface_without_volume_info(tmp_path, caplog):
    """A surface without volume information: the default geometry"""
    write_geometry(tmp_path / "lh.smoothwm", VERTICES, FACES)
    dst = tmp_path / "x_smoothwm.surf.gii"
    with caplog.at_level(logging.WARNING):
        nibabel_fs2gii(tmp_path / "lh.smoothwm", dst)
    points, faces = nib.load(dst).darrays
    assert np.allclose(points.data, VERTICES)
    assert (faces.data == FACES).all()
    assert np.allclose(points.coordsys.xform, np.eye(4))
    assert "lh.smoothwm: no volume information" in caplog.text


@pytest.mark.parametrize("year", ["2005", "2009"])
def test_bidsify_annotations(tmp_path, year):
    """Both parcellations are converted, under their FreeSurfer names
    (`aparc.a2005s` as `Destrieux2005`)"""
    src, dst = tmp_path / "fs", tmp_path / "sub-01"
    destrieux = "Destrieux" if year == "2009" else "Destrieux2005"
    for name in ("aparc", f"aparc.a{year}s"):
        for hemi in "lr":
            annot(src / "label" / f"{hemi}h.{name}.annot")
    actions = {a.dst.name: a for a in bidsify(src, dst, [], json="no")}
    assert set(actions) == {
        f"sub-01_hemi-{h}_atlas-{atlas}_dseg.label.gii"
        for h in "LR"
        for atlas in ("DesikanKilliany", destrieux)
    }
    offsets = {
        name.split("_dseg")[0][7:]: a.offset for name, a in actions.items()
    }
    assert offsets == {
        "hemi-L_atlas-DesikanKilliany": 1000,
        "hemi-R_atlas-DesikanKilliany": 2000,
        f"hemi-L_atlas-{destrieux}": 0,
        f"hemi-R_atlas-{destrieux}": 0,
    }
