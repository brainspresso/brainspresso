# Origins

An *origin* is a public dataset that brainspresso can download and, in
most cases, convert to BIDS. Each origin is a command of `bx`
(`bx ixi`, `bx abide1`, ...), and its page describes the original study, the
data it contains, how to obtain access, its license, and what to cite.

Origins are grouped by collection: OpenNeuro, INDI, OASIS, and datasets that
belong to no collection.

**Status** says how far brainspresso goes with each dataset:

* *converted*: downloaded, then converted to BIDS by brainspresso;
* *hosted*: already in BIDS on its host; harvest places it directly, and roast
  curates the metadata;
* *download only*: not yet converted.

**License** is the license, or terms of use, under which the provider shares
the data (images and tables), not that of brainspresso. Where it is not a single
well-defined license (terms that differ by participant or by kind of data,
data usage agreements, terms not stated or unclear), the *License*
section of the dataset's page says more.

## OpenNeuro

| Command | Dataset | Status | Access | License |
|---------|---------|--------|--------|---------|
| [`openneuro`](openneuro.md) | Any dataset of the OpenNeuro archive | hosted | Open | Per dataset (CC0 for new ones) |

## INDI

The [International Neuroimaging Data-sharing Initiative](indi/index.md).

| Command | Dataset | Population | Status | Access | License |
|---------|---------|------------|--------|--------|---------|
| [`abide1`](indi/abide1.md) | Autism Brain Imaging Data Exchange I | ASD and controls | converted | Open (S3), NITRC | CC BY-NC-SA |
| [`abide2`](indi/abide2.md) | Autism Brain Imaging Data Exchange II | ASD and controls | converted | NITRC | CC BY-NC-SA |
| [`acpi`](indi/acpi.md) | Addiction Connectome Preprocessed Initiative | Substance use | hosted | Open | CC BY-NC |
| [`adhd200`](indi/adhd200.md) | ADHD-200 | ADHD and controls | converted | Open | CC BY-NC |
| [`cobre`](indi/cobre.md) | COBRE | Schizophrenia and controls | converted | NITRC | CC BY-NC |
| [`corr`](indi/corr.md) | Consortium for Reliability and Reproducibility | Healthy, test-retest | converted | Open (S3), NITRC | Non-commercial research |
| [`fcon1000`](indi/fcon1000.md) | 1000 Functional Connectomes Project | Mostly healthy | hosted | Open | CC BY-NC |
| [`hbn`](indi/hbn.md) | Healthy Brain Network | Children and adolescents | hosted | Open | CC BY 4.0; some CC BY-NC-SA |
| [`mpi-lemon`](indi/mpi-lemon.md) | MPI-Leipzig Mind-Brain-Body: LEMON | Healthy, young and old | hosted | Open | PDDL |
| [`natview`](indi/natview.md) | Naturalistic viewing, simultaneous EEG-fMRI | Healthy | hosted | Open | CC BY 4.0 |
| [`nki-rs`](indi/nki-rs.md) | NKI Rockland Sample | Community lifespan sample | hosted | Open | Not stated; phenotypes under DUA |
| [`sald`](indi/sald.md) | Southwest University Adult Lifespan Dataset | Healthy, lifespan | hosted | Open | CC BY-NC |
| [`simon`](indi/simon.md) | SIMON: one individual, ~70 sessions | Healthy, single subject | hosted | Open | CC BY-SA 4.0 |
| [`slim`](indi/slim.md) | Southwest University Longitudinal Imaging Multimodal | Healthy young adults | hosted | Open | CC BY-NC |

### PRIME-DE

The [PRIMatE Data Exchange](indi/prime/index.md).

| Command | Dataset | Population | Status | Access | License |
|---------|---------|------------|--------|--------|---------|
| [`prime`](indi/prime/index.md#all-collections-bx-prime) | PRIME-DE: every collection, as one multi-site dataset | Non-human primates | converted | Open | Per collection |
| [`prime-amu`](indi/prime/amu.md) | PRIME-DE: Aix-Marseille Université | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-caltech`](indi/prime/caltech.md) | PRIME-DE: California Institute of Technology | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-carmen-lyon`](indi/prime/carmen-lyon.md) | PRIME-DE: Université de Lyon - CarMeN Laboratory | Cynomolgus macaques | converted (once decrypted) | Encrypted, data usage agreement | Data usage agreement |
| [`prime-ecnu`](indi/prime/ecnu.md) | PRIME-DE: East China Normal University (Kwok) | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-ecnu-chen`](indi/prime/ecnu-chen.md) | PRIME-DE: East China Normal University (Chen) | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-georgetown`](indi/prime/georgetown.md) | PRIME-DE: Georgetown University | Rhesus macaques (derivatives) | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-ion`](indi/prime/ion.md) | PRIME-DE: Institute of Neuroscience | Rhesus and cynomolgus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-iscmj`](indi/prime/iscmj.md) | PRIME-DE: Institut des Sciences Cognitives Marc Jeannerod | Rhesus and cynomolgus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-lyon`](indi/prime/lyon.md) | PRIME-DE: Lyon Neuroscience Research Center | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-madi700`](indi/prime/madi700.md) | PRIME-DE: MADI@700 (University of Bordeaux) | Cynomolgus macaques | converted | Open | CC BY-SA 4.0 |
| [`prime-mcgill`](indi/prime/mcgill.md) | PRIME-DE: McGill University | Rhesus and cynomolgus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-mountsinai-p`](indi/prime/mountsinai-p.md) | PRIME-DE: Mount Sinai School of Medicine (Philips) | Rhesus and cynomolgus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-mountsinai-s`](indi/prime/mountsinai-s.md) | PRIME-DE: Mount Sinai School of Medicine (Siemens) | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-neurospin`](indi/prime/neurospin.md) | PRIME-DE: NeuroSpin | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-newcastle`](indi/prime/newcastle.md) | PRIME-DE: Newcastle University | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-nimh`](indi/prime/nimh.md) | PRIME-DE: National Institute of Mental Health (Leopold & Russ) | Rhesus macaques | converted (once decrypted) | Encrypted, data usage agreement | Data usage agreement |
| [`prime-nimh-ct`](indi/prime/nimh-ct.md) | PRIME-DE: National Institute of Mental Health (Messinger) | Rhesus macaques | converted (once decrypted) | Encrypted, data usage agreement | Data usage agreement |
| [`prime-nin`](indi/prime/nin.md) | PRIME-DE: Netherlands Institute for Neuroscience | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-nki`](indi/prime/nki.md) | PRIME-DE: Nathan Kline Institute | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-ohsu`](indi/prime/ohsu.md) | PRIME-DE: Oregon National Primate Research Center, Oregon Health and Science University | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-oxford`](indi/prime/oxford.md) | PRIME-DE: University of Oxford | Rhesus macaques | converted (once decrypted) | Encrypted, agreement | CC BY-NC-SA 4.0 and an agreement |
| [`prime-oxford-pm`](indi/prime/oxford-pm.md) | PRIME-DE: University of Oxford (post-mortem) | Rhesus macaques (post-mortem) | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-princeton`](indi/prime/princeton.md) | PRIME-DE: Princeton NA&P Lab | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-rochester`](indi/prime/rochester.md) | PRIME-DE: University of Rochester Medical Center | Cynomolgus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-rockefeller`](indi/prime/rockefeller.md) | PRIME-DE: Rockefeller University | Rhesus and cynomolgus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-sbri`](indi/prime/sbri.md) | PRIME-DE: Stem Cell and Brain Research Institute | Rhesus and cynomolgus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-ucdavis`](indi/prime/ucdavis.md) | PRIME-DE: University of California, Davis | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-ucdavis-amaral`](indi/prime/ucdavis-amaral.md) | PRIME-DE: University of California, Davis (Amaral and Bennett) | Rhesus macaques | converted (once decrypted) | Encrypted, ask the investigators | CC BY-NC-SA 4.0 |
| [`prime-uminn`](indi/prime/uminn.md) | PRIME-DE: University of Minnesota | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-utrecht`](indi/prime/utrecht.md) | PRIME-DE: NIN Primate Brain Bank / Utrecht University | 40 primate species (post-mortem) | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-uwmadison`](indi/prime/uwmadison.md) | PRIME-DE: University of Wisconsin–Madison | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |
| [`prime-uwo`](indi/prime/uwo.md) | PRIME-DE: University of Western Ontario | Rhesus macaques | converted | Open | CC BY-NC-SA 4.0 |

## OASIS

The [Open Access Series of Imaging Studies](oasis/index.md).

| Command | Dataset | Population | Status | Access | License |
|---------|---------|------------|--------|--------|---------|
| [`oasis1`](oasis/oasis1.md) | OASIS-1, cross-sectional | Adult lifespan, dementia | converted | Open | OASIS DUA, non-commercial |
| [`oasis2`](oasis/oasis2.md) | OASIS-2, longitudinal | Older adults, dementia | converted | Open | OASIS DUA, non-commercial |
| [`oasis3`](oasis/oasis3.md) | OASIS-3, longitudinal, MRI and PET | Normal ageing, Alzheimer's disease | converted | Application, NITRC | OASIS DUA, non-commercial |

## Other datasets

| Command | Dataset | Population | Status | Access | License |
|---------|---------|------------|--------|--------|---------|
| [`bullitt`](other/bullitt.md) | Designed Database of MR Brain Images of Healthy Volunteers | Healthy adults | converted | Open | Not stated |
| [`gsp`](other/gsp.md) | Brain Genomics Superstruct Project | Healthy young adults | converted | Dataverse account | GSP data use terms |
| [`ixi`](other/ixi.md) | Information eXtraction from Images | Healthy adults | converted | Open | CC BY-SA 3.0 |
| [`nsd`](other/nsd.md) | Natural Scenes Dataset, 7T fMRI | Healthy adults | hosted | Data access agreement | NSD Data Access Agreement |
| [`unc-wisconsin`](other/unc-wisconsin.md) | UNC-Wisconsin Rhesus Macaque Neurodevelopment Database | Rhesus macaques | converted | Open | Unclear |

## Using a dataset

The data remains under the license and terms of use of its provider.
brainspresso does not change them, and the licenses above are a summary, not
legal advice: *non-commercial* licenses (NC) do not allow commercial use,
*ShareAlike* ones (SA) ask that adaptations be shared under the same license,
and data usage agreements bind whoever signs them. Where a license is *not
stated* or *unclear*, treat the data as non-commercial until its provider
says otherwise. Before publishing results, check the
terms on the provider's website and cite the references given on the dataset's
page.
