"""
The progress tables (`utils.tabular`): the summary of a table of many
rows is not recomputed at every update (issue #77: O(n²)), and it is
exact when the table closes.
"""

import io

import pyout
import pytest
from pyout import summary, tabular_dummy

from brainspresso.download.manager import DownloadTable
from brainspresso.utils import tabular
from brainspresso.utils.tabular import MemorizingTabular

N = 500


@pytest.fixture
def summaries(monkeypatch):
    """Count the summaries that pyout computes."""
    calls = []
    original = summary.Summary.summarize

    def summarize(self, columns, rows):
        calls.append(len(rows))
        return original(self, columns, rows)

    monkeypatch.setattr(summary.Summary, "summarize", summarize)
    # (no refresh during the test: only the first and the final one)
    monkeypatch.setattr(tabular._ThrottledSummary, "interval", 3600)
    return calls


# (on Windows, `pyout.Tabular` is `pyout.tabular_dummy.Tabular`, whose
# stream never supports updates: an interactive table is "incremental"
# there, the "update" mode does not exist)
UPDATES = pyout.Tabular is not tabular_dummy.Tabular


@pytest.mark.parametrize(
    "mode, interactive",
    [
        ("final", False),
        ("incremental", True),
        pytest.param(
            "update",
            True,
            marks=pytest.mark.skipif(
                not UPDATES, reason="pyout has no update mode on Windows"
            ),
        ),
        # (what pyout chooses for a terminal: "update", or "incremental"
        # on Windows)
        (None, True),
    ],
)
def test_summary_is_throttled(summaries, mode, interactive):
    out = io.StringIO()
    table = DownloadTable(stream=out, interactive=interactive, mode=mode)
    with table:
        for i in range(N):
            table({"path": f"sub-{i:03d}.json", "size": 10})
            table({"path": f"sub-{i:03d}.json", "status": "done"})
    # not one per update: the first one, and the exact one at the end
    assert summaries == [1, N]
    last = out.getvalue().rstrip().splitlines()[-1]
    assert f"{N} done" in last
    assert "5.0 kB" in last  # (sizes summed over all the rows)


def test_summary_is_refreshed(summaries, monkeypatch):
    monkeypatch.setattr(tabular._ThrottledSummary, "interval", 0)
    out = io.StringIO()
    with DownloadTable(stream=out, interactive=False) as table:
        for i in range(3):
            table({"path": f"{i}.json", "status": "done"})
    assert summaries == [1, 2, 3]


def test_final_summary_does_not_memorize_again(summaries):
    out = io.StringIO()
    table = MemorizingTabular(
        ["path", "status", "message"],
        style={"status": {"aggregate": tabular.counts}},
        stream=out,
        interactive=False,
    )
    with table:
        table({"path": "a", "status": "done"})
        table({"path": "b", "status": "error", "message": "failed"})
    # (the last row is written again for the summary, not memorized again)
    assert table.memorized["error"] == [
        {"path": "b", "status": "error", "message": "failed"}
    ]
    assert "1 done" in out.getvalue() and "1 error" in out.getvalue()
