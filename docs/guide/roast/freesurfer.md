# FreeSurfer derivatives

Several datasets distribute FreeSurfer reconstructions with their images.
`roast` converts them into a BIDS derivative dataset, the same way for all of
them: FreeSurfer's volumes become NIfTI images, its surfaces and per-vertex
maps become GIFTI files, its parcellations get BIDS lookup tables, and each
file gets a JSON sidecar that says what it is and what it was made from.

| Dataset | FreeSurfer | Keys | Derivative |
|---------|------------|------|------------|
| [OASIS-1](../../origins/oasis/oasis1.md) | 4.0 | `fs`, `fs-all` | `derivatives/oasis-freesurfer/` |
| [OASIS-3](../../origins/oasis/oasis3.md) | 5.3 | `fs`, `fs-all` | `derivatives/oasis-freesurfer/` |
| [ABIDE-I](../../origins/indi/abide1.md) | 5.1 | `fs`, `fs-all` | `derivatives/abide-freesurfer/` |
| [ADHD-200](../../origins/indi/adhd200.md) | 5.3 | `fs` | `derivatives/adhd200-freesurfer/` |

```shell
bx oasis1 roast /data --keys fs
```

## How it works

1. **Unpack.** The FreeSurfer tree of each subject (or session) is taken
   from its archive and written to `derivatives/<fs>/sourcedata/sub-<label>/`
   (`.../ses-<label>/` for longitudinal datasets), in FreeSurfer's own
   layout (`mri/`, `surf/`, `label/`). With `fs`, only the files that the
   conversion uses are unpacked. With `fs-all`, the whole tree is unpacked
   (`stats/`, `scripts/`, `touch/`, ...), but only the same files are
   converted. Datasets whose trees are downloaded as files rather than
   archives (ADHD-200, and ABIDE-I from S3) already have them in
   `sourcedata/freesurfer-<version>/`, and convert them from there.
2. **Convert.** Each of these files is written once to
   `derivatives/<fs>/sub-<label>/[ses-<label>/]anat/`, under the BIDS name
   below, with its sidecar.
3. **Describe.** The derivative gets its `dataset_description.json`
   (FreeSurfer's version in `GeneratedBy`) and the lookup tables of its
   segmentations (`atlas-*_dseg.tsv`).

Archives are located automatically: a FreeSurfer tree is recognised by its
folders (`mri`, `surf`, `label`, `stats`, `scripts`, `touch`), under any
wrapper folders. Template subjects shipped alongside it (`fsaverage`,
`bert`, ...) and second trees are skipped with a warning. So is a tree that
does not name the subject, which is still converted.

## What is converted

File names below omit the `sub-<label>[_ses-<label>]_` prefix. `L`/`R` is
the hemisphere (`lh`/`rh` in FreeSurfer).

### Volumes (`mri/`)

| FreeSurfer | BIDS | Contents |
|------------|------|----------|
| `rawavg.mgz` | `desc-orig_T1w.nii.gz` | The input T1w scans, averaged, at their native resolution |
| `orig.mgz` | `res-1mm_desc-orig_T1w.nii.gz` | The same, resampled to FreeSurfer's 1 mm conformed space (`desc-orig_T1w` when there is no `rawavg.mgz`) |
| `norm.mgz` | `res-1mm_desc-norm_T1w.nii.gz` | Skull-stripped and intensity-normalised |
| `aseg.mgz` | `atlas-Aseg_dseg.nii.gz` | Subcortical segmentation (and cortex, white matter) |
| `aparc+aseg.mgz` | `atlas-AsegDesikanKilliany_dseg.nii.gz` | The same, with the cortex split into the Desikan–Killiany parcels |

### Surfaces (`surf/`)

All the surfaces of a hemisphere share one mesh, the subject's own: the
same vertices in the same order, and the same triangles. Their number of
vertices depends on the subject (typically 100,000–170,000). The surface
names are BEP011's, as used by fMRIPrep.

| FreeSurfer | BIDS | Contents |
|------------|------|----------|
| `?h.white` | `hemi-L_white.surf.gii` | Gray/white boundary |
| `?h.pial` | `hemi-L_pial.surf.gii` | Gray/CSF boundary |
| `?h.smoothwm` | `hemi-L_smoothwm.surf.gii` | Smoothed white surface |
| `?h.inflated` | `hemi-L_inflated.surf.gii` | Inflated white surface |
| `?h.sphere` | `hemi-L_sphere.surf.gii` | The inflated surface mapped to a sphere |

### Per-vertex maps (`surf/`)

One value per vertex of the subject's mesh. A map measured on a surface
other than `white` names it in `desc-`, with the same surface names.

| FreeSurfer | BIDS | Contents |
|------------|------|----------|
| `?h.curv` | `hemi-L_curv.shape.gii` | Mean curvature of the white surface (FreeSurfer's sign: positive in sulci) |
| `?h.sulc` | `hemi-L_sulc.shape.gii` | Sulcal depth (convexity), from the inflation (positive in sulci) |
| `?h.thickness` | `hemi-L_thickness.shape.gii` | Cortical thickness: the mean of the distances from the white surface to the pial surface and back |
| `?h.area` | `hemi-L_desc-white_area.shape.gii` | Vertex areas on the white surface |
| `?h.area.pial` | `hemi-L_desc-pial_area.shape.gii` | Vertex areas on the pial surface |

### Parcellations (`label/`)

| FreeSurfer | BIDS | Contents |
|------------|------|----------|
| `?h.aparc.annot` | `hemi-L_atlas-DesikanKilliany_dseg.label.gii` | Desikan–Killiany parcellation |
| `?h.aparc.a2009s.annot` (FreeSurfer 4.5+) | `hemi-L_atlas-Destrieux_dseg.label.gii` | Destrieux parcellation (2009) |
| `?h.aparc.a2005s.annot` (before FreeSurfer 5) | `hemi-L_atlas-Destrieux2005_dseg.label.gii` | Destrieux parcellation (2005). Trees of FreeSurfer 4.5–4.x may have both |

The lookup tables are at the root of the derivative:
`atlas-Aseg_dseg.tsv`, `atlas-AsegDesikanKilliany_dseg.tsv`,
`atlas-DesikanKilliany_dseg.tsv`, and `atlas-Destrieux_dseg.tsv` and/or
`atlas-Destrieux2005_dseg.tsv` (the atlases that FreeSurfer's version
writes).

- Desikan–Killiany labels are numbered as in FreeSurfer's own table: 1000 +
  the parcel on the left, 2000 + the parcel on the right, the same numbers
  as the cortical labels of `atlas-AsegDesikanKilliany_dseg.nii.gz`.
- Destrieux labels are the parcel numbers of the annotation.

The tables come from FreeSurfer's own tables, which are under the FreeSurfer
license and ship in the `data-open` extra (see
[Licences](../../licences.md)). Without it, the derivative is written
without them, with a note.

## Sidecars

Every converted file has a JSON sidecar with a `Description` and its
`Sources`, as BIDS URIs of the files it was made from:

```json
{
  "Description": "Pial surface",
  "Sources": [
    "bids::sub-0001/anat/sub-0001_res-1mm_desc-norm_T1w.nii.gz",
    "bids::sub-0001/anat/sub-0001_atlas-Aseg_dseg.nii.gz",
    "bids::sub-0001/anat/sub-0001_hemi-L_white.surf.gii"
  ]
}
```

The white and pial surfaces are made from the normalised T1w and the
segmentation, the other surfaces from the white surface, and the maps from
the surfaces they are measured on. In a session, the URIs name the session's
folder (`bids::sub-0001/ses-01/anat/sub-0001_ses-01_...`). The input T1w of `desc-orig` points back to the raw
dataset.

With `--sidecars only`, the sidecars are written from the names of the
archive's members, without unpacking anything.

## What is not converted

FreeSurfer writes many more files than these. They stay in
`derivatives/<fs>/sourcedata/` (with `fs-all`). Among them:

- the other surfaces: `orig`, `white.preaparc`, the `*.nofix` surfaces from
  before topology correction, and `sphere.reg`, the registration to
  FreeSurfer's atlas;
- the other per-vertex maps (`curv.pial`, `area.mid`, `volume`,
  `inflated.H`, `jacobian_white`, ...);
- the other parcellations (`aparc.DKTatlas`, Brodmann areas) and
  `cortex.label`;
- the topology defects (`defect_labels`, on the mesh from before topology
  correction, not the subject's final one);
- `stats/`, `scripts/` and the other volumes (`brain.mgz`, `wm.mgz`,
  `ribbon.mgz`, ...).
