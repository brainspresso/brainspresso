"""
Natural Scenes Dataset (NSD): `bx nsd`.

The raw data of NSD are a BIDS dataset on the public bucket
`s3://natural-scenes-dataset` (`nsddata_rawdata/`): harvest places them
as a hosted dataset (`roast.hosted.harvest_hosted`: images placed
directly, metadata downloaded to `sourcedata/natural-scenes-dataset/`
and roasted), with the experiment files (`--folders sourcedata`) and
the stimuli (`--folders stimuli`) if asked for (`harvest.EXTRAS`).
`roast` and `compost` are those of every hosted dataset; the sidecars of
the bucket lack `TaskName` (REQUIRED for BOLD), which the roast fills from
the task entity (`bids.hosted.TaskNames`, with `--repair`).

Access is under the NSD Data Access Agreement (a form on the NSD
website): the bucket does not check it.
"""

from pathlib import Path

from humanize import naturalsize

from brainspresso.bids.harvest import format_summary, summarize
from brainspresso.bids.hosted import TaskNames
from brainspresso.bids.select import Selection
from brainspresso.datasets.base import Dataset
from brainspresso.datasets.nsd.harvest import BUCKET, FOLDER, collect
from brainspresso.roast.hosted import harvest_hosted

HELP = """
Natural Scenes Dataset (NSD): 7T fMRI of thousands of natural scenes

* **Modalities**    7T fMRI (NSD core, rest, localisers, retinotopy,
                    imagery, synthetic), T1w, T2w, SWI, angio, dwi,
                    physiology; ~40 sessions per subject
* **Populations**   8 healthy adults
* **Host**          s3://natural-scenes-dataset (AWS Open Data)
* **License**       NSD Data Access Agreement (research and education only, no redistribution; fill it in before use)
* **URL**           https://naturalscenesdataset.org
"""  # noqa: E501


class NSD(Dataset):
    """NSD, from its public bucket (raw data, hosted as BIDS)."""

    name = "nsd"
    folder = "NSD"
    title = "Natural Scenes Dataset (NSD)"
    help = HELP
    subject_width = 2
    has_sessions = True
    hosted = True
    harvest_jobs = 8
    option_defaults = {"harvest": {"insecure": False}}
    folder_choices = ("sourcedata", "stimuli")
    commands = ("harvest", "roast", "compost", "info")

    def describe(self, command):
        """Help of the commands."""
        if command == "harvest":
            return (
                "Download (a subset of) the raw data of NSD, as BIDS.\n\n"
                "Metadata (sidecars, tables, top-level files) that applies "
                "to the selected data files is always included. Images are "
                "placed directly; metadata is downloaded to "
                f"`sourcedata/{FOLDER}/` and roasted (repaired, trimmed). "
                "`--folders sourcedata` adds the experiment files "
                "(`sourcedata/nsddata/`: design, stimulus information, "
                "session logs), `--folders stimuli` the stimuli "
                "(`stimuli/`, about 40 GB). Access is under the NSD Data "
                "Access Agreement: fill it in on the NSD website first."
            )
        if command == "roast":
            return (
                f"Roast the metadata again, from `sourcedata/{FOLDER}/` "
                "(after deleting or editing roasted files, or to change "
                "`--sidecars`)."
            )
        if command == "info":
            return "Show the content of the raw data (lists the bucket)."
        return super().describe(command)

    def fill_templates(self) -> list:
        """Opt in to `TaskName` from the task entity (`TaskNames`)."""
        return [*super().fill_templates(), TaskNames()]

    def harvest(self, layout, args):
        """List the bucket (pruned) and download the selection."""
        f, h = args.filters, args.harvest
        sessions = {
            s[4:] if s.startswith("ses-") else s for s in args.sessions.ses
        }
        selection = Selection(
            sub=self.labels(args.subjects.sub),
            exclude_sub=self.labels(args.subjects.exclude_sub),
            ses=sessions,
            folders=list(args.hosted.folders),
            **f.filters(),
        )
        entries, selection = collect(selection, f.where)
        harvest_hosted(
            entries,
            layout,
            selection,
            folder=FOLDER,
            trim=args.hosted.trim,
            if_exists=h.if_exists,
            jobs=h.jobs,
            dry_run=h.dry_run,
            listing=args.hosted.list,
            insecure=bool(h.insecure),
            chunk_size=h.runtime().chunk_size,
            sidecars=args.hosted.sidecars,
            repair=args.hosted.repair,
            fill=self.fill_templates(),
            provenance={"source": f"s3://{BUCKET}", "dataset": self.name},
            check_subjects=False,
        )
        if not h.dry_run:
            print(f"BIDS root: {Path(layout.raw)}")

    def info(self, layout=None, args=None):
        """List the raw data on the bucket."""
        entries, _ = collect(check=False)
        print(self.title)
        print(f"  {format_summary(summarize(entries))}")
        print(f"  total: {naturalsize(sum(e.size or 0 for e in entries))}")
        print(
            "  optional folders: sourcedata (experiment files), "
            "stimuli (about 40 GB)"
        )
