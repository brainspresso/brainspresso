# Selecting data

Every command accepts options that restrict it to part of a dataset. They are
grouped in the same panels in every `--help`.

## Subjects and sessions

| Option | Meaning |
|--------|---------|
| `--sub`                    | Only these subjects |
| `--exclude-sub`            | Not these subjects |
| `--ses`                    | Only these sessions (datasets with sessions) |
| `--site`, `--exclude-site` | Only, or not, these sites (multi-site datasets) |

Subject labels can be given with or without the `sub-` prefix. A file name is
also accepted, in which case the file lists one label per line. For datasets
with numbered subjects, numbers and ranges are expanded to labels of the right
width: in IXI, `--sub 2 12` means `002 012`, and `--sub 1:10` means `001` to
`010`. Labels that are not numbers are kept as they are (`--sub 00448`). Glob
patterns are kept as they are too, and matched against the labels as they are
written: in IXI, `--sub "0*"` matches `002` and `012`, while `--sub 2` is
padded to `002`.

## Keys

*Keys* are the categories of data a dataset provides: image types, metadata,
derivatives. They differ between datasets, and between harvest and roast.
`bx <dataset> info` lists them.

```shell
bx ixi harvest /data --keys T1w T2w          # only these keys
bx ixi harvest /data --exclude-keys dwi      # every key but dwi
```

Some keys are groups of other keys. In Bullitt, for example, `raw` stands for
`flash`, `mprage`, `T2w`, `angio` and `dwi`. Some keys are not selected by
default because they are large or rarely needed. They are listed in the
dataset's page and are only used when named.

## BIDS filters

Datasets hosted in BIDS (OpenNeuro, NSD, INDI projects) accept BIDS filters on
`harvest`. Every dataset accepts them on `compost`, and `--datatype`,
`--suffix` and `--task` on `roast`, where they restrict what is written as
keys do (`bx abide1 roast /data --keys rest --task rest`).

| Option | Meaning |
|--------|---------|
| `--datatype` | Only these datatypes (`anat`, `func`, `dwi`, `fmap`, `perf`...) |
| `--suffix`   | Only these suffixes (`T1w`, `T2w`, `bold`, `dwi`...) |
| `--task`     | Only these tasks |
| `--include`  | Only data files matching these glob patterns, relative to the BIDS root (`"sub-*/anat/*"`) |
| `--exclude`  | Not the files matching these glob patterns |
| `--where`    | Only participants whose `participants.tsv` row matches all these queries (`"age>=60"`, `"sex==F"`) |
| `--folders`  | Also download these optional folders (`derivatives`, `sourcedata`, `code`, `stimuli`) |

Filters match the names of the files of the BIDS dataset, whatever their kind:
`--suffix bold` matches the images and `*_bold.json`, `--suffix events` the
events files. A filter on an entity that a name lacks does not match it:
`--task rest` does not match `sub-01_T1w.nii.gz`. Files that go with a selected
file are added automatically, following the BIDS inheritance principle: its
sidecars at every level, its companions (`events.tsv`, `channels.tsv`,
`physio.tsv.gz`, `.bval`/`.bvec`...), the images of its group (the `sbref` of a
BOLD or DWI series, the `m0scan` of an ASL series, the magnitudes of a phase
difference map, the `mrsref` of a spectroscopy scan), the other parts of its
recording (`.vmrk` and `.eeg` of a BrainVision `.vhdr`), the `scans.tsv` and
`sessions.tsv` that list it. The top-level files and `phenotype/` are always
kept. `--exclude` applies last, to every file but `dataset_description.json`:
`--exclude "*.nii.gz"` keeps the sidecars of the images.

Labels may be glob patterns, matched against the whole label: `--sub "0*"`,
`--ses "[12]"`, `--suffix "T*w"`. Quote them, so that the shell does not expand
them. Labels without `*`, `?` or `[` match exactly.

Names are read by [brainfilter](https://github.com/brainspresso/brainfilter),
which knows the kinds of files of the BIDS specification.

```shell
bx openneuro harvest ds000224 /data --suffix T1w T2w --where "age>=30" "gender==M"
bx fcon1000 harvest /data --site ICBM NYU_TRT --datatype func --dry-run
```

### Changes with brainfilter

The selection moved onto brainfilter (brainspresso#9). What it keeps changed
in these ways:

* `*_blood.tsv` is a PET data file. Harvest and compost still bring it with
  the PET images it was sampled with, but a filter judges it on its own name:
  in a roast, `--suffix pet` does not keep it, nor `--ses` or `--task` when it
  lacks them.
* `--include` tests every kind of file: `--include "*.json"` selects the JSON
  files (and what comes along with them), not only data files.
* A companion asked for by its suffix (`--suffix events`) no longer brings the
  other companions of its folder, and brings the `sessions.tsv` of its subject,
  not the `scans.tsv` of its session.
* In a roast, the sidecar of an image in a datatype folder follows its image:
  `--task rest` writes no `T1w.json`, as it writes no T1w image.
* MEG calibration and crosstalk files come along with the MEG recordings of
  their session; on their own, they are judged by their own name.
* In the Python API, `Selection.could_keep(claim)` (two-valued) replaces
  `Selection.keeps(claim, partial=True)`.
* Without `--token`, OpenNeuro reads `OPENNEURO_API_KEY`, then the keyring.
* The images of a group come with their recordings: `--suffix bold` also
  brings the `sbref` images, `--suffix asl` the M0 scans.
* Glob labels are accepted in every selection option (`--sub "0*"`).
* With `--exclude-sub`, a top-level sidecar (`task-rest_bold.json`) is kept
  when the other filters match it, even if it describes only files of the
  excluded subjects.
* A hosted roast (OpenNeuro, INDI) keeps the metadata that the selection of its
  listing keeps, as harvest does. Other roasts judge each output on its own
  name: a sidecar inherited in the folder of its images, such as
  `sub-01_bold.json`, is not written under `--task rest` (its name has no task).

## Sidecars

`--sidecars` controls the JSON sidecars:

* `yes` (default): write them.
* `no`: do not write JSON sidecars. `bval`/`bvec` files and tables are still
  written.
* `only`: write the sidecars and other metadata but no images. This is useful
  to inspect the metadata of a large dataset before downloading it.

`--sidecars` replaces the older `--json` option, which still works with a
deprecation warning.
