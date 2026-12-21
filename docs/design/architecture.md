# Brainspresso architecture (refactor plan)

Status: **draft, under implementation** on branch `claude/refactor/datasets-core`.
This document is the reference that each refactor step follows. Update it when
a decision changes. Revision 2 folds in a contract review (§10).

## 1. What brainspresso does

One command line tool that, for many public neuroimaging datasets:

| Stage       | Command          | Input → output |
|-------------|------------------|----------------|
| **harvest** | `bx <ds> harvest`| remote host(s) → `sourcedata/` (or BIDS files placed directly) |
| **roast**   | `bx <ds> roast`  | `sourcedata/` → raw BIDS dataset (+ distributed derivatives) |
| **grind**   | `bx <ds> grind`  | raw BIDS dataset → `derivatives/<pipeline>/` |
| **compost** | `bx <ds> compost`| deletes source data, or BIDS data outside a filter |

Plus cross-dataset commands (`bx grind --datasets ...`) and `bx
percolate PLAN`, which runs or tracks a saved roast or grind plan, see §7.

### Things the design must allow (seen in merged and pending work)

* A dataset has **several sources**, possibly one per data category
  (ABIDE-I: s3 / nitrc / xnat; IXI: nitrc / imperial; ABIDE-II: images from
  S3, phenotypes from NITRC). Hosts go offline; sources must be swappable.
* Sources are **generic backends**: static URLs, S3 prefixes (fcp-indi,
  openneuro), Girder, XNAT, OpenNeuro GraphQL, Dataverse (GSP). Plausible
  next: signed S3 (HCP), datalad/git-annex, portals with their own clients
  (NDA, Synapse), data the user downloaded themselves (ADNI).
* Source data comes as **tarballs, folders of files, DICOM, or (nearly) BIDS
  trees**, sometimes mixed in one `sourcedata/`.
* Some datasets need **no roast** (hosted as BIDS: OpenNeuro, INDI), some can
  only be roasted (ADNI).
* **Derivatives** are produced by roast (FreeSurfer, UNC registrations,
  Bullitt vessels) and by grind.
* Non-MRI modalities (PET, CT, EEG, MEG, microscopy), **non-human** subjects,
  multi-site datasets with several local layouts, possibly remote storage
  (`upath`, as prototyped in `balbasty/feat/wiip-grind`).
* Bundled/curated metadata shipped in the package (IXI.xls, Bullitt
  demographics), with `sourcedata/` taking precedence when present.

### Non-goals / things not to impose

* No fixed sequence of roast phases (meta / raw / freesurfer ...).
* No global key hierarchy; no MRI-only assumption anywhere (filters included).
* No single source per dataset; no "source data is a tarball"; no "every
  source is an HTTP GET with a known size".
* No mandatory roast, no mandatory harvest.
* No fixed CLI signature: datasets can add positional arguments, options or
  commands.
* No in-house cluster scheduler; no node/connect wiring syntax.
* No `pathlib.Path`-only APIs in contracts (`os.utime`, mtime-based
  refresh) where remote paths are plausible.

## 2. On-disk layout

`<root>/<DS>/` with one of these layouts, chosen with `--layout` (stored in
`<DS>/.brainspresso/manifest.json`; later commands reuse it, detect it from
the tree when there is no manifest, and fail if `--layout` conflicts):

**study** (BIDS ≥ 1.10.1 `DatasetType: "study"`, `rawbids/` from 1.11.2):

```
<DS>/
  dataset_description.json     DatasetType "study"
  sourcedata/                  harvested files (archives, folders, pristine metadata)
  rawbids/                     raw BIDS dataset (DatasetType "raw")
    dataset_description.json  participants.tsv  README  phenotype/  sub-*/  .bidsignore
  derivatives/<pipeline>/      derivative datasets, SourceDatasets: [{"URL": "../../rawbids/"}]
  .brainspresso/               manifest, pristine tables, per-task state
```

**flat** (classic BIDS: the raw dataset is the root):

```
<DS>/
  dataset_description.json     DatasetType "raw"
  participants.tsv  README  phenotype/  sub-*/  .bidsignore
  sourcedata/
  derivatives/<pipeline>/      SourceDatasets: [{"URL": "../../"}]
  .brainspresso/
```

**sites** (INDI: one BIDS dataset per site under a non-BIDS parent) is a
*composition* of child layouts (each site is a study or flat layout; a site
target can itself be a derivative, e.g. `derivatives/niak`), with one state
directory per child and a parent holding the README and a merged
participants table.

**Composite datasets** (r58, `datasets/composite.py`): a dataset whose
sites are other datasets of the catalog (`bx prime` over the PRIME-DE
collections `bx prime-<site>`). In its `sites` layout (its default) the
site folder `<DS>/<site>/` *is* the folder of the member dataset (one
tree: a member harvested alone is a site of the composite); the parent
holds a README and a merged `participants.tsv`, never a
`dataset_description.json` (the tree detection would read the parent as
a study or flat dataset). In its merged layouts (`study`, `flat`) each
member is a flat dataset of its own in `<DS>/sourcedata/<site>/`, and
the composite's roast puts the members' trees into the merged raw
dataset (images as hard links of the members' files, r60), with site
codes only where labels collide (`<state>/sites.json`, §6 "Composite
datasets").

The historical `<DS>/rawdata/` layout is invalid BIDS and is **removed**,
without migration (pre-release project).

`brainspresso/bids/layout.py` owns all paths:

* `layout.raw`, `layout.source`, `layout.state`, `layout.phenotype`,
  `layout.bidsignore`, `layout.dataset_description(kind)`;
* `layout.derivative(name)` returns a **sub-layout** (its own `source`, for
  derivatives unpacked from archives, e.g. OASIS FreeSurfer, and its own
  `.bidsignore`);
* `layout.relative(path) -> (dataset, relpath)` maps any path to the BIDS
  dataset that contains it (raw, a derivative, a site) and its path inside it.

No module builds `root / "rawdata"` (or any other fixed folder) itself.

Implemented (step 2b-i):

* `make_layout(kind, root, **kw)` (`study`, `flat`, `sites`) and
  `resolve_layout(root, layout=None) -> Layout`: the detected layout of
  an existing dataset, else `layout`, else `DEFAULT_LAYOUT` (`"study"`,
  one constant); `LayoutError` (a `ValueError`) if `--layout` conflicts
  with the detected one. `Layout.detect(root)`: manifest first, then the
  tree (`rawbids/` or a "study" description: study; `sub-*` or another
  description at the root: flat; site datasets under a folder that is
  not a dataset: sites), else `None`. Paths are accepted as
  `os.PathLike`; no `upath` yet.
* Beyond the list above: `layout.root` (`<DS>`), `layout.bids` (root of
  the BIDS dataset the layout describes: `raw`, or the derivative root),
  `layout.derivatives`, `layout.description`, `layout.manifest`,
  `layout.tasks`, `layout.original(path)` (pristine copy of a trimmed
  table in `<state>/orig/<path relative to root>`), `layout.datasets()`
  (itself, or each site) and `layout.resolve(relpath)`, which places a
  path of a flat BIDS listing (as hosts list them: `sub-*/...`,
  `sourcedata/...`, `derivatives/<name>/...`) in the layout. Hosted-BIDS
  harvests (OpenNeuro, INDI) go through `resolve`.
* A derivative sub-layout shares the state folder of its parent; its
  `raw` is the raw dataset it derives from and `source_url` the relative
  URL to it (`../../rawbids/` or `../../`).
* `sites`: `layout.child(name)` (created with `child_kind`, CLI
  `--site-layout`, to become `--layout sites:<kind>` in step 4, §6),
  `layout.children`; the parent's `raw` is the parent
  folder itself (README, merged `participants.tsv`); compost runs on
  each site.
* `layout.write_descriptions()` (after every harvest and roast): the
  study description (`DatasetType: "study"`, name and credits from the
  raw description) and, in every existing derivative description,
  `DatasetType: "derivative"` and a first `SourceDatasets` entry with
  the local URL of the raw dataset (a `../../` entry, meaning the raw
  dataset of a flat layout, is replaced). The raw description stays the
  template copy (or the hosted one) at `layout.raw`.

**State.** `<state>/manifest.json` (one per dataset; each site of a
`sites` layout has its own, and the parent has one that records the
layout of each site):

```json
{"schema": 1,
 "layout": "study | flat | sites",
 "children": {"<site>": "study | flat"},
 "runs": [{"stage": "harvest | roast | compost | grind",
           "date": "<ISO 8601 UTC>", "...": "stage-specific fields"}],
 "files": {"<path relative to <DS>>": {"url": "...", "size": 0,
           "digests": {"md5": "..."},
           "origin": "direct | roasted | generated | converted"}}}
```

`origin` is written by hosted harvests (2b-iii, §4): `direct` for a
file downloaded to its place (images, and the pristine copies in
`sourcedata/<folder>/`), `roasted` for metadata roasted from a pristine
copy, `generated` for files the listing generates; and by engine roasts
(r43, §5): `converted` for the sidecars and visible table-kind files a
roast wrote, with their `sha256` (the edit test of `--if-exists
update`). Roasted and
generated files of a hosted dataset also carry `source` (the pristine
copy, or the generated base in `<state>/generated/<path>`) and
optionally `repair: true`, `trim: false`, `site`, and `fill` (the fill-in
templates merged into them); every file a roast wrote has its `sha256`;
data selected but not fetched (`--sidecars only`) has `"fetched": false`.
The manifest has one writer (`bids.harvest._update_manifest`, behind
`record_run` and `update_files`): an exclusive `FileLock` of the
manifest around the reread-modify-write (#26), an atomic write (a
temporary file and `os.replace`), malformed manifests backed up and
replaced. Per-task state: `<state>/tasks/<task id>.json`, see
§7. Both are defined in `bids/harvest.py` (`record_run`,
`write_manifest`, `write_task_state`, `read_task_states`).

## 3. Filtering: `Selection` everywhere

`brainspresso.bids.select.Selection` is the single filter vocabulary for
harvest, roast, compost and grind. Before anything else depends on it, it must:

* be **modality-agnostic**: today an empty selection drops PET `*_blood`,
  EEG `*_electrodes`, MEG sidecars and `channels.tsv`. Companion and
  inherited files are derived from BIDS rules (schema-driven where
  possible), not from an MRI list;
* treat **directory-format recordings** (`*.ds`, `*.ome.zarr`, `*.mefd`, ...)
  as one unit;
* offer a generic `entities={name: values}` filter instead of one field per
  entity (subjects/sessions/tasks stay as shortcuts);
* expose two operations: `select(listing)` (whole listing, adds inherited
  metadata) and a **per-path predicate** `keeps(relpath) -> bool`, plus
  `could_keep(claim) -> bool` for claims, i.e. partially known paths
  written as `dir/` or `dir/<name fragment>` (§5), and
  `keeps_subject(label)` for early pruning.

Implemented (step 2a): built-in companion table (checked against
`bidsschematools` in an optional test), any directory inside a datatype
folder is a recording unit, `entities=` with `sub`/`ses`/`task` as
shortcuts.

**On brainfilter (P8, brainspresso#9, r66;
`docs/design/p8-brainfilter-migration.md`).** `Selection` stays
brainspresso's record (same fields: fingerprints, scope records and
manifest filters are byte-identical, `tests/test_selection_record.py`),
and holds no state but its fields. `_filter_for` builds the
`brainfilter.BidsFilter` of its fields (a module-level `lru_cache` on a
frozen snapshot of them; brainfilter imported in the functions only, for
the startup time of `bx --help`): `ses`, `task` and `entities` as
`entities=`, `sub`/`exclude_sub` as `sub=` (the set difference, or
`BidsFilter(sub=sub) & BidsFilter(sub=Not(exclude_sub))` with globs; a
file of no subject, a top-level sidecar, passes `exclude_sub` alone,
whatever the listing holds), `datatype`, `suffix`, `include` (as
`fnmatchcase` regexes, case-sensitive on every platform), never `kind=`,
`bidsignore=False`. brainspresso keeps its policy: the dataset files
(`TOP_LEVEL_FILES`, `phenotype/`, top-level files that are not
inheritable metadata), the optional folders (six, `docs/` and `logs/`
included, with `_keeps_folder_file`), hidden files, other top-level
folders skipped, and `exclude` (applied last to every kept file but
`dataset_description.json`, a recording matched whole), which
brainfilter's `exclude` does not apply to associated files.

* `select(paths)`: policy, then `BidsFilter.select(rest,
  associated=True)` on the subject trees and the top-level sidecars and
  companions (every kind, data included: sbref, m0scan, magnitudes,
  mrsref and `*_blood.tsv` come along), then `exclude`. One rule of the
  former selection is kept on top: a sidecar of a data file that the
  listing does not hold stands for it, if the filters match the data
  file (it brings the sidecars above it and the companions). The
  verdict of a file depends on the listing only through association,
  so a listing pruned to the subjects kept (OpenNeuro) selects exactly
  what the whole listing does.
* `keeps(path)` (no listing): data and other files of a subject tree by
  `matches`; the sidecar (`.json`, `.bval`, `.bvec`) of a data file in a
  datatype folder (an image, `*_blood.tsv`: `_image_of`) by its data
  file's verdict (the filter without `include`); other metadata by
  `may_apply` (the entity filters the name has, but `recording` and
  `space`; the datatype if it has one; the suffix if it is a data
  file's sidecar). Two-valued. Limitation: a sidecar inherited in the
  folder of its images (`sub-01_bold.json`) gets the verdict of the
  file it names; only a listing tells which files inherit it.
* `could_keep(claim)`: `could_match` on the filters of what the claim
  tells (the entities of its folders and name start, its datatype
  folder), a trailing suffix token checked against `suffix` when the
  claim names data files (not companions: `*_events`, the MEG
  calibration files); optional folders by policy. Two-valued (roast
  tests `is False`); a file `keeps` keeps is in no claim it rules out.
* `KeySelection` classifies with brainfilter's kinds (`matches`,
  `may_apply`, `PureBidsPath.applies_to`); the sidecar of a data file
  in a datatype folder follows its data file; other metadata is
  described by the keys with the base filters (`branch`), as claims
  are; a key's branch meets the base filters (`--suffix`, `--task`)
  instead of replacing them.
* Hosted roasts: their context judges `sub`, `exclude_sub` and `ses`;
  which metadata `--datatype`, `--suffix`, `--task` keep, the
  selection of the listing tells (with association), as on harvest.
  Source roasters judge each output with no listing (`keeps`).
* Labels may be globs wherever brainfilter takes them; brainspresso's
  policy follows (`keeps_subject`, the optional folders, `match_labels`
  for `--where`, the recorded subject filters of the roast scopes).
* `bx roast --datatype/--suffix/--task` (`RoastFilterOptions`).

The intended changes of what is kept are listed in the selection guide
("Changes with brainfilter"); the parity harness
(`tests/test_brainfilter_parity.py`) compares the selection with the
former one (`tests/legacy_select.py`, a verbatim copy, to be deleted
one release after the merge and replaced by a small golden of the new
selection) and fails on a difference outside them. Not yet: links outside inheritance
(`IntendedFor` field maps), a CLI flag for `entities`, filters on
derivative datasets beyond subject/session.

Names (r52): the command line, the config keys, the
`BRAINSPRESSO_OPT_*` variables and the Python APIs (`roast()`,
`run_compost`, `Dataset.selection`) name the filters after the BIDS
entities, as brainfilter does (`BidsPath.filter(sub=, ses=, datatype=,
suffix=, task=)`): `--sub`, `--exclude-sub`, `--ses`, `--site`,
`--exclude-site`, `--datatype`, `--suffix`, `--task`. So do the
internals (r53): the fields of `Selection` (`sub`, `exclude_sub`, `ses`,
`datatype`, `suffix`, `task`), the key specs (`KeyAliases(bids=)`),
`roast.scope(sub=)` and the scope records (`.brainspresso/tasks/`), the
per-run source options `site`/`exclude_site`,
`sources.base.subject_selection(sub, exclude_sub)`, the grind `Query`
(`datatype`, `suffix`, `extension`) and `GrindOverrides.exclude_sub`:
no table maps one vocabulary onto the other. A former plural keyword
of `roast()` or `Dataset.selection` is a `TypeError` that names the new
one (`bids.select.FORMER_NAMES`, `check_former_names`).

Dataset-specific **keys** (`raw`, `meta`, `fs`, ...) remain as per-dataset
aliases expanding to selection predicates and/or non-BIDS categories
(metadata, phenotypes, a derivative pipeline, source-only files). The global
MRI tree in `utils/keys.py` goes away.

Later (grind): conditions on sidecar JSON fields (`RepetitionTime`), regex
and glob conditions, as prototyped in `wiip-grind`
(`bids/conditions.py`, `bids/filter.py`).

## 4. Sources and harvest

* A **source** declares what it `provides` (dataset keys), the **roaster**
  that understands what it writes to `sourcedata/`, `list(selection, keys)`
  and `fetch(entries, layout, options)`. `fetch` defaults to the shared
  `mirror` (HTTP downloads through `DownloadManager`); sources with their own
  transport (datalad, NDA/Synapse clients, server-built XNAT zips) override it.
* One entry type: `RemoteEntry(path, url=None, size=None, mtime=None,
  digests={}, meta={})`. Everything but `path` is optional.
* Sources are chosen **per key**, with an ordered default list and fallback
  (ABIDE-II: `{"raw": ["s3"], "meta": ["nitrc"]}`). `--source` overrides.
* `LocalSource`: data the user put in `sourcedata/` themselves (ADNI, DUA
  data). It lists nothing and fetches nothing; roast still works.
* A dataset supplies a **label mapping** between host identifiers and BIDS
  labels (`OAS30001` ↔ `sub-0001`, INDI site codes) so that `list(selection)`
  can prune listings.
* Credentials: one helper (env var, then prompt), one async NITRC
  authentifier; `insecure: bool` instead of
  `get_opt={ssl|verify|verify_ssl: False}`.

Implemented (step 3):

* `sources/base.py`. `RemoteEntry(path, url=None, size=None, mtime=None,
  digests={}, meta={})` (`path` a POSIX str, `relpath`/`name`
  helpers); an entry with `meta["content"]` is a file generated from
  the listing (written, not downloaded: `nitrc_experiments.json`,
  `sub2site.json`, UNC `folders.json`). `DownloadOptions(ifexists,
  jobs, chunk_size, insecure, dry_run, path, on_error)`. `mirror(entries,
  dst, keep=, rename=, **download_opts) -> Iterator[Downloader]` and
  `run_downloads(downloaders, options)` replace `fcp.mirror`,
  `Girder.mirror` and the per-dataset Downloader loops.
* `Source` (base class; `SourceProtocol` is the structural type):
  attributes `name`, `provides`, `roaster` (a function declared on the
  class is not a method), `labels`, `folder` (sub-folder of
  `layout.source`), `insecure`, `jobs`, plus per-run options (`user`,
  `password`, `token`, `site`...) given to `__init__`, `configure(**o)`
  (copy; unknown options and None ignored, so a command offers its
  options to every source) or `with_options(**o)` (strict). Methods:
  `list(selection=None, keys=None) -> list[RemoteEntry]`, `fetch(entries,
  layout, options=None)` (default: `downloaders()` + `run_downloads`),
  `harvest(layout, selection, keys, options)` (list + fetch; hosted-BIDS
  sources override it), `auth()` (download hook or None, resolved at
  fetch time, never at declaration), `keeps_subject(selection, host_id)`,
  `destination(layout)`, `local_path(entry)`, `resolve(layout, entry)`
  (`layout` may also be the source folder itself). `SourceUnavailable`
  (host offline, listing refused) triggers the fallback.
* Keys given to sources: `Wants(keys, tree, exclude=)`, a predicate
  `wants(key)` over the dataset tree (the `utils.keys` nested dicts of the
  unported datasets, or a `KeyAliases`): a key is wanted if it is equal,
  above or below a selected key; `Wants.restrict(group)` limits it to the
  keys of one source's group, `Wants.unrestricted()` gives back the keys
  of the whole harvest (r62). A `KeySelection` (its `wants`) or a plain
  list of names also work.
* Label mapping: `LabelMap(to_bids, to_host=None)` with `keeps(selection,
  host_id)` and `hosts(selection)`; `numeric_labels(width, prefix)`
  (`0051456` ↔ `51456`, `OAS30001` ↔ `0001`), `prefix_labels(code)`
  (INDI `Site.labels`, used to prune the bucket listing).
* Implementations: `StaticURLs(urls={key: [url | RemoteEntry]}, keep=)`,
  `CompositeSource(*parts)` (e.g. ABIDE-I xnat: XNAT images + NITRC
  phenotypes), `LocalSource` (lists/fetches nothing, `present(layout)`),
  `s3.S3Prefix(bucket, prefix, keep=, rename=)` and `fcp.FCP(prefix)`,
  `girder.GirderSource(rtype, rid, api=)` (hooks `keep_folder`, `keep`,
  `folder_entries`; `token`), `xnat.XNAT(project, server=)` (async
  `XNATClient`; hooks `keep_experiment`, `keep_scan`, `keep_assessor`,
  `extra`; one server-built `<experiment>/<id>.tar.gz` per scan or
  assessor), `nitrc.NITRC` (static URLs behind the NITRC login,
  `insecure` and one job by default), `openneuro.OpenNeuro(dataset, tag,
  route, token)` (GraphQL with S3 fallback; fetches through
  `bids.harvest.harvest`), `dataverse.Dataverse(files={key: {name: doi}},
  server)` (token header).
* Per-key choice: `plan_sources(sources, defaults, keys, override=None)
  -> [(keys, candidates)]` (defaults per key, in order; keys without
  defaults are only harvested with `--source`, which keeps the keys the
  named sources provide) and `harvest_sources(sources, defaults, layout,
  selection, keys, options, override) -> {key: source used}` (next
  candidate on `SourceUnavailable`); `configure_sources(sources,
  **options)`; `select_roaster(sources, ctx)` (first `roaster.detect(ctx)`,
  else first roaster) for step 4's `register`.
* Credentials (`sources/credentials.py`): `get_secret(what, value, env,
  hidden=, option=)` (value, then environment variables, then a prompt
  if stdin is a terminal, else `CredentialsError` naming the variables
  and option), `get_credentials(service, user, password, env_user=,
  env_password=)`, `nitrc_credentials`; picklable async hooks
  `NitrcAuth` (NITRC form login, POST body) and `XnatAuth` (`JSESSION`
  with basic credentials). Downloads take `insecure=True`; TLS keys in
  `get_opt` raise, the `_normalize_request_options` shim is gone.
* Datasets declare `sources()` and `DEFAULTS` next to their harvest
  command (ABIDE-I `datasets/indi/abide/i/sources.py`: `{"raw": ["s3",
  "nitrc"], "meta": ["s3", "nitrc"]}`, derivatives with `--source xnat`;
  CoRR: s3 then nitrc; IXI: images nitrc then imperial, meta `bundled`
  (`LocalSource`); ABIDE-II: nitrc, `--source s3` opt-in; OASIS-III:
  xnat; UNC-Wisconsin, Bullitt: girder; COBRE: nitrc; GSP: dataverse;
  OASIS-I/II: static URLs; ADNI: user URLs or `local`). Roasters that are
  runner roasters are declared (IXI, UNC-Wisconsin, OASIS-III, imported
  on use; COBRE, ABIDE-I and ABIDE-II in step 5, where ABIDE-I's s3 and
  nitrc share `roast_nitrc` and xnat has `roast_xnat`, and ABIDE-II's
  nitrc and s3 share `roast_nitrc`, which reads the NITRC tarballs, also
  those that s3 fetches for the sites the bucket lacks); the others stay
  None until step 5.
* Not done: ABIDE-II from S3 by default. The bucket holds a re-curated
  BIDS-like copy (one dataset per site, runs, acquisitions, ETHZ for
  ETH, no SU/U_MIA, sidecars in `RawData/sidecards/`), not the tarballs
  that the roaster reads: it needs a hosted-BIDS roaster (2b-iii/step 5)
  before it can be a default. INDI projects keep their command flow
  (`Project` becomes the `Dataset` in step 4) but list through the shared
  entries and site label maps.

### Sources hosted as BIDS: hybrid placement

* Files that are **never repaired or trimmed** (images, recordings) are
  downloaded directly to their final BIDS path (after path remapping).
* Files that **may be repaired or trimmed** (JSON, TSV including events,
  bval/bvec, README, descriptions) are downloaded to `sourcedata/` under
  their **remote, unremapped** path *in the remote dataset* (not their
  whole key: the manifest records the remote root), then roasted into
  the BIDS dataset.
* Metadata roast runs after image placement (some repairs read siblings:
  `_phasediff`, `IntendedFor`) and again after compost.
* Compost keeps pristine metadata of hosted datasets by default
  (`--sourcedata` on a hosted dataset says the next harvest re-fetches it).
* The manifest records each file's origin: `direct`, `roasted`, `generated`.

Implemented (step 2b-iii; pilots OpenNeuro and INDI SALD, every INDI
project ported, since they share `Project.entries`):

* `bids/hosted.py` (BIDS knowledge, no I/O beyond the tree):
  `placement(path) -> "direct" | "roasted"` on the flat view after
  remapping: "roasted" for every file of a BIDS dataset (raw or
  `derivatives/<name>/`) whose `default_kind` is not "data" (sidecars,
  `bval`/`bvec`, every TSV including events, scans, sessions,
  participants, `phenotype/`, README, `.bidsignore`, descriptions);
  "direct" for data files, files inside directory-format recordings
  (`*.ome.zarr/zarr.json`), and `sourcedata/`, `code/`, `stimuli/`...
  `is_data(path)` (data of a `sub-*` tree, for `--sidecars only`).
  `render(content, name, repair=, fill=, intended=, sibling=)`: the
  bytes of a roasted file; the pristine bytes when nothing changes (a
  valid file is a byte-identical copy). Fill-in templates
  (`FillTemplate`, `read_fill_templates`, `plan_fill`, `fill_in`), see
  below. `bids/repair.py` gained pure versions of its in-place repairs
  (`repair_sidecar`, `repair_table`, `intended_for`).
* `roast/hosted.py`: `harvest_hosted(entries, layout, selection,
  folder=, ...)` (the harvest of OpenNeuro, `OpenNeuro.fetch`, and of
  each INDI dataset or site) selects (`bids.harvest.select_entries`),
  downloads direct files to their place and metadata to
  `sourcedata/<folder>/<pristine path>` (`entry.meta["pristine"]`, else
  `entry.meta["remote"]`, default `entry.path`; one download per remote file, also when several local
  files come from it: INDI site sidecars pushed down to every subject),
  writes generated metadata (`InlineEntry`) to `<state>/generated/`,
  records the harvest run and every file (`origin`, `source`), then runs
  `roast_hosted` on what it placed. Folders: `sourcedata/openneuro/`
  (path in the snapshot), `sourcedata/fcp-indi/` (path in the BIDS
  dataset of the bucket, under the site of a multi-site project and the
  target of a derivative: `[<site>/][<target>/]<path>`, the same in
  merged and per-site layouts; harvests before r67 kept the whole
  key under `data/Projects/`, e.g. `INDI/SIMON/rawdata/...`, and the
  next harvest moves such copies, `_move_legacy`). A sites
  parent is not a BIDS dataset: its files (`extra_files`) are placed
  directly (`bids.harvest.harvest`).
* `roast_hosted(layout, fill=, site=, selection=, paths=, existing_only=,
  json=, ifexists=, jobs=)` is the metadata roast: one `RoastMetadata`
  action (an `actions.Action`: sources under shared locks, output under
  an exclusive lock, atomic rename) per manifest entry with a `source`,
  plus new fill-in sidecars; top-level files in the main roaster, one
  shard per subject (`roast/hosted/sub-<label>`, inputs: pristine
  copies, sibling, fill-in templates and the files of the subject on
  disk, so that new images change `IntendedFor`). Repair (`bids.repair`)
  is on by default for every hosted source, OpenNeuro included (owner,
  Q2), with `--repair/--no-repair` on hosted harvests and on `roast`
  (config key `repair`): the per-file `repair` flag of the manifest
  follows the option, a change is part of the shard config (the files
  are roasted again), and `--no-repair` restores the content of the
  pristine copies (trimming and relabelling still apply; edits kept);
  field maps: free-text `IntendedFor` tags replaced, targets not on disk
  dropped (`trim`); phase differences read the pristine copy of their
  `magnitude1`. Paths that hosted metadata gives (`IntendedFor` of
  field maps, plain or `bids::`; the `filename` column of scans tables)
  are remapped as the images are (site codes, label maps, runs,
  typos: from the manifest's `remote_root`, recorded on every file of a
  listing that has one, and `remote`, recorded where the path was
  remapped), then trimmed against what is present (owner, Q1); identifiers
  (`B0FieldIdentifier`, `B0FieldSource`) are not paths and are kept.
  Tables (participants, sessions, scans) are ordinary roasted files:
  their rows are trimmed in `render` (`trim_rows`, a pure filter on
  what is present), so trimming always starts from the base and
  `--no-trim` (`trim=False` in the same render) restores the full
  table (owner, Q5); hosted datasets have no `<state>/orig/` (the
  roast passes `run_roast(trim=False)`; compost re-trims only the
  tables without a rendered entry, e.g. of datasets harvested before
  this step, and leaves the others to the roast after the deletion,
  which `compost --no-trim` tells to leave tables alone). `trim_rows`
  matches `participant_id` with or without `sub-` and keeps, with a
  warning, rows too short to have the column. No INDI project remaps
  session labels (checked: only subject labels, runs, typos and
  entities), so `session_id` columns are not relabelled. It runs after the images are
  placed, on its own (`bx <ds> roast`, everything the manifest records,
  no network), and after a compost of BIDS data (`existing_only`:
  files still there, never re-created). INDI and OpenNeuro gain a
  `roast` command (`Dataset.roast` of a `hosted` dataset:
  `Dataset.roast_hosted` over `hosted_datasets`, each site of a sites
  layout with `--site`; INDI site datasets accept merged labels).

Interactions (decided):

* `--repair/--no-repair` (default on): see above; a harvest records it
  per file, a roast applies it to every roasted file it roasts (the
  generated ones are never repaired).

* `--sidecars yes|no|only` is the placement policy, on hosted harvests
  (new, `HostedOptions.sidecars`) and roasts, through
  `bids.kinds.accepts`: at harvest "no" does not fetch (nor record) the
  JSON sidecars of data files, "only" does not fetch data files; tables,
  `bval`/`bvec`, README and descriptions always. In a roast it drops
  the actions of the excluded kinds; files on disk are left as they are
  (a roast never deletes). A sidecar not fetched with "no" is not in the
  manifest: harvest again with "yes" to get it. Data selected but not
  fetched under "only" is recorded with `"fetched": false` and counts
  as present when tables and `IntendedFor` are trimmed (the selected
  listing, not the disk), in this harvest and in later roasts; a later
  harvest that fetches it makes it an ordinary entry, a compost forgets
  those its filters drop.
* Selection: a harvest roasts what it selected (keys, subjects,
  sessions, sites, datatypes, globs, `--where`) and every roasted file
  of the subjects it touched (new images re-trim `IntendedFor` and scans
  tables of files placed earlier); a roast takes `--sub`,
  `--exclude-sub`, `--ses` (and `--site` for sites layouts).
  Tables are trimmed to what is on disk, so successive partial harvests
  add up (`participants.tsv` lists every subject harvested so far).
* Layouts: study and flat place pristine copies in `<DS>/sourcedata/`;
  `sites[:kind]` in each site's own `sourcedata/` (the parent's files
  are direct). Fill-in placement depends on the layout (below).
* `--if-exists`: downloads as before. Roasted files (r43): "skip"
  (default) is pure, an existing visible file is left alone (not
  rendered, no hash, no log line, no orphan removed; a frozen file too),
  but for the derived files: the participants, sessions and scans
  tables of the raw dataset and the field maps whose `IntendedFor` is
  trimmed or repaired, which follow "update" (they must follow the
  images on disk); a missing visible file is written (repaired and
  filled in). "update" (roast only) is what "skip" did before r43: a
  file is rendered and replaces the visible one if its content changed
  and it is unedited (the edit test of the state model below); the
  roast that a compost runs uses it (it re-trims and repairs what is
  left: not a user's `skip`). "different" replaces edits too (no edit
  test), "overwrite" rewrites, "error" refuses an existing file,
  "refresh" compares mtimes with the base. Harvest has no "update", so
  a harvest never re-renders existing visible metadata, except under
  "different"/"overwrite"; after a harvest under "skip" the bases may
  be newer than the visible files, and `roast --if-exists update`
  renders them.

  | `--if-exists` | absent | recorded, unedited | recorded, edited | no recorded hash |
  |---|---|---|---|---|
  | `skip` (default) | write | left alone | left alone | left alone |
  | `skip`, trimmed table or field map with `IntendedFor` | write | as `update` | as `update` | as `update` |
  | `update` | write | rewritten iff the render differs | identical to the render: adopted; else kept, warning (field map: the user's keys kept, `IntendedFor` from the render) | identical: adopted; else backup in `<state>/replaced/`, then replaced |
  | `different` | write | rewritten iff the render differs | same (edit lost) | same |
  | `overwrite` | write | rewritten | rewritten | rewritten |
  | `refresh` | write | by the mtime of the base | same | same |
  | `error` | write | error | error | error |

  The `update` rows of engine roasts (§5) and of hosted roasts are one
  rule; the backup is shared (`Layout.replaced`, `Action.backup`). A
  hosted derivative description is completed in its render
  (`SourceDatasets`, `bids.layout.complete_description`, as
  `write_descriptions` would), so the file equals the render, its hash
  is recorded and its edits are told like any other's (at any depth:
  `derivatives/<a>/derivatives/<b>/` takes the URL of the layout that
  owns it). An edited field
  map is merged and compared first: the warning only when the merge
  differs from the file (a stale hash is no edit).
  Hosted roasts run with `RoastPolicy(track=False)`: `_record` stays
  the one writer of their hashes (no "converted" entries).
* Re-runs: a harvest that runs again skips existing downloads and the
  subject shards whose signature is unchanged (their bases, templates,
  files on disk, `.bidsignore`, and `Shard.config`: `RENDER_VERSION`,
  bumped whenever repairs or rendering change, and the options of each
  file). Edits are decided by hash only (see the state model). New
  fill-in sidecars are judged from their own record too. A fill-in
  sidecar whose template no longer applies is removed if unedited (and
  forgotten), else kept with a warning, when a roast handles it (not
  under "skip": a removal touches an existing file). Under "skip" a
  file left alone is yielded as a skipped action, so that it is an
  output of its shard and deleting it runs the shard again; its
  existence is no part of the shard config.
* Harvest under "skip" is pure too (r43): a generated file placed
  directly (`write_inline`: fill-in templates and other `InlineEntry`
  files written to their final path, #26) is left alone once it exists
  (not read, no warning, no "refreshed"); "different", "overwrite" and
  "refresh" write it when its content differs (edits included), "error"
  refuses it. A generated file whose path is now in the remote dataset
  (`replace_generated`) is left alone under "skip" (the remote file is
  not downloaded); other modes as before (removed if unedited, so that
  the remote file is downloaded). Unchanged in every mode: the pristine
  copies in `sourcedata/<folder>/`, the generated bases in
  `<state>/generated/` and the merged tables of a sites parent
  (`datasets/indi/harvest.py`, written with "overwrite": a derived
  table, like the trimmed ones). The manifest `sha256` of a generated
  file is recorded when the harvest writes it. Harvest has no
  "update": #26's edit-aware refresh of directly placed files is no
  longer reachable at harvest (it would be `write_inline`'s old "skip"
  branch under a new value).
* `--repair/--no-repair`: applies to the files a roast writes (under
  "skip": absent files, tables and field maps). `bx <ds> roast
  --if-exists update` with the default repairs, so it undoes a
  `harvest --no-repair` unless a config file says `repair = false`;
  under "skip" an existing unrepaired file stays unrepaired (the flag
  is still recorded for the selection, an option of the next render).
  The flags of the manifest are not updated when the roast failed.
* A missing base freezes the file (left as it is; a `Fail` only if the
  visible file is missing too). The accepted cost: after `compost
  --sourcedata`, a later filtering compost no longer trims `IntendedFor`
  (nor the rows of tables) until the next harvest fetches the pristine
  copies again. Datasets harvested before 2b-iii have no pristine
  copies: their next harvest fetches them. A roasted entry whose remote
  file disappeared from the listing keeps its stale pristine copy and
  visible file (nothing deletes them).
* Pristine copies are refreshed against the listing whatever
  `--if-exists` says: by digest (S3 single-part ETags, OpenNeuro annex
  keys), else by size and mtime ("refresh": S3 listings), else
  downloaded again (OpenNeuro GraphQL, files not annexed), an identical
  copy keeping its mtime (shard signatures); `--if-exists` governs the
  visible files (and the data files). An entry that becomes roasted
  clears the `size`/`digests` of an older, direct one.
* Harvests merge their entries into the manifest (a None clears a
  field); only the roast writes the hashes of roasted files.
* Compost keeps the pristine copies (`source` of `roasted` entries,
  `bids.compost.pristine_files`) unless `--sourcedata` is given
  explicitly; then the next harvest fetches them again. A compost that
  deletes BIDS data roasts the rest again (`existing_only`), after the
  BIDS data is deleted and before source data is (`compost(after_data=)`),
  so that `--sourcedata` with filters still renders from the pristine
  copies. In a sites layout the compost holds the exclusive run locks
  of the parent and of every site (`Dataset.lock_states`); its roast
  runs in the same process (one job: no pool worker asks for a shared
  lock), under those locks. Copies
  whose roasted files were all composted are no longer referenced and
  go with the next default compost.

State model of a hosted dataset. Every visible metadata file, tables
included, is `render(base, options, presence)`, written by one `File`
action, with one edit test (one row per kind of file; the
authoritative copy first):

| Kind | Copies | Written | Deleted |
|------|--------|---------|---------|
| Data (images, recordings) | visible only (manifest: `direct`; `fetched: false` if selected, not fetched) | harvest (download; `--if-exists`) | compost filters (entry removed) |
| Hosted metadata, tables included | base: pristine `sourcedata/<folder>/<remote>` (`direct`); visible (`roasted`, `source`, `sha256`, `fill`, `repair`, `trim`, `remote`, `remote_root`) | base: every harvest, refreshed against the listing; visible: when absent, and by every metadata roast under `update` (tables and field maps: also under `skip`; rows of tables trimmed in the render), unless edited | visible: compost filters; base: compost `--sourcedata`, or a default compost once nothing refers to it |
| Generated metadata (templates, merged tables, generated sidecars) | base `<state>/generated/<path>`; visible (`generated`, `source`) | base: every harvest; visible: as hosted metadata | as hosted metadata (the base stays) |
| New fill-in sidecars | templates in the package; visible (`generated`, `fill`, no `source`) | metadata roasts, where a template applies | when no template applies any more, if unedited (and the roast handles it) |
| Directly placed generated files | visible only (`generated`, `sha256`) | harvest, when absent; under `different`/`overwrite`/`refresh` when it differs (r43: no edit test at harvest) | compost filters |

* A missing base freezes its file: left as it is (one info line); a
  `Fail` only if the visible file is missing too.
* Edits, by hash only: a visible file is edited iff its hash differs
  from the recorded one; kept under `update` (an edited field map keeps
  the user's keys and takes `IntendedFor` from the render), left alone
  under `skip` (tables and field maps: as `update`);
  `--if-exists different|overwrite` replaces it.
* No recorded hash (e.g. a dataset of a brainspresso that recorded
  none), under `update`: a file equal to the render is adopted; any
  other is copied to `<state>/replaced/<path>` by the action core as it
  writes it, which replaces it atomically; nothing is copied or lost if
  no action writes (owner decision).
* Only `_record` writes the hashes of roasted files: that of a file
  holding the render, whatever its state was (an edit replaced with
  `--if-exists overwrite` is ours again; a merged field map or a
  replayed output is not). The harvest records the hashes of earlier
  versions of a template as `previous`, never as `sha256`.
* A file the shard leaves as it is (an edit, a file without a hash, a
  frozen one) is not a recorded output: whether it exists is in the
  shard config, so that deleting it runs the shard (re-rendered, or a
  `Fail` for a frozen one).
* Fill-in push-down reads the keys of a top-level sidecar from its base
  (repaired as the running roast repairs), else from the visible file;
  if neither can be read, no fill-in of that suffix is pushed down.

Fill-in sidecars (`bids/hosted.py`): templates of a hosted dataset that
**add** the keys its hosted (or generated) sidecars lack and **never**
change one. Found from the dataset package, never a fixed path:
`<Dataset.template_dir>/_fill.json` (INDI: `Project.template_dir`,
`indi/<project>/templates/`; the marker of the printouts PR #26, written by
`scripts/make_sidecars.py` and checked by its `--check`), listing
`[<site>/]<name>.json` files:

```json
{"fill": ["T1w.json", "ICBM/T1w.json", "*/task-rest_bold.json"]}
```

`<name>` is a sidecar name without `sub-`/`ses-`; `<site>` a site name
of the dataset; patterns glob one segment at a time and must match;
listed files (and `_fill.json`, a `_*` file) are never mirrored as
plain templates (this replaces the stopgap of #26, where a bucket file
at a template's path skipped the template whole: the merge is now key
by key).
Placement (BIDS inheritance principle, chosen over merging into every
hosted sidecar: data files without any hosted sidecar get the fill-in
too, a template is written once per level, and lower levels win, which
is exactly "never override"): dataset templates, and the templates of
the site a dataset *is* (`--layout sites`), at the top level as
`<name>`; site templates of a merged multi-site dataset pushed down to
the subjects of the site (`sub-<label>/sub-<label>_<name>`, the site
from the manifest's `site`); merged into the file already at that path
(precedence: file, site template, dataset template), else written only
where it describes a selected file. A hosted file of the same level
with another name that may describe the same data takes the fill-in if
it is at least as specific, else the template is skipped there (two
sidecars of one level must not describe one file); keys of hosted
top-level sidecars (as roasted: repaired when the file is) are never
pushed down. Recorded as `generated` (new
file) or keeping the origin of the merged file, with `fill: [ids]`.

Not done: ABIDE-II from S3 (§9) would be an INDI-style `Project` over
`ABIDE2/RawData/` (site remap `ETHZ` -> `ETH`, runs, the bucket's
`RawData/sidecards/` as site sidecars) with the ABIDE-II printout
templates as fill-in templates (`templates/<site>/<sample>/`, a
`_fill.json`), opt-in until its roast reads the same subjects as NITRC.

### Archive member index (`sources/index.py`)

One mechanism for every dataset whose host serves archives (COBRE,
ABIDE-I/II and CoRR NITRC tarballs, OASIS-I/II discs and parts, GSP
parts, IXI tarballs, PRIME-DE collections): a maintainer lists each
archive once, the package ships the listing, and the commands that
today can only say "an archive of unknown content" say what it holds.
Datasets without an index behave as before, request for request.

* **Format.** One file per archive, `<dataset package>/index/<dataset
  name>/<archive name>.json.gz` (package data `index/*/*.json.gz`, next
  to `templates/`; `Dataset.index_folder`: one folder per dataset, also
  when one class serves several, as INDI projects, whose folder is in
  the project's package, and PRIME-DE collections), gzipped JSON,
  schema 1: `{"schema", "archive": {name, url, size, etag,
  last_modified, format}, "built": {date, brainspresso, by},
  "members": [[path as stored, size, offset], ...]}`. Members are
  regular files only (folders and links dropped), in archive order; the
  offset is that of the member's header in the uncompressed stream of a
  tarball, of its local header in a zip. Written reproducibly (no gzip
  time stamp, sorted keys, one member per line) and atomically. Names
  are kept as stored; members whose names a roast refuses
  (`utils.archive.is_unsafe`: `..`, absolute, `C:`, `\`) are counted in
  no subject and no selection, and reported. There is no subject field:
  the dataset maps a member to a subject on use
  (`Dataset.index_subject(parts, archive) -> label | None`, from the
  normalised parts of `utils.archive.member_parts` and the archive's
  name, which is all some archives say of their one subject: CoRR's
  `Utah_2_0026017_part1.tar.gz` holds `session_6/rest_10/rest.nii`;
  default None, subjects unknown; ABIDE-II, CoRR and COBRE have one),
  so the format knows nothing of datasets. `ArchiveIndex` (load, dump,
  `match`, `subjects`, `select`), `ArchiveIndexes(folder, subject)` (the
  bundled files of a dataset, read on use; an unreadable file, a newer
  schema or a file named after another archive is one warning and no
  index).
* **Keying and stale rule.** An index applies to a copy of its archive
  when the names and sizes match and, when both sides have one, the
  ETags match (weak prefix and quotes ignored; they decide alone), else,
  when both have one, the Last-Modified times (to the second); without
  a size, equal ETags still match. `match` is "match" (a validator
  agrees), "assumed" (the sizes agree, no validator to compare: a local
  copy, an index built with `--local`, a host without validators),
  "stale" or "unknown" (nothing to compare). A stale index is one
  warning per archive ("does not match the host copy ... it is not
  used") and the archive behaves as without an index. Otherwise the
  index is attached with its `index_match`, and what may be decided
  from it depends on that: a report shows any (saying "size checked
  only" or "not checked against the host"); skipping an archive that
  holds no selected subject (I3) may rely only on "match", or "assumed"
  for a local copy, never on "unknown". S3 entries carry their ETag
  (`meta["etag"]`) for this.
* **Use.** `Dataset.configured_sources` hands the indexes to every
  source (`Source.with_indexes`, a copy; not a per-run option).
  `Source.harvest` attaches them between `list` and `fetch`
  (`Source.attach_indexes` -> `index.attach_indexes`): an entry whose
  name has an index gets a copy with `meta["index"]` and
  `meta["index_match"]` (the class-level entries of static sources are
  never mutated). Static URLs give no size: in a dry run, the source
  probes the indexed archives only (`probe_entries`: one "Checking N
  indexed archives" line, one anonymous HEAD each, at most 8 at once,
  short timeouts, no other request to a host that could not be
  reached, 60 s in all, failures ignored), which fills `size`, `mtime`
  and `meta["etag"]` of the copy; a real harvest probes only for a
  decision (below). `harvest --dry-run` prints, after
  the download list (whose sizes are now known for the indexed
  archives), per indexed archive: its size, the members a roast reads
  for the selection (members of selected subjects and of no subject),
  their uncompressed size, the selected subjects, the date of the
  index, how it was checked. `info` (`Dataset.info_indexes`, also in
  INDI projects' `info`) prints, without a request, the indexes per key
  and per archive (archives per key from `Source.archives()`: the
  archives a source knows without a listing, static URLs,
  `meta["keys"]`; indexes of no declared archive under "(no source)"):
  archives indexed of those declared, compressed and uncompressed
  sizes, members, subjects. Per-key sizes are per *harvest* key (the
  key an archive is listed under); roast keys that map to member globs
  are not summarised.
* **Building** (`scripts/make_archive_index.py`, a maintainer step,
  owner decision: no index is built from a cloud session). The
  archives of the dataset's sources (`Source.archives()`, composite
  sources by part, the first source of a name wins; `--archive`,
  `--source`), or `--url`, or `--local` files. A tarball is streamed
  from a pull-based reader over `RemoteFile` (one event loop thread,
  chunks pulled on demand: back-pressure, no queue, never on disk;
  the reader is kept until the stream is drained, since closing it
  aborts the response) into `tarfile` "r|" (`tar_members`; gzip
  through `gzip.GzipFile`, so `cat a.gz b.gz` reads as one stream as
  in a roast, zero padding ignored; other compressions "r|*"). The tar
  data must end with its end-of-archive block (`TruncatedArchive`:
  a tarball cut at a member boundary is not complete); what follows
  it (record padding of `tar -b`, zeros after the gzip data) is read
  and counted. A zip's central directory is read by range requests (3
  small GETs; a host that ignores ranges is an error, not a full
  download). The bytes are counted: fewer than the size, a payload or
  connection error is a cut stream, and the archive restarts from its
  start (`--retries`, default 3; no partial index); an unreadable but
  complete archive is not retried. Resumable per archive: an index that
  still matches its host copy (HEAD) is skipped (`--force`). `--check`:
  HEAD only; ok / stale / missing / unknown (no size nor validator) /
  error (the request failed: host down, 404, refused login) per
  archive, orphan index files; exit 2 on an error, else 1 on stale or
  orphan (or missing, `--strict`), else 0. Credentials: the source's
  hook, created on the first 401/403 (anonymous NITRC hosts never ask),
  or its request options (a Dataverse token).
* **Decisions** (`index.plan_archives`, `Source.select_archives`,
  between `attach_indexes` and `fetch`). Only with a subject selection
  (`--sub`, `--exclude-sub`), only for a dataset whose `index_subject`
  is its own (`ArchiveIndexes.knows_subjects`), and only from a
  *trusted* index (`index.trusted`): "match", or "assumed" for the
  local copy that the harvest keeps (`--if-exists skip`, an existing
  file of the indexed size: `attach_indexes(local=)`, no request);
  never "stale" (not attached), "unknown" or "assumed" for a host copy
  (a size alone does not tell a replaced archive). (1) **Skipping**: an
  archive is not downloaded when its index holds no selected subject
  and no member of no subject that the harvest needs
  (`Dataset.index_needs(parts, archive, wants)`: True by default, so
  that a README or a table in an archive keeps it; False where the
  roaster reads members of subjects only: ABIDE-II, OASIS-I, OASIS-II;
  COBRE: the scans its roaster reads); `Dataset.index_skip = False` turns skipping off (IXI: every tarball
  holds a modality of every subject, and a roast that names a key
  requires its tarball). An archive that the user named
  (`Source.named_archive`: OASIS `--discs`, `--parts`) is never
  skipped. Members of unsafe names never count. One info
  line names the skipped archives; `--dry-run` lists them ("skipped, no
  selected subject in its N subjects") and leaves them out of the
  download list. (2) **Early `--sub` errors**: when the source holds
  its subjects in its archives (`Source.subjects_in_archives()`: static
  archives plus dataset files, opt-in per source; a composite only if
  every part is) and every archive of its listing is indexed and
  trusted, the subjects of those indexes are checked as a hosted
  listing is (`bids.harvest.check_selected_subjects`, `place`: "the
  archives of <source> (archive indexes)"): a warning for the missing
  ones, a `UsageError` if none is there, before the source downloads
  anything (a source that is not complete, or one archive without a
  trusted index: no check). (3) **What could not be decided**: with a
  subject selection, archives without a trusted index (none, stale,
  unknown, or a host size alone) are downloaded whole, and one warning
  says so (`index.unchecked_note`), with, for a complete source, the
  selected subjects that no trusted index holds: `--sub` is never
  silently ignored. **Probe**: without a subject selection, a real
  harvest sends none (a dry run probes the sizeless indexed archives,
  as in #53); with one, one anonymous HEAD for each indexed archive
  whose index may decide something (`index.decisive`: those that would
  be skipped, and all of them when every archive is indexed and a
  selected subject is in none) and whose listing gives no size or no
  validator (`attach_indexes(decide=)`), with the rules of the dry-run
  probe (one "Checking N indexed archives" line,
  no other request to a host that could not be reached, 60 s in all).
  Without an index, `harvest` is today's, request for request (no
  probe, no check: `tests/test_archive_skip.py`). Harvest takes `--sub`
  in datasets whose sources cannot prune subjects
  (`harvest_subjects = False`: ABIDE-II, COBRE, OASIS-I/II) only when
  they bundle indexes (`Dataset.harvest_takes_subjects`). Wired:
  ABIDE-II (`nitrc`; not `--source s3`, whose bucket part lists images),
  CoRR (`nitrc` tarballs; members of no subject keep their tarball:
  CoRR has no roaster to say they are not needed), COBRE (one tarball:
  early errors), OASIS-I (discs; a FreeSurfer disc's look-up of the
  image disc of its number only reads subjects of its own, which keep
  that disc), OASIS-II (parts), IXI (`--source imperial`: early errors
  only). Not wired: GSP (no listing of its parts is shipped, and the
  Dataverse files may not answer an anonymous HEAD; its roaster reads
  the members `Sub<N>_Ses<n>/...`), ABIDE-I (no `index_subject` yet). A local copy of an entry of
  a composite source is that of its part (`CompositeSource.resolve`).
  **Record** (`Source.record_skipped`): a real harvest writes the
  archives it skipped (source, size, ETag, date and subjects of the
  index) to `<state>/skipped_archives.json` and forgets an archive
  that it fetches. Compost is unchanged; roast reads the archives that
  are on disk, and the OASIS-I/II roasters report a missing disc or
  part that harvest skipped, and that holds none of the subjects the
  roast selects, as one info line ("not harvested") instead of a
  warning (or, when named, an error: `roast.helpers.skipped_by_harvest`);
  any other missing one (not recorded: no index, an untrusted one, a
  harvest without `--sub`; or one that holds a selected subject) is
  reported as before.
* Not in this step: roasters that list an archive first (OASIS-I/II)
  using a matching index instead, and the indexes themselves.

## 5. Roast: roasters on the action engine

* A **roaster** is a plain callable `roaster(ctx) -> Iterator[Action |
  Roaster]`. It reads source data through `utils/archive.py` (tar, folder,
  zip, DICOM folder). No base class, no fixed phases. Optional
  `roaster.detect(ctx) -> bool` lets roast pick the roaster that matches what
  is in `sourcedata/` without a harvest manifest (mixed tarball/folder
  `sourcedata/` keeps working).
* **Outputs.** An action declares either `dst` (one path or a list: DWI
  nii+bval+bvec) or a **claim** (output directory + partial entities) when
  names are only known after running (dcm2niix, FreeSurfer trees,
  OASIS-III sessions parsed from member names). After running it reports its
  actual outputs. Multi-output rule: run if any output may be selected,
  write all outputs, apply `IfExists` to the set.
* `Action.kind` is an opaque label in the action core; roast computes it
  from the names of the outputs (`bids.kinds.default_kind`: `data` /
  `sidecar` / `meta` / `table`) for its JSON yes/no/only policy;
  `Action.tag` groups progress lines.
* **Engine** (`brainspresso/actions/engine.py`, stage-agnostic, shared
  with grind): consumes each action **before requesting the next**
  (actions may close over open archive handles and are not picklable),
  asks the acceptance **policy** it is given whether each action runs
  and with which defaults, and keeps counters, display, reports and task
  states. Parallelism is at **shard** level: a roaster yields
  sub-roasters (one per archive or subject chunk), which also gives
  progress totals (`ctx.progress(total=)`). The roast layer
  (`brainspresso/roast/`) gives it a `RoastContext` and a `RoastPolicy`
  (`Selection.keeps` on outputs or claims, JSON policy, category
  folders, `IfExists` of tables).
* **Dataset-level tables**: roasters write complete tables
  (participants, sessions, scans) to `.brainspresso/orig/`; the common trim
  step derives the visible ones from what is on disk. No table is
  accumulated across actions. A `finalize(ctx)` hook sees the finished tree
  (e.g. sites computed from a tar scan).
* Common steps after every roast, also for hosted datasets: repair, trim,
  `dataset_description` for the layout, `.bidsignore`, manifest. For
  hosted datasets, repair is part of their metadata roast
  (`roast.hosted`, §4), not a common step.
* For gz tarballs, listing members is a full decompression: early pruning by
  selection (`ctx.keeps_subject(label)`, which also reports the subject
  to a `SEEN` scope) is expected there. A gz
  tarball that holds every subject (COBRE) is read by one shard (id and
  `inputs`: skipped by signature), not by one shard per subject, each
  of which would decompress it up to its own members (step 5).
* A gz tarball that holds many subjects (OASIS-I discs) is read by one
  shard (task id `roast/discs/<kind>-disc<NN>`; `inputs`: the disc;
  `config`: the template its actions read, path and sha256; so an
  unchanged disc is skipped by signature), not one shard per subject: each of those would
  decompress the disc again, up to its own members. The shard lists
  the disc once, then extracts in archive order (actions sorted by the
  offset of their first member, each reading its members in order: a
  backward seek in a gz `TarFile` restarts decompression from byte
  0); a FreeSurfer disc is unpacked by one `ExtractMembers` pass. Cost:
  2 decompressions per image disc, 1 per FreeSurfer disc (plus a
  listing of the image disc of the same number if a tree lacks the
  `mri/orig/<NNN>.mgz` that give its raw runs), 0 when skipped (step 5).
  OASIS-II parts are read the same way (one shard per part, task id
  `roast/parts/part<N>`, inputs: the part, config: the `T1w.json`
  template; 2 decompressions per part).
* Subjects that are folders of small files (UNC-Wisconsin, Bullitt)
  are read by one shard per subject (`subject_shards`, task id
  `roast/subjects/sub-<label>`; Bullitt `inputs`: the files of the
  subject that its actions read for the wanted keys; `config`: the keys
  named by `--keys` and, when sidecars are written, the templates of the
  images it converts, path and sha256).
* Several gz archives (ABIDE-I and ABIDE-II, step 5): one shard per gz
  archive (NITRC `<Site>.tgz`, `ABIDEII-<SITE>_<n>.tar.gz`, id
  `roast/raw/<name>`), or per folder that stands for
  one (a site folder of a bucket copy, `RawData/<Site>/`, its files as
  `inputs`), or per subject where each subject's scans are small
  archives of their own (XNAT `<label>/<scan>.tar.gz`); members are
  read lazily in archive order and each selected one is extracted when
  it is reached (ABIDE-II, whose names depend on the other scans of a
  session, spools the selected images of the session being read and
  moves them into place once it ends: still one decompression). An action that must read a member twice (the NIfTI
  header of a bold image whose template lacks `RepetitionTime`) comes
  after the extraction and reads the written file, or the member it is
  on when the image is not written (`--sidecars only`): a backward seek
  in a gz stream decompresses from the start again. The templates a
  shard may use (path, sha256) are its `Shard.config`; a corrupt
  archive is a `Fail` of its own shard (the others run). FreeSurfer
  trees packed under any number of wrapper folders are rooted just
  before the deepest FreeSurfer folder of each member (`mri`, `surf`,
  `label`, `stats`, `scripts`, `touch`), not by a fixed number of
  leading parts; the first root seen is the subject's, other trees
  (`fsaverage/`), absolute paths and `..` are skipped with a warning.
  Work that a shard would hand to a child shard (FreeSurfer conversion
  after unpacking) is yielded as a sibling shard by the roaster, or as
  actions after the unpacking: a shard that yields shards is never
  skipped by signature.
* **Archive conventions** (step 6 PR A, `roast/archives.py`; a library,
  not a framework: the roaster keeps its loop, its `ctx.keeps_subject`
  calls, its `seen` set and its `Fail`s).
  * Opening: `with archives.reading(path, opener=TarArchive) as tar`,
    where `opener` is the roaster's own module-level name, read at call
    time (tests patch `roaster.TarArchive`; `TarArchive` stays in
    `utils/archive.py`, which `actions/` can import). The archive is
    closed through its `__exit__` on every path: end of the members, an
    error, the roaster's generator closed by the engine.
  * Members: `for member in tar` is lazy, forward only, in archive
    order, regular files only, and never lists the archive
    (`getmembers`); `tar.listing()` / `tar.index()` are the one full
    pass of the roasters that must know every member first (OASIS-I/II,
    then `archives.in_order(pairs)` sorts their actions by the offset of
    their first member); `archives.names(path, opener=)` lists and
    closes (IXI sites; with `extractable=True`, only the names that
    `ExtractMembers` gives to `rename`: the sidecars-only FreeSurfer
    listings, so that `--sidecars only` sees the members that a full
    roast unpacks). A `Member`
    has `name` (as stored), `parts`/`path` (normalised by
    `member_parts`: `\` read as `/`, no `.`, empty parts or leading
    `/`), `info` (for `ExtractMember(tar.archive, member.info, dst)`),
    `offset`, `open()` and `read(n)`. Members with a `..` part are
    skipped, one warning per archive.
  * Errors: only what the archive does is converted to `ArchiveError`
    (opening, moving to the next member, listing, opening or reading a
    member through `Member.open`); code between them (templates,
    `ctx.resource`, the output folder) raises its own errors, which the
    engine reports as errors of the shard under their own type (owner
    decision, step 6: before, an `OSError` listing ABIDE-II's output
    folder was "tarball cannot be read"). `ArchiveError.fail(tag=,
    name=, note=)` is the one `Fail` of an unreadable archive, in its
    shard only: `"<name>: cannot be read (<Type>: <message>)"` (the
    XNAT archives of ABIDE-I are named `<folder>/<name>`). A member cut
    by a truncation whose extraction had started is also an error of
    its own output. `ARCHIVE_ERRORS` is used inside `roast/archives.py`
    only.
  * Forward only: a roaster extracts each member when it is reached (the
    engine runs an action before asking for the next) or lists once and
    sorts; a second read of a member is from the written file or from
    bytes kept while on it. `reading(..., strict=True)`, or
    `BRAINSPRESSO_STRICT_ARCHIVES=1`, raises `BackwardRead` on a member
    opened (or extracted) before the last one; the roast suites pass
    with it.
  * `ExtractMembers` (`actions/archive.py`) drops the members whose name
    is unsafe before `rename` sees them (OASIS-I and OASIS-III join
    member parts to the output folder). `utils.archive.is_unsafe` splits
    the stored name on `/` and judges it on every platform as Windows
    would too: absolute, a part that is empty or blank, made only of
    dots and spaces (`..`, `...`), holding a `\` or anchored for
    `PureWindowsPath` (`C:`). `rename` gets the others normalised
    (`utils.archive.member_path`: `./a/b` is `a/b`, the `Member.path`
    of the listing). Second line of defence against a path escape: an
    output that `rename` puts outside `ExtractMembers(root=)` (the
    roasters pass the dataset, `ctx.layout.root`; resolved,
    `os.path.realpath`) is dropped too. It does not enforce the claim:
    OASIS-III writes a member named after another session than its
    folder to that session, as before. One warning per archive for
    each.
  * Spools (ABIDE-II): `spool_folder(ctx)`, `spool_prefix(name)`,
    `sweep_spools(ctx, name)`, `spool(src, path)` (member read errors
    raised, write errors returned), `place(spool, path)`; folders
    `.brainspresso/tmp/<name>-<host>-<pid>-*`.
  * Shards: `roast.helpers.archive_shards(ctx, archives, fn, tag=,
    keys=, id=, inputs=, config=)`, the sibling of `subject_shards`
    (progress total, `roast/<tag>/<name>` ids, `scope(keys, SEEN)`).
  * Templates in signatures: every roaster signs the sidecar templates
    that a shard may use by content in its `Shard.config` (path and
    sha256: `roast.sidecars.template_config(ctx.resource, names)`,
    `{name: [path, sha256] | None}`, or ABIDE's `{"site", "templates"}`,
    the same digests of a site's own lookup), never in its
    `inputs` (owner decision, step 6: OASIS-I/II and Bullitt listed them
    in `inputs`, signed by size and mtime). Bullitt signs those of the
    images a subject shard converts, when sidecars are written (as its
    `inputs` did): a template of another key does not re-run it, and
    a narrower selection still skips it (`subject_shards(config=)` takes
    a function of the label).
* **Converter conventions** (step 6 PR C, `brainspresso/convert/`; a
  library of functions, no class hierarchy).
  * Modules: `metaimage` (`.mha`, `.mhd` + raw: `read_header`, `read`,
    `metaimage_to_nifti`), `nrrd` (`.nrrd`, `.nhdr`, DWI gradients:
    `nrrd_to_nifti(inp, out, *, bval, bvec)`), `analyze`
    (`analyze_to_nifti(hdr, img, dst, *, affine, sources)`, paths or
    binary file objects, in memory; `analyze_action(archive, src,
    members, dst, ...)` reads a pair of members of an open archive in
    the order given, archive order: OASIS-I and OASIS-II), `afni`
    (`.HEAD` + `.BRIK[.gz]`: `afni_to_nifti(src, dst, *, brik)`, paths,
    bytes or file objects; its own `parse_head`, a string being the
    `count` characters after its quote, because nibabel splits a HEAD
    on blank lines and fails on an `ATLAS_LABEL_TABLE`; then nibabel's
    `AFNIHeader` and `AFNIArrayProxy`; `volume_labels`, `statistics`
    of `BRICK_STATAUX` with `STATCODES`, `label_table`; r64), `nibabel`
    (`nibabel_convert`, `.mgz`/`.mgh`..., and its action
    `BabelConvert`), `nifti` (`NIFTI`, `image_ext`, `header_tr`,
    `TR_RANGE`), `volume` (`make_affine`, `relabel(data, sources)`
    with `sources = {new: old or [old]}`: FAST's CSF, GM, WM to the SPM
    order is `{1: 2, 2: 3, 3: 1}`).
  * Registry: `CONVERTERS`, source extension to function, so that
    `Convert(src, dst)` (an `Action`, `input="path"`) needs no argument
    in the common case; `converter=` overrides it, `outputs={"bval":
    ..., "bvec": ...}` adds outputs written by the same conversion
    (passed by keyword; give `kind="data"`), the other keywords are
    options of the converter. `convert(src, dst, **options)` is the
    function. DICOM is not in it (no user yet). The registry is keyed by
    the lower-case extension; a companion file (the `.img` of an
    Analyze `.HDR`) is looked for in the case of the source first, then
    in the other, in the listing of its folder (`analyze.pair`: named as
    on disk, also on case-insensitive file systems). `SOURCES` gives the files a source
    consists of (`sources_of`: a `.mhd` and its data file, a `.nhdr` and
    its data, an Analyze pair; never raises): they are the sources of
    `Convert`, locked while it runs and dating its output.
  * Error contract: a corrupt, truncated or unsupported input raises
    `ConvertError` (a `ValueError`; `"<file name>: <reason>"`, the
    original error chained): a missing or empty header field, an
    unknown element type, a data file that is missing or not a file,
    data shorter than declared or an implausible declared size
    (`base.check_size`, in Python integers: `np.prod` overflows;
    `MAX_BYTES`), data that neither zlib nor gzip reads, a truncated
    archive member (named after the member),
    pynrrd's and nibabel's read errors (`convert.base.input_errors`
    wraps the reading of an input, `READ_ERRORS`). Never
    `IsADirectoryError`, `KeyError`, `zlib.error` or `struct.error`. An
    error writing an output (a full disk) passes through unchanged: each
    converter reads everything first, then writes. A missing optional
    package stays an `ImportError` (`Dataset.requires` reports it
    first).
  * A conversion runs inside its action: a corrupt input is an error of
    its own output, reported under the output's name with the
    converter's message; no output is left (the action writes to
    temporary files; the three outputs of a NRRD DWI are all written or
    none), and the shard goes on. A converter called while producing
    actions (a header read to choose a name) goes through
    `roast.helpers.attempt` (a `Fail` named after the output; a
    `ConvertError` names its file itself).
  * Layering: `convert/` builds on `actions/` and `utils/` only;
    `actions/` imports no format package (`Freesurfer2Gifti` is in
    `freesurfer/actions.py`, `BabelConvert` in `convert/`;
    `tests/test_convert.py::test_layering`).
* **Sidecar conventions** (step 6 PR C, `roast/sidecars.py`):
  `template_config(find, names)` (above); `read_template(path, stem,
  key)` (a `Fail` of the sidecar if the template cannot be read or is
  not a JSON object); `copy_sidecar(ctx, name, dst, tag=)` (a template
  found with `ctx.resource`, else a `Fail` named after the sidecar when
  sidecars are written: Bullitt, IXI, OASIS-II); `template_sidecar`
  (a found template: a copy, or a bold sidecar: ABIDE-I, ABIDE-II,
  COBRE); `TemplateError` (no template, from a site's lookup). Bold
  sidecars (`bold_sidecar`, `HeaderSidecar`) add the REQUIRED
  `TaskName` of the name and `RepetitionTime`, which one function
  decides, `repetition_time(template, header, default)`, the TR policy:
  the template's, else the NIfTI header's (`convert.nifti.header_tr`,
  read when the action runs, from the image written or the source),
  else the dataset's documented default (COBRE: 2 s, one warning per
  roast), else none (an error of the sidecar: ABIDE). A change of
  policy (header before template, TR written into headers) changes
  that function only.
* Shared helpers: `ExtractMember(archive, member, dst)`, converters
  (`convert/`, above), sidecars (`roast/sidecars.py`), table helpers (step 6
  PR B: `roast/tables.py`, below; the unused `TableMapper` was removed
  in step 6 PR 0), `ctx.resource(name)` (`sourcedata/` first, then
  package templates).
* **Roaster scaffolding** (step 6 PR D):
  * `roast.python_api(roasters, aliases, folder=, width=, spec=,
    options=, ...)` builds the `roast(root, *, keys, exclude_keys, sub,
    exclude_sub, ses, datatype, suffix, task, <dataset options>,
    **options)` of every ported
    dataset, with the meaning of the command line: subjects through
    `subject_labels(values, width)` (numbers, labels with or without
    `sub-`, ranges, files; a path is a file), keys through `as_list`
    (and `KeySpec.effective` when the dataset has a roast `spec`: ABIDE-I/II,
    Bullitt, IXI), the dataset's
    own options (`--discs`, `--parts`, `fs_named`, `named`) from
    `options(keys, **extra)` into `RoastContext.options`, `source` among
    several roasters (ABIDE-I; `options=` itself is then a `TypeError`),
    the BIDS filters (`FILTERS`, with their help) passed as they are to
    the `Selection` fields of the same names. Its signature and
    docstring are built from the same parameters; the templates are the module's
    `TEMPLATES`, read at each call.
  * A missing optional input: `named_keys(spec, keys, leaves)` (the
    leaves that `--keys` names, itself or through a group, in any case;
    nothing without `--keys` or with its CLI default spelled out) and
    `missing_input(message, name=, required=, ...)` (a `Fail` when
    required, else one log line under the roaster's logger). ABIDE-I
    FreeSurfer, Bullitt scans, IXI tarballs, OASIS-I discs and OASIS-II
    parts; the named keys stay in the shard `config` where they were.
  * `freesurfer/archive.py`: FreeSurfer subjects in archives (OASIS-I,
    OASIS-III, ABIDE-I): where a member sits in its tree
    (`FreeSurferTree.relpath`, the anchor rule of ABIDE-I;
    `fixed_root(depth)`, OASIS), `tree_rename` (only what BIDS
    describes unless `fs-all`), `tree_exists` (the listing of
    `--sidecars only`, `archives.names`) and `tree_actions` (list, or
    unpack with `staging` then `freesurfer.bidsify`).
* **Table conventions** (step 6 PR B, `roast/tables.py`; every roaster's
  participants, sessions and phenotype tables):
  * Reading: `read_csv` (a path or a binary file object, such as a tar
    member; UTF-8 with or without BOM, else Windows-1252, then
    Latin-1, logged; any `csv.reader` option), `read_xlsx` (openpyxl,
    imported on use; whole workbook, never `read_only`, which trusts the
    stored dimension; values of formulas; closed on every path),
    `read_xls` (xlrd, imported on use; `Sheet.datemode`, `xls_date`)
    give a `Sheet`: header, rows numbered as in the file with blank rows
    dropped, columns found by name without case or whitespace, aliases
    allowed, first match wins (`find`, `require`; `locate`: by name,
    else at the expected position, with one warning). A table that
    cannot be read, that lacks a required column, or whose optional
    dependency is missing (with the `pip install brainspresso[<extra>]`
    hint) is a `TableError` whose message starts with the file name.
  * Cells: `clean` makes a cell safe for an unquoted TSV table: None
    and NaN are `n/a` (and the spellings in `nans`, `NANS` by default,
    when the roaster asks), each run of tabs and line breaks is one
    space, `"` is `'`, text is stripped, and an integral float is
    written in its shortest form (`30.0` is `30`, `0.0` is `0`, `0.5`
    stays `0.5`). Text that reads as a number is written in the same
    shortest form only in the columns that the table's data dictionary
    declares numeric (`numeric_columns`: no `Levels`, and a `Format`
    `number` or `integer`, or `Units` that are not a date or time
    format; `"70.0"` is `70`), so IDs, codes (`295.70`), versions and
    dates stay as in the source. Every roasted table goes through it once, in
    `table_action`, with one warning per table that names how many
    cells it changed; the OASIS-III medications tables are no exception
    since #43 (they are trimmed tables too, written without an escape
    character).
  * Writing: `table_action(ctx, dst, rows, src, *, tag="meta",
    pristine=True)` is the one action of a roasted table: an `Action`
    of kind "table" that writes `ctx.layout.original(dst)` (the
    pristine copy, trimmed after every roast by `trim_originals`;
    `pristine=False`: `dst`, as ABIDE-I phenotypes) with
    `utils.io.write_tsv` (unquoted); `bids.tables.write_tsv` stays the
    quote-aware writer of trimmed and hosted tables. `rows` is a list,
    or a picklable callable that reads the sources when the action runs;
    its data dictionary (`sidecar=`) is by default the resource of the
    table's JSON name (`sidecar_name`: `participants.json`,
    `phenotype/<name>.json`, the inherited `sessions.json`), or a dict
    (OASIS-III builds its phenotype dictionaries).
  * Errors: read in the action (the default), a `TableError` (or any
    error) is an error of that table only, under its tag; read while
    producing (one sheet gives several tables, or a header that a data
    dictionary needs: OASIS-II, OASIS-III, Bullitt), through
    `roast.attempt(fn, ..., fail_name=, fail_tag=)` (its own parameters
    are prefixed, the others are the reader's), which returns
    `(result, None)` or `(None, Fail)`. Row level: blank rows dropped
    silently; a bad row (no subject, an ID that cannot be parsed, short,
    listed twice) skipped with a warning naming the file and the
    physical line (CSV: the line the record starts on) or row; a cell
    that a roaster must parse and cannot is `n/a`, one warning per table
    and column with a count (OASIS-III `delay`, `age`);
    a mapped column that no file has is `n/a` with one warning.
  * Layer 2, `Table`: a table that is a pure mapping of columns
    (`columns`, `values`, `baseline`, `nans`, `label`, `prefix`), the
    ABIDE tables (`datasets/indi/abide/tables.py` keeps `WIDTH`,
    `participant_label` and its `NANS` with `-9999`). OASIS-II
    (sessions from the MRI ID), COBRE (a diagnosis cell split in two),
    IXI (dates, sites from image names) stay code on a `Sheet`.
  * Warn-once caches (`roast.tables._warned`, keyed by the file and its
    mtime) are cleared by `scripts/golden.py` before each roast. The
    tables of hosted datasets (`datasets/indi/engine.py`,
    `bids/hosted.py`) are not migrated.

Implemented (step 2b-ii; pilots UNC-Wisconsin, IXI, OASIS-III; revised by
the review fixes of 2b-ii-fix, then split into an action core and a roast
layer in 2b-iv):

* Packages (2b-iv). `brainspresso/actions/` knows nothing of BIDS or
  roast (a test checks its imports): `action.py` (`Action`, `Claim`,
  `Fail`, `IfExists`), `writers.py`, `archive.py`, `file.py` (`File`)
  and `locks.py` (its locks), `engine.py` (`Context`, `Policy`,
  `Rejected`, `Shard`, `Engine`, `LocalExecutor`, `Report`, `run`),
  `state.py` (task state files). `brainspresso/roast/`: `context.py`
  (`RoastContext`, `make_context`, `as_list`), `policy.py`
  (`RoastPolicy`), `run.py` (`run_roast`, `roast_dataset`,
  `RoastReport`), `helpers.py` (`copy_templates`, `subject_shards`).
  `bids/kinds.py`: `default_kind`, `kinds_of`.
* Acceptance policy (2b-iv): the engine calls
  `policy.accept(action, ctx, staging=) -> bool` (False drops the action
  silently; raising `Rejected(message)` counts it as an error without
  running it), then `policy.prepare(action, ctx)` (defaults: the base
  `Policy` sets `IfExists` from `ctx.ifexists`), and includes
  `policy.fingerprint(ctx)` (a JSON-able dict) in the input signature of
  shards that declare no scope. Four hooks serve the shards that do
  (all with defaults that keep the behaviour of undeclared shards):
  `policy.scope(ctx, shard) -> dict | None` (None: no scope),
  `policy.covers(old, new, seen) -> bool` (default `old == new`),
  `policy.expects(path, ctx) -> bool` (default True) and
  `policy.audit(ctx, scope, outputs, seen) -> str | None` (default
  None); see "Task state" below. `staging` is inherited by the
  sub-actions of a staging claim.
  The policy is pickled to workers with the context. `RoastPolicy`
  implements the roast rules below (selection, kinds, JSON policy,
  tables).
* Context (2b-iv): the engine reads `ctx.root` (outputs are recorded
  relative to it), `ctx.state` (task states; None: none written, no
  skip), `ctx.ifexists`, `ctx.tag`, `ctx.source`, `ctx.stage` ("roast":
  task records and ids of anonymous tasks, `<stage>/.auto/...`) and
  calls `ctx.progress`. `RoastContext` is a dataclass subclass whose
  `root`/`state` are those of its layout.
* `Action(src, dst | None, fn, *, claim=Claim(folder | [folders],
  fragment), kind=None, tag=None, ifexists=None, staging=False,
  compare=None)`: `declared` outputs, `outputs` after running. In roast,
  `kind` defaults to `bids.kinds.default_kind` (`*.tsv`, dataset files
  such as README/`.bidsignore` and the JSON of tables or of the
  dataset: "table"; other `*.json`: "sidecar"; `*.bval`/`*.bvec`:
  "meta", non-JSON metadata as in `bids.select`; else "data"); outputs
  of several default kinds (`[nii, json]`, `[nii, bval, bvec]`) need an
  explicit `kind`, else the roast policy counts the action as an error.
  JSON policy: `--sidecars no` drops sidecars, `--sidecars only` drops data (formerly `--json no|only`); tables and "meta" always pass;
  `staging=True` actions (intermediate files, e.g. an unpacked
  FreeSurfer tree in `derivatives/<fs>/sourcedata/`) and the
  sub-actions of a staging claim are exempt (there is no implicit
  exemption of `sourcedata/` any more). `ifexists=None` is the policy
  of the engine (still `different` outside it). Roast sets
  `Action.compare` on tables and on tracked files under `different`
  and `update`: without size/digests the output is regenerated and
  replaces the existing one only if its content changed (`compare` is
  opt-in in the core: actions run outside roast do not compare unless
  they set it). By what an action writes (r43, `RoastPolicy.prepare`):
  a **pristine table** (every output in `<state>/orig/`) uses
  `different` under `skip`, `update` and `different`, so pristine
  tables follow new harvests and the visible ones are trimmed from
  them after every roast; a **tracked file** (kind "sidecar" or
  "table", one declared output, no claim, not staging, no `ifexists` of
  its own: `sub-*_T1w.json`, `README`, `dataset_description.json`,
  `participants.json`, the JSON of tables) follows the mode table
  below; other tables (several outputs) are compared under `update`
  and `different` and skipped under `skip`; anything else takes the
  mode as given (`update` is `different`). An action with
  `compare=False` is left alone under `different`/`update` once it
  exists. A claim action's `fn()` yields concrete sub-actions
  (selected one by one; it never writes files itself); a claim is
  selected if any of its paths can be; one that yields nothing is
  counted as "empty". `ExtractMember`, `ExtractMembers` (claim,
  `staging=`) in `actions/archive.py`; `Fail(message)` reports a
  missing input and is never hidden (no outputs).
* `LinkOrCopy(src, dst, link=None)` (r60, `actions/writers.py`): an
  output that is a file already on disk elsewhere (the members' trees
  of a merged composite layout). Its actor `os.link`s the source to the
  writer's temporary file, which `File` renames into place like any
  output, and falls back to a real copy (`shutil.copyfile`) on the
  errors that mean "no hard link here" (`LINK_ERRNOS`: `EXDEV`,
  `EPERM`, `EMLINK`, `ENOTSUP`/`EOPNOTSUPP`, `EACCES`, `ENOSYS`,
  `EINVAL`; on Windows any error code but a missing file); other errors
  (a missing source) are errors of the action. Small text files are
  always copied (`is_text_file`: a name that ends with one of
  `TEXT_SUFFIXES` = `.json`, `.tsv`, `.bval`, `.bvec`, `.txt`, `.md`,
  `.csv`, `.rst`, `.html`, `.bidsignore`, or whose part before the
  first dot is one of `TEXT_NAMES` = README, CHANGES, LICENSE, CITATION,
  case-insensitive; `link=False`/`True` forces it): they are rewritten
  or relabelled, and tracked files must be files of their own for the
  digest test of `update`. `IfExists` and records are the `Action`
  core's (`refresh`: a link has its source's mtime; `overwrite`,
  `error`, `size`/`digests`, `compare`, `backup` (a copy of the old
  output), `keep_edit`; tracked text files are copies, hashed and
  edit-tested as before), except for an existing output that would be
  a link (no size, digests or compare): the same file as the source
  (`samefile`) is identical; another file (a member roasted again
  renames new files over its names; or the output was replaced) is
  linked again under `different`/`update` where links work between the
  two filesystems (learnt from the links tried, `_LINKS`), else copied
  again unless it has the source's size and time within 2 s
  (`_same_copy`, `TIME_WINDOW`: a copy made earlier; FAT has 2 s
  times); under `skip` it is linked again only if it is such a copy
  (stored once again, no content change). No writer ever writes into a
  linked file: every write is a temporary file renamed over the output
  (`a`/`r+` copy the old file first), which replaces the name and
  leaves the source's inode alone; digests are checked on the
  temporary files, before the rename (a mismatch is discarded, the
  output left as it was). `Action.set_times(path, atime, mtime)` sets
  the times of an output once written; `LinkOrCopy` skips it for a
  link (shared with its source, which must not change). An outside
  program that rewrites a linked file in place changes both names
  (documented in the layout guide). Tests: `test_link_or_copy.py`,
  `test_roast_ifexists.py` (both copiers).
* File locks (2b-iv, `actions/locks.py`): a reader (`File(path, "r")`)
  holds a **shared** lock for its whole context (any number of readers;
  every reopen inside it sees the same content), a writer an
  **exclusive** one while it writes `<dst>.tmp/<name>` and renames it
  into place (writers of one file are serialised; `a`/`r+` copy the file
  under the exclusive lock only). Acquisition polls up to a timeout
  (`timeout=`, else `$BRAINSPRESSO_LOCK_TIMEOUT`, else 10 min) and
  raises `LockTimeout` naming the file and its holder (readers, or a
  writer with its pid and host). Lock files are never created next to
  files nor deleted by their holders: inside a dataset (nearest ancestor
  with `.brainspresso/`) they are
  `<DS>/.brainspresso/locks/<h[:2]>/<h>.lock`, `h` the SHA-256 of the
  dataset-relative path, on the dataset's filesystem (also across
  cluster nodes where the filesystem shares locks, whatever the mount
  point; the path is NFC-normalised and casefolded first on every
  platform, so that two spellings of a file on a caseless filesystem
  (macOS, Windows) and the Linux, macOS and Windows clients of one
  shared dataset agree on its lock file, at the price of files that
  differ only by case sharing one); outside datasets
  (package templates, other source folders) in a private per-user local
  folder (`$BRAINSPRESSO_LOCK_DIR`, else
  `$XDG_RUNTIME_DIR/brainspresso/locks`, else
  `<tmp>/brainspresso-<uid>/locks`), which protects one user's processes
  on one machine. A reader that cannot create or open its lock file
  (read-only state folder) reads without a lock; a writer raises
  `LockError`, as does a filesystem that refuses locks. Only
  `$BRAINSPRESSO_LOCKS=0` disables locks (an unsafe escape hatch): no
  platform runs unlocked silently, and without a lock backend every
  `FileLock` raises `LockError` naming that variable. Two layers, so
  that under-exclusion needs both to fail (no dependency: `fcntl`,
  `struct`, `ctypes`; fasteners is no longer used, the per-download lock
  of `download/incomplete.py` included, which is a `FileLock` of the
  partial file: it does not exclude the `<name>.lock` of earlier
  versions, which is never deleted; outside datasets it is in the
  per-user local lock folder, so it does not exclude other machines). A
  lock taken before a `fork` is dead in the child (no descriptor;
  `release` there is a no-op). Layer A, the registry of a process: one
  `_Entry` per lock file, which owns its descriptor for life, found by
  path (`str(lockfile)`, not folded) and by identity, `(st_dev, st_ino,
  alias key)` from `fstat` of a held descriptor, the alias key being the
  resolved path, NFC-normalised and casefolded (a symbolic link or a
  case alias merges; two distinct files with equal inodes do not);
  descriptors of other spellings are parked (`spares`), never closed
  while the entry lives; a live entry found by identity wins over a
  retired one found by path; no filesystem call under the registry lock;
  the last holder retires the entry, closes its descriptors, then
  removes its keys and sets `gone`, which a thread that found it waits
  for; lock, then verify (POSIX: the path must still name the entry's
  file, else retire and lock again, at most 3 rounds). Layer B, the OS
  primitive (a chain, the next one on EINVAL/ENOTSUP/ENOSYS): Linux OFD
  locks (`F_OFD_SETLK`, per descriptor, the lock space of classic
  `fcntl` locks), then `lockf`; macOS `lockf` (per process), then
  `flock`; Windows `LockFileEx` on byte 0 (per handle; the writer's
  signature "pid N on host" follows at byte 1). A timed-out writer
  probes for readers with a shared try-lock; a writer released inside
  its own reader keeps a shared lock without a gap where the primitive
  converts (OFD, `lockf`, Windows stacking), else stays exclusive until
  the last reader leaves. Cost of an acquisition (#77): no `realpath`
  once its folders are known. The resolved path of each folder is cached
  (`_real_dir`, 4096 folders, 2 s each; a folder that does not exist
  is not cached), each hit checked by one `os.stat` of the folder
  (`(st_dev, st_ino)`), and a hit reached through a link by one more of
  its resolved path (a retargeted link whose new folder reuses the inode
  number of the old one), and the dataset of a folder is cached as a
  plan (dataset, lock-key prefix, lock folder; hits only), from which
  `_lock_path` computes the lock file on strings (the same file as the
  pathlib `_lock_file_reference`); `forget_datasets` and a fork drop
  both. The alias key resolves the lock file's folder through the same
  cache, the lock file itself only if it is a link. The folder of a lock
  file is created only when opening it fails with ENOENT. A writer's
  signature ("pid N on host") is padded with newlines to 128 bytes and
  written over the previous one (the lock file is truncated only if
  longer: truncating at every hold cost about 0.2 ms on ext4); the
  `utime` of its acquisition follows it (the write refreshes mtime and
  ctime, not the atime that cleaners such as `tmpwatch` go by). Lock
  files keep their names: earlier commits and this one exclude each
  other on all platforms. Not handled
  (documented in `actions/locks.py`): a per-process primitive plus an
  identity split (two mounts of one export, `st_ino` 0); two lock files
  with equal inodes and paths that differ only by case on a
  case-sensitive filesystem; a lock file or state folder replaced while
  held (split across processes; the next acquisition retires the entry);
  a folder moved and linked back from its old path (same inode) while
  a command runs (the cache keeps its old resolved path for up to 2 s,
  or until `forget_datasets`).
  Across machines: NFSv4, or NFSv3 with `lockd`, share the locks (not
  `nolock` / `local_lock=all` mounts); Lustre with `-o flock`; SMB
  servers enforce `LockFileEx` between Windows clients; CIFS clients
  unless `nobrl`; none verified here; a lock upgrade (write a file the
  thread reads) or a nested writer of one file raises `LockError` at
  once instead of deadlocking. Not handled: cross-process cycles (A
  reads X, writes Y; B reads Y, writes X) end in a `LockTimeout`; the
  locks are not fair (steady readers can delay a writer up to its
  timeout); lock files accumulate (delete `locks/` only when nothing
  runs). `run_roast` creates the state folder first so that all locks of
  a roast are in the dataset.
* `run_roast(roaster, ctx, *, jobs=1, display=True | callable,
  executor=None) -> RoastReport` (counts per tag, errors, outputs,
  progress, `status`). `RoastContext(layout, selection, aliases, json,
  ifexists, options, templates, tag, source)` with `wants(key)`,
  `resource(name)` (`ctx.source`, then templates), `progress(total=,
  advance=, tag=)`, `keeps(path, partial)` (`selection` on the raw
  dataset, its subject/session filters elsewhere; `<state>/orig/` paths
  judged as the table they copy; False in the folder of an unwanted
  category, `KeyAliases(folders=)`) and `accepts(kind)`. `ctx.source`
  is the source folder of the running roaster (default `layout.source`;
  a roaster or `Shard(source=)` sets it for itself and what it yields),
  the seam for `LocalSource`/per-source folders in step 3.
  `make_context(root, aliases, select_keys=, exclude_keys=, source=,
  **filters)` builds it from CLI values; `roast_dataset(roaster, root,
  aliases, keys=, ..., **options)` is the `roast()` of a dataset.
  `ctx.tag` is the tag of the running roaster. Roaster exceptions are
  counted as errors of its tag; the rest of the roast goes on.
* Shards: any callable yielded; `Shard(fn, *args, tag=, id=, inputs=,
  advance=, unit=, source=, config=, scope=)` is a picklable one. With `jobs > 1` every
  shard runs in the pool, through `submit(task, resources=None) ->
  Future` (`LocalExecutor`, "spawn" process pool; `resources` ignored
  locally): shards yielded in the main process are submitted, shards
  yielded in a worker are handed back and submitted when it finishes
  (a shard runs asynchronously: roasters must not rely on the outputs
  of the shards they yield). Decision (step 4 review): this stays; the
  parent never waits on its children, so a full pool cannot deadlock. Unpicklable shards run where they are
  yielded, an unpicklable `ctx` runs the roast in the main process
  (warnings). A dying worker (`BrokenProcessPool`): shards that had
  started (their state file says so, or a start marker that a worker
  of the local pool writes in `<tmp>/bx-shards-<host>-<pid>-*`: the state
  folder may be missing or not writable) are errors, never run again,
  the others and all later ones run in the main process. Other
  executors (workers on other machines) get no markers.
* After all actions and shards: the `finalize(ctx)` hook of every
  roaster that has one, once per run (also that of a shard skipped as
  unchanged), children first, the top-level one last (each may yield
  actions and shards); then, in a `finally`,
  `trim_originals(layout)` (every table under `<state>/orig/`; sessions
  and scans tables only where their folder exists) and `finish_roast`
  (keys, json policy, counts and `status`: "complete", "partial" if
  anything failed, "failed" if the engine stopped). No repair yet.
* Task state (§7): a shard with an `id`, and every shard run in a
  worker, writes `<state>/tasks/<id>.json` as it runs; the main process
  reads the progress of running shards from these files. A shard with
  `id` and `inputs` (its source archives) that is "done" with the same
  input signature (paths, sizes, mtimes; `config`; selection; JSON
  policy) and whose outputs exist is skipped under `skip` without
  reopening its archives (a shard that yielded shards never is; one
  that stopped, an exception or an interrupt, is "failed").
* `--if-exists` (r43). `skip` (default) is pure: an existing file is
  never touched and nothing is said about it; the exceptions are the
  pristine tables (regenerated and compared) and the visible tables
  trimmed from them (`trim_originals`, after every roast, in every
  mode). `update` (roast only; `IfExists.UPDATE`, which the action core
  treats as `different`) adds an edit test: a tracked file is *edited*
  iff its SHA-256 differs from the one recorded in the manifest (origin
  `converted`); the roast policy reads the state of each tracked file
  (`RoastContext.recorded`, the manifest read once per run and
  process, keyed by the manifest's inode, size and mtime, so that the
  shards of a worker share one read). A tracked action that leaves its output holding what it
  renders (`Action.rendered`: written, or an identical compare) reports
  its hash (`Action.track`, `Report.digests`, also from workers);
  `run_roast` merges them into the manifest (`finish_roast(files=)`),
  also when the roast is partial. `write_descriptions` completes
  (`SourceDatasets`, `DatasetType`) only the derivative descriptions
  that the run wrote: new ones, and those it rendered or rewrote under
  the active mode (`bids.harvest.description_hashes` before the run,
  `untouched` after it, `write_descriptions(keep=)`); any other
  existing description, recorded or not, edited or not, is left byte
  for byte, in every mode (an edit kept under `update`, every existing
  file under `skip`, `error`, `refresh` when the mtime matches). A
  completed tracked description gets the hash of the file as left on
  disk. The harvest (`bids.harvest.harvest`) follows the same rule.
  Tracked files:

  | `--if-exists` | absent | recorded, unedited | recorded, edited | no recorded hash |
  |---|---|---|---|---|
  | `skip` (default) | write | left alone | left alone | left alone |
  | `update` | write | rewritten iff the content differs | compared: identical (a stale hash, e.g. of a killed roast): adopted; else kept, warning (`Action.keep_edit`) | identical: adopted (hash recorded); else backup in `<state>/replaced/<path>` (`Layout.replaced`, `Action.backup`; an existing backup is kept, the copy goes to `<path>.1`, `.2`...), then replaced |
  | `different` | write | rewritten iff the content differs | rewritten iff the content differs (edit lost) | rewritten iff the content differs |
  | `overwrite` | write | rewritten | rewritten | rewritten |
  | `refresh` | write | rewritten iff its mtime differs from its sources' | same | same |
  | `error` | write | error | error | error |

  A hash is recorded wherever the file ends up holding the render,
  never for a file left alone or kept. Other outputs:

  | `--if-exists` | data, `meta` (bval/bvec) | pristine tables (`<state>/orig/`) | trimmed tables (visible) |
  |---|---|---|---|
  | `skip` | left alone | regenerated, replaced iff the content differs | re-trimmed from the pristine copy |
  | `update` | as `different` | same | same |
  | `different` | rewritten only if an expected size or digest is given and differs | same | same |
  | `overwrite` | rewritten | rewritten | same |
  | `refresh` | rewritten iff the mtime differs from the sources' | same rule | same |
  | `error` | error | error | same |

  Trimmed tables have no edit test (an edit of `participants.tsv` is
  lost at the next roast). Shards are skipped by signature under `skip`
  only: under every other mode all shards run (and read their archives
  again), so an up-to-date signature never hides a stale sidecar.
  After a template change under `skip` the shard re-runs, every
  sidecar action is skipped and the new signature is recorded: by
  design (`roast --if-exists update` renders them).
* **Scope of a shard** (problem 1 of the engine follow-ups). A shard
  may declare what of the roast can change its outputs:
  `Shard(scope=roast.scope(keys=[...], sub=[labels] | SEEN | None))`.
  `keys`: every key whose being wanted can change what it writes (the
  BIDS keys of its raw outputs, the categories it reads with
  `ctx.wants`; None: all); `sub`: the subjects it writes for (a list),
  `SEEN` (it asks `ctx.keeps_subject(label)` for every subject its
  inputs hold, before any other pruning, on every run; that call
  reports the subject, `Context.seen`, then prunes), or None (unknown).
  `subject_shards(..., scope_keys=)` declares `sub=[label]`. A scoped
  shard's signature holds only its inputs and `config` (`"scoped":
  true`, no fingerprint); `RoastPolicy.scope` describes the roast for
  it: `fixed` (JSON policy, the base selection without its subject
  filters, the declaration: must be equal), `keys` (wanted keys among
  the declared ones), `mode` (`all` > `exclude` > `keys`, rules 2, 6,
  3-5 of `bids/keys.py`; ignored when the declared keys hold no BIDS
  key) and `sub` (the declared subjects kept, `{"kept": [...]}`, or the
  subject filters, `{"sub": [...], "exclude_sub": [...]}`; the base
  selection holds the `Selection` fields, `ses`, `datatype`...). The record keeps the scopes (`scopes`, most recent last, at
  most 8) and, on a complete run, the subjects seen (`seen: {"sub":
  [...]}`). Under `skip` the shard is skipped if one recorded scope
  **covers** the new one (`RoastPolicy.covers`: keys and mode no wider,
  subjects: declared lists by inclusion; with `SEEN` and `seen`, every
  seen subject that the new filter keeps was kept; else by the filters
  themselves) and every recorded output that the roast still selects
  (`expects`: `ctx.keeps(path) is not False`) exists; a skipped shard
  reports those outputs only, and counts the actions that wrote them
  (`groups` in the record: the outputs of each action and its progress
  group). A scoped shard that runs although its
  record is done with the same signature and all its outputs (only
  coverage failed) extends its record (scopes and outputs carried, the
  new scope appended): `--sub A`, `--sub B`, `--sub A` skips the
  third time. Only under `skip` (as every shard skip): under `update`
  and the other modes a covered shard runs, so the sidecars of the
  selected subjects follow their templates. So: removing subjects or
  keys, or toggling `meta`, skips;
  adding a subject re-runs only the shards that hold it; after a
  compost of a subject, `--exclude-sub` it skips and a plain roast
  writes it again; `--sidecars`, `--ses`, include/exclude globs,
  templates (`config`) and inputs match exactly, as before. It rests on
  two promises of the roaster: the selection decides which outputs
  exist, never their content (what else does is in `config`, as
  Bullitt's `named`), and a selection that keeps no more writes no more.
  `RoastPolicy.audit` checks the outputs of each run against the
  declaration (a raw file of an undeclared key, a file in the folder of
  undeclared categories, a subject neither declared nor seen): a wrong
  declaration is logged and recorded as `scopes: []`, never skipped by
  its scope. The audit cannot see a category without a folder of its
  own, nor tell apart the categories of a shared folder (OASIS-I `avg`,
  `tal`, `fsl`): per-roaster tests check that `seen` is complete, that
  adding each key a shard reads re-runs it, and a differential test
  (`tests/test_roast_scope_fuzz.py`) compares incremental roasts with
  fresh ones. A record whose signature is not that of the shard is
  never reused (no record of another format is upgraded: the
  signature version, `_SIGNATURE_VERSION`, is in every signature).
  Declared:
  COBRE (`roast/scans`: `T1w`, `func`, `SEEN`), OASIS-I
  (`roast/discs/raw-*`: `raw`, `avg`, `tal`, `fsl`; `fs-*`: `fs`,
  `fs-all`; `SEEN`), OASIS-II (`roast/parts/*`: `raw`, `SEEN`),
  OASIS-III (subject shards: every key but `meta`, `pheno`), ABIDE-I
  (`roast/raw/*`: `T1w`, `T2w`, `rest`, `SEEN`; XNAT subjects: the same
  keys; `roast/fs/*`: `fs`, `fs-all`), ABIDE-II (`roast/raw/*`: `T1w`,
  `rest`, `dti`, `SEEN`), Bullitt (subject shards: its raw and
  derivative keys; its `inputs` follow the wanted keys, so a key change
  still re-runs them). IXI, UNC-Wisconsin and hosted roasts declare
  nothing: their shards behave as before.
* Keys: `bids/keys.py`. `KeyAliases(tree, bids={leaf: Selection
  filters}, folders={category: [folders]})`; other leaves are
  categories; groups expand to their leaves; lookup is exact, then
  case-insensitive. A group may also be a category (OASIS-III `meta`).
  `KeyAliases.selection(keys, exclude_keys, **filters) ->
  KeySelection` **classifies** paths: `key_of(path)` is the first BIDS
  key, in declared order, whose predicate keeps the path as a data file
  (specific keys first: OASIS-III `TSE` before `T2w`). Dataset files
  and sessions/scans tables follow the subject/session filters only;
  without a key filter (all BIDS keys wanted) so does every path; with
  one, a data file is kept iff its key is wanted, a metadata file iff a
  wanted key up to its class may describe it (inheritance), an
  unclassified metadata file iff a wanted key may describe it, and other
  unclassified files (`_sbref`, `_m0scan`) iff a wanted key's predicate
  without its suffix keeps them (they follow their scans), else they are
  dropped. Claims are judged on the wanted keys only: `--keys meta` or
  `--keys fs` answer False for every subject claim, so no tarball is
  opened. Same `keeps`/`keeps_subject`/`select` interface as
  `Selection`, plus `wants(key)`, `key_of`, `base`, `keys` (wanted
  leaves).
* Helpers for ports (`roast/helpers.py`): `copy_templates(ctx,
  names | {name: dst})` (a missing resource is a `Fail`) and
  `subject_shards(ctx, labels, fn, *args, inputs=, scope_keys=)`
  (pruning, progress total, one `Shard` per subject with id
  `roast/subjects/sub-<label>`, advanced when done; `scope_keys`: each
  declares `scope(keys=..., sub=[label])`), `scope(keys=, sub=)` and
  `SEEN` (the scope of a shard, above). Missing inputs are `Fail`s,
  never warnings only.

## 6. Dataset registration

Status: **implemented in step 4** (design r9, review folded in r10,
as implemented r11). It replaces INDI's `Project` command flow,
`add_compost` and the per-dataset `command.py` modules (each dataset
package now has a `dataset.py`).

### Shape

* A dataset is a `Dataset` subclass (`datasets/base.py`) that *declares*
  what it is (name, folder, keys, sources, per-key defaults, layouts,
  sites); `register` turns it into `bx <name> {harvest,roast,compost,info}`
  built from shared option groups. A dataset that needs more overrides a
  command body, edits the option groups of a command, or adds raw
  cyclopts commands in `cli(app)` (unusual commands, INDI's many
  projects, OpenNeuro's per-accession datasets all fit).
* `Dataset.run(command, layout, args)` (not meant to be overridden) is
  the one entry point of the CLI wrapper and of the Python API: it takes
  the run lock, then calls the command body. `Dataset.execute(command,
  *arguments, path=, out=, **groups)` also binds the arguments and
  resolves the folder and layout, as the command line does.

### `Dataset`: attributes (immutable class defaults)

```python
class Dataset:
    name: str  # CLI command ("ixi", "nki-rs")
    folder: str  # <root>/<folder>; may use arguments
    #   ("OpenNeuro/{dataset}")
    title: str = ""
    help: str = ""  # markdown; first line = catalog summary
    keys: KeySpec | None = None  # tree, choices, default, off of --keys
    subject_width: int | None = None  # None: labels verbatim (strip
    #   `sub-`); int: numbers, ranges, width
    has_sessions: bool = False  # SessionOptions in harvest/roast
    site_names: tuple[str, ...] = ()  # SiteOptions; names in the help
    layouts: tuple[str, ...] = ("study", "flat")  # multi-site: ALL_LAYOUTS
    default_layout: str | None = None  # layout of a new dataset without
    #   --layout (None: DEFAULT_LAYOUT)
    help_group: str = "Origins"  # panel of `bx --help` (catalog.GROUPS)
    template_dir: Path | None = None
    defaults: Mapping[str, Sequence[str]] = {}  # per-key sources (§4)
    roaster: Roaster | None = None  # when no source has one (staticmethod)
    credentials: Literal["login", "token"] | None = None
    harvest_jobs: int | None = None  # default of harvest --jobs
    harvest_subjects: bool = True  # harvest takes --sub (sources prune)
    has_sites: bool = False  # --site without a list of names
    hosted: bool = False  # hosted as BIDS: filter groups
    folder_choices: tuple[str, ...] = ()  # --folders (hosted)
    download: Mapping[str, Any] = {}  # fixed DownloadOptions (on_error...)
    option_defaults: Mapping[str, Mapping[str, Any]] = {}
    # {command: {field: default}}
    panels: Mapping[str, tuple[str, float]] = {}  # help panel of a
    #   standard group (OpenNeuro: token)
    requires: Mapping[str, tuple[str, ...]] = {}  # {"roast": ("xlrd",)}
    extra: str | None = None  # pip extra that installs `requires`
    commands: tuple[str, ...] = ("harvest", "roast", "compost", "info")
    arguments: tuple[Argument, ...] = ()  # leading positionals of every
    #   command (OpenNeuro: accession)
```

`roast` is dropped from the default `commands` when neither a source nor
`roaster` provides one and `roast()` is not overridden (CoRR and
ADHD200 had none, GSP had none until its source roaster). A command whose `requires` are missing (`find_spec`, no import)
is a stub: listed with "(needs pip install 'brainspresso[x]')" in its
summary, it exits 1 with the hint; it is still recorded in
`utils.deps.UNAVAILABLE`. The class body and `sources()` run at
registration: no network access and no optional import there.

### `Dataset`: methods

```python
def sources(self, args: Args | None = None) -> dict[str, Source]
                                  # fresh instances (ADNI: from --urls)
def configured_sources(self, args) -> dict   # + Source.configure(
                                  #   **self.source_options(args)),
                                  #   + with_indexes(archive_indexes())
def index_folder(self) -> Traversable | None # <package>/index/<name>
def archive_indexes(self) -> ArchiveIndexes  # bundled, read on use (§4)
def index_subject(self, parts, archive) -> str | None  # member -> label
def info_indexes(self, sources=None) -> None # `info` lines of the indexes
def bind(self, **arguments) -> Self          # copy for one accession
def keys_for(self, command: str) -> KeySpec | None   # default: keys
def select_sites(self, values) -> tuple[str, ...]   # case-insensitive;
                                  #   UsageError on unknown names
def groups(self, command: str) -> tuple[str, ...]   # standard groups
def options(self, command: str) -> dict[str, type[OptionGroup]]
                                  # extra groups of a command (Args.extras)
def describe(self, command: str) -> str      # summary of a command
def root(self, path=None, out=None) -> Path  # --out, else tree path/folder
def layout(self, root, layout=None) -> Layout
def labels(self, values) -> set[str]         # subject_labels(width)
def selection(self, sub=(), exclude_sub=(), ses=(), **filters
              ) -> Selection
def wants(self, command, keys=(), exclude_keys=()) -> Wants
def select_roaster(self, ctx, override=None) -> tuple[Source | None, Roaster]
def roast_options(self, args) -> dict       # RoastContext.options
                                  #   (OASIS-I: --discs); default {}
def check(self, command, args) -> None      # keys, sites, subjects
def chosen_sites(self, args) -> tuple       # --site minus --exclude-site
def run(self, command, layout, args)         # check, lock, then the body
def execute(self, command, *arguments, path=None, out=None, **groups)
# Bodies of the default commands
def harvest(self, layout, args) -> dict[str, str]  # harvest_sources(...)
def roast(self, layout, args) -> RoastReport       # make_context + run_roast
def compost(self, layout, args) -> CompostPlan | list
def info(self, layout=None, args=None) -> None     # no path, no lock
def cli(self, app: App) -> None   # add or replace commands (after defaults)
```

`Args` (a documented dataclass) has one always-populated field per
standard group (`keys`, `subjects`, `sessions`, `sites`, `filters`,
`hosted`, `source`, `login`, `token`, `harvest`, `roast`, `compost`,
`layout`, `log`; defaults filled in for groups a command does not show)
and `extras: dict[str, OptionGroup]` for dataset groups, whose fields
never reuse a standard name. `args.source_options()` is the union of the
groups' `source_options()` (sites, credentials, extras such as OASIS-I
`discs`), offered to every source through `Source.configure` (unknown
options ignored, §4; a test checks that each is accepted by a source).
`Args.of(ds, "harvest", subjects=...)` is the Python API. The default
`harvest` is `harvest_sources(self.configured_sources(args),
self.defaults, layout, selection, wants, options, override=--source)`
after `record_run` (without `defaults`: the first source, or the one of
`--source`): per-key defaults, fallback and per-source roasters are
unchanged. The default `roast` builds the context from `keys_for("roast")`
and `template_dir`, then runs the roaster of `select_roaster` with
`ctx.source` set to its source folder; `roast --source` only exists when
sources have different roasters (ABIDE-I: nitrc/s3 and xnat).
`--dry-run` creates nothing and takes no lock. `KeySpec(tree, choices,
default, off).effective(keys, exclude)`: `--keys` that covers every
choice, or the default `--keys` of a spec whose default is "all but
`off`" (groups expanded to their leaves, `KeySpec.leaves`: `all`),
counts as no `--keys` (so `--exclude-keys` alone means "all but" and,
in a roast, keeps the files of no key), and the default
excludes `off` (IXI roast: `trace` only when named in `--keys`);
`implies=((add_on, key),)` makes an add-on follow its key (ABIDE-I
`fs-all`: `--keys fs-all` also selects `fs`, `--exclude-keys fs` also
excludes `fs-all`, in harvest and roast); a
default that is a real subset (UNC-Wisconsin harvest: `raw meta`) stays
a selection. Choices come from `choices`, else from a nested-dict tree
(flattened); keys are checked (`KeySpec.check`: choices, else
`KeyAliases.expand`) before anything is written, and the hierarchy is
listed in the help of the command and in `info`. Every roast is on the
engine: roast `--sub` are labels (`labels`), as for the other commands. A roast of a missing dataset folder is refused before
anything is created. The command functions return nothing (cyclopts >=
4 prints a return value; the cyclopts 3 console script would print it
and exit 1); `execute` returns it.

### Option groups (`datasets/options.py`)

Frozen dataclasses flattened into flags (`option_group(title,
sort_key)`: `@Parameter(name="*", group=...)`), help from
`Parameter(help=)`; subclassable. Signature parameters are `Group | None
= None` and `Args` fills the defaults. `OptionGroup.for_dataset(ds,
command)` returns the group, or a subclass built with
`dataclasses.make_dataclass` for per-dataset choices (`choices`: keys,
sources, layouts, folders), helps (`helps`: site names) and defaults
(`defaults`, then `option_defaults`); closures over a local `Literal`
break under `from __future__ import annotations`.

| Group | Flags | Used by |
|-------|-------|---------|
| `KeyOptions` | `--keys`, `--exclude-keys` (`keys_for(command)`) | harvest, roast |
| `SubjectOptions` | `--sub`, `--exclude-sub` | harvest, roast, compost |
| `SessionOptions` | `--ses` | compost; harvest/roast if `has_sessions` |
| `SiteOptions` | `--site`, `--exclude-site` (str, `select_sites`) | harvest if `site_names`/`has_sites`; compost if `sites` layouts |
| `FilterOptions` | `--datatype`, `--suffix`, `--task`, `--include`, `--exclude`, `--where` | compost; hosted harvests |
| `RoastFilterOptions` | `--datatype`, `--suffix`, `--task` (field `roast_filters`; the "Filters" panel) | roast |
| `HostedOptions` | `--folders`, `--trim`, `--list` | hosted harvests |
| `SourceOptions` | `--source` (names of `sources()`, several = ordered) | harvest; roast (several roasters) |
| `LoginOptions` / `TokenOptions` | `--user`, `--password` / `--token` | `credentials` |
| `HarvestOptions` | `--if-exists` (no `update`), `--jobs`, `--packet`, `--insecure`, `--dry-run`, `--lock-wait` (`--wait`, hidden, deprecated) | harvest |
| `RoastOptions` | `--sidecars yes\|no\|only` (`--json VALUE`, `--no-json`: hidden, deprecated), `--if-exists` (`skip`, `update`, `different`, `overwrite`, `refresh`, `error`; `update` is roast only, §5), `--jobs`, `--lock-wait` | roast |
| `CompostOptions` | `--sourcedata`, `--nested`, `--keep`, `--derivatives`, `--trim`, `--force`, `--ignore-runs`, `--yes/-y`, `--dry-run`, `--list`, `--lock-wait` (`--wait`, hidden, deprecated) | compost |
| `LayoutOptions` | `--layout` (`layouts`), `--site-layout` (hidden) | all but info |
| `LogOptions` | `--log`, `--level` | all |

**Help panels** (r38). The flags of a command are shown in panels
(cyclopts `Group`s, one per title, `options.panel`), in one order
(`options.Panel`): the options of every dataset first, "Dataset"
(`path`, `--out`, the arguments, `--layout`), "Selection" (`--sub`,
`--ses`, `--site`), "Filters" (BIDS filters, `--folders`),
"Keys"; then the panel of the command ("Harvest", "Roast", "Compost":
the hosted `--trim`, `--list`, `--sidecars`, `--repair` too);
"Sources" (`--source`, and the options of harvest that every source
reads, `--jobs`, `--packet`, `--insecure`, whose help gives the
defaults of each source of the dataset, `DEFAULT_JOBS` of the
`DownloadManager` for a source without `jobs`); one panel per source that
reads options of its own, "NITRC (--source nitrc)" ("NITRC" for a
dataset of one source), in the order of `sources()`; then a collection
("INDI": `info --derivatives`) and one dataset ("OASIS-1": `--discs`,
whichever command has them); "Logging" last. Credentials
(`by_source` groups: `--user`/`--password`, `--token`) are shown in
the panel of each source that reads them (`Source.reads(option)`,
the per-run options that `configure` keeps, but no `user`/`password`
for a NITRC or XNAT source with `login = False`; a `CompositeSource` reads
those of its parts, titled "XNAT + NITRC"), so a login shared by two
sources is repeated in both panels (one parameter, two groups), and
each panel says all that its `--source` needs; options that every
source reads stay in "Sources", once, since repeating them would
duplicate that panel for every source. A source titles its panel with
`Source.title`. `Dataset.panels` moves a standard group to another
panel when no declared source reads it (OpenNeuro: `--token` in
"OpenNeuro"). The groups of a dataset name their own panel
(`option_group("OASIS-1", Panel.OWN)`). Help only: names, defaults,
config keys and parsing are unchanged; the panels are set on the
signature (`Annotated[group | None, Parameter(name="*",
group=panels)]`, `register.command_panels`; cyclopts 3.17 replaces,
rather than merges, the `Parameter` of the class, hence `name="*"`
again) and on fields (`Parameter(group=)`), both supported from 3.17.
`--keys` choices follow the hierarchy (`KeySpec.all_choices`, the order
of the help: `tree_keys` lists the keys of `tree_lines` once, leaves of
sets and lists sorted) when they are its keys.

Every command but `info` also takes `path` (root of all datasets,
`BDP_PATH`) and `--out` (dataset folder). A `--sub` value that names an
existing file is read as a list of subjects (one per line). Labels that
match nothing are warned about by the hosted harvests (INDI, OpenNeuro;
an error if none matches); their format is not validated. `subject_width`
is set where subjects are numbers (IXI 3, Bullitt 3, OASIS-III 4,
ABIDE-I 5, ABIDE-II 5, ADHD-200 7, CoRR 0: host `0003001` is BIDS
`3001`).

### `register`, the catalog and `cli.main`

* `register(dataset) -> App` instantiates a class (INDI registers one
  instance per project subclass) and adds, for each command, a function
  whose `__signature__` is `arguments` + `path` + `--out` + one
  keyword-only parameter per group. Its body: `setup_filelog`,
  `bind(arguments)`, `root`, `layout`, `Args`, then `run`. Then `cli(app)`.
  Builders are a plain dict `COMMANDS`.
* `user_errors` prints `UsageError` (option validation; a `ValueError`),
  `LayoutError`, `CredentialsError`, `SourceUnavailable`, `LockError`
  and `LockTimeout` without a traceback (exit 1); other exceptions keep
  theirs. Tracebacks always go to the file log, and are printed with
  `--level debug`.
* `datasets/catalog.py` imports no dataset: `CATALOG = {name: (import
  path, summary)}` and `load(name) -> Dataset`, plus two tables for the
  config file: `ARGUMENTS` (arguments of the entries that take some)
  and `KEYS` (config keys of each command over every dataset).
  `scripts/make_catalog.py` regenerates it; a test checks that each
  summary is the first line of `help` and that it is up to date.
  `GROUPS = {name: panel}` (generated from `Dataset.help_group`, only
  the entries outside `DEFAULT_GROUP`, "Origins") is the panel of
  `bx --help` that lists each entry, placeholder or registered (r54):
  several panels (PRIME-DE collections) without importing datasets.
* `cli.main(tokens)` registers only the dataset named by the first token
  (a stub printing the error if it fails to import), and one placeholder
  `App(name, help=summary)` per other entry, so `bx --help` imports no
  dataset and `bx ixi --help` shows the long help. No cyclopts lazy
  commands (`CommandSpec`, cyclopts >= 4, would also overwrite the
  resolved app's help with the summary). `cli.app` (module
  `__getattr__`) is the app with every dataset registered, for tests and
  scripts.
* Why `python -m brainspresso.cli` listed nothing: the package `__init__`
  imported every dataset, which registered on the module
  `brainspresso.cli`, while `-m` ran a second copy as `__main__`. Now
  datasets never import `brainspresso.cli`, `__init__` imports none, and
  `brainspresso/__main__.py` exists.
* cyclopts floor `>= 3.17` (Python `>= 3.10`), measured with the whole
  test suite in a throwaway environment (Python 3.10, cyclopts 3.17.0;
  A CI job runs at the floor); 3.1 cannot decorate classes with
  `Parameter`. No option may take zero or one value: a `Literal | bool`
  field only parses from cyclopts 5.1 (3.17 to 4.25 refuse the union of
  token counts 1 and 0 on any value, 5.0 a bare flag). Roast's old
  `--json [yes|no|only]` / `--no-json` was such a field and never parsed
  below 5.1 (no test parsed it, r23), so it became `--sidecars
  yes|no|only` (r25 tried two booleans; r26, owner: one option): a plain
  `Literal["yes", "no", "only"]` that always takes a value, default
  "yes". "yes" writes the sidecars; "no" skips the JSON sidecars of the
  data files (bval/bvec and tables are still written, as with `--json
  no`); "only" writes the sidecars and metadata only, no images.
  `RoastOptions.sidecar_policy` is the value the roasters already take
  (the identity). `--json VALUE` (a `Literal` that always takes a
  value) and `--no-json` (`--sidecars no`; a separate hidden bool,
  `Parameter(name="--no-json", negative="")`) are hidden deprecated
  aliases, logged once; two of them with different values (`--json yes
  --sidecars no`, `--no-json --sidecars only`) are a `UsageError`,
  checked before anything is written (`Dataset.check`). A bare `--json`
  (a no-op: the default) is no longer accepted.
* Later: an entry-point group for third-party datasets, merged into the
  catalog.

### Config file (`brainspresso/config.py`)

Defaults of the options of the dataset commands, from TOML files and
environment variables. Layers, later wins (`Loader.layers`):

1. built-in defaults (option groups, `for_dataset`, `option_defaults`);
2. the user file, `~/.brainspresso/config.toml`
   (`$BRAINSPRESSO_CONFIG_HOME` replaces the folder; the tests point it
   at an empty folder, `tests/conftest.py`);
3. the root file, `<root>/.brainspresso/config.toml`: `<root>` is the
   `path` argument, else a `path` from the user file, `--config` or the
   environment, else `$BDP_PATH`, else the current folder (as for the
   dataset folder, also with `--out`);
4. the dataset file, `<DS>/.brainspresso/config.toml` (`--out`, else
   `<root>/<folder>`, with the bound arguments; a site dataset `--out
   <DS>/<site>` reads its own, not its parent's);

   `path` and `out` are one location: if the command line gives either,
   neither is read from config, for the values and to find these files
   (a configured `out` never overrides a `path` given). A root or
   dataset file that is the user file or a `--config` file (running from
   `~`: `~/.brainspresso/config.toml`; paths compared resolved) is only
   read as that;

   A `.brainspresso/` folder that holds only `config.toml` (`~`, the
   root of all datasets), or other files that are not state entries
   (its backup and swap files, `.DS_Store`), is a config folder, not a
   state folder: a state folder holds a state entry (`locks/`,
   `manifest.json`, `run`, `runs/`, `tasks/`, `orig/`) or nothing
   (`actions.locks.STATE_ENTRIES`). A config folder does
   not make its folder a dataset for the file locks
   (`actions.locks.is_state_folder`) nor a sites parent whose run lock
   every dataset under it would take (`bids.layout.is_sites_parent`,
   used by `Dataset.lock_states`: the manifest, else the tree of a real
   state folder). The first command on a dataset whose `.brainspresso/`
   only holds `config.toml` adds `locks/` to it (`Layout.ensure_state`)
   before it takes a lock. Whether a folder is a state folder is never
   cached when it is not (another process may make it one: two
   processes must not lock one file through two lock files); found
   datasets are cached, and an entry computed across `forget_datasets`
   is dropped. The user config folder (`~/.brainspresso`,
   `$BRAINSPRESSO_CONFIG_HOME`) is never a state folder. Only state
   folders are run-lock targets (`Dataset.lock_states` picks sites with
   `is_state_folder`, and `run_lock` refuses another `.brainspresso/`:
   its run records would make it a state folder mid-run). `bx config`
   only reads: it creates no manifest, state or lock file; `bx config
   show` prints the effective value of an option whose default is None
   (`sidecars = "yes"`, `lock-wait = 0`) and an unset one as a comment
   (TOML has no null);
5. the files of `bx --config FILE`: a global option, before the dataset
   name, repeatable, applied in order (`cli.global_options`; TOML, or
   YAML if PyYAML is importable);
6. `BRAINSPRESSO_OPT_*` variables;
7. the command line.

A later layer wins over any section of an earlier one (an env variable
for `[defaults]` beats `[ixi.harvest]` in a file). Within one layer,
the most specific section wins (`Entry.rank`): `[defaults]` <
`[<command>]` < `[<dataset>]` < `[<dataset>.<command>]`, with one more
level per argument (`[openneuro]` < `[openneuro.harvest]` <
`[openneuro.ds000224]` < `[openneuro.ds000224.harvest]`; command names
are a fixed set, so accessions and commands do not clash; accessions
compare case-insensitively, as names do). Datasets are
named by their command name, case-insensitively (`[abide1]`,
`[ABIDE1]`, `[unc-wisconsin]`, `[fcon1000]`); `config.dataset_names` is
the one naming rule, and the catalog's generated `ARGUMENTS` table
(`{"openneuro": ("dataset",)}`) gives the extra levels without
importing a dataset. The same section written twice in one file
(`[ixi.harvest]` and `[IXI.harvest]`) with the same key is an error.

Keys are the long flags without `--` (`exclude-keys`, or
`exclude_keys`; OpenNeuro's `--source` is `source`, whatever the field
name), `no-<flag> = true` for a boolean flag (`no-bids`).
Lists are TOML arrays (a scalar is a list of one, `[]` the empty list,
which replaces a non-empty default); values become cyclopts tokens
(`config.tokens`), so lists, `Literal` choices (per dataset, from
`for_dataset`), `int | str`, `bool | None` and `Literal | bool`
(`json`) convert and fail as on the command line, and the error names
the file and the section (`Invalid value for --jobs from <file>
[ixi.harvest]`). A value of a shared section (`[defaults]` or
`[<command>]` of the user, root or `--config` file, or of a variable)
that is not one of a dataset's choices (`[harvest] layout = "sites"`
for IXI) is ignored for that dataset (a debug log; a lower value, or
the built-in, applies). A list keeps its elements that are choices
(`[harvest] keys = ["T1w", "bold"]`: IXI takes `T1w`), and a warning
names the dropped elements, the dataset and the section (dropping
them silently would widen the selection). In a section of the dataset,
and in every section of its own file (`<DS>/.brainspresso/config.toml`,
whose `[harvest]` is that dataset's), it is an error. A shared value that fits
no dataset at all (not a choice of any dataset that has the option, the
generated `catalog.CHOICES`) is also ignored, with a warning naming the
file, section and key.

Deprecated aliases (`site-layout`, `bidsify`, `wait`:
`OptionGroup.deprecated`, the generated `catalog.DEPRECATED`) are
refused in config ("use layout (--layout sites:<layout>)", "use bids
(--bids/--no-bids)", "use lock-wait (--lock-wait)", also in `[roast]`,
whose `--wait` is reserved for grind; `json` and `no-json`: "use
sidecars"): an alias from a
file would beat, or break, the current flag given on the command line.
An alias and its option are one option (`OptionInfo.aliases`): when the
command line gives either (`--no-bidsify`, `--site-layout`), the other
is not read from config either.

Never read from a file or variable (an error naming the key and the
file): `yes`/`y`, compost `force` and `ignore-runs`, `password`,
`token`, `config`. A root or dataset file cannot set `path` or `out`
(they locate it), and `out` only goes in the section of one dataset
(not `[defaults]`, `[harvest]`, nor `[openneuro]` without an
accession). The positional arguments of a dataset (the accession) are
not keys.

Checks: every file is checked when it is read (`config.parse`):
sections (unknown ones with a did-you-mean), forbidden and location
keys, and keys against the generated `catalog.KEYS` (the config keys of
each command over every dataset, so that `[harvest] discs = ...`, an
OASIS-I option, is accepted and ignored by IXI). The sections of the
running dataset are also checked against its own options
(`config.resolve`): `[ixi.harvest] tag` is not an option of IXI's
harvest, `[ixi] discs` of no IXI command. `[profiles.<name>]` and
`grind` tables (`[grind]`, `[<dataset>.grind.<pipeline>]`) are reserved
for the execution profiles and pipelines of §7 and ignored
(`TODO(§7)` in `config.py`).

Environment: `BRAINSPRESSO_OPT_[<SECTION>__...]<KEY>`, `__` between
the parts, case-insensitive, `_` for `-` in dataset names and keys
(`BRAINSPRESSO_OPT_JOBS`: `[defaults]`; `..._HARVEST__JOBS`;
`..._ABIDE1__ROAST__EXCLUDE_KEYS="rest anat"`; lists are split on
whitespace by `config.split_env` (`shlex.split(posix=False)`, then a
pair of quotes around a value removed): `..._COMPOST__WHERE='"age >=
60" sex==F'`; backslashes and quotes inside a value are kept
(`sub-0\d*`, `C:\data`, `O'Brien`), so a value can neither start and
end with the same quote nor hold an unbalanced quote at its start, and
only whole values can be quoted (`"a b"c` is `a b` and `c`);
`..._NKI_RS__HARVEST__JOBS`; `..._OPENNEURO__DS000224__HARVEST__TAG`;
`..._ADHD200__HARVEST__NO_BIDS=1`). Two variables for one key of one
section (`..._JOBS` and `..._DEFAULTS__JOBS`, case variants, `BIDS` and
`NO_BIDS`) are an error naming both. The dedicated prefix keeps them
apart from `BRAINSPRESSO_LOCKS`, `BRAINSPRESSO_LOCK_TIMEOUT`,
`BRAINSPRESSO_LOCK_DIR`, `BRAINSPRESSO_CONFIG_HOME`, `BDP_PATH` and the
credential variables, which keep their meaning.

Mechanism: `config.Loader` is the cyclopts config callable of the root
app (`App(config=loader)`; its first argument, a list of apps in
cyclopts 3 and the app in >= 4, is not used). It
runs after the command line is parsed: it reads the parsed `path`,
`--out` and arguments, finds the files, resolves the values of the
command's options (`register.config_options`: one `OptionInfo` per
long flag of the flattened groups) and appends tokens only to the
arguments that have none. `cli.dataset_app` records the dataset in the
loader. `bx config show [DATASET [COMMAND [ARGS...]]]` parses the
command with `App.parse_args` (nothing runs) and prints every option,
its effective value and its origin (`built-in`, `<file> [<section>]`,
`env $VAR`, `CLI`); without a dataset, the merged sections of every
layer; without the arguments of a dataset (`bx config show
openneuro`), the built-in and config values that apply to every
accession, without parsing, and which arguments narrow it.
`bx config paths [DATASET [COMMAND] [ARGS]] [--path] [--out]` lists the
files looked up for COMMAND (default `harvest`, printed: its sections
may set `path`), whether they exist, and the variables set. `config.py`
imports neither datasets nor option groups (`bx --help` imports it;
measured about 5 ms), and `bx config` imports only the dataset it
shows. Example:

```toml
[defaults]
path = "/data/bids"
[harvest]
jobs = 4
[ixi]
keys = ["T1w", "T2w"]
[abide1.roast]
exclude-keys = ["rest"]
[openneuro.ds000224.harvest]
tag = "1.0.4"
```

A null value (YAML) is refused: TOML has none and "unset" is the
absence of the key.

### Layouts

* One option: `--layout {study,flat,sites,sites:study,sites:flat}`;
  choices are the dataset's `layouts`. `parse_layout(value) -> (kind,
  child_kind)` (`bids/layout.py`); `sites` = the layout of existing
  sites, else `DEFAULT_LAYOUT` (`study`, final, §9). Manifest unchanged.
* `Dataset.default_layout` (r54): the layout of a new dataset when no
  `--layout` is given by the command line, a config file, a
  `BRAINSPRESSO_OPT_*` variable or the Python API (`resolve_layout(...,
  default=)`, below the detected layout of an existing dataset and above
  `DEFAULT_LAYOUT`); `sites:<kind>` included. The PRIME-DE umbrella uses
  `sites` (`CompositeDataset.default_layout`, r58). Shown by `info` and in the `--layout` help.
* `--site-layout X`: hidden, deprecated (warning) until the end of step
  5; with `--layout sites` it means `sites:X`, alone it is an error.
* Every INDI project keeps `--site` and the `sites*` layouts (single-site
  ones use the child kind, as before). Compost runs site by site;
  compost `--site`/`--exclude-site` only apply to a sites layout
  (error otherwise); the default `roast` refuses a sites layout. A
  `--sub` selection that matches no site is refused before anything is
  downloaded (every site is listed first).

### Run lock (`actions/runlock.py`)

* `run_lock(state, command, exclusive=, wait=0)`: a `FileLock` on
  `<state>/run`, **shared** for harvest and roast, **exclusive** for
  compost, taken after `ensure_state()` and before `record_run`; compost
  takes it before planning and holds it through its confirmation.
  `--dry-run` and `info` take none. Sites: the parent and every
  existing site; a site created by a harvest takes its own shared lock
  when it is created (`indi.harvest.harvest_sites`, with the `--lock-wait` of
  the command), and a command on one site (`--out <DS>/<site>`, listed
  by the parent or not) also takes the lock of its parent, so a compost
  of a site waits for a whole-parent compost. The parent's lock is
  always taken **shared** by a command on a site, which takes its own
  mode only on its target (the dataset, then its sites): a compost of
  `<DS>/A` runs next to a roast of `<DS>/B` and fails during a roast of
  `<DS>/A`, and a compost of `<DS>` (exclusive on the parent and every
  site) excludes every site command. Locks are always taken parents
  first (`Dataset.lock_states`): two commands that took a site and its
  parent in opposite orders would wait on each other. All three
  commands fail at once by default (`--lock-wait SECONDS`, the name of
  `Profile.lock_wait` in the grind contract, #23; `--wait SECONDS` is a
  hidden alias, logged as deprecated, on harvest and compost only: on
  roast, `--wait` is kept for the execution flag `--wait`/`--detach`
  of §7, so roast has none). Locks disabled
  (`BRAINSPRESSO_LOCKS=0`, only explicitly): no lock, no record; no lock
  backend: `LockError`.
* A shared lock that cannot be opened raises `LockError` (`FileLock`
  would go on unlocked).
* Run records: every holder writes `<state>/runs/<host>-<pid>.json`
  (command, user, host, pid, start), removed on exit; `FileLock` only
  signs exclusive holders, so the messages name holders from the
  records ("harvest running: pid N on host since ..."). Roast pool
  workers take the shared lock in the pool initializer.
* Second line of defence: compost holding the exclusive lock refuses
  (unless `--ignore-runs`; `--force` only means "delete source data
  that does not seem roasted") while a record from another host exists
  ("locks may not be shared on this filesystem, or a run crashed on
  <host>") or one from this host with a live pid; records of dead local
  pids are removed. `pid_alive`: `os.kill(pid, 0)` on POSIX,
  `OpenProcess` + `GetExitCodeProcess` (`STILL_ACTIVE`) through
  `ctypes` on Windows (no dependency); invalid pids count as alive.
* Deletions and rewritten tables take no per-file lock: they run under
  the exclusive run lock (a per-file lock would leave one never-deleted
  lock file per deleted file, and `File` writers would nest with the
  writers of `bids.tables`).

### Grind seam (decided in step 4g, §7)

`grind` will be one more builder in `register.COMMANDS` (`bx <ds>
grind <pipeline>`, step 7). Decided in §7: a bound dataset is named
`<name>/<argument>` in `--datasets` (`openneuro/ds000224`, then an
optional site); a sites layout is ground site by site
(`layout.datasets()`), group outputs in the parent; grind does not take
`<state>/run` (too coarse for long jobs) but a second lock file,
`<state>/grind`, per running process: `LOCKS` in `datasets/base.py`
gives each command its lock name and mode (`"grind": ("grind",
"shared")`), which `Dataset.run` passes to `run_lock`. Ports must not assume that grind
units take the run lock (§7, "What the ports must and must not assume").

### Migration

| Dataset | harvest | roast | Notes |
|---------|---------|-------|-------|
| IXI | declared (login) | declared (source roasters) | `requires` roast xlrd, width 3 |
| UNC-Wisconsin, OASIS-III | declared (token / login) | declared | UNC sessions |
| ABIDE-I | declared (sites, login) | declared (source roasters, step 5: `roast_nitrc` for s3 and nitrc, `roast_xnat`) | width 5; `download-nitrc/xnat` dropped; roast `--source` (default s3) |
| ABIDE-II | declared (sites, login) | declared (source roaster, step 5: `roast_nitrc` for nitrc and s3, which reads the tarballs only) | width 5; no roast `--source` (one roaster) |
| CoRR | declared (sites, login) | none | |
| COBRE | declared (login) | declared (source roaster, step 5) | width 7 |
| OASIS-I | declared (`discs` group) | declared (source roaster, step 5) | width 4; `roast_options` (`--discs`) |
| OASIS-II | declared (`parts` group) | declared (source roaster, step 5) | width 4; `roast_options` (`--parts`); sessions |
| Bullitt | declared (token) | declared (source roaster, step 5) | width 3; `roast_options` (scans named by `--keys`); own `keys_for("roast")` (roast keys without `dwi`, `phantoms`) |
| ADHD200 | declared (`--bids/--no-bids` group, `--bidsify` a hidden alias) | none | |
| GSP | declared (token) | declared (source roaster) | width 4; sessions (`ses-2`: the retest scans); own `keys_for("roast")` |
| ADNI-I | declared + `--urls` group | none | still not in the catalog |
| INDI projects | override (`harvest_sites`/`collect`), hosted groups, jobs 8 | hosted metadata roast (2b-iii) | `INDIDataset` wraps a `Project` (composition: no clash with `Project.sites`/`templates()`); `info` override; `INDI/command.py` became `INDI/harvest.py` |
| OpenNeuro | override; `arguments=(dataset,)`; `--tag`, `--source` (field `route`) | hosted metadata roast (2b-iii) | default compost (re-roasts after composting BIDS data); `info` override |
| NSD | override (`nsd.harvest.collect`: `s3://natural-scenes-dataset`, listing pruned by subject and session), hosted groups, jobs 8 | hosted metadata roast | width 2; sessions; `--folders sourcedata` (experiment files) and `stimuli`; derivatives (betas, time series) not harvested; `info` override |
| PRIME-DE collections | declared (`s3` archives, `nitrc` page tables; `--sub` with indexes, no `--ses`) | declared (one roaster, `roast_prime`, for every collection) | one `PrimeDataset` per `Collection` (r57); width 6; `roast_options` (the collection); `info` override |
| PRIME-DE umbrella (`prime`) | composite: each collection's harvest | composite: each collection's roast, then the merge (merged layouts) | `PrimeUmbrella(CompositeDataset)` (r58); default layout `sites`; `info` override |

### PRIME-DE collections (`datasets/indi/prime/`)

PRIME-DE (INDI's non-human primate resource) is one dataset per
collection, `bx prime-<site>` in `PRIME-DE/<site>/` (owner decision;
the umbrella `bx prime` over them is a composite dataset, r58: see
"Composite datasets" below). The pattern every
collection follows (r57):

* **Declaration** (`collection.py`, `collections.py`): a frozen
  `Collection`, data only. What it is: `site` (the S3 archive name,
  lower case: the dataset `prime-<site>`), title, INDI page, species
  (NCBI binomial), licence (an SPDX id of `LICENCES`, or any SPDX id /
  `LicenseRef-<name>` with `licence_name`, `licence_url`,
  `licence_terms`), `access` ("public" | "encrypted"), `kind` ("raw" |
  "derivative"), investigators, acknowledgements, funding, ethics,
  citations (the PRIME-DE descriptor is always cited). Where: `archives`
  (keys under `s3://fcp-indi/data/Projects/INDI/PRIME/`; several for a
  collection in parts, each downloaded whole), `wrapper`. How members
  map: `renames` (regexes, the escape hatch), then `repair_name`, then
  the named rules `drop_entities`, `entity_map`, `default_task`, then the
  entity order. Keys: `keys` from `SUFFIX_KEYS` (T1w, T2w, FLAIR, PDw,
  T2star, MP2RAGE, bold, dwi, fmap) or `extra_keys` (a test checks, on
  the committed listing of each real archive, that the keys classify
  every image and that each key has images; most listings are samples,
  the first 32 MB of the archive, and their keys from the page alone are
  listed, r59). Tables: `phenotypes` (a
  tuple of `Phenotype`: a page CSV, its digest, `level` participants |
  sessions, column map, value aliases, units, ages from dates of birth,
  `curated`: fetched, never parsed), `participants` ("page" | "archive":
  the archive's own top-level tables win), `defaults` (a value of every
  subject, "all male") and `column_notes` (its source, in
  `participants.json`). `sidecars`: templates written as top-level
  sidecars. `harvest_subjects`: `--sub` without indexes. Checked in
  `__post_init__` (keys, licence, values, entities, template files).
  README and `dataset_description.json` are generated from it.
  `label_species` (r63): a regex (`label`, `species` groups) of subject
  labels that hold a species (Utrecht): `remap` writes the BIDS label,
  `split_label` gives the species (CamelCase, in the declared spelling).
  `derivatives` (r63): `Derivative` declarations of the archive's
  `derivatives/<folder>/` (output name, the archive's `DatasetLinks`
  name, renames, sidecar `fields`, `.bidsignore`, `GeneratedBy`), roasted
  with the key `derivatives`, off by default (`roaster.roast_spec`, for
  `bx` and the Python API); `spaces`: the `SpatialReference` of each
  non-standard space (`{sub}` filled).
* **Dataset** (`dataset.py`): one class, `PrimeDataset`, one instance
  per collection; the catalog entry of every collection is
  `dataset(name)`, a function whose `catalog_names` lists them
  (`scripts/make_catalog.py` reads any such function); `help_group`
  "PRIME-DE collections". Archive indexes (r56): `index_subject` is
  `Collection.subject_of`, `index_needs` is true only for the archive's
  tables with `participants="archive"` and `meta` wanted by the harvest
  (`Wants.unrestricted`, r62), `PrimeS3.subjects_in_archives`
  is true: with bundled indexes harvest takes `--sub`
  (`harvest_takes_subjects`), skips the archives that hold no selected
  subject (recorded; the roast does not report them missing,
  `skipped_by_harvest`) and refuses a `--sub` that none holds. The roast
  refuses one too, after the shards (subjects they saw, or on disk;
  `check_subjects`), except when the last shard of an archive found it
  unreadable (r60, `unreadable_archives`: the `Fail` of `ArchiveError`
  has the mark `archives.UNREADABLE`, kept in the `marks` of the shard's
  task record; such a shard records no subjects). Its error is in the
  report, and a `Note` of the shard (a `--sub` roast) says that `--sub`
  is not checked; `roasted_subjects` is then None (the rows of the
  tables are not cut to the subjects seen). Other failures of a shard
  (a member that cannot be written, two members of one output) do not
  stop the check: the archive was read.
* **Harvest** (`harvest.py`): `PrimeS3` (one listing per archive key; a
  key not on the bucket is `SourceUnavailable`; `archives()` without a
  listing) for `raw`; the page tables from NITRC (`login=False`) to
  `sourcedata/phenotype/` for `meta`. Whole archives: resumed by the
  downloader, refreshed by size and date (multipart ETags). A page
  table that cannot be fetched is a failed download; the roast falls
  back (a note).
* **Roast** (`roaster.py`): one roaster for every collection
  (`ctx.options["collection"]`). README and description first; images:
  one shard per archive (`archive_shards`, scope = the collection's keys
  and `SEEN`, config = its member rules, template digests and `RULES`),
  forward only. Members remapped (`Collection.remap`); unsafe names,
  links, labels that are not BIDS labels and members outside the
  subject folders skipped; two members of one output a `Fail` naming
  both; the archive's top-level files not copied, except its tables with
  `participants="archive"`, staged in `sourcedata/archive-tables/
  <archive>/`. Sidecars: the archive's, repaired (`rename_keys`,
  `repair_sidecar`, `task_name`), written after their image
  (`MemberSidecar`); `TaskName` and the header's `RepetitionTime` are
  added only where the sidecar templates (BIDS inheritance) give none,
  and a bold image without sidecar gets one only if something is
  missing. Tables in the `finalize` hook, once the images are on disk
  (`phenotype.page_tables`: the archive's, else the page tables read
  strictly by their maps, a changed file read with a note if its map
  still reads it, else the curated table; every subject on disk gets a
  row; sessions tables per subject). `Note`: an action of no output (a
  row of the display, tag `notes`, logged as a warning), which
  `PrimeDataset.roast` prints again after the display (the console log
  is hidden while it is shown), from `Report.notes` (the actions done
  with a message: those of shards in worker processes, and those that
  a skipped shard replays from its task record, `notes`).
* **Curated tables** (owner decision): under the licence of their
  collection, so in the data packages of this repository (r65:
  `datasets/bundled.py`), `prime/<site>/` of `brainspresso-data-nc`
  (CC BY-NC-SA 4.0 and the data usage agreements, the `data-nc` extra)
  or of `brainspresso-data-open` (MADI@700, CC BY-SA 4.0, the
  `data-open` extra; `Collection.data_package`), excluded from the
  brainspresso package (`test_package`); CI installs both from the
  checkout (`brainspresso-prime-data` 0.5.0 held them all until r65).
  Without them: the subjects on disk with their species and
  `defaults`, and one note naming the extra.
  `scripts/make_prime_phenotypes.py` writes them from the page tables
  (only the collections with one table a map reads).
* **Derivatives and encrypted collections** (r64). `kind="derivative"`
  (georgetown): `afni_name` (the name of the derivative dataset) and
  `afni` (`AfniOutput`: an AFNI dataset of each subject, its key, BIDS
  path, description, atlas, figures); its keys are flat categories
  (the umbrella merges flat keys only); the raw dataset has its README
  and description only, the shard is `afni.roast_afni` (members
  buffered until a dataset has its HEAD and BRIK, read forward once;
  `AfniConvert`, sidecar from the header, `.tsv` of an atlas), and the
  `finalize` hook writes the participants table in the derivative
  dataset (the derivative's `.bidsignore` lists `_stats`). The umbrella
  counts its subjects in the derivative; the merged participants table
  and merged layouts take raw subjects only (its `derivatives/` is
  named as not merged). `access="encrypted"`: `password` (how to get
  it, from the INDI page), `agreement`, archives named
  `<name>_encrypted.tar.gz`, `wrapper=ANY` (any one folder; contents
  never seen, keys from the PRIME-DE table); harvest downloads the
  ciphertext and prints `access_guidance` (the password, `DECRYPT`, the
  INDI command); the roast reads `decrypted_name` next to it or
  `--decrypted` (`DecryptedOptions`), refused unless gzip (the
  ciphertext, base64 of `Salted__`, is named as such), under the task
  of the encrypted archive (`archive_shards(id=)`); without it, one
  `Fail` with the guidance. No password is ever asked for, stored or
  sent; the ciphertext is never opened.
* **Archive repairs** (`bids/repair.py`, not applied to hosted trees):
  `repair_name` (`run_1` -> `run-1`, then `reorder_entities`, moved
  there from `indi/engine.py` with `ENTITY_ORDER`), `rename_keys`
  (misspelt keys, `TE`/`TI` in seconds), `task_name`, `unquote`.
  `roast.archives.Reader.links` lists the links an archive skipped.
* Tests (`tests/test_prime.py`): synthetic archives only (and the
  listings of the real archives, names only); golden fixture
  `prime-ecnu`; BIDS-validator fixture `prime-ecnu` (warnings only;
  `GZIP_HEADER_MTIME` ignored as for the other copying roasters).
  The umbrella (`tests/test_prime_umbrella.py`, r58): delegation, site
  selection and aliases, keys and subjects per collection, failures,
  locks against a collection run alone (a holder process), merged
  layouts with and without collisions, kept codes, combined licence;
  golden and validator fixtures `prime` (merged) and `prime-sites`
  (`--layout sites:<kind>`; `scripts/golden.py` records the datasets
  nested in a fixture, `validate_bids.targets` the sites).

### Composite datasets (`datasets/composite.py`)

A `CompositeDataset` (r58, PRIME-DE plan P3) is a dataset whose sites
are other datasets of the catalog, its *members*: `member_names()`
(site -> catalog name, loaded once with `catalog.load`), `site_aliases()`
(`--site` also takes them, case-insensitive: the catalog names, and for
PRIME-DE the INDI page names), `in_all_sites(site)` (a harvest without
`--site`: PRIME-DE leaves encrypted collections out), `member_columns`
(columns of the merged tables: `license`; PRIME-DE adds `species`),
`readme`, `description`, `info_row`. Everything else is computed from
the members: `site_names`, `keys_for` (union of the choices and
defaults; the union of flat `KeyAliases` as the hierarchy),
`groups` (union of the members' groups, with `--site`), `source_names`,
`harvest_takes_subjects`. `layouts` are `ALL_LAYOUTS`, the default
`sites`.

* **Delegation** (`delegate`): every command of a site runs the member's
  command on its dataset (`member_layout_of`: `<DS>/<site>/`, or
  `<DS>/sourcedata/<site>/` in a merged layout, flat). `member_args`
  hands each standard group over as the member's own group (the
  member's defaults, with the values that differ from the composite's
  defaults: `--jobs` stays the member's), `--keys` and `--source`
  filtered to those of the member (none of the given ones: the member
  is skipped), `--site` and `--layout` the composite's. Compost filters
  say what is kept in every member (as `run_compost` with the sites of
  a sites layout). Harvest and roast `--sub` (a member's label, with
  or without its site code) go to every member, except one that
  trusted archive indexes say hold none of them (`route`,
  `complete_subjects`: its bundled indexes, when they know subjects
  and index every archive of its sources, each matching its local copy
  by size and modification time (`ArchiveIndex.verify_file`: the
  index's `last_modified`, the host's Last-Modified that the downloader
  gives the file; a size alone, `assumed`, is not enough: a re-packed
  archive can have the same size; `match_file`, name and size, stays
  the test of a local copy that a harvest keeps, r56) or, without one,
  the host copy as its source lists it (`match`, as
  `sources.index.trusted`)). Nothing else excludes a subject (r60): the subjects on disk,
  seen by roasted archives or listed in the pristine participants table
  (`listed_subjects`; it may be older than the archives, e.g. an
  archive replaced by a larger one) are positive evidence only; the
  member decides. A member whose own check of `--sub` fails
  (`SubjectsNotFound`, the `UsageError` of `check_selected_subjects`)
  is skipped; any other error is a failure; only a selection that no
  member holds is an error. A member that fails does not stop the
  others: the command then raises `CompositeError` (a `UsageError`)
  naming each one (an unexpected exception with its type, the first
  one as the cause; tracebacks in the log).
* **Run locks** (no new protocol: `Dataset.run`, `lock_states`,
  `actions.runlock`): the composite takes the lock of its folder in the
  mode of the command, in the sites layout also on every existing site.
  Harvest and roast of a site go through the member's `Dataset.run`,
  which takes the parent lock shared (a nested reader of this process)
  and its own (a new site when it is created). Compost holds the parent
  and the existing sites exclusively and calls the members' compost
  bodies (a nested writer of one lock file raises `LockError`). So a
  member run alone (shared on the parent, `lock_states`) and the
  composite exclude each other as a site and its parent do: a
  composite compost fails while a member runs, a member fails while a
  composite compost runs, and harvests and roasts run together. The
  composite writes its manifest (`record_run`, layout `sites`) before
  any member runs, so that members find the parent. In a merged layout
  the members' datasets (`<DS>/sourcedata/<site>/`) are lock targets
  too (`CompositeDataset.lock_states`: the composite first, then the
  existing members in the order of the sites, in the mode of the
  command): a member run there alone (`--out`: its own lock only, as
  `sourcedata/` is not a sites parent) and a compost of the composite
  exclude each other, and the merge reads the members' trees under
  their shared locks. That compost keeps the members' lock files,
  which it holds (an open file cannot be deleted on Windows).
* **Sites layout**: `layout()` adds the member folders on disk that the
  manifest does not list (a member harvested alone); after each
  command, `update_parent` rewrites the manifest's sites, the README
  and the merged `participants.tsv`/`.json` (member labels, `site`,
  `member_columns`), each under an exclusive `FileLock`.
* **Merged layouts** (`roast_merged`): the members are roasted first,
  then merged by one engine roast of the composite (`with_study_readme`,
  the members' files as `LinkOrCopy` actions (r60: images are hard links
  of the members' files where the filesystem allows, text files copies;
  relabelled sidecars and scans tables rewritten), `--if-exists`,
  `--sidecars`, `--keys` of the merged `KeyAliases`, `--sub` of merged
  labels). Site codes
  (`plan_codes`, `site_codes`, `<state>/sites.json`: `{"codes":
  {site: code}, "merged": [...]}`, under an exclusive `FileLock`): a
  member gets its code (its name without non-alphanumerics, made unique
  among the sites: `ab`, `ab2`) only if one of its labels is a label of
  another member: of a member already recorded (that one keeps its
  labels) or of another new member (both are coded). Labels are those
  on disk, seen by its shards, listed in its pristine participants
  table, and listed completely by trusted indexes (`known_subjects`). Codes are recorded the first time a member has
  subjects and never change. Members recorded without a code that come
  to share a label cannot be merged: the codes are checked before any
  member runs (and again after the members' roasts, before the merge),
  and the error names the site that needs its code, the merged subject
  folders that would be relabelled, and how to recode it by hand (an
  explicit `--recode` that relabels the merged tree is not
  implemented). Paths
  are relabelled (`relabel_path`, `prefix_labels`), and with them
  `IntendedFor` (`relabel_intended`) and the `filename` of scans tables
  (`relabel_scans`). Top-level metadata of a member (JSON sidecars,
  `bval`/`bvec`, `tsv`: BIDS inheritance) goes to the subject level of
  each of its subjects. Tables (`participants.tsv`,
  `phenotype/*.tsv`): the members' pristine copies concatenated, with
  `site` and `member_columns`, written as pristine copies (trimmed by
  the common step); dictionaries merged (first description, levels
  united). Description: the members' merged, `License` the SPDX
  expression of the merged members (`licence_expression`, `A AND B`,
  an `OR` parenthesised), lists united; `README` from `readme`. Compost
  of a merged layout is the generic one, with merged labels (`--site`
  refused); members' derivatives and other top-level folders are not
  merged (the roast names them). A member run alone (`bx prime-<site>`)
  leaves the parent's README and tables as they were until the next
  command of the composite.

### CLI compatibility

Every flag of the step-3 snapshot (`tests/data/cli_flags_step3.json`)
keeps its names, default and choices, except (listed in `test_cli.py`):

* the selection options, renamed after the BIDS entities (r52; no
  alias): the snapshot holds the new names (`--sub`, `--ses`, `--site`,
  `--datatype`... and their `--empty-*` negations), and
  `test_selection_flags_renamed` checks that no old name is left.

* `--layout sites:study|sites:flat` (new); `--site-layout` deprecated.
* `--site`: free text validated by `select_sites` (was a choice list
  for ABIDE-I/II and CoRR); default `()` = all (was the list of sites).
* `--sub` and `--exclude-sub` parse as strings (same inputs accepted;
  numbers are formatted with `subject_width`); harvest takes them only
  where it did (`harvest_subjects`).
* `--exclude-keys` alone keeps files that match no key (they were
  dropped once a BIDS key was excluded: `--exclude-keys T2w` dropped IXI
  `sub-*_FLAIR.nii.gz`); files that follow an excluded key's scans go.
* ABIDE-I `download-nitrc`/`download-xnat` removed (`harvest --source`).
* Missing optional dependencies: stub commands instead of none.
* Added (additive): compost `--ignore-runs`, `info` everywhere, `--out`, `--level`, `--lock-wait`,
  `--exclude-keys` (harvests),
  `--dry-run`, `--insecure`, `--jobs` and `--source` on harvests,
  `--packet` on hosted harvests, `--exclude-site`, `--sidecars` on
  UNC-Wisconsin roast, compost `--site` (sites layouts).
* `python -m brainspresso[.cli]` lists datasets; `--help` panels regrouped.
* Roast `--json [yes|no|only]` / `--no-json` became `--sidecars
  yes|no|only` (r25, r26); `--json VALUE` and `--no-json` (`--sidecars
  no`) are hidden deprecated aliases (a bare `--json` is refused).
* Breaking: roast has no `--wait SECONDS` (its `--wait` is the future
  execution flag `--wait`/`--detach` of §7): use `--lock-wait` (cyclopts
  suggests it); harvest and compost keep `--wait` as a deprecated
  alias.
* `--wait SECONDS` (step 4) renamed `--lock-wait SECONDS`; `--wait` is a
  hidden deprecated alias on harvest and compost, none on roast (r24).
* Added: `bx config show|paths`, the global `--config FILE`, and config
  files and `BRAINSPRESSO_OPT_*` variables as option defaults (Config file).
* Added (2b-iii): `--sidecars yes|no|only` on hosted harvests
  (OpenNeuro, INDI); a `roast` command for OpenNeuro and every INDI
  project (`--site` where sites layouts exist). Changed: compost keeps
  the pristine metadata of hosted datasets unless `--sourcedata`.

### Tests

* Toy `Dataset`: default commands, groups, `for_dataset`, stubs, `cli()`.
* Flag snapshot (names, choices, defaults) against step 3, exceptions
  listed; each dataset-group option is accepted by one of its sources.
* Subprocesses: root help of `bx`, `python -m brainspresso[.cli]` lists
  the catalog without importing datasets; `bx ixi --help` shows the long
  help; broken entry -> stub; catalog summaries match.
* Labels: zero-padded labels verbatim (fcon1000, OpenNeuro, compost);
  numeric labels with a width (IXI).
* Layouts: `sites`, `sites:flat`, alias, errors. `--exclude-keys`.
* Run lock: held by another process -> fail fast, `--lock-wait` (and the
  deprecated `--wait` of harvest and compost), records,
  stale records, `--ignore-runs`; dry runs create nothing;
  `BRAINSPRESSO_LOCKS=0`.
* Config file (`tests/test_config.py`): every layer in order, the
  most specific section, root and dataset files from the parsed path
  (`--out`, a configured `path`, `$BDP_PATH`), dataset names and
  OpenNeuro accessions, forbidden, unknown and location keys, type and
  choice errors, lists, bools, `Literal`s, deprecated aliases, repeated
  `--config`, environment variables, `bx config show|paths`, and `bx
  --help` / `bx config` importing no dataset.

### Risks

* Synthesised signatures rely on cyclopts behaviour: snapshot test, run
  at the documented floor.
* Deferred imports move import errors to first use: every catalog entry
  is loaded in the package test.
* Cluster locks: NFSv3 keeps the lock of a crashed client (until the
  lock daemon notices; remedy: restart the client or clear the lock on
  the server, then delete the stale record); NFSv4 can drop the lock of
  a partitioned node; Lustre `localflock` and some FUSE mounts do not
  share locks between nodes; a stopped (SIGSTOP) job keeps its lock. Run
  records catch the cases where the lock is not shared; without a lock
  backend every command refuses unless `BRAINSPRESSO_LOCKS=0`. Windows
  releases the locks of a crashed process with a short delay.
* Over-generalising: `cli()` is an escape hatch.

## 7. Grind

The grind **contract** (step 4g): what step 7 implements and what the
ports of step 5 may rely on. Every name below is a stub of
`brainspresso/grind/` or, for what roast shares (plans, execution
options, cluster jobs, `bx percolate`), of `brainspresso/percolate/`
(interfaces and docstrings, no behaviour).
Decisions are marked **D** or "decided" (the owner's); the last
subsection lists them; no question is left open. The `wiip-grind` prototype is the reference for configs
(pydantic models with documented fields, SPM Segment); its paths
(`{sub:d}`, no `ses`), its missing execution, state and selection are
what this contract replaces.

### Model (`grind/model.py`)

* **Pipeline** (`Pipeline`): dataset-agnostic and declarative. `name`
  (also the derivative folder), `version`, `stages`, `config` (a model
  class), `requires=("<pipeline>", ...)`, default `container`. Found by
  name (`register_pipeline`, `get_pipeline`; a lazy catalog like the
  datasets').
* **Config**: a pydantic v2 model with documented fields; CLI options,
  `--config` files and hashes derive from it. The contract only needs
  the `Config` protocol (`model_dump`, `model_validate`,
  `model_json_schema`), so `grind/` imports no pydantic (step 7 adds it
  to a `grind` extra). The **effective** config of a dataset is: model
  defaults < dataset overrides < `--config` file < command line.
* **Stage** (`Stage`, abstract): `name`, `level`, `inputs`
  (`Requirement`s), `outputs` (`Output`s), `resources`, `container`,
  `fingerprint(config)` (what of the config decides its outputs;
  default: all) and `run(ctx, work)`, a producer of the action engine
  that receives a `Work` (unit, resolved inputs, output paths, scratch
  folder). Kinds: `FunctionStage` (a Python function that yields
  actions), `CommandStage` (an argv, run through the container
  runtime), `BidsAppStage`; other kinds (MATLAB batch, QC report,
  table aggregation) subclass `Stage`. There is no wiring syntax: the
  order of stages follows from their requirements.
* **Level** and **Unit**: a level is a name and the entities that key
  its units (`LEVELS`: `session` = `sub`+`ses`, `subject` = `sub`,
  `dataset` = one unit per dataset, `group` = one unit per run; more
  can be added, e.g. `run`). A `Unit` is `(level, dataset, sub, ses,
  extra)`; its `label` is `sub-01/ses-1`, `sub-01`, `dataset` or
  `group`. A dataset without sessions has one `session` unit per
  subject (no `ses`).
* **Requirement**: a named input of a stage. `query` (a `Query`:
  `datatype`, `suffix`, `extension`, `entities`, reserved sidecar
  conditions), from the raw dataset (default), from an earlier `stage`
  of the pipeline, or from a `pipeline` listed in `requires`; `min` and
  `max` matches per unit (`max=1`, the default, with several candidates
  is an error unless `pick` or a dataset override decides); `need`
  ("any", "all" or a count) for fan-in. The levels give the mapping:
  same level, unit to unit; a finer upstream level fans **in** (all
  upstream units inside the unit: sessions of a subject, everything
  for `group`); a coarser one **broadcasts** (the subject's base to
  each session). Example, FreeSurfer longitudinal: `cross` (session,
  raw T1w) → `base` (subject, `cross` with `need="all"`) → `long`
  (session, `cross` and `base`).
* **Output**: `name` and a `template` relative to the derivative root.
  Templates are `str.format` strings over the unit entities, `{base}`
  and `{suffix}` of a named input, and config fields; a bracketed
  segment is dropped when one of its fields is missing
  (`sub-{sub}[/ses-{ses}]/anat/{base}_label-{label}_probseg.nii.gz`).
  Labels are strings, never `:d` (`format_output`). `claim=True`
  marks a folder whose content is only known once the stage has run.
  Templates are fixed per pipeline (decided); a config field `paths`
  stays reserved and is not read.

### Units and selection (`grind/graph.py`)

* `enumerate_units(layout, level, selection, overrides)` walks the
  `sub-*/[ses-*]` folders of `layout.raw` (what is on disk, not
  `participants.tsv`), filtered by the `Selection` of the command line
  (`--sub`, `--exclude-sub`, `--ses`, later `entities`) and by
  the dataset's exclusions. Tables are only read for `--where` (below).
* A unit of a stage is planned if each raw requirement finds between
  `min` and `max` files; otherwise it is **blocked**, with the reason.
  Upstream requirements are resolved when the task **starts**: the plan
  only needs the upstream task to be planned, queued or done.
* **D**: the graph is static, planned before anything runs (needed
  for saved plans and scheduler dependencies). A stage may still yield
  shards of its own inside its task.

### State and skip (`grind/graph.py`, `actions/state.py`)

One task per (stage, unit): id
`grind/<pipeline>[@<variant>]/<stage>/<unit label>` (`task_id`;
`derivative_name` gives the folder), state file `<state>/tasks/<id>.json` in the state folder
of the unit's dataset (group units: that of the run's home, below).
The id is unique in one dataset only: wherever a plan refers to a task
(`after`, jobs, `--task`, status reports, `requires`) it uses the
**plan key** `<dataset ref>:<id>` (`PlanTask.key`; the bare id for a
task of the home). The
record is the **done marker** (decided: no other marker file, also
not inside the derivative) and uses the
schema of `actions/state.py` (schema 1, fields added, none changed):

```json
{"schema": 1, "task": "grind/fs-long/cross/sub-01/ses-1",
 "stage": "grind", "pipeline": "fs-long",
 "pipeline_stage": "cross", "variant": null, "dataset": "IXI",
 "unit": {"sub": "01", "ses": "1"},
 "status": "pending | running | waiting | done | failed | skipped",
 "config_hash": "<hex> | null",
 "started": "<ISO 8601> | null", "finished": "<ISO 8601> | null",
 "error": "<message> | null",
 "outputs": ["<path relative to <DS>>"],
 "requires": {"<upstream task key>": "<its config_hash>"},
 "version": "<pipeline version>", "container": "<image@digest> | null",
 "plan": "<plan id> | null",
 "job": {"backend": "slurm", "id": "1234_5", "host": "n1", "pid": 1},
 "staged": "none | inputs | all", "scratch": "$SLURM_TMPDIR | null"}
```

(Roast shards write `stage: "roast"`, `pipeline: null` and the fields
up to `outputs`, plus `run`, `counts`, `progress` and `children`,
`notes`, `marks` (what its errors mean: the `mark` of a `Fail`, e.g.
"unreadable" for an archive that cannot be read, r60), and, when done,
`scopes` and `seen` for a shard that declares a scope (§5); see
`actions.engine`. Grind adds the fields from `pipeline_stage` on.)

* `config_hash` is the task **signature** (`signature`): SHA-256 of the
  pipeline name and version, `stage.fingerprint(effective config)`, the
  image reference, the raw inputs (path relative to the dataset root,
  size, mtime) and the canonical key and `config_hash` of each
  upstream task (so a change propagates downstream), plus the member
  list of a fan-in. The **canonical key** of an upstream task
  (`canonical_key`) does not depend on how a reference was typed or on
  where the run's home is: the bare id for a task of the same dataset,
  else `<canonical reference>:<id>` (`str(DatasetRef)`: lower case,
  arguments and site as the catalog spells them), `@home:<id>` for a
  task of the home. `requires` uses the same keys. Grind inputs are
  always inside their dataset, so `root` is required and a signature
  holds no absolute path.
* The image **digest** is not in the signature: it is recorded
  (`container`) and compared apart. `plan(..., runtime=)` asks
  `ContainerRuntime.inspect` (local store, image cache; never a pull)
  and a done task is stale only if both digests are known and differ.
  An unknown digest never makes a task stale; the plan records it as
  null (unchecked). The digest is the **registry manifest digest** of
  the image, whatever the runtime (Docker reports it; Apptainer keeps
  it next to the image file it converts; for a local image file, the
  SHA-256 of the file), so records made under Docker and Apptainer
  compare. The signature holds the image reference as declared, never
  a local path: an image declared as a file (`Container.image` a path
  to an Apptainer image) enters it as `file:<SHA-256 of the file>`,
  which `inspect` computes (and caches by size and mtime); the plan
  refuses a file that is missing. Images are pulled only when a plan
  is run, and the plan is never rewritten. **One image per plan**:
  when percolate first runs a plan it pulls its images once, under the
  plan lock (`StagePlanner.prepare`), and writes the resolved digests
  in a sidecar next to the plan (`<plan>.images.json`,
  `write_images`; kept with the plan in memory for a local run without
  a file). Later runs of the plan reuse the sidecar; every task reads
  it (`read_images`), records the digest (`container`) and refuses to
  run an image whose digest differs from the sidecar or from one the
  plan records, so a tag that moves between jobs cannot give two
  builds in one plan.
* Plan verdicts (`PlanTask.verdict`): **done** (record `done`, same
  signature, recorded outputs exist: not run); **todo** (no record, or
  `failed`/`skipped`/`waiting`: a waiting record holds no job, whatever
  plan wrote it, so a new plan runs the task and never counts it as
  queued); **queued** (recorded `pending`/`running`, by
  another plan or an earlier run: not run by this plan, whose
  dependents check its record when they start); **stale** (`done`
  with another signature); **blocked**. `--redo [STAGE]` forces a
  stage and what depends on it.
* A stale unit stops the command (`--if-stale error`); `redo`
  recomputes it, `keep` leaves it and marks dependents blocked. The
  choice is made when planning and recorded in the plan.
  A derivative folder with content but no grind record of this
  pipeline is refused: foreign outputs are never adopted as done
  units (decided).
* **Variants**: two configurations side by side use `--variant NAME`
  (letters and digits). The variant is part of the task id
  (`grind/fs-long@hires/...`), of the record (`variant`), of the plan,
  `Scope` and `GrindContext`, and of the folder
  (`derivatives/<pipeline>-<NAME>/`; refused if that is the name of a
  registered pipeline), so variants never share records. It is not
  part of `Unit`: the same unit is ground under each variant. A
  required pipeline is read in its **default** (unnamed) variant unless
  `--with <pipeline>=<variant>` says otherwise (`Scope.variants`,
  recorded in the plan); the run's own variant is never inherited. `GrindContext.required`
  returns that choice, which enters the signature through the upstream
  task ids.
* **D**: actions of a task that runs use `IfExists` "overwrite" (the
  skip decision is per unit; the roast default "skip" would keep stale
  files under a new hash).
* `pending` is written when a job is submitted, with its id; the
  task writes its own `job` (scheduler id, host, pid) when it starts,
  and `staged`/`scratch` (the option as given, never a full path).
  `skipped` means
  "requirements not met when it started" (`error` names them).
* Records are updated, not replaced: the engine keeps the fields it
  does not own and merges the extra fields of the shard
  (`Shard(record={...})`, how grind passes the `GRIND_FIELDS`), so the
  `pending` record survives the start of the task. Updates are
  read-merge-write under a short `FileLock` on the record.

### Plans and percolate (`percolate/plan.py`, `percolate/run.py`)

Owner decisions; roast and grind share all of this.

* `plan(pipeline, scope, configs, ...) -> Plan` (`grind/graph.py`):
  `PlanTask`s in dependency order (those of required pipelines
  included), each with `after` (must succeed), `after_any` (must
  finish), `resources` and its verdict. A requirement on a `pipeline`
  without `stage` depends on every terminal stage of that pipeline.
  Each dataset ends with a `finalize` task (descriptions, manifest run
  entry, failure list), `after_any` all its tasks.
* **Default: no plan file.** `bx <ds> roast` and `bx <ds> grind
  <pipeline>` plan in memory and run on the local pool. `--plan PATH`
  (both commands) writes the plan and runs nothing: the persisted
  `--dry-run`. `--detach`, and any scheduler backend (its jobs must
  read the plan), save it under `<state>/plans/` first. A local roast
  without a plan keeps today's single engine run (decided); step 7
  tests that it gives the same dataset as its plan run task by task.
* **`--wait` / `--detach`**: one option with two spellings, on roast,
  grind and percolate. Default: wait on the local backend, detach on
  SLURM, SGE and PBS; a profile may set `detach = true|false`; the
  command line wins. Detaching prints the `bx percolate <plan>
  --status` command and returns. `--wait` on a scheduler behaves like
  `sbatch --wait`: it shows progress and exits non-zero if any task
  failed. Waiting is monitoring only: it is never needed for
  correctness, and killing it never affects the jobs.
* **A plan task is a scoped re-invocation, not a serialised
  callable.** The plan records the stage (`roast`, or `grind` with
  pipeline name, version and variant), the datasets (reference, root
  and id), a snapshot of the command options and of the effective
  configs, and per task its scope (`TaskScope`: subject, session,
  dataset or group), dependencies and resources. Plan-time choices
  are in it too: `if_stale`, the variants of required pipelines, image
  references and digests. To run a task, percolate calls the planner
  of its stage (`StagePlanner.run`, found in `PLANNERS`) restricted to
  the scope:
  * grind (`GrindPlanner`): one stage on one unit. The pipeline is
    found by name (`get_pipeline`) and must have the plan's version,
    else the task refuses. So pipelines run from plans are registered,
    and stage callables (`FunctionStage.fn`, `CommandStage.command`)
    are importable as `module:qualname`; `Pipeline.validate` refuses
    lambdas and closures. The task builds its own `GrindContext`
    (`stage = "grind"`; `pipeline`: the **name**, which records pick
    up; `spec`: the `Pipeline`) and runs `stage.run` as one shard of
    the action engine, with `GrindPolicy`.
  * roast: one top-level shard that has an id (a subject, as
    `subject_shards` yields them); nested shards are found when it
    runs, as today. A `head` task runs the actions of the top-level
    roaster itself, and `finalize` the hooks, trimmed tables and
    manifest. The roaster is driven again with a scope filter (step 7,
    engine): only the shard of the scope runs.
* Every task re-checks its inputs, its requirements (upstream
  records) and its signature when it starts, and applies the failure
  policy itself. A plan that no longer matches (pipeline version,
  image digest, signature recorded in the plan) raises `PlanError`:
  reported as a **stale plan**, never followed blindly.
* **`waiting`**: a task that finds an upstream record `pending`,
  `running` or `waiting` when it starts records itself `waiting`
  ("upstream not over", naming it) and exits; it is neither `pending`
  (no job holds it) nor `skipped`. Reconciliation never turns it into
  `failed` for its job being gone. A plain `bx percolate PLAN` submits
  `waiting` tasks again, like tasks without a record. When percolate
  or `--status` reconciles, a `waiting` task whose upstream ended
  without success is settled by the failure policy: `skipped` (plan
  verdict blocked) if a `need="all"` requirement, or fewer upstream
  units than it needs, can no longer be met; else it stays `waiting`
  and runs at the next submission on what succeeded. For `--wait` and
  `--status --watch` a `waiting` task is unfinished only while one of
  its upstream tasks is `pending` or `running`; when none is, waiting
  percolate submits it again, and a watch ends with the plan
  `incomplete` and says to run `bx percolate PLAN`.
* **Plan files** are YAML, `<state>/plans/<timestamp>-<hash>.yaml`
  (`<root>/.brainspresso/plans/` for a collection), with `schema: 1`
  (`PLAN_SCHEMA`; format in `percolate/plan.py`). They are written
  once and never changed: state lives in the task records, which stay
  JSON (written often, atomically) and name their `plan`.
* **YAML and strings**: plans are read with `yaml.safe_load` and
  written (`write_plan`) with a `SafeDumper` subclass that quotes every
  string scalar (`plan_dumper`), so `1e3`, `01`, `no` and `on` (`YAML_PITFALLS`)
  round-trip as strings for any reader; nothing is refused when
  writing. Labels are still written with their BIDS prefix (`sub-01`),
  and `read_plan` checks that every field that must be a string is one
  (`check_strings`; a plan edited by hand with `sub: 01` is an error
  that names the field): nothing is converted back. Pinned in
  `tests/test_grind_contract.py`. PyYAML is a **core** dependency from
  step 7 (decided; roast plans need it; imported only when a plan is
  read or written).
* **`bx percolate PLAN`** (`percolate`; a top-level command, since
  the plan fixes dataset, pipeline, options and scope) runs the tasks
  that are not done. `--retry failed` also reruns `failed` and
  `skipped` tasks; `--status` prints a snapshot of the tasks from
  their records, reconciled with the scheduler (`plan_status`: a
  `pending`/`running` record whose job is gone becomes `failed`, or
  `skipped` if it never started and the record of a task it requires
  (`after`) is `failed` or `skipped`: the upstream records decide,
  not the scheduler, which reports the same state for a job it drops
  for its dependency and for one a user cancels; `waiting` records are
  left; stale run records of
  jobs that are over are removed; a local run on another host cannot
  be checked and is listed as unknown); `--status --watch` refreshes it until the plan finishes
  (`watch_plan`: read-only, it writes no record and takes no lock;
  `--follow` is not used, it is kept for a future `--logs <task>
  --follow`); `--cancel` cancels
  the jobs and records their tasks `failed`, unknown ones included
  (`cancel_plan`). Without argument it lists the plans of the dataset
  that contains the current folder, else of `--out` (`list_plans`).
  A plan written by another brainspresso version is run with a
  warning: the pipeline version and the signatures decide. One lock per plan: all forms but `--task`, `--array`
  and a read-only `--status` hold an exclusive lock on the plan file.

### Execution and cluster jobs (`percolate/options.py`, `percolate/jobs.py`)

* **`ExecutionOptions`**: one option group on roast, grind and
  percolate, so a cluster run is one command: `--profile NAME`,
  `--backend local|slurm|sge|pbs`, `--jobs` (local), `--partition`
  (`--queue`), `--account`, `--time`, `--mem`, `--cpus`, `--gpus`,
  `--max-array`, `--max-running`, `--directive` (repeatable raw
  scheduler lines), `--container-runtime docker|apptainer|none`, `--wait`/`--detach`,
  `--path-map SRC=DST`, `--stage none|inputs|all`, `--scratch PATH`,
  `--keep-scratch-on-failure`.
* **`Profile`**: a `[profiles.<name>]` section of the config file
  (separate PR; `~/.brainspresso/config.toml`, then the root and
  dataset files, `--config FILE`, environment and the command line,
  later ones winning). Beyond the
  options: resource defaults, overrides per task id pattern, `setup`
  lines (modules, environment), the `bx` executable on the nodes,
  `detach`, `lock_wait` and image cache.
* **Fixed in the plan**: tasks, dependencies, the resources stages
  declare (`PlanTask.resources`) and those datasets override
  (`PlanTask.overrides`). **Chosen at percolate time**: backend,
  profile, runtime, limits, overrides, path map and staging (neither
  is in the signature). Precedence (`resolve_resources`): stage
  declaration < profile < dataset overrides < command line.
* **Local**: the pool of `actions.engine` (`LocalExecutor.submit`, as
  it is); each worker runs one task (`run_task`: a plan and a task id,
  nothing else is pickled) and percolate holds a task until the tasks
  in its `after` are over; a task counts `cpus` slots of `--jobs`.
  A task that needs more CPUs than `--jobs` could never start:
  percolate refuses the plan before anything runs, naming the task,
  its stage and both numbers (lower `--cpus` or raise `--jobs`).
* **Schedulers**: percolate creates and submits the jobs
  (`make_jobs`, `submit_jobs`). The payload of a job is plain data: a
  batch script that runs `bx percolate PLAN --task <key>`, or for an
  array `--array <job> --index <n>`. Backends are native templates
  (`Scheduler`: `script`, `submit_command` with `sbatch --parsable` or
  `qsub`, `query`, `cancel_command`) for SLURM, SGE and PBS.
* **Job dependencies wait for the end of the upstream job, not for its
  success** (`Job.after_any`): tasks re-check their requirements when
  they start, and a "must succeed" dependency on an array would leave
  every dependent queued forever after one failed element. A job only
  gets a must-succeed dependency (`Job.after`) in two cases: on a
  whole job, when each of its tasks requires **every** task of that
  job (`need="all"`; a required input between two single tasks); or
  element-wise on an aligned array, when element `n` requires element
  `n` (a required unit-to-unit input). A dependency of either shape
  that does not have to succeed is `Job.after_any`. What each
  scheduler gets (`submit_command` receives the four kinds apart:
  `any`, `ok`, `pairwise_any`, `pairwise_ok`):

  | | `any` | `ok` | `pairwise_any` | `pairwise_ok` |
  |---|---|---|---|---|
  | SLURM | `afterany` | `afterok`, with `--kill-on-invalid-dep=yes` | whole array, `afterany` (SLURM has no element-wise form that ignores failure) | `aftercorr`, with `--kill-on-invalid-dep=yes` |
  | SGE | `-hold_jid` | `-hold_jid`, the task checks | `-hold_jid_ad` | `-hold_jid_ad`, the task checks |
  | PBS | `depend=afterany` | `depend=afterok` between single jobs; arrays: `afterany` | whole array, `afterany` | whole array, `afterany` |

  A job that the scheduler drops because its dependency can no longer
  be met leaves a `pending` record, which reconciliation settles from
  the upstream records (above).
* **No submitit**: its value is pickling callables and fetching their
  results; jobs here are command lines and results are task records.
  It also only covers SLURM well. Dask and Ray are not backends.
* **Arrays**: tasks of one stage with equal resources form one array,
  split at `--max-array`. Element-wise dependencies (`Job.pairwise`,
  SLURM `aftercorr`) are only used between arrays that `make_jobs`
  built together from one ordered list of scopes and split at the same
  places; equal lengths are not enough. Anything else, and schedulers
  without them, wait for the whole array.
* **`--write-jobs DIR`** (`write_jobs`) submits nothing: it writes the
  batch scripts, `manifest.json` and a `submit.sh` that submits them
  in order, feeds captured job ids into the dependencies and logs them
  in `submitted.tsv`. Tasks write their own records when they run, so
  `--status` works after a submission by hand. `submit_jobs` is the
  same, run by percolate, which also writes `pending` records with
  the job ids.
* Scheduler dependencies only order the jobs; correctness comes from
  tasks re-checking their requirements when they start.
* **Path translation**: login node, compute nodes and containers may
  mount the same data elsewhere. A plan holds no path but roots
  (`Plan.home`, `PlanDataset.root`, next to the reference and the
  dataset id); everything else is relative to a root. A profile
  carries an ordered path map (`[[profiles.<name>.paths]]` with `from`
  and `to`; `--path-map`), applied (`translate`) when job scripts are
  written (plan file, config file, files named by options) and when a
  job reads the plan. `resolve_roots` then checks that each translated
  root exists and that its manifest has the dataset id of the plan
  (decided: a UUID that `ensure_state` writes once in the manifest; a
  dataset without one, made earlier, is accepted with a warning), and
  fails naming the root and the map otherwise. Lock files and signatures use
  dataset-relative paths, so they do not depend on the mount point.
* **Staging** (`grind/staging.py`; grind tasks only, decided: roast
  ignores `--stage` with a warning): `--stage none` (default) runs in
  place. With `inputs` or `all`, the task resolves
  its inputs and computes its signature from the originals, then
  copies them (`stage_in`: the raw query and upstream outputs of each
  `Requirement`, with inherited metadata) into a minimal tree under
  scratch that mirrors dataset-relative paths, holding read locks only
  while copying, and gives the tool the scratch paths. With `all`,
  commands also write under scratch and `stage_out` commits what they
  wrote through the action layer (declared files through `File` under
  exclusive locks, renamed into place; claimed folders through
  `CommitTree`, below; never a raw copy), so locks and recorded
  outputs stay correct; actions that already write through
  `File` write to the dataset directly. Scratch (`--scratch`, else
  `$SLURM_TMPDIR`, `$TMPDIR`, `$TMP`) is removed afterwards, unless
  the task failed and `--keep-scratch-on-failure` is set. Containers
  get the staged folders bound in place of the originals, at the same
  paths inside. For a BIDS App, stage-in builds a minimal BIDS dataset
  (`dataset_description.json` and the participant's selected files),
  which becomes its `bids_dir`.
* Engine changes of step 7, all additive and stage-agnostic
  (`actions/` imports neither `percolate/`, `grind/` nor `roast/`): a
  signature given by the shard; input signatures hashed on relative
  paths (`_signature` hashes `str(path)` today: on translated roots no
  roast shard would ever be skipped). An input is hashed relative to
  the first root that contains it, with the name of that root: the
  dataset (`ctx.root`), the source folder (`ctx.source`, which a
  `LocalSource` or `--source` may put outside the dataset), the sites
  parent; an input under none of them keeps its absolute path, and
  its shard is then only skipped where that path is the same. This
  changes every signature: `_SIGNATURE_VERSION` is bumped. Also: a
  `CommitTree` action (below); extra record fields merged
  into the existing record (`Shard(record=)`, `update_task_state`);
  the `waiting` status; a scope filter on top-level shards (roast
  tasks); an `Adopt` action (below); named run locks with their own
  records and a liveness hook (below). Outside `actions/`: a
  `collection` layout kind in `bids/layout.py` (below). No
  change to the pool, to `submit` or to how shards are collected.

### Locks

* **D** (§6): one run-lock domain per dataset *is* too coarse. Grind
  tasks read BIDS data only, never `sourcedata/`, and run for hours on
  other nodes: with the `<state>/run` lock, composting source data
  would wait for days, and a detached submitter cannot hold a lock for
  its jobs (locks belong to processes).
* So grind uses a second lock file, `<state>/grind`, with the same
  mechanism, `run_lock(..., name="grind")`: held **shared** by the
  process that plans (a local run: until it ends) and by each task
  while it runs, with the `lock_wait` of the profile;
  **exclusive** for a compost whose plan deletes BIDS data or anything
  under `derivatives/`. A compost of `sourcedata/` only does not take
  it. Grind never takes `<state>/run`; roast and harvest never take
  `<state>/grind` (a roast that rewrites an input is caught by the
  signature, and files are replaced atomically under `File` locks).
  Order: `run` before `grind`, parents before sites. Queued jobs hold
  nothing: they re-check their inputs when they start.
* **Records per lock** (step 7, `actions/runlock.py`): today every
  holder writes `<state>/runs/<host>-<pid>.json` and an exclusive
  `<state>/run` refuses while any live record exists, so grind records
  would block a compost of `sourcedata/`. Each lock name gets its own
  records folder (`run`: `<state>/runs/`, unchanged; `grind`:
  `<state>/runs-grind/`, with the task id and job), and
  `read_records`/`_check_records` only read those of the lock being
  taken. `_held` is keyed by (state, name); `held_states` and
  `hold_shared` carry (state, name) pairs, so pool workers take the
  locks their parent holds, not always `<state>/run`.
* **Stale grind records**: a job killed by its scheduler (walltime,
  memory) leaves its record in `runs-grind/`, on another host, which
  would block compost until `--ignore-runs`. Grind records carry the
  plan, the task key and the job id, and the record check of an
  exclusive lock takes a liveness hook (`run_lock(..., alive=)`, step
  7; `actions/` imports no scheduler). A record is stale, and removed,
  only when the scheduler says its job is over (same host: when its
  process is dead), or when the task record names the **same** job id
  and is final. A final task record alone proves nothing: a job that
  runs a task again (`--redo`, `--retry`) writes its run record before
  it sets the task `running`, while the task record still shows the
  job before it; and a record whose job id differs from the task
  record's may be that new job, so it is left to the scheduler check.
  A local percolate (and each of its pool workers) writes one record
  per process, with the plan and no task or job: it covers every task
  the process runs, and is live while its pid is, on its host; from
  another host it cannot be checked and is kept. `plan_status`
  reconciliation removes stale records too. Where nothing can be
  asked, the message names `bx percolate <plan> --status`.
* **`Dataset.run`**: `LOCKS` (`datasets/base.py`) maps a command to a
  lock name and mode: `"grind": ("grind", "shared")`; the other
  commands keep the `run` lock. `Dataset.run` passes the name to
  `run_lock` over `lock_states(layout)` unchanged (parent shared first,
  then the dataset and its sites), so `bx <ds> grind` never takes
  `<state>/run`. Compost takes `("grind", "exclusive")` itself, after
  planning, when its plan needs it. `grind_collection` takes the locks
  of every dataset the same way, datasets sorted.
* **Tasks** hold `<state>/grind` shared in every dataset whose data or
  derivatives they read (`GrindPlanner.locks`, `GrindContext.locks`):
  their
  own dataset (and its sites parent) for unit tasks; for a group task
  the home and each site or each dataset of the collection, parents
  before sites.
* A running task holds an **exclusive** `FileLock` on
  `<state>/tasks/<id>.run` (fail at once: the unit is already running
  elsewhere; the record itself is locked only while updated), then
  writes its outputs through `File` (exclusive per file, renamed into
  place). Tools that write directly (BIDS Apps) are covered by the unit
  lock and a claim on their output folder.

### Failures

* A failed task is recorded (`failed`, `error`) and the run goes on.
* A requirement with `need="all"` blocks its task when any upstream
  unit failed or is missing; "any" (default) or a count runs it on the
  units that succeeded: `Work.members` and `Work.failed` list both,
  and the record keeps the members in `requires`.
* A blocked task is recorded `skipped`; its dependents follow the same
  rule. `GrindReport` gives counts per stage and the failure list
  (also in the manifest run entry); the exit status is non-zero if
  anything failed. Failed and skipped tasks are retried by the next run.

### BIDS Apps (`grind/bidsapp.py`)

`BidsAppPipeline` wraps any BIDS App: one `participant` stage (level
`subject`, or `session` when the app has a session flag) that runs
`<app> <bids_dir> <out_dir> participant --participant_label <sub>
[args]` in the app's container, and an optional `group` stage (level
`dataset`: an app takes one `bids_dir`). `bids_dir` is `layout.raw`
(read-only mount). Each participant task runs with **its own
`out_dir`** (scratch under `--stage all`, else a folder of the task
under `<state>/work/`), never the derivative root: concurrent apps
would race on `dataset_description.json`, `logs/` and shared
reference data, and overwrite grind's provenance. Outputs cannot be
listed beforehand: the stage is one **claim action** on the `claims`
templates
(default `sub-{sub}/` and `sub-{sub}.html`; with a session flag
`sub-{sub}/ses-{ses}/` only). `Pipeline.validate` refuses a claim that
does not use every entity of the level of its stage: session tasks
would overwrite each other's `sub-{sub}/`. An app that writes
per-subject files whatever the session runs at the subject level.
Once the app has exited, the claim yields one `CommitTree` action per
claimed path found in its `out_dir` (step 7, `actions/`), which
commits it to the derivative under an exclusive lock on that path:
one rename of the folder when `out_dir` is on the filesystem of the
derivative (`<state>/work/`), else a copy of the tree into a
temporary sibling, renamed into place. Either way symbolic links are
recreated as links (never followed; a link that leaves the folder is
kept and reported) and empty folders are kept, which per-file writes
would lose and FreeSurfer subjects need. The claimed path is the
recorded output; a claim that commits nothing is an error (the engine
alone would count it "empty"). What else the app wrote is handled by
kind: `dataset_description.json` is not committed to the derivative
but saved as `<state>/grind/<derivative name>/descriptions/<unit
label>.json` (through `File`), where the `finalize` task reads the
copies after the apps to write the description: `GeneratedBy` from
grind, plus the fields that the app's copies add;
`logs/` goes to `logs/<unit label>/`; paths listed in
`BidsAppPipeline.shared` (reference data that every participant
writes alike, e.g. `sourcedata/freesurfer/fsaverage/`) are committed
once, under an exclusive lock, first writer wins; anything else stays
in `out_dir`, is reported and is removed with it. The `group` stage
is one task per dataset and writes to the derivative root. A
`CommandStage` whose command writes a claimed folder in place
(`--stage none`) yields an `Adopt` action per claimed path instead
(step 7, `actions/`): it writes nothing, fails if the path is
missing, and declares it as an output. Selection is
by subject (and session). Finer filters ("which T1w") go through
staging, which gives the app a minimal BIDS dataset with only the
selected files (above), or through the app's own filter file when
`BidsAppConfig.bids_filter` is set; with neither they are refused
(decided), with a message that names `--stage inputs`.

### Containers (`grind/containers.py`)

`Container` (image reference, digest, environment); `ContainerRuntime`
(`pull`, `command(container, argv, mounts=, env=, workdir=)`) with
runtimes `docker` (local default), `apptainer` (HPC; images converted
once into a cache) and `none` (tools installed on the host), chosen by
the profile. Mounts (`Mount`) derive from the translated roots, or
from the staged folders in their place; raw data is mounted read-only,
the derivative and scratch folders read-write; containers run as the calling user. The image
reference is part of the signature; the registry digest (`inspect`, `pull`) is
recorded, compared when known, and written in `GeneratedBy`. Python stages run
in the job's own environment (brainspresso must be importable there).

### Dataset overrides (`grind/overrides.py`)

`GrindOverrides` is data that a `Dataset` may declare as its `grind`
attribute: `exclude_sub`, `exclude` (globs never used as inputs),
`inputs` (`{requirement name or suffix: Query}` that narrows a
requirement, i.e. "which T1w"), `species`, `template`, `config`
(`{pipeline: {field: value}}`) and `resources`. The same fields may
come from `[<name>.grind]` and
`[<name>.grind.<pipeline>]` sections (`[abide1.grind.fs]`) of
the config file (separate PR), which win over the declaration. They apply in `bx <ds>
grind` and per dataset in a cross-dataset run, and enter the signature
through the effective config and the resolved inputs.

### Commands, datasets and the index (`grind/run.py`, `grind/index.py`)

* `bx <ds> grind <pipeline>` (`grind_dataset`; a builder in
  `register.COMMANDS`): selection options, the options of the
  pipeline's config (generated from its fields, over the sections of
  the config file, separate PR, which owns `--config`: there is no
  second config option), the execution options, `--redo`, `--if-stale`, `--variant`, `--with`, `--plan`,
  `--detach`, `--dry-run` (prints the plan; pulls nothing).
* **D** (§6): a sites layout is ground site by site
  (`layout.datasets()`): session, subject and dataset units, state and
  `derivatives/<pipeline>/` belong to each site; `group` units belong
  to the parent, which acts as the home of a small collection.
* `bx grind <pipeline> --datasets REF... --where EXPR...`
  (`grind_collection`) makes **one** plan over all datasets. Per-dataset
  tasks keep their ids and state in their dataset (a later `bx <ds>
  grind` sees them done); `group` tasks and outputs live in the
  **home**: `<root>/derivatives/<pipeline>/` with state in
  `<root>/.brainspresso/` (manifest `"layout": "collection"`).
  `bids/layout.py` does not know that kind today: `Layout.detect`
  would ignore it, find datasets below `<root>` and return a
  `SitesLayout`, and every dataset command would then lock `<root>` as
  a sites parent. Step 7 adds a `collection` kind (`CollectionLayout`:
  `derivatives`, `state`, no raw data, `datasets()` empty), read by
  `_from_manifest`, never guessed from the tree, and not a sites
  layout, so `Dataset.lock_states` takes no parent lock for it. The
  state stays at `<root>/.brainspresso/` rather than moving elsewhere:
  plans (`<root>/.brainspresso/plans/`) and the config file (separate
  PR) live there anyway, so that folder must not read as a sites
  parent in any case (settled in #24: a `.brainspresso/` folder without
  a state entry, e.g. one that only holds the config file, is neither a
  state folder nor a sites parent, `actions.locks.is_state_folder`,
  `bids.layout.is_sites_parent`; a `collection` manifest is read by
  `_from_manifest`).
* **D** (§6): a dataset reference (`DatasetRef`) is
  `<name>[/<argument>...][/<site>]`, case-insensitive: the
  dataset's CLI name (`ixi`, `abide1`, `openneuro`, `fcon1000`: the
  catalog key, also used for the sections of the config file, separate
  PR `claude/feat/config-file`), then the dataset's positional
  `arguments`, then at most one site (`openneuro/ds000224`,
  `abide1/NYU`). `*` globs match what is on disk (`openneuro/*`); a path names a BIDS dataset outside the
  catalog. The reference is the `dataset` of units, records and the
  index.
* The index (`build_index`): one row per subject (and session) on
  disk, with `dataset`, `participant_id`, `session_id` and the columns
  of each `participants.tsv`/`sessions.tsv`. `--where` takes
  `<column> <op> <value>` conditions (`== != < <= > >= in ~`), ANDed;
  a missing value never matches.

### Provenance (`grind/provenance.py`)

* `<DS>/derivatives/<pipeline>/dataset_description.json`, written when
  the run is planned and completed by `finalize`: `DatasetType`
  "derivative", `GeneratedBy` (the pipeline: `Name`, `Version`,
  `CodeURL`, `Container {Type, Tag, URI}`; then brainspresso), and
  `SourceDatasets`: the raw dataset (`DerivativeLayout.source_url`)
  and the derivative of each required pipeline.
* The home of a cross-dataset run lists every input dataset in
  `SourceDatasets` (relative URL, DOI when known).
* The effective config is saved once per signature under
  `<state>/grind/<pipeline>/` and named in the manifest run entry.
  Stages written in Python add `Sources` (BIDS URIs) to sidecars.

### What the ports (step 5) must and must not assume

Must: write valid BIDS at `layout.raw` through `Layout` and `File`
(atomic writes); `participant_id` with `sub-`, a sessions table when
there are sessions, `age`/`sex` in BIDS form where known; keep task ids
under `roast/` (`grind/` belongs to grind).

Must not: take or expect a lock on behalf of grind, or assume grind
holds `<state>/run`; add `grind` to `Dataset.commands`, define a
`grind` method or import `brainspresso.grind` (except to declare
`grind = GrindOverrides(...)`, optional, data only); name a roasted
derivative after a pipeline (`derivatives/<provider-specific name>/`);
assume one state folder per run, numeric labels, that every subject has
sessions, or that `Shard` keeps exactly today's arguments (keywords
will be added); yield subject shards without `id` and `unit` (use
`subject_shards`), or make them depend on outputs of the top-level
roaster's own actions (a roast task runs one shard alone); read or write `derivatives/<pipeline>/` of a
grind pipeline.

### Decisions (owner) and open questions

Decided, and built into the text above and the stubs: `--if-stale
error` by default, recorded in the plan; the task record is the only
done marker; the second lock file `<state>/grind`, which a compost of
BIDS data waits for; `dataset` and `group` both stay levels; `--where`
uses raw column names (a harmonised set may be added later, as new
columns); output templates are fixed per pipeline; a BIDS App with a
file-level selection needs staging or its filter file, else it is
refused; foreign outputs are never adopted; required pipelines are
read in their unnamed variant unless `--with`; PyYAML is a core
dependency; `bx percolate` alone lists the plans of the dataset of the
current folder; a plan of another brainspresso version runs with a
warning; local roast keeps its single engine run; pipeline options
come from the config file and generated options, with no second
`--config`; staging is for grind; datasets get a UUID in their
manifest; SPM runs as compiled standalone SPM in a container;
`--wait`/`--detach` and `--status --watch` as above.

The run-lock option becomes `--lock-wait SECONDS` (profile field
`lock_wait`); `--wait SECONDS` stays as a deprecated alias **only** on
harvest and compost, which have no execution options. On roast and
grind, `--wait`/`--detach` is only the execution flag: it takes no
value. **Breaking change**: roast gets no alias, so `bx <ds> roast
--wait 600` is an error (the command line parser suggests
`--lock-wait`); use `bx <ds> roast --lock-wait 600`. The "dataset is in
use" message of `RunLocked` names `--lock-wait`. The rename is done in
the config PR (#24).

Open: none.

## 8. Implementation steps

Each step lands as commits on the refactor branch with its tests green.

| # | Step | Tier | Status |
|---|------|------|--------|
| 1 | Characterization tests for roasts without tests (COBRE, OASIS-I/II/III, ABIDE-II, ABIDE-I nitrc); known bugs as strict xfail | Low-Effort Opus | done (300 passed, 16 xfailed) |
| 2a | `Selection`: modality-agnostic companions, directory formats, generic entities, per-path `keeps` | High-Effort Opus | done (333 passed) |
| 2b-i | Manifest/state schema; `Layout` (study / flat / sites, sub-layouts, `relative`, detection); `--layout`; every writer of `rawdata/` (roasters, compost, harvest, INDI) goes through `Layout`; `rawdata/` removed | High-Effort Opus | done (421 passed, 32 xfailed: the 16 known bugs, under both layouts) |
| 2b-ii | Runner + action outputs/claims/kind/tag + shards; tables via `.brainspresso/orig` + trim + `finalize`; pilot ports UNC-Wisconsin, IXI, OASIS-III | High-Effort Opus, Fable review | done (461 passed, 28 xfailed: OASIS-III sessions name and exclude-keys fixed) |
| 2b-ii-fix | Review fixes: readers take no lock (shared and read-only sources); tables use `different` under `skip`; every shard runs in the pool (nested ones handed back), every `finalize` runs; pool failures fall back to the main process, common steps in a `finally`, run `status`; key classification (`key_of`) instead of a union; kinds (`meta` for bval/bvec, mixed kinds rejected, `Fail` never hidden), `staging`, category folders; claims yield actions only (lists of folders, "empty"); task state per shard, progress from it, input-signature skip, `submit` protocol; `ctx.source`; port helpers | High-Effort Opus | done (511 passed, 28 xfailed) |
| 2b-iv | Actions core / roast layer split (`actions/engine.py` with an acceptance `Policy`, `roast/`, `bids/kinds.py`), RW locks (`actions/locks.py`: shared readers, exclusive writers, lock files in `.brainspresso/locks/`, timeouts), docstrings (pydocstyle, numpy convention, on `actions/`, `roast/`, `bids/`) | High-Effort Opus | done (608 passed, 2 skipped, 28 xfailed, with step 3 merged) |
| 2c | Dataset module names match the stage names (`download.py` → `harvest.py`, `bidsify.py` → `roast.py`); temporary re-exports of the 2b-iv split removed | Low-Effort Opus | done |
| 2b-iii | Hybrid placement for hosted-BIDS sources; pilot on one INDI project and OpenNeuro | High-Effort Opus | done (§4; pilots OpenNeuro and SALD, every INDI project ported; fill-in sidecar hook; 1459 passed, 2 skipped, 28 xfailed) |
| 3 | Sources: `RemoteEntry`, `provides`/`roaster`/`fetch`, per-key defaults, `LocalSource`, label mapping, credentials; drop request-option shim | High-Effort Opus | done (536 passed, 28 xfailed; every harvest on sources, ABIDE-II S3 opt-in only, see §4) |
| 4 | `Dataset` + `register` (absorbs INDI `Project`, `add_compost`); shared option groups; catalog; `--layout sites:<kind>`; run lock | High-Effort Opus | done (913 passed, 2 skipped, 28 xfailed, after merging #18; §6) |
| 4p | Dataset packages: PEP 8 lower-case names grouped by collection (`datasets/indi/`, `oasis/`, `adni/`, ...), one subpackage per INDI project; no behaviour change (CLI names, config sections and dataset folders kept); INDI sharing category as `Dataset.indi_category` | Low-Effort Opus | done (Conventions, §8) |
| 4g | Grind contract written down (pipelines, stages, state, submit protocol), doc + interfaces only, so that ports do not bake in assumptions | Fable plan |done (§7 rewritten as the contract; stubs in `brainspresso/grind/` and `brainspresso/percolate/`, nothing implemented; `tests/test_grind_contract.py`; 1051 passed, 2 skipped, 28 xfailed) |
| 5 | Port remaining datasets one by one; fix known bugs | Low-Effort Opus each | in progress: COBRE done (`participant_id` fixed; 1532 passed, 2 skipped, 26 xfailed); OASIS-I ported (one shard per disc, `Dataset.roast_options` for `--discs`, its 5 known bugs fixed; with COBRE: 1580 passed, 2 skipped, 16 xfailed); ABIDE-I done (nitrc/s3 and xnat roasters; `participant_id`, MaxMun phenotypes, UCLA `acq-hires_T2w`, the XNAT bugs fixed; with OASIS-I and #35: 1773 passed, 2 skipped, 12 xfailed); OASIS-II ported (one shard per part, `--parts` through `roast_options`, its known bug and the legacy bugs found while porting fixed; with ABIDE-I: 1859 passed, 2 skipped, 10 xfailed); Bullitt ported (characterization tests first, one shard per subject folder, the legacy bugs found while porting fixed; 1954 passed, 2 skipped, 10 xfailed); ABIDE-II ported (one shard per NITRC tarball, a session's images spooled until its runs are known, ABIDE helpers shared with ABIDE-I, phenotype tables trimmed, its 5 known bugs and the suspected one fixed; with Bullitt: 2082 passed, 2 skipped, no xfail left) |
| 6 | Tabular helpers, converter registry, archive helpers | Low-Effort Opus | done: PR 0 [#42](https://github.com/brainspresso/brainspresso/pull/42) (golden-output harness `scripts/golden.py`, baseline in `tests/golden/`, checked by `tests/test_golden.py`; dead helpers removed); PR A [#44](https://github.com/brainspresso/brainspresso/pull/44) (archive helpers `roast/archives.py`, `archive_shards`, `ExtractMembers` drops unsafe members); PR B [#45](https://github.com/brainspresso/brainspresso/pull/45) (table helpers `roast/tables.py` and `roast.attempt`; every roaster's tables migrated); PR C [#47](https://github.com/brainspresso/brainspresso/pull/47) (converter package `convert/`, sidecar helpers `roast/sidecars.py`); PR D [#48](https://github.com/brainspresso/brainspresso/pull/48) (scaffolding: `roast.python_api` for every ported `roast()`, `named_keys`, `missing_input`, `RoastContext.wants_any`, `freesurfer/archive.py`); golden outputs unchanged by A to D except where the PRs list it |
| 7 | Grind implementation: local backend, plans and `percolate`, one BIDS-App pipeline, scheduler scripts; then SPM Segment from `wiip-grind` | High-Effort Opus | |
| CI | BIDS-validator check of roasted fixtures in both layouts | Low-Effort Opus | done (`.github/workflows/bids-validator.yaml`, `tests/validate_bids.py`: bids-validator 3.0.2 with the BIDS 1.11.2 schema; 11 fixtures × 2 layouts, raw, study and derivative datasets; 116 known errors in `tests/bids_validator_known.json`, to fix in separate PRs; a new error fails the job) |

### Conventions

* Docstrings: every public module, class, function and method has one,
  numpy style: a one-line summary (imperative, or a noun phrase for
  properties), a blank line, then the description; `Parameters`,
  `Returns`, `Yields`, `Raises` sections for the important API and for
  functions with several arguments (arguments are at least briefly
  explained everywhere). Constructor arguments go in the class
  docstring (or in `__init__`'s, after a summary line).
* Enforced by `ruff check .` (pydocstyle `D` rules, `convention =
  "numpy"`) in `brainspresso/actions/`, `brainspresso/roast/`,
  `brainspresso/bids/` (step 2b-iv), `brainspresso/sources/` and
  `brainspresso/download/` (step 3), `brainspresso/grind/` and
  `brainspresso/percolate/` (step 4g); other packages are exempt through
  one negated `per-file-ignores` pattern in `pyproject.toml`
  (`!brainspresso/{actions,bids,download,grind,percolate,roast,sources}/**`
  and the ported modules and datasets, `datasets/indi/cobre/**`,
  `datasets/oasis/i/**`, `datasets/oasis/ii/**`, `datasets/bullitt/**`
  and `datasets/indi/abide/**` (ABIDE-I, ABIDE-II and their shared
  helpers) in step 5, `convert/**`, `freesurfer/actions.py` and
  `freesurfer/archive.py` in step 6;
  two negated patterns would exempt every file).
  Extend it as datasets and
  modules are ported (step 5), one package at a time.
* Dataset packages (step 4p): lower-case PEP 8 names, grouped by
  collection, with the modules shared by every dataset (`base.py`,
  `options.py`, `register.py`, `catalog.py`, `compost.py`) at
  `datasets/`:

  ```
  datasets/
    indi/        INDI: the shared engine of the s3://fcp-indi projects
                 (engine.py, harvest.py, dataset.py), then
      fcon1000/ slim/ sald/ nki_rs/ mpi_lemon/ hbn/ natview/ acpi/ simon/
                 one subpackage per project: dataset.py (its Project and
                 catalog entry), templates/ (curated files, _fill.json)
      abide/i/ abide/ii/ adhd200/ corr/ cobre/
    oasis/i/ oasis/ii/ oasis/iii/
    adni/i/
    ixi/ bullitt/ unc_wisconsin/ gsp/ openneuro/ nsd/
  ```

  Templates sit in `templates/` next to the module that uses them
  (`Path(__file__).parent`; INDI: `Project.template_dir`, next to the
  module that defines the project), and ship as package data
  (`templates/**` of every package, `setup.cfg`). Package names are
  not user-facing: CLI names (`bx abide1`), config sections
  (`[abide1.roast]`) and dataset folders (`ABIDE-1/`) are the
  `Dataset` declarations. INDI's sharing category
  (`fcon_1000.projects.nitrc.org/indi/{retro,pro,enhanced}/`) is
  metadata (`Dataset.indi_category`, `Project.category`, shown by
  `info`), not a folder.
* Ports (step 5, COBRE, ABIDE-I and later): the roaster is declared on each
  source (`Source(roaster=)`); sources whose files share one layout
  share one roaster (ABIDE-I s3 and nitrc), so that `roast --source`
  exists only where the layouts differ. The module has a `roast(root,
  *, sub=, exclude_sub=, **options)` Python API whose subjects go
  through `subject_labels(values, width)`, as on the command line. Keys a roaster must
  tell apart are sibling leaves of a `KeyAliases`, never a group and its
  only leaf (a group expands to its leaves: ABIDE-I `fs`/`fs-all`). A
  missing input that the selection needs is a counted `Fail` (one per
  missing file, not one per output it would feed; for optional inputs
  such as derivatives, only when `--keys` names them, as OASIS-I discs
  and ABIDE-I FreeSurfer archives; otherwise an info line); a missing
  sidecar
  template is one only when sidecars are written; tables are written
  complete to `<state>/orig/` (participants) with `n/a` for missing
  values, `participant_id` with its `sub-` prefix, blank rows skipped and
  bad rows skipped with a warning.
* `--if-exists skip` is pure (r43): a roast or harvest under the
  default never changes a file that exists, says nothing about it, and
  a roaster need not do anything for it (the roast policy sets the
  `IfExists` of its actions). The only exceptions are derived tables
  (pristine copies and the tables trimmed from them, hosted field maps'
  `IntendedFor`, the merged tables of a sites parent) and the pristine
  copies and generated bases of hosted datasets. Refreshing files that
  exist is `--if-exists update` (roast: keeps edits) or `different`
  (replaces edits). A roaster passes `ifexists=` on a sidecar only for
  a reason it documents, which takes the file out of the tracked files.
* Imports are at the top level of modules (ruff `PLC0415`, step 4). A
  local import is kept only for an optional dependency, a genuine
  import cycle that moving code cannot break, or the start-up time of
  `bx --help` (the catalog and the CLI import one dataset), with
  `# noqa: PLC0415` and the reason (`# lazy: optional dependency`).
  Tests written before step 4 are exempt.
* Golden outputs (step 6): `scripts/golden.py` roasts the fixture of
  every ported roaster (the `make_source` helpers of its roast tests,
  or its fake server) with `bx <dataset> roast`, in both layouts and
  with fixed option sets (default, `--sidecars only`, `--keys meta`,
  `--keys` of a few image keys, `--keys` of every key, a roast and its
  re-run), and records the files (SHA-256), the task records (with a
  normalised input signature), the manifest, and per roast its exit
  status, report and warnings, in `tests/golden/<dataset>.json`.
  Machine-specific parts are normalised (paths, gzip content hashed
  decompressed, timestamps and run ids dropped; the module docstring
  lists them). `tests/test_golden.py` checks a reduced matrix
  (`golden.CI_MATRIX`) in every test run. A change that is meant to
  change outputs regenerates the baseline explicitly (`python
  scripts/golden.py record`, for every dataset, which also drops stale
  entries, or `--datasets`, `--layouts`, `--cases` to replace only some
  entries, `--prune` to drop the others), commits it,
  and pastes `python scripts/golden.py diff` (the baseline at `HEAD`,
  or `--base REV`, against the working tree) in the pull request;
  `python scripts/golden.py check` prints the same list without
  recording, `--work DIR` keeps the roasted datasets for `diff -r`.
  A new roaster, or a new fixture builder, gets an entry in
  `golden.FIXTURES`.
* Wording: the stage is "roast" (roasters); "bidsify" only survives in
  the names of pre-existing helpers (`freesurfer.bidsify`).
* Layering: `actions/` (stage-agnostic) imports neither `bids/`,
  `roast/`, `percolate/` nor `grind/`; `percolate/` (plans, execution,
  stage-agnostic) builds on `actions/` and `bids/` and imports neither
  `roast/` nor `grind/`; `roast/` and `grind/` build on all three;
  BIDS knowledge lives in `bids/`.
* Platforms: Linux, macOS and Windows (CI runs the tests on all three).
  No `fcntl`, `os.pread`/`pwrite`, `os.getuid`, `os.kill` probe or
  signal without a portable path or an explicit guard; replace files
  with `os.replace` (`os.rename` fails onto an existing file on
  Windows, and a folder in the way raises `PermissionError` there, not
  `IsADirectoryError`); path keys (lock files, task ids) are POSIX
  strings (`as_posix()`), never `os.sep`-joined, and archive members
  are `PurePosixPath`s; text files are read and written as UTF-8, and
  written with "\n" line endings (`File` does so by default; update
  modes, `+`, translate no line ending either way; TSV rows end with
  "\n", not the "\r\n" of `csv`, and a field with a line break is
  refused), so outputs are
  byte-identical on every platform; `.gitattributes` checks text files
  out with LF everywhere (`* text=auto eol=lf`), since templates are
  copied byte for byte; listings that become inputs, actions or records
  are sorted with `utils.path.sorted_paths` (POSIX order: `sorted` of
  Windows paths ignores case). A test is skipped on
  Windows (`skipif(sys.platform == "win32", reason=...)`) only for a
  feature the platform lacks (POSIX permissions, symbolic links
  without privileges), never to hide a bug.

### Known bugs to fix while porting (step 5)

Each one has a strict `xfail` test in `tests/test_roast_*.py`, so it shows
up as an XPASS failure once fixed (then drop the marker).

* ~~ABIDE-II `_make_raw`: `return` instead of `continue` in the member
  loop.~~
* ~~ABIDE-II `_run`: `rawkeys` built from `allleaves`, ignoring `keys`~~
  (~~same pattern in `indi/abide/i/bidsifier_xnat.py`~~: there the
  derivative leaves were removed with `lower_keys` of the generic tree,
  so `proc-min`, `qa-man` and `qa-pcp` each converted the rest scans
  again; gone with the port, step 5, which selects by output).
* ~~ABIDE-II participants mapper: stray backtick in `CURRENT_MED_STATUS`.~~
* ~~ABIDE-II `make_participants` reads ABIDE-I's `Phenotypic_V1_0b.csv`
  (suspected, no xfail).~~ Confirmed (the harvest never fetches it) and
  fixed in the port of ABIDE-II (step 5, `datasets/indi/abide/ii/`;
  xfails removed), which reads `ABIDEII-<SITE>_<n>.csv`, else
  `ABIDEII_Composite_Phenotypic.csv`. Also fixed there: every scan of a
  kind (`anat_1`, `anat_2`...) was written to one name (later ones lost:
  now `run-<n>` on every one of them, decision below); members of another depth, or of `U_MIA` (three `_`
  parts), raised and the `except` of `make_raw` dropped the rest of the
  tarball; the archive was listed (`getmembers`) before being read, a
  second decompression; KKI had no `T1w.json`/`bold.json` template
  (now what its 8- and 32-channel templates share, `common`); the
  `RBSR` mappers set `headers` (ignored: the tables had no columns) and
  their tables `rbsr5`/`rbsr6` did not match the templates
  `rbsr_5`/`rbsr_6`; 20 phenotype data dictionaries were empty files
  (invalid JSON) and README was CoRR's; the phenotype tables were built
  from every `*.csv` (ABIDE-I's file included) and written complete;
  `participant_id` of the phenotype tables lacked `sub-` too; a CSV
  file without one of the columns raised (`list.index`), and each CSV
  file wrote its header row again in the middle of the table; `-9999`
  only, not `-9999.0`, was `n/a`, and a cell with a line break made
  the table fail. Review round 1 of #37: SU and U_MIA have no
  templates (no protocol printout): every image of theirs was a `Fail`,
  so a full roast was always "partial" and both tarballs were read
  again on every run; now their images are written without sidecars,
  with one warning per shard (`sites.NO_TEMPLATES`; a missing template
  of another site stays a `Fail`). Also fixed in that round (shared
  with ABIDE-I): a `"` in a cell failed the whole table
  (`_csv.Error: need to escape`: `utils.io.write_tsv` does not quote):
  ABIDE cells now replace `"` by `'` (warned once per table), so that
  they never need quoting (review round 2: the engine's TSV reader and
  writer, `bids.tables`, stay quote-aware, as other tables are written
  with quotes, `datasets/indi/engine.format_tsv`); an unreadable or invalid
  template override was reported as an unreadable tarball, or escaped
  the shard, now a `Fail` of its sidecar.
* Decision (owner, review of #37): ABIDE-II runs are written only when
  needed. Per subject and session, several scans of a kind (`rest_1`,
  `rest_2`) all carry `run-<n>` (`<n>` the number of the scan folder);
  a single scan of a kind has no run entity. The names are known once
  a session has been read, so its selected images are spooled
  (`.brainspresso/tmp/`) until the next session starts, then moved
  into place (no second decompression). Sessions whose folders come
  apart in a tarball: the later folders are skipped, a `Fail` of the
  session. Under `--if-exists skip`, an image whose name of an earlier
  roast (the runs on disk of its kind and session) exists is not
  spooled; if the tarball changed so that it gets another name, its
  output is a `Fail` naming `--if-exists overwrite`. A spool that
  cannot be written is a `Fail` of its output. Spool folders are named
  after the host and process of their shard
  (`.brainspresso/tmp/abide2-<host>-<pid>-*`); those of dead processes
  of this host (a hard kill) are removed when a roast starts, under its
  run lock (shared: those of live roasts stay).
* ~~ABIDE-I nitrc: phenotype glob misses `phenotypic_MAX_MUN.csv`.~~
  (fixed in its port, step 5)
* ~~`participant_id` without `sub-` prefix: ABIDE-I, ABIDE-II,
  COBRE~~ (fixed in their ports, step 5).
* ~~OASIS-I: missing comma in `PARTICIPANTS_HEADER` (`'handednessage'`);
  `do_tal` looks up members without `.img` (Talairach never written);
  avg/tal `Sources` miss `_` before `run-`; empty xlsx cells written as `''`;
  relabel saved to `dst` instead of the action's path.~~ Fixed in the
  port of OASIS-I (step 5, `datasets/oasis/i/roaster.py`; xfails
  removed). Also fixed there: `fs-all` crashed on the directory members
  of a FreeSurfer disc; a truncated disc aborted the roast; blank
  trailing spreadsheet rows crashed the participants table. The FSL
  segmentation keeps the lookup `{1: 2, 2: 3, 3: 1}` of the legacy
  roaster, which `utils.vol.relabel` reads as `{new: old}`: FAST's
  1 = CSF, 2 = GM, 3 = WM become GM = 1, WM = 2, CSF = 3 (SPM order,
  confirmed on review; the xfail of step 1 expected `{old: new}`),
  described by `derivatives/oasis-processed/space-Talairach_res-1mm_dseg.tsv`.
* ~~FreeSurfer (`freesurfer/bidsify.py`, OASIS-I/III, ABIDE-I XNAT):
  the lookup tables `atlas-AsegDesikanKillian_dseg.tsv` and
  `atlas-Desikan-Killian_dseg.tsv` did not match the `atlas-` of the
  images (`AsegDesikanKilliany`, `DesikanKilliany`), so they did not
  apply by inheritance.~~ Renamed in the review of #32 (tables of an
  earlier roast keep their old names; delete them by hand). OASIS-I
  also listed raw runs 1 to 4 as the `Sources` of every FreeSurfer
  tree (now its `mri/orig/` volumes, else the runs of its image disc),
  and wrote `"Manual": "False"` (a string) in the FSL `dseg` sidecar.
* ~~OASIS-II `_raw_skip_path`: `if skip_subject(id): True` lacks
  `return`.~~ Fixed in the port of OASIS-II (step 5,
  `datasets/oasis/ii/roaster.py`; xfail removed). Also fixed there:
  sessions tables labelled from the `Visit` column while the scans are
  in the folders of the MRI ID (`OAS2_<sub>_MR<n>`, now both `ses-<n>`;
  the visit is a column); `PATHOLOGY_MAP` raised `KeyError` on an
  empty or unknown group (now `n/a`, with a warning); MMSE, CDR and
  other integral cells written as floats (`30.0`, CDR `0.0`: not a
  level of `sessions.json`) and empty cells as `None`; the IDs parsed
  with `int(id.split('_')[-1])` crashed on blank rows and on IDs that
  are not `OAS2_<n>`, and runs `mpr-<n>` with more than one digit
  were misread; a subject missing from the spreadsheet crashed the
  roast of its part; participants were read from visit 1 only (now the
  first visit); `sessions.json`: `Unit` for `Units`, `delay` described
  as the time *to* the first visit.
* ~~Bullitt (`bidsifier.py`, no characterization test before step
  5): `--sidecars only` wrote the derivative images
  (`desc-brain_T1w.nii.gz`, `.tre`) and `--sidecars no` the sidecar of
  the skull-stripped image; the derivative dataset files (`README`,
  `dataset_description.json`, `.bidsignore`) were only written with
  the `meta` key, so `--keys skullstripped vessels` wrote a derivative
  dataset without a description; a missing `sourcedata/` was a
  warning; `participants.tsv` was copied whole (109 rows) whatever was
  roasted; the per-modality error counters of `fixstatus` were one
  global count shown under each modality.~~ Fixed in the port of
  Bullitt (step 5, `datasets/bullitt/roaster.py`; strict xfails of
  the characterization tests removed).
* ~~ABIDE-I XNAT (`bidsifier_xnat.py`), found in step 4 and on #18:
  FreeSurfer archives are looked up with the OASIS-3 pattern
  `OAS3{id:05d}_MR_*`, so `fs`/`fs-all` roasts find nothing; `fixstatus`
  is called without `mod` and with int counters;
  `int(label.split('_')[1])` fails on sample labels; `glob(site + '_*')`
  misses `UCLA1_...`; the `*_{id:05d}` glob misses 7-digit labels.~~
  (all fixed in the port, step 5)
* ~~ABIDE-I NITRC: `acq-hires_T1w.json` (UCLA `anat_2`) is never
  used.~~ (step 5: `sub-<label>_acq-hires_T2w`). Decision (owner, review
  of #33): the template describes a "Matched Bandwidth HiRes" 2D
  spin-echo EPI (`ep_seg_se`, `SliceTiming`, `PhaseEncodingDirection`),
  not a T1w: it is named `acq-hires_T2w` (templates
  `UCLA_{1,2}/acq-hires_T2w.json`, key `T2w` under `anat`, in harvest
  and roast).
* ~~`set(*map(lower_keys, exclude_keys))` raises with more than one
  exclude key: ABIDE-I/II~~ (fixed in OASIS-III, step 2b-ii, with its
  sessions table name; in ABIDE-I/II in step 4, where `--exclude-keys`
  lists their keys).
* IXI DWI (**fixed** on `claude/bugfix/ixi-dwi-volumes`): the bundled
  16-entry table always won over per-subject NITRC tables, and the volume
  count was never checked. `IXI-DTI.tar` has 17 3D members for IXI002
  (no duplicate entries); the old roast's `sub-002_dwi.nii.gz` has 18
  volumes, origin unexplained (being checked by matching volumes to
  members). Now: members de-duplicated, raw DWI = volumes 0..15; the
  canonical 16-entry table is written once as dataset-level
  `dwi.bval`/`dwi.bvec` (BIDS inheritance), and a per-subject
  `bval`/`bvec` only when the subject's NITRC table numerically differs
  from it; volume 16, if it correlates >= 0.95
  with the geometric/arithmetic mean of the DW volumes, goes to
  `derivatives/ixi-scanner/` as `desc-trace`/`desc-powderavg` `_dwimap`
  (key `trace`); any other layout is a counted error. Checked on synthetic
  data only; to validate on real IXI subjects of each site.
* ~~Harvest: ABIDE-II and ABIDE-I xnat use the sync `nitrc_authentifier`
  with aiohttp sessions.~~ Fixed in step 3 (async `NitrcAuth`/`XnatAuth`,
  regression tests with fake login servers in `tests/test_sources.py`).
  Also fixed there: OASIS-I `--discs 12` was never downloaded, OASIS-III
  PET experiments (FDG, PIB, AV45, AV1451) were only harvested with
  `pup`, ABIDE-I xnat sent the XNAT login to the NITRC phenotype URL.
* ~~BIDS validator (r45, 116 known errors on the fixtures): OASIS-I
  `oasis-freesurfer` and `oasis-processed`, OASIS-III
  `oasis-freesurfer` and ABIDE-I xnat `abide-freesurfer` had no
  `dataset_description.json` (so their top-level `atlas-*_dseg.tsv`
  and `space-Talairach_res-1mm_dseg.tsv`, and their `space`/`res`/`desc`
  entities, were read as raw files); the bold sidecars of COBRE,
  ABIDE-I and ABIDE-II had no `TaskName`, COBRE's no
  `RepetitionTime`; `participants.json` declared levels or units that
  the values do not have (ABIDE `sample`, COBRE `icd9_subtype`, IXI
  `dob`/`study_date`); ABIDE-II `phenotype/cbcl_1.5-5` (a `.` in the
  stem).~~ Fixed (r47): the roasters write the derivative descriptions
  (`GeneratedBy`; `SourceDatasets` completed by
  `DerivativeLayout.write_descriptions`), `abide.scans.bold_sidecar`
  adds `TaskName` (the task entity of the name) and the header's
  `RepetitionTime` (ABIDE: no usable TR is a `Fail` of that sidecar;
  COBRE: 2 s, the TR of the COBRE fact sheet quoted in its
  `templates/README`, `DOCUMENTED_TR`, with one warning per roast that
  counts the images), the data dictionaries were corrected, the table
  renamed `cbcl_1p5-5` (the old tables removed by the ABIDE-II roast).
  Still known (`tests/bids_validator_known.json`):
  OASIS-III per-visit phenotype tables have several rows per
  participant, and the BIDS 1.11.2 schema indexes phenotype tables by
  `participant_id` alone (`TSV_INDEX_VALUE_NOT_UNIQUE`), whatever
  `session_id` says; left until the schema indexes `session_id` too.
* FreeSurfer derivatives (OASIS-I, OASIS-III, ABIDE-I xnat), two
  validator warnings left by r47 and by step 6 PR C (metadata, not
  converters): `TSV_ADDITIONAL_COLUMNS_UNDEFINED` (the `hemisphere`
  column of `atlas-{Aseg,AsegDesikanKilliany,DesikanKilliany}_dseg.tsv`
  is described nowhere: a data dictionary `atlas-<X>_dseg.json`, of kind
  "table" so that `--sidecars no` keeps it, inherited by the subject
  images too) and `ATLAS_DESCRIPTION_RECOMMENDED` (no
  `atlas-<X>_description.json` at the root of the derivative, for the
  four atlases; `bids.kinds` would read `description` as a table
  suffix). Both are written by `freesurfer.bidsify.bidsify_toplevel`
  and change the derivative trees of the three roast suites.

## 9. Open questions

* ~~Default layout: `study` or `flat`.~~ Decided: `study`
  (`DEFAULT_LAYOUT`, one constant in `bids/layout.py`).
* ~~Validator/tooling support for `DatasetType: "study"` and `rawbids/`
  (new in BIDS 1.11.2).~~ Checked (CI step): the BIDS validator
  (`jsr:@bids/validator` 3.0.2) accepts `DatasetType: "study"`
  (`--datasetTypes study`), but its bundled schema is BIDS 1.11.1, which
  has no `rawbids/`: a study root then fails (`NOT_INCLUDED`,
  `INVALID_LOCATION` "expected location: /sub-*/" for every file of
  `rawbids/`). With the BIDS 1.11.2 schema (`--schema`, JSR
  `@bids/schema` 2.0.1) `rawbids/`, `derivatives/` and `sourcedata/` are
  opaque and a study root validates (warnings only). `rawbids/` and
  each derivative validate as plain raw and derivative datasets, in
  both layouts; the hosted pristine copies in `sourcedata/` are never
  read (opaque, also at the root of a flat dataset). The CI check pins
  both versions.
* ~~Grind runtime for SPM.~~ Decided: compiled standalone SPM in a
  container (§7).
* ABIDE-II from S3 (planned default for raw data): roast the bucket's
  BIDS-like copy as a hosted-BIDS source (INDI-style project with
  hybrid placement, 2b-iii), or keep the NITRC tarballs as the default.
  The two copies differ (runs, acquisitions, sessions), so a dataset
  harvested from both is not one BIDS dataset. What the S3 route would
  need is listed at the end of §4 (2b-iii).
  Step 5 ported the NITRC roast only (`roast_nitrc`, also the roaster of
  `--source s3`, which reads the tarballs of SU and U_MIA and warns that
  `sourcedata/RawData/` is not roasted); the question stays open.

## 10. Revision log

* r1: initial plan.
* r2: contract review. Selection made modality-agnostic before use (verified:
  an empty selection dropped PET/EEG/MEG companions); action claims and
  multi-output rules; sequential runner with shard-level parallelism;
  tables via `.brainspresso/orig`; per-key sources with `fetch` and
  `LocalSource`; hybrid placement classified by "may be repaired"; layout
  sub-layouts, `relative`, sites as composition; grind stages, done-markers,
  resources in the submit protocol, per-task state; step order revised.
* r3: step 2b-i. Layout API as implemented (`resolve`, `original`,
  `bids`, `datasets`, `resolve_layout`), manifest schema 1 and per-task
  state format; INDI `--layout merged` becomes `--layout study|flat`,
  `--layout sites` gains `--site-layout`.
* r4: step 2b-ii. Keys select a union of selections (`KeySelection`);
  the JSON policy skips `sourcedata/`; tables trimmed from
  `.brainspresso/orig/` in every roast.
* r5: step 2b-ii-fix (review). Keys classify paths (first matching key)
  instead of a union; the `sourcedata/` exemption becomes
  `Action(staging=True)`; claims never write directly; tables default
  to `different`; every shard runs in the pool and every `finalize`
  runs; roast shards write the per-task state of §7 and go through the
  local `submit` protocol; `ctx.source` prepares step 3.
* r6: step 3. Sources as implemented (§4): keys reach sources as a
  `Wants` predicate; generated files are entries with `meta["content"]`;
  per-run options through `configure`; ABIDE-II keeps NITRC as its
  default (the S3 copy is not what its roaster reads).
* r7: step 2b-iv (owner review). The runner becomes a stage-agnostic
  engine (`actions/engine.py`) driven by an acceptance `Policy`; the
  roast layer moves to `brainspresso/roast/`, the BIDS kind classifier
  to `bids/kinds.py` (`Action.kind` is opaque, `Action.compare`
  opt-in); readers take shared locks again, with lock files in
  `<DS>/.brainspresso/locks/` (never next to sources, never deleted)
  and blocking acquisition with a timeout; docstrings enforced with
  pydocstyle on `actions/`, `roast/` and `bids/` (Conventions, §8).
* r8: step 2c. Dataset modules renamed after the stages
  (`download.py` -> `harvest.py`, `bidsify.py` -> `roast.py`); the
  temporary re-exports of the 2b-iv split are removed (no open branch
  used them).
* r9: step 4 design (§6, under review). `Dataset` class with declared
  attributes and overridable command bodies, `register` building the
  commands from shared option groups, a lazy catalog (`bx --help` imports
  no dataset; `python -m brainspresso.cli` lists them), one `--layout`
  option with `sites:<kind>` (`--site-layout` deprecated), `--exclude-keys`
  alone keeps files that match no key, compost takes an exclusive run
  lock that harvest and roast hold shared; default layout `study` is
  final; nested shards stay handed back to the main process (§5).
* r10: step 4 design review. `cli.main` registers only the named
  dataset (placeholders for the others, no cyclopts lazy commands, which
  lose the long help; cyclopts floor at the measured minimum); `--subs`
  verbatim unless a dataset sets `subject_width`; `--sites` free text validated by
  `select_sites`; run lock with run records, failing fast for all three
  commands, a pool-initializer lock in roast workers and stale-record
  checks; narrow `user_errors` (`UsageError`); `Args` dataclass and
  `for_dataset` groups; per-command keys; `HarvestOptions`; missing
  optional dependencies become stub commands; ABIDE-I `download-nitrc/
  xnat` dropped; grind items left open for 4g.
* r11: step 4 implemented (§6 as built). `sources()` stays raw and
  `configured_sources(args)` configures it; `groups(command)` picks the
  standard groups (`harvest_subjects`, `hosted`, `has_sites`,
  `folder_choices` declarations); `execute` is the Python API of a whole
  command; `INDIDataset` wraps a `Project`; roast `--source` only where
  sources have different roasters; tables rewritten by compost rely on
  the exclusive run lock (no per-file `File` lock); cyclopts floor 3.17
  (measured), with a CI job at the floor.
* r12: review of PR #19. Compost applies `--exclude-sites`; command
  functions return nothing; `--ignore-runs` (run records) is separate
  from `--force`; a sites harvest checks `--subs` before downloading,
  new sites take their run lock and a site command takes its parent's;
  legacy roasts expand subject files and ranges; nested key trees give
  choices, checks and a hierarchy in the help; `KeySpec.off` (IXI
  `trace`) and `effective`; options are checked and a missing dataset
  refused before anything is created; nested run-lock failures keep the
  outer count.
* r13: PR #19 round 3. Top-level imports (ruff `PLC0415`; kept local
  ones say why; `read_manifest` moved to `bids/layout.py` to break the
  cycle with `bids/harvest.py`); roast wording ("legacy roasters"
  for the `Bidsifier` classes); ADHD-200 `--bids/--no-bids` (`--bidsify`
  a hidden alias); docstring-only `roast.py` modules and ABIDE-I's CLI
  wrappers deleted; locks taken parents first, a new site's lock takes
  `--wait`, a site command always locks a sites parent; `KeySpec.leaves`
  expands groups (`all` covers everything); ABIDE-I/II `--exclude-keys`
  with several keys fixed (`set().union`), and the roast help says what
  the legacy roasters do not filter; unnamed key groups are not keys;
  bad `--subs` ranges are `UsageError`s.
* r14: round 4. A command on a site takes its parent's run lock shared
  and its own mode only on its target (compost of a site runs next to a
  roast of a sibling; a compost of the whole parent still excludes every
  site command); legacy roasters get the keys given plus the leaves
  below them (`fs` stays `fs`); deprecated flags are logged warnings;
  `--subs` names a file before a range (`C:\subs.txt`); ABIDE-I XNAT and
  NITRC roast bugs listed for step 5.
* r15: step 4g. §7 rewritten as the grind contract (model, units,
  state and skip by signature, graph and backends, failures, BIDS
  Apps, containers, overrides, cross-dataset index, provenance, what
  ports may assume, open questions); interface stubs in
  `brainspresso/grind/` (no behaviour). Decided: grind takes a second
  lock file `<state>/grind` per running process instead of
  `<state>/run`; dataset references `<name>/<argument>[/<site>]`;
  sites layouts ground site by site with group outputs in the parent;
  static graph, scheduler dependencies as hints (tasks re-check their
  requirements); stale units stop the run by default.
* r16: review of the grind contract (PR #23). Variants in task ids,
  records, `Task`, `Scope` and `GrindContext`, required pipelines read
  in their default variant unless `--with`; run records per lock name
  and `_held`/`hold_shared` keyed by (state, name); `LOCKS["grind"]`
  names the grind lock; `GrindContext.pipeline` is the name (`spec` the
  object) and records are merged, not replaced; `Executor.attach`,
  `NotReady` and job liveness for detached runs; pairwise dependencies
  only between arrays built together (`TaskArray`); the engine polls
  `Handle.done()` (`TaskLost`, `Executor.local`); per-session claims
  for BIDS Apps with a session flag, `Adopt` actions record claimed
  paths; tasks lock every dataset they read; image digests compared
  apart from the signature (`ContainerRuntime.inspect`, no pull in dry
  runs); a requirement on a pipeline depends on its terminal stages.
* r17: owner decisions on plans. Roast and grind plan in memory by
  default; `--plan PATH` writes a YAML plan (`<state>/plans/`) and
  runs nothing; `bx percolate PLAN` runs, retries, cancels or reports
  it (one lock per plan). A plan task is a scoped re-invocation
  (`StagePlanner`), not a pickled callable; plan-time choices (stale
  policy, variants, images, configs) are recorded. New stage-agnostic
  stubs in `brainspresso/percolate/` (`Plan`, `ExecutionOptions`,
  `Profile`, `Scheduler`, `Job`). Cluster jobs are native batch
  scripts that run `bx percolate PLAN --task <id>` (`--write-jobs`);
  no submitit, Dask or Ray. Path maps (`translate`, `resolve_roots`)
  and staging to node-local scratch (`grind/staging.py`). Removed:
  `grind/execution.py` (`Executor`, `Handle`, `After`, `attach`,
  `NotReady`, `TaskLost`, requeues) and `Task`/`Graph`/`TaskArray`.
  Profiles and dataset overrides also come from the config file
  (separate PR).
  Dataset references use the CLI name (`abide1/NYU`).
* r18: final owner decisions. The open questions of §7 become
  decisions; plans are written with a `SafeDumper` subclass that
  quotes every string (no writer refusal); `--wait`/`--detach` (wait
  locally, detach on schedulers, profile `detach`, CLI wins);
  `--status --watch` (read-only); the run-lock option becomes
  `--lock-wait SECONDS` (`Profile.lock_wait`; renamed in PR #24), so
  no question is left open.
* r19: final review of the grind contract (PR #23). Plan keys
  `<ref>:<id>`; the `waiting` status; job dependencies wait for the
  end (`afterany`, `-hold_jid`), must-succeed only where every element
  requires it; a `collection` layout kind; input signatures relative
  to the dataset root; registry digests, never written back into the
  plan; ~~`roast --wait <number>` kept as deprecated `--lock-wait`~~
  (withdrawn in r21);
  BIDS-App tasks get their own `out_dir` and commit claimed paths;
  stale grind run records reconciled; a local plan whose task needs
  more CPUs than `--jobs` is refused.
* r20: second round of the final review. Pairwise dependencies split
  into `pairwise_ok` (`aftercorr`) and `pairwise_any` (whole-array
  `afterany` on SLURM); a `waiting` record is a `todo` verdict;
  canonical upstream keys in signatures and `requires`; one image per
  plan (digest sidecar, `StagePlanner.prepare`); reconciliation
  decides `skipped` from upstream records; BIDS-App descriptions kept
  for `finalize`; `CommitTree` keeps links and empty folders; run
  records stale only by scheduler, pid or the same final job; input
  signatures relative to the dataset, source or sites-parent root
  (`_SIGNATURE_VERSION` bumped); image files enter signatures by
  content.
* r21: correction of r19. `--wait SECONDS` stays a deprecated alias
  only on harvest and compost; roast gets none, so `bx <ds> roast
  --wait 600` is an error (breaking change: use `--lock-wait`), and
  `--wait`/`--detach` on roast and grind is only the execution flag.
* r22: config file (§6, "Config file"). Layered defaults of the options
  (user, root, dataset, `--config`, `BRAINSPRESSO_OPT_*`, command line)
  read by a cyclopts config callable after parsing; sections
  `[defaults]`, `[<command>]`, `[<dataset>]`, `[<dataset>.<command>]`
  named by the command names (owner decision, over module paths and
  folder names; one naming function), an accession level for OpenNeuro;
  confirmations, secrets and `--config` never configurable; `bx config
  show|paths`; catalog tables `ARGUMENTS` and `KEYS`.
* r23: review of PR #24. Deprecated aliases are refused in config files
  (they beat or broke the current flag of the command line), and an
  alias given on the command line keeps its option out of config;
  `path` and `out` are one location; a root or dataset file that is the
  user file or a `--config` file is read once; shared-section values
  outside a dataset's choices are ignored there; duplicate environment
  variables are errors, their lists are split with `shlex`; accessions
  compare case-insensitively; `bx config show` without arguments, `bx
  config paths` with a command. Roast `--json` never parsed on cyclopts
  3.17 to 5.0 (no test parsed it): the floor becomes cyclopts 5.1, the
  first that parses `--json`, `--json only` and `--no-json`, so Python
  3.11 (tomllib, no backport).
* r24: owner decision on PR #24: the run-lock option becomes
  `--lock-wait SECONDS` on harvest, roast and compost (`lock_wait`, as
  `Profile.lock_wait` of the grind contract, #23); `--wait SECONDS`
  stays a hidden, deprecated alias on harvest and compost only (roast's
  `--wait` is the execution flag `--wait`/`--detach` of §7); config key
  `lock-wait`, `wait` refused. `Args.lock_wait` (was `Args.wait`).
* r25: owner decisions on PR #24. The floor raise of r23 is reverted
  (cyclopts `>= 3.17`, Python `>= 3.10`, tomli before 3.11): roast
  `--json` becomes `--sidecars/--no-sidecars` and `--sidecars-only`,
  which parse on 3.17 (`--json VALUE`, `--no-json`: hidden deprecated
  aliases; config keys `sidecars`, `sidecars-only`, `json` refused). A
  shared config value that fits no dataset is a warning
  (`catalog.CHOICES`).
  A `.brainspresso/` folder with only `config.toml` (`~`, the root of
  all datasets) is no longer a dataset for the file locks nor a sites
  parent for the run lock (`is_state_folder`, `is_sites_parent`).
* r26: review of f852f46 and owner correction. `--sidecars yes|no|only`
  (one option, a value always required) replaces the two booleans of
  r25; config key `sidecars`. Values of a dataset's own file are never
  dropped as shared ones; a shared list keeps the elements that are
  choices of the dataset (a warning names the others). A state folder
  is one with a state entry (`locks/`, manifest, `run`, `runs/`,
  `tasks/`, `orig/`) or an empty one, so that backup and swap files of a
  config file do not make one; config folders were remembered for 2 s
  (dropped in r27).
  Env lists: `split_env` (`shlex.split(posix=False)`, quotes removed,
  backslashes kept). `--wait` with a different `--lock-wait` is a
  `UsageError`; `bx config show` hides deprecated aliases and, without
  the arguments of a dataset, reads `--path`/`--out`.
* r27: last review of PR #24. No negative cache of state folders (a
  config-only `.brainspresso/` made a state folder by another process is
  seen at once); the positive cache is not filled across
  `forget_datasets`; the user config folder is never a state folder;
  run-lock targets are state folders only (`lock_states`, `run_lock`).
  `--lock-wait` defaults to None, so `--wait N --lock-wait 0` is a
  conflict; `bx config show` prints no `null` and, without the
  arguments of a dataset, the location the command line does not give
  as built-in; a shared list warns once per value; `split_env` quotes
  whole values only.
* r28: step 2b-iii. Hybrid placement for hosted BIDS (§4): images
  direct, metadata to `sourcedata/<folder>/<remote path>` then roasted
  (`roast.hosted`, through the action engine), generated files based in
  `<state>/generated/`; manifest entries carry `origin` and `source`;
  OpenNeuro and every INDI project harvest this way and gain `roast`;
  `--sidecars` on hosted harvests is a placement policy; roasted files
  under `skip` are compared, subject shards skipped by signature;
  compost keeps pristine metadata unless `--sourcedata` and re-roasts
  what is left; fill-in sidecar templates (`<template_dir>/_fill.json`,
  the marker of #26; inherited sidecars, never overriding); edited
  roasted files are kept under `skip` (`sha256` in the manifest).
* r29: review of #27, round 1, with #26 merged. Every manifest write
  goes through one locked, atomic writer; edits without a recorded hash
  are kept unless equal to the output; fill-in sidecars keep their
  record; a harvest re-roasts every file of the subjects it touches;
  `--sidecars only` trims against the selected listing (`"fetched":
  false`); hosted top-level keys are judged after repair; phase
  difference siblings are found by their local name; compost roasts
  before deleting source data, and trims field maps in place without
  pristine copies; stale `fill` lists are removed.
* r30: owner decisions on #27 and review round 2. Paths in hosted
  metadata (`IntendedFor`, scans `filename`) are remapped like the
  images, then trimmed (Q1); repair stays off for OpenNeuro (Q2,
  revised in r32); edited
  roasted files are kept under `skip` (Q4); trimming always starts from
  the pristine copy, `--no-trim` restores full tables (Q5). Hashes are
  recorded only for files holding what the roast writes; edited or
  orphaned field maps are trimmed in place; the no-hash migration
  compares with what an older harvest wrote; orphan fill-in sidecars are
  removed; `Shard(config=)` enters shard signatures; directly placed
  generated files refresh if unedited; compost applies forgotten
  entries alone; `read_manifest` tolerates non-UTF-8 manifests.
* r31: review round 3 of #27. `remote_root` on every file of a listing
  that has one (relabel of files that kept their name); `--no-trim`
  keeps `orig/` (never trimmed from) and starts from it when the
  pristine copy is gone; orphan fill-ins are only forgotten when a roast
  handles them; older field maps are compared with renders without
  relabel and fill-in; old tables without copies are left alone;
  `Shard.config` signed as `shard_config`; state model table (§4).
* r32: owner decision Q2 on #27: metadata repair is on by default for
  every hosted source, OpenNeuro included, `--repair/--no-repair` on
  hosted harvests and roasts (config `repair = false`); the per-file
  flag follows it and enters the shard config.
* r33: state model of hosted datasets, after an independent review of
  #27: every visible metadata file, tables included, is `render(base,
  options, presence)` (table rows trimmed in the render; no `orig/` for
  hosted datasets); a missing base freezes the file; edits by hash
  only, tables included; `MIGRATION_RULE` for files without a hash;
  harvests merge manifest entries and only the roast writes hashes;
  pristine copies follow the listing whatever `--if-exists`; fill-in
  push-down reads the visible top-level file when its base is gone;
  `write_inline` locked and atomic; `RENDER_VERSION` and `.bidsignore`
  in shard signatures; a restricted roast leaves the files of
  unselected data alone.
* r34: Fable follow-up of #27. Hashes recorded whenever the file holds
  the render; the existence of kept and frozen files in the shard
  config; "replace" copies as the action writes; compost re-trims
  tables without a rendered entry, `--no-trim` reaches the roast;
  pristine refresh by digest, size and mtime, or content.
* r35: step 4p, dataset packages renamed to lower-case PEP 8 names and
  grouped by collection (`datasets/indi/`, ...; Conventions, §8);
  `INDI/projects.py` split into one subpackage per project, each a
  catalog entry; `Dataset.indi_category`. No import shim.
* r36: step 5, COBRE ported to the roast engine
  (`datasets/indi/cobre/roaster.py`, roaster of its NITRC source; the
  legacy `Bidsifier` and its `roast` override are gone, and with them
  COBRE's use of `legacy_keys`/`legacy_subjects`: subjects are labels of
  width 7). `participant_id` gets its `sub-` prefix (known bug, xfail
  dropped); the participants table is written complete to
  `.brainspresso/orig/` and trimmed to the subjects on disk; a missing
  tarball or phenotype file is an error (`Fail`), no longer a warning.
  The images of the single gz tarball are extracted by one shard
  (§5), not one per subject, reading it once (members extracted as they
  are reached); the sidecar templates (paths, hashes) are its
  `Shard.config`. Review of #31: CSV ids zero-padded to the 7 digits of
  the tarball labels; missing diagnoses and empty cells are `n/a`
  (BIDS), blank and short CSV rows skipped; a missing sidecar template
  is an error only when sidecars are written. Open: the shard
  signature includes the whole selection, so toggling `meta` re-reads
  the tarball (a per-shard fingerprint needs an engine hook).
* r37: step 5, OASIS-I on the roast engine: one shard per disc (§5),
  participants table through `.brainspresso/orig/` and trim,
  FreeSurfer lookup tables with the `fs` keys, a `dseg.tsv` for the
  relabelled FSL segmentation; missing discs are skipped with a warning
  unless named with `--discs`; `Dataset.roast_options(args)` passes
  dataset options (`--discs`) to `RoastContext.options`;
  `legacy_subjects`, `legacy_keys` and the `Bidsifier` class no longer
  used by OASIS-I (`subject_width = 4`); its known bugs fixed (§8).
  Open, as for COBRE: the shard signature includes the whole
  selection, so a changed `--subs` or key re-reads every disc (once).
  Review round 2 of #32: `roast(subs=)` takes the values of `--subs`
  (`subject_labels`); a named `--discs` (even all 12) makes missing
  discs errors, values outside 1 to 12 are a `UsageError`; missing
  members are not errors under `--sidecars only`; FreeSurfer lookup
  tables renamed to match the images; FreeSurfer `Sources` from the
  runs of the tree; `"Manual": false`.
* r38: help panels by source, collection and dataset (§6, "Help
  panels"): one order (`options.Panel`), one panel per source that reads
  credentials (`Source.title`, `Source.reads`), "Sources" for the
  options that every source reads (with the defaults of each source),
  `Dataset.panels`; the hosted options move to "Filters" (`--folders`)
  and to the command panels, `path`/`--out` to "Dataset". `--keys`
  choices in the order of the hierarchy. No change of names, defaults
  or parsing.
* r39: step 5, ABIDE-I ported to the roast engine
  (`datasets/indi/abide/i/roaster.py`: `roast_nitrc`, the roaster of the
  s3 and nitrc sources, and `roast_xnat`; `sites.py` for site names and
  per-sample templates, `tables.py` for the participants and phenotype
  tables). The legacy `Bidsifier` classes, the `roast` and `groups`
  overrides and ABIDE-I's `legacy_subjects`/`legacy_keys`/`numbers` are
  gone: subjects are labels of width 5; `roast --source` (default s3)
  stays. One shard per NITRC tarball or `RawData/<Site>/` folder, one
  per XNAT subject, members extracted lazily in archive order, the
  templates of the site in `Shard.config`, a corrupt archive a `Fail`
  of its shard (§5). Keys: `fs` and `fs-all` are siblings (they were a
  group and its leaf, which `KeyAliases` cannot tell apart); `meta` is
  also the category of the dataset files (`--keys pheno`: phenotypes
  only). Fixed: `participant_id` with `sub-`, `phenotypic_MAX_MUN.csv`
  read, UCLA `anat_2` written as `acq-hires_T2w` with its template, and
  every XNAT bug of §8 (FreeSurfer archives found by name, sample and
  `UCLA1_` labels, ids of 5 or 7 digits, keys selecting by output instead
  of `rawkeys`); the harvest fetches FreeSurfer assessors with `fs` or
  `fs-all` (`assessor_keys`) and `anat_2`-like scans with `anat`
  (`scan_key`). Site and sample of `participants.tsv` come from
  `parse_site` (`OLIN` is now `Olin`). The NITRC-IR labels of FreeSurfer
  assessors and the members of the server-built archives are not
  confirmed (login needed): names with `freesurfer`, `-fs` or type
  `fs:*` are accepted, FreeSurfer trees found under any wrapper folders.
  Review round 1 of #33: `fs-all` is off by default (only when it or
  a group above it is named;
  `--sidecars only` never unpacks) and an add-on of `fs` (`KeySpec(
  implies=)`: `--exclude-keys fs` excludes both, `--keys fs-all` implies
  `fs`, harvest and roast); a missing FreeSurfer archive is an error
  only when `--keys` names `fs`/`fs-all` or a group above them
  (`Dataset.roast_options`),
  looked for in the selected subjects only; one FreeSurfer predicate
  for harvest and roast (`roaster.is_freesurfer`; an assessor known by
  its type only is saved as `<label>-freesurfer.tar.gz`); FreeSurfer
  trees rooted at the deepest FreeSurfer folder, other trees and `..`
  skipped; subject folders need an ABIDE-I site and an id of 5 or 7
  digits (others warned); FreeSurfer work is one sibling shard per
  subject (`roast/fs/sub-<label>`), so re-runs skip it. Decision
  (owner): UCLA `anat_2` is `acq-hires_T2w` (a spin-echo EPI, not a
  T1w; key `T2w`, templates renamed).
  Review round 2 of #33: key names matched through the hierarchy, in
  any case (`KeySpec.selects`: the add-on rule, `fs_named`), so
  `--keys FS-ALL` implies `fs` and `--keys all`/`derivatives`/`proc`
  name FreeSurfer; `roast(keys="fs")` is one key; `fs-all` unpacks
  every member under the subject's root (`tmp/`, `bem/`, root files),
  once the root is known (members before it are skipped: one pass); a
  root that does not name the subject's id is warned about.
* r40: step 5, OASIS-II on the roast engine: one shard per part (§5),
  participants and per-subject sessions tables through
  `.brainspresso/orig/` and trim (both with the `meta` key, as in
  OASIS-III: a `--keys raw` roast no longer writes sessions tables);
  missing parts are skipped with a warning unless named with `--parts`
  (default `()`, values outside 1 and 2 a `UsageError`), `--parts`
  passed through `Dataset.roast_options`; `legacy_subjects`,
  `legacy_keys` and the `Bidsifier` class no longer used by OASIS-II
  (`subject_width = 4`); its known bug fixed, and the legacy bugs
  found while porting (§8). Session labels are the numbers of the MRI
  IDs (the folders of the scans); member names are matched with and
  without the top folder `OAS2_RAW_PART<N>/` (not checked on the real
  tarballs). Open, as for OASIS-I: the shard signature includes the
  whole selection. Review round 1 of #34: member names normalised
  (`./`, any prefix before `OAS2_<n>_MR<m>/RAW/`), a part without any
  recognised scan is an error; the spreadsheet is read without
  `read_only` (which trusts a stale `<dimension>`), short rows padded,
  columns found by name (else by position, with a warning), an MRI ID
  of another subject skipped, the visit used (with a warning) when the
  MRI ID cannot be parsed; a missing openpyxl is an error with the
  install hint; `--sessions` for roast (`Dataset.sessions`).
* r41: step 5, Bullitt on the roast engine. Characterization tests of
  the legacy roaster first (`tests/test_roast_bullitt.py`, a synthetic
  Girder download, both layouts; its bugs as strict xfails, §8), then
  the port: `datasets/bullitt/roaster.py` declared on the Girder
  source (`bidsifier.py` deleted, no `roast` override), one shard per
  subject folder, a Python `roast()` (subjects through
  `subject_labels`, `keys` a name or a list). Roast keys are a
  `KeyAliases` tree (groups `raw`, `anat`, `T1w`, `derivatives`;
  `--keys` default unchanged, the seven leaves), `KeySpec.leaves`
  expands `KeyAliases` trees so that such a default still means all.
  Missing scans are errors only when `--keys` names their key or a
  group above it (`Dataset.roast_options`: the source distributes
  scans incompletely, e.g. no MPRAGE for many subjects); no subject
  folder is an error; a missing sidecar template only when sidecars
  are written. `participants.tsv` (the template) goes through
  `.brainspresso/orig/` and trim (bad rows skipped with a warning,
  empty cells `n/a`); the derivative dataset files are written with
  any derivative key. DTI is still not converted (no gradient table).
  Review round 1 of #36: the keys named by `--keys` are read from
  `--keys` as given (`KeySpec.effective` turns keys that cover every
  choice into "all"; only no `--keys` or its CLI default name nothing)
  and are the `config` of the subject shards, so that a run naming
  more keys does not skip them; shard inputs are the files the actions
  read for the wanted keys (not DTI); an empty, headless or non-UTF-8
  `participants.tsv` is an error, read as `utf-8-sig`, header cells
  stripped. `KeySpec.leaves` checked against every dataset whose roast
  keys are a `KeyAliases` (ABIDE-I, Bullitt, COBRE, OASIS-I, OASIS-II,
  UNC-Wisconsin): `effective` is unchanged except for Bullitt.
* r42: step 5, ABIDE-II ported to the roast engine
  (`datasets/indi/abide/ii/roaster.py`: `roast_nitrc`, the roaster of
  the nitrc and s3 sources, both of which put NITRC tarballs in
  `sourcedata/`; `sites.py`, `tables.py`). What ABIDE-I and ABIDE-II
  share moved to `datasets/indi/abide/tables.py` (`Table`: columns by
  name without case or whitespace, alternative names, CSV files in
  UTF-8 or Windows-1252, cells with line breaks collapsed) and
  `datasets/indi/abide/scans.py` (`TemplateError`, `ARCHIVE_ERRORS`,
  `member_parts`, `template_config`, `scan_actions`, `read_template`,
  `HeaderSidecar`, `roast_meta`); ABIDE-I imports them. Small changes
  for ABIDE-I: `-9999.00` is `n/a` too; a CSV file that is not UTF-8 is
  read as Windows-1252 (logged), not refused; of two columns with the
  same name the first one is read; row numbers in warnings count rows,
  not physical lines (a cell with a line break); a subject listed more
  than once is one warning per file; a mapped column that no file has
  is warned about once; `"` in a cell becomes `'` (warned once per
  table). The
  legacy `Bidsifier`, the `roast` override and ABIDE-II's
  `legacy_subjects`/`legacy_keys`/`numbers` are gone: subjects are
  labels of width 5; after this port and Bullitt's (#36) no dataset
  uses `legacy_subjects`, `numbers` or `legacy_keys` (their CLI tests,
  moved here by #31, are dropped; the methods are left for a later
  clean-up). One shard per tarball, members
  read lazily in archive order (no listing), the templates of the
  tarball's site and sample in `Shard.config`, a corrupt tarball a
  `Fail` of its shard; member names normalised (`./`, `/`, leading
  folders; `..` skipped), the site from the member's folder, else from
  the tarball. Scans: `anat_<n>`, `rest_<n>`, `dti_<n>` (and `dwi_<n>`)
  of `session_<s>` are `ses-<ss>`, with `run-<n>` only when a session
  has several scans of a kind (decision, §8; a session's images are
  spooled until its names are known); UCLA `anat_<n>` with n > 1,
  maybe the bucket's `acq-hires`, has no template and is skipped with
  a warning; gradient tables `.bval(s)`, `.bvec(s)` (any case); in a
  scan folder, hidden files (`._*`) are skipped and the image named as
  the folder's kind is used (else the only one; several: a warning);
  other folders skipped with one warning per tarball. A tarball whose
  name gives no site has the templates of every site in its
  `Shard.config`. SU and U_MIA (no templates) are written without
  sidecars, with one warning per shard.
  Templates `<SITE>/<sample>/`; KKI's `T1w.json`/`bold.json` are the
  `common` keys of its 8- and 32-channel templates (the tarballs do
  not tell the coil); bold templates without `RepetitionTime` (UCLA/2,
  UPSM/1) take it from the header. Tables: `ABIDEII-*.csv` (else the
  composite file), participants and phenotype tables through
  `.brainspresso/orig/` and trim (`bids.tables.is_phenotype`:
  `trim_originals`, `trim_tables` and compost's `retrim_tables` trim
  phenotype tables that have a pristine copy, by `participant_id`;
  ABIDE-I's, written directly, are left as they are; the table of a
  hosted harvest named `phenotype/<name>_sessions.tsv`, which
  `trim_tables` used to empty, by session folders under `phenotype/`,
  is trimmed by `participant_id`; the metadata roast of hosted datasets
  is unchanged); `site`/`sample` from `SITE_ID` in any of its spellings
  (`ABIDEII-NYU_2`, `ABIDE-II_NYU_2`, `ABIDE-I_PITT`; `OILH` is ONRC;
  an unknown one warned once); the `SITE_ID`s of ABIDE-I are the
  baselines of the longitudinal samples (sample `UCLALong`,
  `UPSMLong`), so that ABIDE-II's own UCLA_1 is the only `UCLA1`; of
  the rows of a subject listed twice in a file (`*_Long.csv`: baseline
  and follow-up), that of the lowest `AGE_AT_SCAN` is kept (session
  phenotypes not done; missing ages never rank first); numeric
  `HANDEDNESS_CATEGORY` codes are kept as they are, warned once (the
  legend of the legacy roaster gives none); 20 empty
  phenotype data dictionaries filled (column names only), README
  replaced (it was CoRR's). Known bugs fixed (§8) and the others found
  while porting. Not confirmed on the real data (NITRC login): the
  member names of the tarballs (beyond the legacy layout), the
  `SITE_ID` spellings, the column names of the CSV files and the
  scan folder of UCLA's high-resolution anatomical. Not done: the
  roast of the bucket copy (§9).
* r43: engine follow-ups (PR 1). Dead legacy helpers removed: every
  roast is on the engine since r42, so `Dataset.legacy_subjects`,
  `legacy_keys`, `numbers`, `legacy_roast()` and `KeySpec.expand` (the
  only user of which was `legacy_keys`) are gone; `Dataset.check` reads
  roast `--subs` as labels, as every command does, and
  `KeyOptions.helps` gives the engine texts of `--keys`/`--exclude-keys`
  to every roast.
  `--if-exists` of engine roasts (§5): `skip` is pure, so a visible
  table-kind file (`README`, `dataset_description.json`,
  `participants.json`, the JSON of tables) that exists is no longer
  compared and replaced under `skip` (sidecars: unchanged); pristine
  tables are still compared and the visible tables trimmed from them.
  New roast-only mode `update` (`IfExists.UPDATE`, "different" in the
  action core): a tracked file (sidecar or visible table-kind file)
  whose content changed is rewritten unless the user edited it (kept,
  with a warning); edits are told by the SHA-256 that every roast now
  records for the tracked files that hold what it wrote (manifest
  origin `converted`, `Action.track`/`rendered`, `Report.digests`,
  `RoastContext.recorded`; a derivative description rewritten by
  `finish_roast` is hashed as left on disk); a file without a hash is
  adopted if identical, else copied to `<state>/replaced/<path>` and
  replaced (`Layout.replaced`, `Action.backup`, shared with hosted
  roasts; `MIGRATION_RULE` moved to `bids.harvest`). `different` now
  compares sidecars too (it left an existing sidecar alone: nothing set
  `compare` on them), so it rewrites a sidecar whose content differs,
  edits included. Shards are still skipped by signature under `skip`
  only, so `update` and `different` read every archive again. No
  signature version bump, nothing rewritten at upgrade: `roast
  --if-exists update` does what a plain roast did to visible table-kind
  files. `harvest --if-exists` does not take `update`.
  Hosted roasts (§4): `skip` is pure too; what hosted `skip` did (render,
  replace if unedited, keep an edit with a warning, adopt or migrate a
  file without a hash, remove unedited orphan fill-ins, repair existing
  files) is now `update`, the same rule as for engine roasts. Under
  `skip` the participants, sessions and scans tables and the field maps
  whose `IntendedFor` is trimmed still follow `update`, a missing file
  is written, and a file left alone is a skipped action of its shard
  (an output, so that deleting it runs the shard again). The roast that
  a compost runs passes `update`; `bx <ds> roast` keeps the user's
  value (default `skip`). The hosted default stays `skip`.
  Harvest (§4): `skip` is pure for the generated files placed directly
  (`write_inline` leaves an existing file alone, its `generated`
  argument is gone; `replace_generated` leaves a file now in the
  remote dataset alone); pristine copies, generated bases and the
  merged tables of a sites parent are still refreshed by every harvest.
  Harvest gets no `update`: the edit-aware refresh of #26 is now
  `roast --if-exists update` for roasted files only; `harvest
  --if-exists different` replaces generated files, edits included.
  Review round 1 of #39: under `update` an edited tracked file is
  compared first (`Action.keep_edit`): one that holds the render (a
  hash not recorded because the roast was killed) is adopted, any other
  kept with a warning, in engine and hosted roasts alike (the "keep"
  migration rule likewise); `write_descriptions` completes only the
  derivative descriptions that the run wrote (new, rendered or
  rewritten): an existing one is left byte for byte otherwise (an edit
  kept under `update`; anything under `skip` and `error`, recorded or
  not; also in harvests), and a completed tracked one is re-hashed as
  left on disk; a backup never replaces an
  earlier one (`<path>.1`, `.2`...); the recorded hashes are cached per
  process and manifest version (`roast.context._recorded_hashes`).
  Review round 2 of #39 (hosted): a hosted derivative description is
  completed in the render (`complete_description`, shared with
  `DerivativeLayout.write_descriptions`), so that it equals the render,
  is recorded, and goes through the edit test (an edit kept under
  `update`, an unedited one not rewritten, no backups piling up; an
  interrupted roast leaves it complete); an edited field map that holds
  the merge is not warned about.
  Round 3: nested derivative descriptions too (`roast.hosted.
  _derivative_url`).
* r44: engine follow-ups (PR 2), problem 1: per-shard scope (§5 "Scope of a
  shard"). A shard may declare `Shard(scope=roast.scope(keys=,
  subs=))`; its signature then holds only its inputs and `config`, and
  its record keeps the scopes it ran with (`scopes`) and the subjects
  its inputs hold (`seen`, reported by `ctx.keeps_subject` on a
  complete run). Under `skip` it is skipped when a recorded scope
  covers the new one and the outputs that the roast still selects
  exist: narrowing `--subs`/`--keys` or toggling `meta` no longer
  re-reads every archive, adding a subject re-reads only the archives
  that hold it, a roast after a compost of a subject writes it again.
  New `Policy` hooks `scope`, `covers`, `expects`, `audit` and
  `Context.seen` (defaults: undeclared shards, grind and hosted roasts
  unchanged; `Policy.fingerprint` keeps its signature); `_signature`
  takes the scope (`"scoped": true`), records of declared shards made
  with the same selection are upgraded in place (no
  `_SIGNATURE_VERSION` bump), a re-run extends a record whose outputs
  are all there (`--subs A`, `B`, `A` skips the third time; at most 8
  scopes); `Engine.dispatch` signs each shard once (`Engine.plan`),
  for `skip`, `run_shard` and `submit`. A shard that an exception or an
  interrupt stops is recorded "failed", in the main process (it was
  "done", and skipped by the next roast) and in a worker (it stayed
  "running"). A skipped scoped shard counts the actions of the outputs
  that the roast selects (`groups`), not those of its last run. Declared by COBRE, OASIS-I,
  OASIS-II, OASIS-III, ABIDE-I (NITRC/bucket, XNAT, FreeSurfer),
  ABIDE-II and Bullitt (the table in §5). Roasters report every
  subject before pruning (OASIS-I FreeSurfer discs: before the
  `fs-all` filter; ABIDE-I: before the BIDS-name test); ABIDE-II
  sessions start and end on the members of every subject and key, so
  that the names (and the "folders not together" `Fail`) no longer
  depend on the selection, which the scope requires.
* r45: CI step (§8). `bids-validator.yaml`, a workflow of its own (one
  Linux job, Python 3.12, Deno 2.9.6, the validator and schema cached,
  the validator's dependencies locked in `tests/deno.lock`, the schema
  checked against its sha256):
  `tests/validate_bids.py` harvests or roasts the fixtures of the roast
  tests (IXI, OASIS-I/II/III, COBRE, ABIDE-I NITRC and XNAT, ABIDE-II,
  Bullitt, UNC-Wisconsin, SALD from a fake `fcp-indi` bucket) with
  `--layout study` and `flat`, and runs bids-validator 3.0.2 (BIDS
  1.11.2 schema) on the raw dataset, the study root and each
  derivative. Errors listed in `tests/bids_validator_known.json` are
  reported, a new one fails the job, warnings never do; codes that only
  the synthetic images raise are ignored for the fixtures and files that
  raise them (`tests/bids_validator_ignore.json`:
  `REPETITION_TIME_MISMATCH` and `SLICETIMING_ELEMENTS` on the ABIDE
  bold images, `GZIP_HEADER_MTIME` on images copied from the fixture
  archives; SALD's images agree with its templates). The fixtures of Bullitt and OASIS-I/II/III are
  now `make_source` functions (as for the other roasts), the IXI
  tarballs `write_tarballs`. §9: the study/`rawbids/` question is
  answered. The 116 known errors (derivatives without
  `dataset_description.json`, top-level `atlas-*_dseg.tsv` not
  included, bold sidecars without `TaskName`, COBRE without
  `RepetitionTime`, `participants.json` types, OASIS-III phenotype
  index, an ABIDE-II phenotype name) are left to separate PRs.
* r46: step 6, PR 0. Golden-output harness (`scripts/golden.py`,
  baseline `tests/golden/`, check of a reduced matrix in
  `tests/test_golden.py`; Conventions), recorded on
  `claude/refactor/datasets-core` at 4014c2a (48b3400 plus #41, help
  text only) and checked again after merging #40 (tests and CI only):
  every ported roaster (ABIDE-I NITRC and XNAT, ABIDE-II,
  Bullitt, COBRE, IXI tarballs, OASIS-I/II/III, UNC-Wisconsin) in
  both layouts; hosted roasts are not covered. The fixtures are
  built by the `make_source`/`write_tarballs` functions of the roast
  tests (#40), as `tests/validate_bids.py` builds them. Dead code
  removed (no importer, checked by grep over code, tests, scripts and
  docs): `utils/tsv.py`
  (`TableMapper`), `utils/dl.py` (and `utils/ui.round_bytes`, its
  only user, with the byte-unit constants), `download/test.py` (and
  its `.vscode/launch.json` entry), `utils/tabular.get_style_bidsify`
  and `memory_tab`, `utils/keys.lower_equal_key`, `lower_key`,
  `upper_equal_key`, `upper_key`, `utils/path.with_bids_suffix`.
  `.gitattributes`: text files are checked out with LF on every
  platform (the Windows runner's `core.autocrlf` turned the templates,
  copied byte for byte, into CRLF outputs: the golden check found it);
  the printouts keep their published bytes, binaries stay binary; the
  wheel and sdist are unchanged. Roasters sort their listings with
  `utils.path.sorted_paths` (`posix_key`): `sorted` of Windows paths
  is case-insensitive, so OASIS-III signed and ran the tarballs of a
  session in another order on Windows (`anat1` before
  `OAS3..._Freesurfer...`; the golden check found it); ABIDE-I,
  ABIDE-II, Bullitt and UNC-Wisconsin listings too. No roaster output
  changes on POSIX. Review round 1: the harness and the test suite
  read no root config file (`BDP_PATH` points at an empty folder: the
  root of `--out` datasets is read from it, else from the current
  folder); `sorted_paths` also where a listing picks a file (Bullitt
  `raw_image`, UNC-Wisconsin DWI series, INDI templates) and in
  `bids/layout.py` (derivatives, sites), `bids/compost.py` (phenotype
  tables) and `actions/state.py` (task records); the run records of
  `actions/runlock.py` keep `sorted` (they only order a message).
  OASIS-III accepts `--keys all` (an `all` group above its keys, as
  ABIDE-I/II). IXI: a missing tarball (or folder) is a `Fail` only when
  `--keys` names its key (`roast_options` `named`, as Bullitt; the
  default `--keys` names nothing), else an info line; the default roast
  of a dataset without PD or MRA images is complete (golden: IXI
  default, re-run and `--sidecars only` cases). `golden.py`: `--work`
  folders replaced, `diff --base` refuses a bad revision, `record
  --prune`.
* r47: BIDS-validator findings fixed (§8, known bugs): 116 known
  errors down to 2. Derivative descriptions of OASIS-I (`oasis-processed`,
  `oasis-freesurfer`), OASIS-III and ABIDE-I xnat (`*-freesurfer`),
  written by their roasters (`GeneratedBy`: the provider's pipeline or
  FreeSurfer and its version, then brainspresso) and completed by
  `DerivativeLayout.write_descriptions` (`SourceDatasets`); with them,
  the top-level `dseg.tsv` of a derivative are valid (BIDS 1.11.2:
  `anat_discrete_segmentation`, inherited). Bold sidecars:
  `abide.scans.bold_sidecar` (ABIDE-I, ABIDE-II, COBRE) adds the
  `TaskName` of the task entity and, if the template has none, the
  `RepetitionTime` of the NIfTI header (`HeaderSidecar`, now with
  `extra` fields); COBRE writes the image before its sidecar (the
  header is read from it; under `--sidecars only` from the member). The
  ABIDE templates of `scripts/make_sidecars.py` are left as they are:
  `TaskName` is a property of the BIDS name, not of the protocol
  printout. Data dictionaries: ABIDE `sample` lists every value it
  takes (the site, or the site and its sample); COBRE `icd9_subtype`
  is a subtype only if it is one of `depressed`, `bipolar` (another
  word after the code, as `295.3 Schizophrenia`, is `n/a`, warned
  once); IXI `dob`/`study_date` are `"Format": "date"` (were numbers
  with `Units: "yyyy-mm-dd"`); `age` in `"year"` (BIDS unit, was
  `"years"`: `AGE_UNITS`); OASIS-III `daddem` (was described as
  `dadem`). OASIS-III phenotype tables: `session_id` is the session of
  the subject on the day of the visit, else `n/a` (the day is in
  `delay`), described in each data dictionary.
  ABIDE-II `phenotype/cbcl_1.5-5.*` renamed `cbcl_1p5-5.*`. Study
  datasets get a `README` (`bids.layout.study_readme`). Review round 1:
  the ABIDE-II roast removes the tables of an earlier roast under the
  old name (`RENAMED_PHENOTYPES`: the pristine copy always, so that
  `trim_originals` does not bring the table back; the table and its
  dictionary unless edited, then kept with a warning), whatever
  `--if-exists` says. COBRE: a bold header without a usable TR falls
  back to `DOCUMENTED_TR` (2 s, the COBRE fact sheet quoted in its
  `templates/README`), one warning per roast with a count (it was a
  `Fail`); the "not a subtype" warning is once per roast (per table).
  OASIS-III: blank CSV rows are dropped and truncated phenotype rows
  skipped (warned; short rows padded with `n/a`); the phenotype tables
  are mapped against the sessions of the raw dataset on disk, never
  those of `sourcedata/` that are not roasted (round 2: by trimming). The study README goes through the
  engine (`roast.run.with_study_readme`, for `roast_dataset` and the
  command line: `--if-exists`, its hash in the manifest, tag `study`),
  unless the user has a README of any name or case
  (`StudyLayout.readme_of_user`); hosted roasts do not write one.
  OASIS-I writes the description and lookup table of `oasis-processed`
  in its `finalize` hook, only when the derivative has images. Review
  round 2: the OASIS-III phenotype tables are trimmed tables (a
  visible table follows what is on disk, whatever `--if-exists` says):
  written complete to `.brainspresso/orig/` with the visit's day as
  `session_id`, the visible ones derived after every roast by
  `trim_originals`; `bids.tables.trim_tables` sets the `session_id` of
  a phenotype row that names no session on disk to `n/a`
  (`known_sessions`, an info line with a count; the `finalize` hook of
  round 1 is gone); cells with `"` or a tab are replaced so that the
  tables need no quoting. The ABIDE-II migration runs only when the
  roast writes the phenotypes (`pheno`), drops the manifest entries of
  the files it removes, and warns and goes on if a leftover cannot be
  checked or removed. The study README is written by the `finalize`
  hook, after the roaster (its title: the raw description's name), and
  a `<DS>/README` is ours only if the manifest records a hash for it or
  it holds `study_readme`'s text: else it is the user's and never
  written, in any mode; `with_study_readme` keeps the attributes of the
  roaster (`functools.update_wrapper`, `tag`, `source`).
* r48: step 6, PR A. Shared archive helpers (§5 "Archive conventions"):
  `roast/archives.py` (`reading`, `Reader`, `Member`, `ArchiveError`
  with its one message form, `names`, `in_order`, `strict` and
  `BRAINSPRESSO_STRICT_ARCHIVES`, the ABIDE-II spool mechanics),
  `roast.helpers.archive_shards` and `template_config`,
  `utils.archive.member_parts` and `is_unsafe`. Migrated: the archive
  loops of ABIDE-I (NITRC, XNAT scans, FreeSurfer listing), ABIDE-II,
  COBRE, OASIS-I and OASIS-II; the CSV opening of OASIS-III; the site
  listing of IXI. Owner decisions: archive errors narrowed (an
  `OSError` of a template or of the output folder fails the shard under
  its own type), one message form (OASIS-I/II gain a colon: `<name>:
  cannot be read (...)`), a corrupt COBRE tarball is a `Fail` named
  after it (was an exception of the shard), an unreadable IXI image
  tarball no longer aborts the metadata (a warning; its shard reports
  it); `ExtractMembers` drops `..` and absolute members (OASIS-I/III
  FreeSurfer `rename`); sidecar templates signed in `Shard.config`
  everywhere (OASIS-I/II, Bullitt: one re-read after upgrading, see the
  upgrade note). Golden: only the signatures of those shards change.
  Not migrated here: tables (PR B), converters and sidecars (PR C), the
  FreeSurfer archive helpers and the OASIS-III FreeSurfer listing
  (PR D); a corrupt OASIS-III `demo.tar.gz` still stops its top-level
  roaster (now as an `ArchiveError`; PR B makes it a `Fail` of
  `participants.tsv`).
  Review round 1: `is_unsafe` splits on `/` and also rejects empty,
  blank and dots-only parts, any `\` and Windows-anchored parts (`C:`),
  on every platform; `ExtractMembers` gives `rename` the normalised name
  (`member_path`) and drops an output that `rename` puts outside the
  dataset (`root=ctx.layout.root`: not the claim, OASIS-III takes the
  session of a member from its name); the sidecars-only FreeSurfer listings of OASIS-I and
  ABIDE-I list the same names (`archives.names(extractable=True)`), so
  `--sidecars only` writes the sidecars of a full roast (also for `./`
  and `/` names); OASIS-I reads the `mri/orig` runs of `./`-prefixed
  members; Bullitt signs only the templates of the images a subject
  shard converts, when sidecars are written (a narrower selection
  skips again: the scope fuzz); `Reader` converts a folder that cannot
  be listed (`FolderArchive`) to an `ArchiveError`.
* r49: step 6, PR B. Shared table helpers (§5 "Table conventions"):
  `roast/tables.py` (`read_csv`, `read_xlsx`, `read_xls` -> `Sheet`
  with header lookup by name and alias; `clean`; `TableError`;
  `table_action`, the one action of a roasted table; `warn_once`,
  `row_warning`; the ABIDE `Table`, moved and generalised with `nans`,
  `label`, `prefix`) and `roast.attempt` (a reader's error as a `Fail`
  while producing). Migrated: ABIDE-I/II (`abide/tables.py` keeps
  `WIDTH`, `participant_label`, `NANS`), COBRE (CSV not in UTF-8 now
  read as Windows-1252), OASIS-I (columns by name with a positional
  fallback, an ID that cannot be parsed skipped with a warning, an
  unreadable spreadsheet an error of `participants.tsv`), OASIS-II
  (`column_index`, `cell`, `number` replaced), OASIS-III (participants
  read in their action, ages, diagnoses and phenotype tables through
  `attempt`: a data file that cannot be read is an error of its tables,
  no longer of the whole roast; a line break in a phenotype cell is a
  space instead of an error of the table), Bullitt, IXI (xlrd imported
  by the reader only), UNC-Wisconsin. Owner decisions: every roasted
  table is cleaned (the OASIS-III medications tables too: since #43 they
  are trimmed tables written without an escape character), and
  integral floats are written in their shortest form in every dataset,
  in `clean`: on the fixtures, IXI `height` and `weight` (547 cells
  each of the shipped `IXI.xls`, `164.0` -> `164`) and OASIS-III
  `age` of the phenotype and sessions tables (`70.0` -> `70`) change
  once on the next roast; the shard signatures do not change.
  Replaced and removed: `abide.tables.write_table` and `read_csv`
  (`table_action`, `roast.tables.read_csv`). Merged with PR A (r48):
  OASIS-III reads its CSV tarballs through `archives.reading` (`attempt`
  errors: `ArchiveError` and `ValueError`).
  Review round 1: the OASIS-III phenotype rows are built in their
  action (a `delay` or `age` that is not a number is `n/a`, one warning
  per table and column; a subject that is not an OASIS-III ID skips its
  row; a broken header is a `Fail` of its table only), the header is
  cleaned once for the table and its data dictionary, a tarball without
  a file is a `TableError`; `read_csv` numbers rows by physical line
  and refuses empty `encodings`; `attempt` takes `fail_name`,
  `fail_tag`, `fail_what`, `fail_errors`. Owner decision: numeric text
  in the columns that a table's data dictionary declares numeric is
  written in its shortest form (`numeric_columns`, `table_action(sidecar=)`):
  on the fixtures, OASIS-III `participants.tsv` `age` `70.0` -> `70`.
* r50: step 6, PR C. Converter package and sidecar helpers (§5
  "Converter conventions", "Sidecar conventions"). `brainspresso/convert/`
  (`metaimage`, `nrrd`, `analyze`, `nibabel`, `nifti`, `volume`, the
  `CONVERTERS` registry, `convert`, the `Convert` action, one
  `ConvertError`); `utils/metaimage.py`, `utils/nrrd.py`, `utils/vol.py`
  moved there (no shim; `tests/test_metaimage.py` and `test_nrrd.py`
  merged into `tests/test_convert.py`), `utils.io.nibabel_convert` and
  `actions.writers.BabelConvert` to `convert/nibabel.py` (its unused
  `remove=` dropped, `utils.path.fileparts` with it),
  `Freesurfer2Gifti` to `freesurfer/actions.py` (owner decision, no
  shim: `actions/` imports no format package). `roast/sidecars.py`:
  `template_config` (from `roast.helpers`, now `template_config(find,
  names)`, and ABIDE's site variant), `TemplateError`, `read_template`,
  `HeaderSidecar`, `bold_sidecar`, `bold_fields` (from
  `abide/scans.py`, which keeps `scan_actions` and `roast_meta`; no
  re-exports), new `copy_sidecar`, `template_sidecar` and
  `repetition_time` (the TR policy of #43, unchanged, in one
  function); `roast.attempt` gives a `ConvertError`'s message as it is
  (as a `TableError`'s). Migrated: Bullitt (`Convert`,
  `copy_sidecar`), UNC-Wisconsin (`Convert`, the DWI's three outputs
  through `outputs=`), OASIS-I and OASIS-II (`convert.analyze`: the
  pair read in archive order into memory, relabelled before it is
  saved instead of save, load, save; OASIS-II no longer imports OASIS-I's
  roaster), ABIDE-I, ABIDE-II and COBRE (`template_sidecar`), IXI
  (`copy_sidecar`), `freesurfer/bidsify.py`. Fixed: a MetaImage header
  that ends at `ElementDataFile = ` read the folder of the file as its
  data ("Is a directory"), and one cut earlier raised `KeyError`: both
  are a `ConvertError` saying the header is incomplete; compressed
  MetaImage data that neither zlib nor gzip reads, an unknown element
  type, a bad `NDims`/`DimSize`/geometry, and every corrupt NRRD,
  Analyze, MGZ or NIfTI header are a `ConvertError` naming the file
  (were `zlib.error`, `KeyError`, `struct.error`, nibabel's errors);
  the error of a bold sidecar without a TR named the first character
  of its path instead of the sidecar; OASIS-I without (or with an
  unreadable) `T1w.json` fails each sidecar that it gives (was a
  `TypeError` of the whole disc). Wording only: a missing template of
  OASIS-II and IXI is `<name> not found (sidecar template)` (IXI: was an
  engine error on a `None` source), COBRE reads its non-bold templates
  too (an unreadable one is a `Fail` of its sidecar, as in ABIDE).
  Golden: no change. Left: the FreeSurfer validator warnings of #43
  (`hemisphere` column, atlas descriptions), see §8 known bugs.
  Review round 1: an Analyze pair named in upper case (`X.HDR`) finds
  its companion in its own case, else the other (`analyze.pair`); sizes
  declared by MetaImage, NRRD and Analyze headers are computed in
  Python integers and an implausible or too large one is a
  `ConvertError` (an absurd `DimSize` overflowed `np.prod` and raised a
  bare `ValueError`); a singular DWI frame is "unsupported DWI
  gradients" (`LinAlgError` is a `ValueError`); `Convert` lists every
  file of its input as a source (`SOURCES`, `sources_of`); a truncated
  archive member of `analyze_action` is a `ConvertError` naming it
  (was a bare `ReadError`/`EOFError`); `header_tr` decompresses a
  `.NII.GZ` too.
* r51: step 6, PR D. Roaster scaffolding (§5 "Roaster scaffolding"):
  `roast.python_api` builds the `roast()` of ABIDE-I/II, COBRE,
  OASIS-I/II/III, IXI, Bullitt and UNC-Wisconsin (one rule for
  subjects, keys and dataset options; listed signature and docstring);
  `roast.named_keys` and `roast.missing_input` replace the five copies of
  "a missing input is an error only when it is named" (ABIDE-I
  `fs_named`, Bullitt `named`, IXI tarballs, OASIS-I discs, OASIS-II
  parts; log levels and texts kept); `RoastContext.wants_any`;
  `freesurfer/archive.py` (ABIDE-I's `FreeSurferTree`, the OASIS-I and
  OASIS-III relative paths, the listing and unpacking of a tree; ABIDE-I's
  unused `fs_relpath` and OASIS-III's `bidsify_freesurfer` removed).
  Owner decision: IXI and OASIS-III `roast(subs=)` take labels, ranges
  and files as everywhere else (were numbers only; `sub-0002` raised
  `ValueError`); UNC-Wisconsin's go through `subject_labels` without a
  width (`sub-` stripped, files read). OASIS-III FreeSurfer with
  `--sidecars only`: the listing goes through `archives.names` (PR A
  had left it out), so an unreadable tarball is a `Fail` named after it
  (was an exception of its sub-shard) and unsafe members are not
  listed. ABIDE-I's FreeSurfer tree warnings come from the logger
  `brainspresso.freesurfer.archive`. Golden: no change. Step 6 done
  (§8). Review round 1: IXI's `roast()` goes through `ROAST_SPEC` as
  `bx ixi roast` does, so the off key `trace` is no longer roasted by
  default from Python (`keys=["dwi", "trace"]` does); a `Path` (alone
  or in a list) is a file of subjects (`as_list`, `subject_labels`; was
  an error, or nothing selected); `options=` given to a `roast()` whose
  dataset has its own options is a `TypeError` (was silently dropped);
  OASIS-I `roast(discs=)` de-duplicated as on the command line.
* r52: selection options named after the BIDS entities, as
  brainfilter's keywords (owner decision, no deprecated alias):
  `--subs`, `--exclude-subs`, `--sessions`, `--sites`,
  `--exclude-sites`, `--datatypes`, `--suffixes`, `--tasks` become
  `--sub`, `--exclude-sub`, `--ses`, `--site`, `--exclude-site`,
  `--datatype`, `--suffix`, `--task` (and the `--empty-*` negations,
  which cyclopts derives); there was no `--exclude-sessions` and no
  other plural entity filter. The config keys and `BRAINSPRESSO_OPT_*`
  variables follow (an old key is an unknown key, as any other, with
  "did you mean"); `roast(sub=, exclude_sub=, ses=, datatype=, suffix=,
  task=)` (`SELECTION_ARGS`, `FILTER_ARGS`, all in its signature; an old
  keyword is a `TypeError` that names the new one), `run_compost(sub=,
  ..., site=, exclude_site=)`, `Dataset.selection(sub=, exclude_sub=,
  ses=, datatype=, suffix=, task=)` and the fields of
  `SelectionOptions`, `SessionOptions`, `SiteOptions` and
  `FilterOptions`. Kept: the `Selection` fields (§3),
  `roast.scope(subs=)` and the scope records, the per-run source
  options `sites`/`exclude_sites`, the `Args` group names (`select`,
  `sessions`, `sites`, `filters`), `Dataset.sessions`,
  `subject_selection`, `GrindOverrides.exclude_subs` and the grind
  `Query` fields (contract of §7, not options yet). The step-3 flag
  snapshot holds the new names. Golden: no change (the cases use none
  of these options). Review round 1: `roast()` takes `datatype=`,
  `suffix=`, `task=` again (only `ses` was mapped, so the BIDS filters
  had become unreachable from Python), in its signature and docstring;
  `Dataset.selection` maps them too. `GrindOverrides.exclude_subs` is
  renamed with step 7. Known: `roast(task=)` alone keeps the sidecars
  of images without a `task` entity (`Selection.keeps` of metadata:
  "may apply"), e.g. `T1w.json` without its image; with `datatype=` it
  does not arise.
* r53: internal selection names match the command line; record
  back-compat dropped (owner decision: the shard signatures, task and
  scope records and manifest formats of the refactor were never used
  in production). Renamed (§3, §5): the `Selection` fields `sub`,
  `exclude_sub`, `ses`, `datatype`, `suffix`, `task` (and the key specs
  of every roaster), `roast.scope(sub=)` and the scope records (`sub`;
  `{"kept": [...]}` or `{"sub": [...], "exclude_sub": [...]}`), the
  per-run source options `site`/`exclude_site`,
  `subject_selection(sub, exclude_sub)` (and the harvest helpers of IXI
  and CoRR), `FilterOptions.filters()` (`datatype`, `suffix`, `task`),
  the `Args` group `select` (now `subjects`, `SubjectOptions`), the
  `Dataset.sessions` flag (now `has_sessions`, as `has_sites`),
  `GrindOverrides.exclude_sub` and the grind `Query` fields
  (`datatype`, `suffix`, `extension`; the contract tests follow). The
  translation layers of r52 are gone: `SELECTION_ARGS` and
  `FILTER_ARGS` (`roast()` passes its filters as they are; `FILTERS`
  holds their help) and the mapping of `Dataset.selection`; the former
  plural keywords are still a `TypeError` that names the new one
  (`bids.select.FORMER_NAMES`, `check_former_names`). Removed: the
  in-place upgrade of task records of before scopes (`Engine.plan`,
  `_rewrite`; r44) and its "no re-run after the upgrade" promise, the
  upgrade notes of step 6 PR A and of the step-7 signature bump, the
  note on lock files of earlier refactor versions (§4), and the "keep"
  branch of `MIGRATION_RULE`, with the constant itself: under
  `--if-exists update`, a file with no recorded hash that differs from
  the render is backed up to `<state>/replaced/` and replaced, engine
  and hosted roasts alike (owner-approved rule, unchanged).
  `_SIGNATURE_VERSION` is bumped to 2 (simpler than resetting the
  format: a record of any earlier format has another signature, so it
  is never reused, scoped or not). Kept, for datasets written by
  `main` (not by this refactor): manifests without `schema` read as is
  (and `scripts/migrate_layout.py`), the earlier SLIM template hash
  (`PREVIOUS_TEMPLATES`), ABIDE-II's renamed phenotype tables, the
  `<name>.lock` note of the download locks, `Selection.keep_subject`
  and the deprecated command-line aliases. Tests removed: the upgrade
  test of the engine and the "keep" variants of the hosted and engine
  no-hash tests; the "keep"-only ones now check "replace". Golden: only
  the task records change (the names in the scope records, and the
  signatures: version 2); no output file, manifest or log line.
* r54: PRIME-DE plan P1, two generic CLI attributes. `Dataset.help_group`
  (default "Origins", `catalog.DEFAULT_GROUP`) and the generated
  `catalog.GROUPS` (entries outside the default panel; empty for now):
  `cli.build_app` sets the panel of every entry, placeholder or
  registered, so `bx --help` still imports no dataset (§6, "`register`,
  the catalog and `cli.main`"). `Dataset.default_layout` (default None:
  `DEFAULT_LAYOUT`): the layout of a new dataset without `--layout`,
  under every value the user gives (command line, then
  `BRAINSPRESSO_OPT_*`, then config files) and under the detected layout
  of an existing dataset (`resolve_layout(default=)`; §6, "Layouts");
  `info` and `bx config show` print it when set (`layout = "sites"  #
  dataset default`), the `--layout` help names it. It must be one of
  `layouts` (`TypeError` at class creation, `Dataset.check_default_layout`);
  a caller's `child_kind` wins over that of a `sites:<kind>` default; with
  a `sites` default the deprecated `--site-layout X` alone means
  `sites:X`. `register` gives the app the dataset's own `help_group`
  (datasets outside the catalog too); `GROUPS` serves the placeholders
  and broken stubs. No dataset changes either attribute yet.
* r55: archive member index (§4 "Archive member index"): one generic
  mechanism for every archive dataset (owner decision). Format (one
  gzipped JSON file per archive, package data `index/<dataset>/*.json.gz`
  next to the dataset; members `[path, size, offset]`, no subject field: the
  dataset's `index_subject`), keying (name and size, then ETag else
  Last-Modified when both sides have one) and stale rule (one warning,
  then as without an index), `Source.with_indexes` /
  `Source.attach_indexes` / `Source.archives`, `meta["index"]`,
  `harvest --dry-run` (anonymous HEAD of indexed archives only) and
  `info`; `RemoteFile.stat()`; S3 entries carry their ETag. Maintainer
  script `scripts/make_archive_index.py` (streamed, never stored; zip
  by ranges; cut streams restart their archive; resumable; `--check`,
  `--local`, `--url`). No index is bundled yet (owner decision: built by
  the maintainer). Refined from the plan: `index_subject(parts,
  archive)` is a `Dataset` method (the archive layout is the dataset's,
  whatever source serves it; the archive's name names the one subject
  of some), indexes are in one folder per dataset
  (`index/<name>/`), static sources are probed only in a dry run, and
  an index that cannot be checked is attached as "unknown" (shown as
  such, never a reason to skip an archive).
* r56: archive indexes decide (§4 "Archive member index",
  "Decisions"; plan item I3). With a subject selection and a trusted
  index ("match", or "assumed" for the local copy that `--if-exists
  skip` keeps; never "stale", "unknown" or a host size alone), harvest
  skips archives that hold no selected subject and no member of no
  subject it needs (`Dataset.index_needs`, True by default;
  `Dataset.index_skip`), and, for sources that hold their subjects in
  their archives (`Source.subjects_in_archives`) whose archives are all
  indexed and trusted, checks `--sub` as a hosted listing is
  (`check_selected_subjects(place=)`) before any download. Real
  harvests send one HEAD per indexed archive whose index may decide
  something (`index.decisive`), only with a subject selection; without
  an index, nothing changes. `--sub` on harvest for ABIDE-II, COBRE,
  OASIS-I/II only with bundled indexes; archives without a trusted
  index are reported (one warning), named discs/parts are never
  skipped, skipped archives are recorded in the state folder and the
  OASIS-I/II roasters do not report them missing when they hold no
  selected subject. Wired: ABIDE-II, CoRR, COBRE, OASIS-I, OASIS-II,
  IXI (errors only); GSP left out. Compost unchanged.
* r57: PRIME-DE plan P2, the core and two pilot collections
  (`prime-ecnu`, `prime-ecnu-chen`; §6 "PRIME-DE collections"). One
  dataset per collection (owner decision): a data-only `Collection`
  (with the fields later collections need: several page tables and
  per-session tables, value aliases, units, dates of birth, curated
  tables, archive tables, extra keys, named rename rules, any SPDX
  licence, access, kind, per-collection `--sub`), one `PrimeDataset`
  class and one roaster for all, the catalog entry `dataset(name)` with
  `catalog_names` (`scripts/make_catalog.py` reads such functions; both
  pilots in the "PRIME-DE collections" panel). Harvest: whole archives
  from `s3://fcp-indi` (`PrimeS3`, plugged into the archive indexes of
  r56), the INDI page tables from NITRC. Roast: members remapped and
  repaired, sidecars after their images and below the templates, tables
  in the finalize hook, notes printed after the display, `--sub` checked.
  Curated tables in a separate data package (`brainspresso-prime-data`,
  CC BY-NC-SA 4.0, the `prime-data` extra; owner decision). Archive
  repairs in `bids/repair.py` (hosted output unchanged);
  `Reader.links`. Golden and validator fixture `prime-ecnu`. Not in this
  step: the umbrella `bx prime` (P3), the other collections, encrypted
  archives, bundled indexes (maintainer).
* r58: PRIME-DE plan P3, the umbrella `bx prime` on a generic
  `CompositeDataset` (`datasets/composite.py`; §2, §6 "Composite
  datasets"). Its sites are the collections (`--site` with aliases); in
  the default `sites` layout every command runs the collection's own on
  `PRIME-DE/<site>/` (one tree with `bx prime-<site>`), under the
  existing run locks (the parent and its sites, the collections' own
  `Dataset.run` nested; compost: their bodies under the exclusive
  locks), and the parent gets a README and a merged participants table
  (no description). Merged layouts (`study`, `flat`): collections in
  `sourcedata/<site>/`, copied into one raw dataset, site codes only
  where labels collide (decided once, `<state>/sites.json`), merged
  tables (`site`, `species`, `license`), the SPDX expression of the
  licences merged. Failures of a collection are reported after the
  others ran. Golden and validator fixtures `prime`, `prime-sites`.
  Review: `--sub` routed only by complete listings, merged `--sub` with
  the codes decided by the roast, members' locks in merged layouts,
  late collisions refused before any work, unique site codes,
  `SubjectsNotFound`, inherited bval/bvec/tsv pushed down.
* r59: PRIME-DE plan P4, batch A: the 14 public single-archive
  collections with a page table (`prime-amu`, `-ion`, `-mcgill`,
  `-mountsinai-p`, `-mountsinai-s`, `-newcastle`, `-nin`, `-nki`,
  `-oxford-pm`, `-princeton`, `-sbri`, `-ucdavis`, `-uminn`, `-uwo`),
  declarations only (no core change). Owner constraint: no full-archive
  pass from the cloud session, so their listings
  (`tests/data/prime/<site>.txt`) are the members of the first 32 MB of
  each archive: rename rules cover the sampled quirks (`qcq-<scanner>`
  dropped, two `acq` entities merged) plus the generic repairs, keys the
  sample does not show come from the modalities of the INDI page (listed
  in `test_prime.SAMPLED`), and each declaration says what was sampled.
  Messy page tables are read by value aliases and extra columns that
  keep the text (ranges, "over 10 y.o", `NA`, `Mmulatta`); every
  collection has bundled tables too (`make_prime_phenotypes.py`, with
  `--sessions` for nki's `sessions.tsv`). Rows of a page table whose
  subject the archive does not hold (`roasted_subjects`: seen by its
  shards, or on disk) are not written, with one note naming them
  (princeton lists 032114/032115, its archive holds 032144); sessions
  tables are written for the subjects on disk only, with the rows of
  their session folders. Samples come from the tables
  (`phenotype.sample_summary`), prose facts labelled "from the INDI
  page". The page tables as fetched are kept verbatim in
  `packages/brainspresso-prime-data/pages/` (CC BY-NC-SA 4.0, not
  installed, `-text` in `.gitattributes`), where table-driven tests read
  them with their maps (digest, one row per listed subject or session,
  species). Pages generated from the declarations
  (`scripts/make_prime_docs.py`, `--check` in the tests). Synthetic roasts
  of nki (sessions table), mountsinai-s, ion; BIDS-validator fixture
  `prime-nki`.
* r60: follow-ups of the umbrella (r58). `actions.LinkOrCopy` (§5): a
  hard link of a file already on disk, a copy where no link can be made
  (`LINK_ERRNOS`) and always for small text files (`TEXT_SUFFIXES`,
  `TEXT_NAMES`); `IfExists`, digests and records are those of the
  `Action` core, except that a stale link (its source rewritten) is
  linked again (`different`/`update`; `skip`: only a copy of the same
  size and time); no write ever goes into a linked file (temporary file
  renamed over the name); `Action.set_times` (a link keeps its source's
  times). Merged composite layouts link the members' images instead of
  copying them (stored once; layout guide). `route`/`complete_subjects`:
  only bundled indexes that match a local copy by size and time
  (`ArchiveIndex.verify_file`), or the host copy as listed, exclude a
  subject; the pristine participants table is positive evidence only
  (`listed_subjects`, in `known_subjects`): a subject of an archive
  replaced by a larger one, or re-packed to the same size, is roasted.
  Engine: `Fail(mark=)` and the `marks` of a task record. PRIME-DE: an
  unreadable archive (`archives.UNREADABLE`) is reported, with a note,
  and `--sub` is not checked against the subjects its shard did not see
  (`unreadable_archives`), instead of "no selected subject"; other
  shard failures still check `--sub`. `Action` checks the digests of
  its outputs on the temporary files, before the rename (a mismatch
  leaves the output as it was), with the algorithm, not the digest, as
  the name of the algorithm (a latent swap). `tests/validate_bids.py`
  reads the BIDS version of a downloaded schema before its temporary
  folder is deleted (it failed at the end without `--schema-cache`).
* r61: PRIME-DE plan P5, batch B: the public single-archive collections
  whose INDI page has no table: `prime-caltech`, `-iscmj`, `-lyon` (alias
  `crnl`), `-neurospin`, `-ohsu`, `-rockefeller`; facts from
  the INDI pages and the first 32 MB of each archive (owner constraint:
  no full-archive pass). Their bundled participants tables are written
  by `make_prime_phenotypes.py <site> --listing tests/data/prime/<site>.txt`
  (new: the subjects of a listing, the species of the declaration, its
  `defaults`), so they list the sampled subjects only; the roast adds a
  row for every other subject of the archive (species and `defaults`).
  Sex and age are filled only where the page gives them for every
  subject ("both male", "All female", "5 years": `defaults`, cited in
  `participants.json` through `column_notes`); ranges stay prose in the
  `sample`. One core option, mixed-species collections:
  `Collection.species` may be a tuple (`species_names`, `mixed`); a
  subject that no table gives a species gets `n/a`
  (`default_species`: `complete`, page tables without a species column,
  archive tables), with one roast note ("species unknown for N subjects
  of a mixed-species collection"); README, help, `info`, the umbrella's
  README and `info` list every species, its merged participants keep
  `n/a`. iscmj and rockefeller use it (curated tables: species only where
  a source gives it per subject, so `n/a`); iscmj takes the species, size
  and licence of the PRIME-DE table of collections over its own page (an
  unfilled template). The data package is 0.2.0 (`__version__`,
  `DATA_VERSION`, required by the `prime-data` extra); an installed
  package without a collection's table says "brainspresso-prime-data
  <version> has no participants table for <site>: upgrade it".
  `make_catalog.py` patches the entries it writes into the live catalog
  only while it computes the other tables (`patch.dict`: the umbrella
  loads its members by name), then restores it. Synthetic roasts of
  caltech (no sidecars), neurospin (misspelt keys), rockefeller (mixed
  species); umbrella roasts of `--site crnl ohsu` and `--site
  rockefeller`.
* r62: PRIME-DE plan P6, batch C: the two collections whose BIDS tree is
  at the root of their archives (`wrapper=None`): `prime-rochester`
  (listed in full, 3 cynomolgus macaques: bold named without a task,
  `default_task="rest"`; `{}` sidecars; field maps `epi`; the page
  table's "Macaque fascicularis" a value alias; 7-digit labels) and
  `prime-uwmadison` (592 rhesus macaques, 30 parts
  `UWMadison/site-uwmadison_part<n>.tar.gz`, 167 GB; sampled on the
  first 4 MB of parts 1, 2 and 30; not `unc-wisconsin`).
  UW-Madison is the first collection with `participants="archive"`
  (part 1's quoted `participants.tsv`/`.json` win; the page table
  `uwmadison.csv`, the same rows, then the bundled table, while part 1
  is not harvested) and `harvest_subjects=True` (`--sub` without
  indexes: every part is downloaded; with bundled indexes, the
  generic #53/#54 machinery skips the parts of no selected subject: no
  part-to-subject table in code). Core gap fixed: harvest gives each
  source the keys of its own group (`Wants.restrict`), so the s3 source
  of `raw` never saw `meta` and its index skipped part 1 (the tables);
  `PrimeDataset.index_needs` reads `Wants.unrestricted()` (new: the
  keys of the whole harvest), so `harvest --sub` keeps part 1 only when
  `meta` is among the wanted keys (not with `--keys raw`). `--keys meta` alone runs no s3 source (`plan_sources`): for a
  `participants="archive"` collection `PrimeDataset.harvest` then also
  fetches the archives whose trusted index holds the top-level tables
  (`table_archives`); without indexes, which archive holds them is not
  known (a warning: harvest `--keys raw meta`). The roast note of tables
  not staged names only those archives where an index says which, and
  gives the command that gets them (`--keys meta` with indexes, `--keys
  raw meta` without). A collection is in parts when its archives share
  one folder (`Collection.parts_folder`, `archive_summary`: `info` and
  the docs say "30 parts, first to last"). The PRIME-DE tests read and
  write text files as UTF-8 (Windows CI decoded the README's en dash with
  cp1252), as do the config loader (YAML) and `skipped_archives`. Smaller changes: `PrimeS3.list` lists a folder of parts
  once (`UWMadison/`: one request, not 30); the roast note of tables not
  staged names the first three of many archives (`roaster.some`); the
  README and roast help say where an archive-table collection's table
  comes from; the docs generator handles collections in parts (glance
  row "30 parts, first to last"), without sessions, with a listing
  that starts with top-level files, and the archive's own table. Data
  package 0.3.0 (tables of rochester and uwmadison; the `prime-data`
  extra requires it). Tests: synthetic roast of rochester; uwmadison in
  three parts on the fake bucket with fixture indexes (`--sub` skips a
  part, keeps part 1 for `meta`, the archive's table wins; `--keys raw`
  skips part 1 too and the roast says so; without indexes every part is
  downloaded); umbrella roast of `--site rochester uwmadison`.
* r63: PRIME-DE plan P7 and P8, batches D and E. `prime-madi700`
  (MADI@700, `bordeaux24.tar.gz` of 2026-04, the owner's source, not the
  `BORDEAUX24/` pre-release folder; sampled on its first 32 MB): BIDS
  under a `MADI@700/` wrapper with AppleDouble (`._*`) and `.DS_Store`
  members (junk, dropped as before; `Collection.unwrap`), its own
  `participants.tsv` (`participants="archive"`; the page table
  `MADI@700.csv` is `curated`: fetched, not read, the bundled copy has
  the archive's lower-case labels), labels `sub-m01`. Licence: the
  archive's description (CC BY-SA 4.0, `CC-BY-SA-4.0`), while the INDI
  page says CC BY 4.0 (unsettled; the README names both). Derivatives
  (new, generic: `collection.Derivative`, `Collection.derivatives`,
  `spaces`): with `--keys derivatives` (off by default: `KeySpec.off`;
  the composite's `keys_for` now carries its members' `off` keys, so
  that `bx prime`'s default still covers every choice) the members below
  `derivatives/<folder>/` go to `derivatives/<name>/` after the
  derivative's renames (`brain_extraction`: `_T1w_space-orig_desc-brain_
  mask` loses its `T1w`; `madi@700-template` becomes `madi700-template`
  with `tpl-MADI700/`), sidecars read leniently and completed (declared
  `fields`, `SpatialReference` of non-standard spaces: `space-orig` ->
  the subject's raw T1w as a `bids:raw:` URI, `space-NMTv2` -> the NMT v2
  paper), `bids:` URIs of the archive's links rewritten through the
  renames (`Collection.rewrite_uri`), images of such a space without
  sidecar given one; curated description (`DatasetLinks` to the raw
  dataset and the other derivatives, relative to the layout), README and
  `.bidsignore` (folders that are not datatypes, images whose REQUIRED
  `SkullStripped` no source gives). Core fix: `RoastContext.keeps` kept
  no file of a derivative's `tpl-<label>/` or `atlas-<label>/` folder
  (`Selection` skips unknown top-level folders): such files, of no
  subject, are kept. Derivative names are those of the pre-release
  folder (`tests/data/prime/madi700-derivatives.txt`); the archive's
  past 32 MB are unverified. In `bx prime`, the sites layout has them in
  `PRIME-DE/madi700/derivatives/` (the member's tree); merged layouts do
  not merge derivatives yet (F2). `prime-utrecht` (`utrecht.tar.gz`,
  alias `NINPBBUtrecht`: the older `NINPBBUtrecht.tar.gz` is not
  harvested; equality of their full listings is a maintainer step): 51
  post-mortem brains of the 40 species of the page (`species` tuple);
  `label_species` writes `sub-032224PanTroglodytesTroglodytes` as
  `sub-032224` (`--sub 32224` works), its shard stages the map of labels
  and species (`sourcedata/archive-tables/<archive>/labels.tsv`, `meta`
  wanted; `roaster.Labels`), which `finalize` reads into the `species`
  column (per-subject evidence, over the bundled table, made from the
  labels of the listing by `make_prime_phenotypes.py --listing`). Labels
  are decided once from the whole listing (`Collection.labels`, review
  of #62): labels without a species keep themselves (a bare `sub-032224`
  wins its number), then, in sorted order, a species label takes its
  number unless it is taken, else keeps the archive's label (unique:
  every label of the archive is reserved; a note); the roaster takes the
  listing from the bundled index when it matches the file, else from a
  listing pass before the extraction, and `index_subject` (per archive,
  from its index), `make_prime_phenotypes.py` and `make_prime_docs.py`
  use the same mapping. `bids:` URIs and `IntendedFor` follow the BIDS
  labels; `bids::` in a derivative's sidecar takes that derivative's
  renames. A species that the page does not list is kept (a note, for
  the subjects on disk). The members of a derivative are of their
  subject in archive indexes (`subject_of` through `remap_derivative`),
  and its files of no subject are needed by a harvest of `raw`
  (`index_needs`), so that `--sub` keeps their archive. A derivative's
  names (folder, output, link) are its own (`__post_init__`; `raw`
  refused). MADI@700 has `width=None` (labels `m01`): a number given to
  `--sub` is a `UsageError` naming a label of the collection
  (`roaster.check_labels`, from `bx` and the Python API). Shard configs gain
  `label_species`, `derivatives`, `spaces` only where set (other
  collections' signatures unchanged). Data package 0.4.0 (tables of
  madi700, utrecht; `MADI@700.csv` in `pages/`). Tests
  (`tests/test_prime_batch_de.py`): synthetic archives (wrapper and
  junk, derivatives, template-space file; species from labels,
  collisions), umbrella runs (`--site MADI@700 --keys derivatives`,
  `--site NINPBBUtrecht`); validator fixtures `prime-madi700` (every key,
  derivatives included) and `prime-utrecht`: warnings only.
* r64: PRIME-DE plan P9 and P10 (r63: P7/P8, another branch). P9:
  `prime-georgetown`, a collection of derivatives only (owner decision
  7): the AFNI datasets of `georgetown.tar.gz` (13 MB, listed in full:
  `Archakov2020/<Do|Ra>/<M>_{Anatom,AtlasSegm,Stats}+orig`, `Ra_StatsEarly`)
  are converted by the new `convert/afni.py` (registered for `.HEAD`
  and `.BRIK`) into `derivatives/archakov2020/`: `space-orig` underlay
  (`desc-underlay_T1w`; by its history the D99 template warped to the
  monkey, `SkullStripped`), `atlas-D99_dseg` (+ `.tsv` of the 196 labels
  of `ATLAS_LABEL_TABLE`), `task-piano_..._desc-<trained|early>_stats`
  (4D, `VolumeLabels`, `Statistics`, `Figures` of the archive's readme
  in the sidecar), every sidecar's `SpatialReference` the underlay;
  `.bidsignore` for `_stats` (BEP041); participants (sex from the
  page's prose) in the derivative; the raw dataset has no subject (the
  validator: warning `SUBJECT_FOLDERS`; a participants table there would
  be an error). P10: `prime-nimh`, `-nimh-ct`, `-oxford`,
  `-carmen-lyon`, `-ucdavis-amaral` (owner decision 3): declarations from
  the INDI pages, page tables mapped (nimh, oxford, carmen-lyon) or
  curated (nimh-ct per session, ucdavis-amaral per scan age: bundled
  tables by hand), keys from the PRIME-DE table (unverified); harvest
  guidance, decrypted-copy roast, `--decrypted` (see "Derivatives and
  encrypted collections"). `Collection` gains `password`, `agreement`,
  `afni_name`, `afni`, `ANY`; `COLLECTIONS` is sorted by site. Data
  package 0.5.0 (tables of the six; the five page CSVs; 0.4.0 is r63's). Docs pages
  generated for the six (derivative contents; access sections), index
  and origins tables. Tests: `test_convert_afni.py` (hand-written
  HEAD/BRIK, `tests/afni_utils.py`), `test_prime_georgetown.py`,
  `test_prime_encrypted.py` (no prompt, ciphertext never opened);
  golden and validator fixtures `prime-georgetown` (0 errors) and
  validator fixture `prime-nimh`; the umbrella's golden key lists gain
  `underlay`, `atlas`, `stats`. Review of #63: `wrapper=ANY` strips only
  the wrapper an archive shows (`Collection.detect_wrapper`: a top
  folder holding `sub-*` or `dataset_description.json`, never a BIDS
  folder, `BIDS_FOLDERS`; the first one of the archive, `remap(wrapper=)`),
  so `derivatives/`, `code/`... of a tree at the root stay out of raw (a
  note); `afni_member` takes one leading folder with `ANY`; malformed
  AFNI attributes are `ConvertError`s naming the HEAD (`statistics`,
  `volume_labels`, `label_table`, `ijk_to_dicom` take `name`); `to_nifti`
  keeps the stored data type (one factor: the NIfTI scale; several:
  float32) and codes sform/qform by the view (`xform_code`: +orig 1,
  +acpc 2, +tlrc 3 Talairach, 4 MNI, else 5 template); the decrypt
  command quotes paths per platform (`shell_quote`: `shlex.quote` on
  POSIX, `list2cmdline` on Windows; docs pages POSIX); `info` uses the
  layout's `sourcedata/`; harvest guides for the ciphertexts on disk and
  names a failed download; `--decrypted` is refused for a collection of
  several archives.
  Merged after r63: `Collection.derivatives` (`Derivative`: the
  derivative datasets of a raw collection's archives, copied with the
  key `derivatives`) and a derivatives collection (`kind="derivative"`:
  its archive's AFNI datasets converted into `derivatives/<afni_name>/`,
  `datasets/indi/prime/afni.py`, `afni_description`, `afni_readme`) are
  two mechanisms: the field `derivative` became `afni_name` (the method
  `Collection.derivative(link)` of r63), the module `derivatives.py`
  `afni.py`; a derivatives collection has no `derivatives` and no key
  `derivatives`; georgetown declares its space as r63's `spaces`
  (`orig` -> its underlay: `spatial_reference`) and `width=None`;
  `wrapper=ANY` lives in `unwrap`; `COLLECTIONS` stays sorted by site.
* r65: licensing of the packages. Third-party data leaves the
  brainspresso package for two data packages of the repository, split
  by licence class: `packages/brainspresso-data-open/`
  (`brainspresso_data_open` 0.1.0, the `data-open` extra; `MIT AND
  CC-BY-SA-3.0 AND CC-BY-SA-4.0 AND LicenseRef-FreeSurfer`: IXI's
  `IXI.xls`, `bvals.txt`, `bvecs.txt`; the FreeSurfer lookup tables,
  with the full FreeSurfer licence prefaced as its Part B 1(b) asks, in
  `freesurfer/LICENSE.txt`; the MADI@700 table) and
  `packages/brainspresso-data-nc/` (`brainspresso_data_nc` 0.6.0, the
  `data-nc` extra, continuing the numbering of
  `brainspresso-prime-data`; `MIT AND CC-BY-NC-SA-3.0 AND
  CC-BY-NC-SA-4.0 AND LicenseRef-Bullitt-CASILab AND
  LicenseRef-INDI-FCP-CC-BY-NC AND LicenseRef-PRIME-DE-DUA`: the FCON1000
  participants table, the Bullitt one (terms not verified: treated as
  non-commercial), the ABIDE phenotype dictionaries, the other PRIME-DE
  tables, and `pages/`, the test fixtures). `brainspresso-prime-data`
  0.6.0 is an empty package that requires both (upgrading removes the
  0.5.0 module; brainspresso reads only the new ones), and the
  `prime-data` extra is an alias of `data` (both: MADI@700 is open).
  `datasets/bundled.py`: `PACKAGES` (distribution, module, extra,
  required version), `bundled_table(package, path)` (a path or None),
  `missing_note` ("install it", or "upgrade it" with the version
  brainspresso needs: the PRIME `missing_table` generalised),
  `TEMPLATES` (templates folders whose files moved, with their
  patterns): `RoastContext.resource` finds them in the package after
  `sourcedata/` and the templates (`template_resource`), and
  `copy_templates` turns those it cannot find into one `Note`
  (`actions.Note`: a done row with a message, the generic form of the
  PRIME roaster's) instead of a `Fail`. Fallbacks without a package
  (a note naming the extra, no error): IXI participants with the
  subjects on disk and their site, no dataset-level gradient table
  (subjects keep theirs); Bullitt participants with the subjects on
  disk; FCON1000 participants with the subjects and their site (a
  warning); ABIDE phenotype tables without dictionaries; FreeSurfer
  derivatives without their `atlas-*_dseg.tsv` (`lookup.missing_luts`;
  `write_lookup` raises `MissingLookup`); PRIME as before. What stays
  in the core: the OASIS-3 phenotype dictionaries (NACC UDS forms, the
  Knight ADRC codebook, NHANES drug codes: `LicenseRef-NACC-UDS`, owner
  decision) and (until they were reworded in brainspresso's own words, which made
  the core `MIT AND LicenseRef-NACC-UDS`) the README templates of COBRE
  and OASIS-1/2/3, which quoted their fact sheets
  (`LicenseRef-Fact-Sheet-Quotations`);
  `utils/schemas/` (unused; BIDS specification text, CC BY 4.0) is no
  longer shipped. Core metadata: PEP 639 in setup.cfg
  (`license_expression = MIT AND LicenseRef-NACC-UDS AND
  LicenseRef-Fact-Sheet-Quotations`, `license_files`; build requirement
  `setuptools>=77`, the licence classifier dropped). `LICENSES/` and
  `REUSE.toml` cover the repository (code and documentation MIT; data,
  printouts and artwork their own), `reuse lint` (6.3.0) in the lint
  workflow; `test_package` checks that the shipped files of each package
  are under the licences its metadata declares (from REUSE.toml).
  Tests: `BRAINSPRESSO_REQUIRE_DATA` (the former
  `BRAINSPRESSO_REQUIRE_PRIME_DATA` still read), markers
  `requires_data_open`, `requires_data_nc`, `requires_data` (and
  `requires_prime_data`: both), fixture `no_data` (the fallbacks of each
  moved table). Goldens unchanged, but for the README of the PRIME-DE
  collections, which names the data package of the curated table.
  `docs/licences.md`. Review of #64: without `data-nc`, FCON1000 refuses
  `--where` (`Project.participants_missing`: a `UsageError` naming the
  extra, not a selection of nobody) and warns once per run
  (`indi.harvest.prepare`); without `data-open`, IXI's missing gradient
  tables are one note and the subjects without a table of their own
  skip their DWI (an invalid table is still an error); the ABIDE
  dictionaries declare no numeric column, so the phenotype tables are
  the same with or without `data-nc` (tested); the
  `brainspresso-prime-data` shim resolves only once the data packages
  are on PyPI (its README, docs/licences.md).
* r66: selection on brainfilter (P8, brainspresso#9;
  `docs/design/p8-brainfilter-migration.md`). brainfilter pinned to
  `bbf34d5`, openneurofs (>= 0.1.0rc1) and fsspec added. `bids/select.py`
  builds a `BidsFilter` from the fields of `Selection` and keeps the
  dataset files, optional folders, hidden files and `exclude` as policy
  (§3); `BidsName`, the companion and datatype tables, `_classify`,
  `_check` and `applies` are deleted, their call sites read names with
  `PureBidsPath`. `keeps` gives a sidecar of an image its image's verdict
  (the `roast(task=...)` bug), `could_keep` replaces `keeps(...,
  partial=True)`, `may_apply` and `matches` are new; `KeySelection` on
  brainfilter's kinds, `keys._restrict` meets the base filters. Globs in
  every label. `bx roast --datatype/--suffix/--task`. OpenNeuro snapshots
  are listed through openneurofs, pruned to the subject folders the
  selection may keep (1 request for the tag, 1 for the top level, 1 per
  folder kept; one recursive listing without a subject filter), with
  brainspresso's retries, errors and S3 fallback. Tests: the parity
  harness (cases and 4000 seeded draws, every difference in a class of
  section 4 of the plan), the record pins, the startup imports
  (`bx --help`, `bx openneuro --help`: no brainfilter, fsspec,
  openneurofs), recorded OpenNeuro answers with request counts, a live
  test (`BRAINSPRESSO_LIVE=1`) and a speed benchmark
  (`BRAINSPRESSO_SLOW=1`).
  Review of #9: `exclude_sub` keeps the top-level sidecars (plain
  `Not`), so pruned and whole listings select alike; a sidecar stands
  for its data file only if the filters match it; keys and blood
  sidecars follow their data files; `could_keep` rules out by suffix
  only claims of data files; key metadata judged with the base filters;
  glob subjects in `check_selected_subjects`, archive plans and
  `RoastPolicy.covers`; hosted roasts follow their listing; OpenNeuro
  lists per folder only up to 8 subjects or a quarter of them, retries
  429, keeps its timeouts (`openneurofs < 0.2`); the parity harness runs
  `tests/legacy_select.py` (to be deleted one release after the merge).
* r67: shorter pristine paths of the INDI hosted projects (owner):
  `sourcedata/fcp-indi/[<site>/][<target>/]<path in the remote dataset>`
  (`meta["pristine"]`, `engine.remote_entry`) instead of the whole key
  under `data/Projects/` (`INDI/SIMON/rawdata/...`), which repeated the
  dataset and the bucket's root folder. `meta["remote"]` and the
  manifest's `remote_root` are unchanged; the next harvest moves the
  copies of older harvests (`roast.hosted._move_legacy`).
