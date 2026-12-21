# Harvest

`harvest` downloads the source data of a dataset into `<DS>/sourcedata/`, in
the form it has on its host: archives, folders of images, spreadsheets.

```shell
bx oasis1 harvest /data --discs 1 2 --dry-run
bx oasis1 harvest /data --discs 1 2
```

`--dry-run` prints the files that would be downloaded and exits. `--list`
prints them before downloading.

## Archive indexes

Some datasets are served as large archives (NITRC tarballs, OASIS discs,
GSP parts). When brainspresso ships an *index* of an archive (the list of its
files, built by the maintainers), `--dry-run` also says what the archive holds
for your selection, before anything is downloaded:

```console
$ bx abide2 harvest /data --site KUL --dry-run
...
Indexed archives (members for this selection):
  ABIDEII-KUL_3.tar.gz (3.8 GB): 120 of 120 members, 4.1 GB uncompressed, 28 of 28 subjects; index of 2026-11-29
```

and `bx <dataset> info` lists the indexed archives, per key, with their
number of files, subjects and uncompressed size. An index is used only if the
archive on the host is still the one that was indexed (same name and size,
and the same ETag or modification time): if the host copy was replaced, a
warning says so, and the archive is handled as if it had no index. If the
host cannot be asked, the line says "not checked against the host". Without
an index, nothing changes.

### Subject selection with indexes

An archive is downloaded whole, whatever subjects you select. With indexes,
`--sub` (and `--exclude-sub`) also decide which archives are downloaded:

* an archive whose index holds none of the selected subjects is **skipped**
  (not downloaded), unless it also holds files of no subject that the dataset
  may need (a README, a table): those keep it;
* when every archive to download is indexed, a selected subject that none of
  them holds is reported before anything is downloaded: a warning, or an
  error if no selected subject is there;
* an archive that you name (`--discs`, `--parts`) is never skipped;
* archives that the indexes cannot decide for (no index, or one that could
  not be checked) are downloaded whole, and a warning says so.

For example (sizes and counts illustrative):

```console
$ bx abide2 harvest /data --site KKI --sub 29273 --dry-run
...
Indexed archives (members for this selection):
  ABIDEII-KKI_1_29273_29322.tar.gz (3.0 GB): 241 of 241 members, 3.2 GB uncompressed, 50 of 50 subjects; index of 2026-11-29
  ABIDEII-KKI_1_29323_29372.tar.gz (3.0 GB): skipped, no selected subject in its 50 subjects; index of 2026-11-29
...
```

Only an index that is known to describe the archive that would be downloaded
decides: the host is asked (one request per archive, no download, only when a
subject selection is given and an index could skip an archive or report a
subject) and must give the same size and ETag (or modification time) as the
index; or the archive is already in `sourcedata/` with the indexed size and is
kept (`--if-exists skip`). An index that does not match, that could not be
checked, or that the host only confirms by size, skips nothing.

This applies to ABIDE-II (`--source nitrc`), CoRR (`--source nitrc`), COBRE,
OASIS-1, OASIS-2 and IXI (`--source imperial`, errors only: each tarball holds
one modality of every subject). ABIDE-II, COBRE, OASIS-1 and OASIS-2 take
`--sub` on harvest only when brainspresso ships indexes for them. Harvest
records the archives it skipped (`.brainspresso/skipped_archives.json`) and
forgets one once it downloads it. Roast reads the archives that are in
`sourcedata/`; OASIS-1 and OASIS-2 do not report a disc or part that harvest
skipped as missing, unless the roast selects one of its subjects. Compost is
unchanged.

## Sources

Most datasets can be downloaded from more than one host. Each host is a
*source*, and `bx <dataset> info` lists which keys each source provides and in
which order they are tried:

```console
$ bx abide1 info
...
  source s3: meta, raw
  source nitrc: meta, raw
  source xnat: derivatives, meta, raw
```

`--source` overrides the defaults. With several sources, they are tried in the
given order:

```shell
bx abide1 harvest /data --source nitrc
bx ixi harvest /data --source imperial
```

The download options are shared by every source. Their defaults depend on the
source, and `--help` shows them:

| Option | Meaning |
|--------|---------|
| `--jobs`     | Number of parallel downloads |
| `--packet`   | Chunk size of each download (e.g. `8MB`) |
| `--insecure` | Do not verify TLS certificates |

!!! warning "TLS verification on NITRC"

    The NITRC sources do not verify TLS certificates by default, because
    NITRC's certificate chain is often incomplete. This also applies to the
    login request. Pass `--no-insecure` to verify certificates.

## Credentials

Sources that need an account have their own panel in `--help`, named after the
source. Credentials are looked up in this order:

1. the command-line options (`--user`, `--password`, `--token`);
2. environment variables;
3. an interactive prompt, when standard input is a terminal.

| Service | Options | Environment variables |
|---------|---------|-----------------------|
| NITRC and NITRC-IR (XNAT) | `--user`, `--password` | `NITRC_USER`, `NITRC_PASS` (or `XNAT_USER`, `XNAT_PASS`) |
| Dataverse | `--token` | `DATAVERSE_TOKEN` |
| Girder (data.kitware.com) | `--token` (optional) | `GIRDER_TOKEN` |
| OpenNeuro | `--token` (private datasets and drafts only) | `OPENNEURO_API_KEY` (then the keyring) |

Secrets are never read from [configuration files](config.md).

Accounts are created, and data-use terms accepted, on the provider's website.
Each [origin](../origins/index.md) page says what is required.

## Existing files

`--if-exists` decides what happens to a file that is already on disk:

| Value | Behaviour |
|-------|-----------|
| `skip` (default) | Leave it alone. Pristine metadata copies in `sourcedata/` still follow the remote dataset. |
| `different` | Replace it if its size, checksum or content differs from the remote file |
| `refresh` | Replace it if its modification time differs |
| `overwrite` | Replace every file |
| `error` | Stop at the first existing file |

Downloads are written to a partial file and renamed when complete, so an
interrupted harvest leaves no truncated files. Running the same command again
resumes the partial downloads.

Some files are truncated on the server itself: their size and checksum
agree with the listing, but the image cannot be read whole. Every
downloaded `.gz` file is decompressed once to check that its stream ends.
The files that do not are kept, and listed in a warning at the end of the
harvest and in the log.

## Datasets hosted in BIDS

OpenNeuro datasets, NSD and most INDI projects are already in BIDS on their
host.
For these, harvest uses a *hybrid placement*:

* Images and recordings are downloaded directly to their place in the raw BIDS
  dataset.
* Metadata (sidecars, tables, `events.tsv`, `bval`/`bvec`, `README`,
  descriptions) is downloaded to `sourcedata/<source>/` as an untouched
  *pristine* copy, then roasted into the BIDS dataset. The copy keeps its
  path in the hosted dataset (`sourcedata/openneuro/sub-01/...`,
  `sourcedata/fcp-indi/sub-032633/...`,
  `sourcedata/natural-scenes-dataset/sub-01/...`), under its site for a multi-site
  project (`sourcedata/fcp-indi/du_1/sub-0028631/...`).

Roasting the metadata repairs common defects, such as numbers stored as text,
invalid JSON, slice timing in milliseconds, sessions tables without
`session_id`, and field maps whose `IntendedFor` is a tag rather than a path. The pristine copies are
never modified. `--no-repair` keeps their content as is.

The tables (`participants.tsv`, `*_sessions.tsv`, `*_scans.tsv`) are rewritten
to list only what was downloaded, and field maps lose the `IntendedFor` targets
that were not. `--no-trim` keeps them complete. The original tables are kept in
`.brainspresso/orig/`. A top-level sidecar that describes none of the selected
files (`recording-cardiac_physio.json` when no physiological recording is
selected) is not written, with or without `--no-trim`.

Every harvest of a hosted dataset is recorded in `.brainspresso/manifest.json`,
with the snapshot, the filters, the files, their URLs and checksums.
