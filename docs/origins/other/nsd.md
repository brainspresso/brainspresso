# NSD

The *Natural Scenes Dataset* (NSD) is a large 7T fMRI dataset acquired at the
Center for Magnetic Resonance Research (CMRR) of the University of Minnesota.
Eight healthy adults each viewed 9,000–10,000 distinct colour natural scenes
(images of Microsoft COCO) over 30–40 weekly scan sessions, while doing a
continuous recognition task. Resting-state runs, retinotopy, category
localisers, anatomical scans (T1w, T2w, SWI, angiography), diffusion,
physiology and two later additions (NSD-synthetic, NSD-imagery) complete it.

<div class="glance" markdown>

| | |
|---|---|
| Command | `bx nsd` |
| Folder | `NSD/` |
| Population | 8 healthy adults (19–32 years), about 40 sessions each |
| Modalities | 7T fMRI (1.8 mm, TR 1.6 s), T1w, T2w, SWI, angiography, DWI, physiology |
| Size | 926 GB (raw data); stimuli 40 GB |
| Access | NSD Data Access Agreement ([below](#license)); the bucket is open |
| Host | `s3://natural-scenes-dataset` (AWS Open Data, us-east-2) |
| License | NSD Data Access Agreement |
| Website | <https://naturalscenesdataset.org> |

</div>

## Contents

The raw data are a BIDS dataset on the bucket (`nsddata_rawdata/`), which
`bx nsd` harvests as a hosted dataset: the images are placed directly, the
metadata (sidecars, tables, `README`) is kept in
`sourcedata/natural-scenes-dataset/` and roasted into the dataset (repaired,
tables trimmed to what is on disk).

* The top-level physiology sidecars (`recording-cardiac_physio.json`,
  `recording-respiratory_physio.json`) are only written when the selection
  has physiological recordings (only some sessions have them).

* `sub-01` to `sub-08`; `--sub 1` selects `sub-01`.
* Sessions `ses-nsd01` to `ses-nsd40` (the NSD core experiment, `task-nsdcore`,
  with `_events.tsv`), `ses-prffloc` (retinotopy and category localiser),
  `ses-nsdanat`, `ses-nsddiffusion`, `ses-nsdsynthetic` and `ses-nsdimagery`.
  The listing is pruned: only the subjects and sessions that are selected are
  listed.
* `participants.tsv`: age and sex.

Two optional folders come with `--folders`:

| `--folders` | Files |
|-----|-------|
| `sourcedata` | `sourcedata/nsddata/information/` (demographics, session log, known data problems) and `sourcedata/nsddata/experiments/` (experimental design `nsd_expdesign.mat`, stimulus information `nsd_stim_info_merged.csv`, screen captures; 124 MB) |
| `stimuli` | `stimuli/`: the NSD images (`nsd/nsd_stimuli.hdf5`, 40 GB), the shared 1000 images, and the stimuli of the retinotopy, NSD-synthetic and NSD-imagery experiments |

The prepared data and the derivatives of the NSD team (`nsddata/ppdata/`,
FreeSurfer subjects, single-trial betas, time series, diffusion
derivatives; tens of TB, in their own `subj01` layout) are not harvested yet:
download them with the AWS command line, following the NSD Data Manual.

## Access

The bucket can be listed and read without an AWS account. The NSD team asks
every user to fill in the *NSD Data Access Agreement* (a short form linked from
the [NSD website](https://naturalscenesdataset.org)) before using the data:
do so before harvesting. brainspresso does not check it.

## Examples

```shell
bx nsd info
bx nsd harvest /data --sub 1 --ses nsdanat --dry-run
bx nsd harvest /data --sub 1 2 --task nsdcore --ses "nsd0*"
bx nsd harvest /data --sidecars only --folders sourcedata
bx nsd roast /data
```

## License

The `dataset_description.json` of the bucket declares `CC0`, but access to NSD
is granted through the *NSD Data Access Agreement*, the *Data Sharing and Usage
Agreement* of the Center for Magnetic Resonance Research (CMRR): fill it in on
the NSD website before downloading or processing the data. In short, it
requires that you

* use the data only for research and educational purposes;
* do not distribute the dataset or any of its components to anyone else, and
  do not sell or monetise it;
* have everyone on your team who uses the data comply with the agreement;
* comply with the rules of your institution and its IRB, and with federal,
  state and local regulations;
* do not try to retrieve protected health information of the participants
  (the data are de-identified), and report any you come across to the
  principal investigator;
* cite the NSD data paper (below) in every presentation and publication, and
  the NSD-synthetic paper if you use those data.

The data come "as is", without warranty or support from CMRR. The agreement
also asks you to acknowledge the funding of NSD, with wording similar to:
*"Collection of the NSD dataset was supported by NSF IIS-1822683 and NSF
IIS-1822929."*

Because of the no-distribution clause, a harvested or roasted NSD folder must
not be shared outside the people covered by the agreement.

The images shown to the participants come from
[Microsoft COCO](https://cocodataset.org/#termsofuse). The COCO Consortium does
not own their copyright: their use is subject to the Flickr Terms of Use (and
the licence of each image), whatever the terms of NSD.

## How to cite

!!! references "References"

    1. Allen EJ, St-Yves G, Wu Y, Breedlove JL, Prince JS, Dowdle LT, et al.
       *A massive 7T fMRI dataset to bridge cognitive neuroscience and
       artificial intelligence.*
       Nat Neurosci **25**:116–126, 2022.
       [doi:10.1038/s41593-021-00962-x](https://doi.org/10.1038/s41593-021-00962-x)
    2. Gifford AT, Cichy RM, Naselaris T, Kay K.
       *A 7T fMRI dataset of synthetic images for out-of-distribution
       modeling of vision.*
       Nat Commun **17**:1589, 2026.
       [doi:10.1038/s41467-026-69345-9](https://doi.org/10.1038/s41467-026-69345-9)
       (cite it too if you use the NSD-synthetic data)

    ??? quote "BibTeX"

        ```bibtex
        @article{allen2022massive,
          author  = {Allen, Emily J and St-Yves, Ghislain and Wu, Yihan and Breedlove, Jesse L and Prince, Jacob S and Dowdle, Logan T and Nau, Matthias and Caron, Brad and Pestilli, Franco and Charest, Ian and Hutchinson, J Benjamin and Naselaris, Thomas and Kay, Kendrick},
          title   = {A massive {7T} {fMRI} dataset to bridge cognitive neuroscience and artificial intelligence},
          journal = {Nature Neuroscience},
          volume  = {25},
          number  = {1},
          pages   = {116--126},
          year    = {2022},
          doi     = {10.1038/s41593-021-00962-x},
        }

        @article{gifford2026synthetic,
          author  = {Gifford, Alessandro T and Cichy, Radoslaw M and Naselaris, Thomas and Kay, Kendrick},
          title   = {A {7T} {fMRI} dataset of synthetic images for out-of-distribution modeling of vision},
          journal = {Nature Communications},
          volume  = {17},
          pages   = {1589},
          year    = {2026},
          doi     = {10.1038/s41467-026-69345-9},
        }
        ```
