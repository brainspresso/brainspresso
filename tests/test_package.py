"""
Smoke tests for the installed package: every module imports, every
dataset of the catalog loads and is registered, and package data is
shipped.

The command line turns a dataset that fails to import into a stub
command (with a warning) so that one broken dataset does not break the
CLI; these tests make such failures fail CI (e.g. subpackages or
template files missing from a wheel). Commands whose optional
dependencies are missing are stubs that print the hint (see
`brainspresso.utils.deps`).
"""

import ast
import importlib
import importlib.metadata
import json
import pkgutil
import re
import subprocess
import sys
from pathlib import Path

import pytest

import brainspresso
from brainspresso.cli import app
from brainspresso.datasets.catalog import CATALOG, load


def all_modules():
    root = Path(brainspresso.__file__).parent
    for info in pkgutil.walk_packages([str(root)], "brainspresso."):
        yield info.name


# Optional dependencies that are not part of the `test` extra. A module
# that fails to import *only* because one of them is missing is skipped;
# any other import error fails.
OPTIONAL_DEPENDENCIES = {"datalad", "xlrd", "openpyxl", "pymupdf", "nrrd"}


def import_or_skip(module):
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as e:
        if (e.name or "").split(".")[0] in OPTIONAL_DEPENDENCIES:
            pytest.skip(f"{module} needs {e.name}")
        raise


@pytest.mark.parametrize("module", sorted(all_modules()))
def test_import(module):
    import_or_skip(module)


@pytest.mark.parametrize("dataset", sorted(CATALOG))
def test_dataset_import(dataset):
    module = CATALOG[dataset][0].partition(":")[0]
    import_or_skip(module)
    assert load(dataset).name == dataset


def test_cli_commands():
    commands = set(app._commands)
    expected = {
        "abide1",
        "abide2",
        "adhd200",
        "cobre",
        "corr",
        "gsp",
        "ixi",
        "oasis1",
        "oasis2",
        "oasis3",
        "openneuro",
        "unc-wisconsin",
        "bullitt",
        "fcon1000",
        "nki-rs",
        "hbn",
        "sald",
        "slim",
        "mpi-lemon",
        "acpi",
        "natview",
        "simon",
        "nsd",
    }
    assert expected <= commands


# Run in a fresh interpreter, with optional dependencies made unimportable
HIDE_DEPS = """
import sys, json
for name in ("xlrd", "openpyxl"):
    sys.modules[name] = None
from brainspresso.cli import app
from brainspresso.utils.deps import UNAVAILABLE
import contextlib, io
out = io.StringIO()
with contextlib.redirect_stderr(out):
    try:
        app(["ixi", "roast", "--keys", "T1w"])
    except SystemExit as e:
        code = e.code
print(json.dumps({
    "commands": sorted(app._commands),
    "ixi": sorted(app["ixi"]._commands),
    "oasis1": sorted(app["oasis1"]._commands),
    "unavailable": [[u.command, list(u.missing), u.hint] for u in UNAVAILABLE],
    "stub": [code, out.getvalue()],
}))
"""


def test_missing_optional_dependencies():
    out = subprocess.run(
        [sys.executable, "-c", HIDE_DEPS],
        capture_output=True,
        text=True,
        check=True,
    )
    # Nothing is logged about missing extras
    assert out.stderr == ""
    info = json.loads(out.stdout)
    # Commands whose dependencies are missing are stubs...
    assert "roast" in info["ixi"] and "harvest" in info["ixi"]
    assert "roast" in info["oasis1"] and "harvest" in info["oasis1"]
    code, err = info["stub"]
    assert code == 1
    assert "pip install 'brainspresso[ixi]'" in err
    # ... but other commands still are
    assert {"ixi", "oasis1", "openneuro", "corr", "adhd200"} <= set(
        info["commands"]
    )
    # ... and they are recorded, with a hint
    unavailable = {u[0]: u for u in info["unavailable"]}
    assert unavailable["ixi roast"][1] == ["xlrd"]
    assert unavailable["ixi roast"][2] == "pip install 'brainspresso[ixi]'"
    assert {"oasis1 roast", "oasis2 roast"} <= set(unavailable)


def test_package_data():
    root = Path(brainspresso.__file__).parent
    assert (root / "freesurfer" / "lookup.py").exists()
    assert (root / "datasets" / "ixi" / "templates" / "README").exists()
    templates = root / "datasets" / "oasis" / "iii" / "templates"
    assert any((templates / "phenotype" / "UDSv3").glob("*.json"))
    bullitt = root / "datasets" / "bullitt" / "templates"
    for name in (
        "participants.json",
        "acq-flash_T1w.json",
        "derivatives_bidsignore",
    ):
        assert (bullitt / name).exists()
    # INDI: templates and fill-in indexes next to each project
    indi = root / "datasets" / "indi"
    for name in ("mpi_lemon", "nki_rs", "sald", "slim"):
        assert (indi / name / "templates" / "_fill.json").exists()
    assert (indi / "hbn" / "templates" / ".bidsignore").exists()
    assert (indi / "fcon1000" / "templates" / "_sites.tsv").exists()
    assert (
        indi
        / "simon"
        / "templates"
        / "derivatives"
        / "niak"
        / "dataset_description.json"
    ).exists()
    for path in ("abide/i", "abide/ii", "corr", "cobre"):
        assert any((indi / path / "templates").rglob("*.json")), path
    # gradient tables of ABIDE-II NYU, for the sessions without theirs
    # (shipped: judged on setup.cfg, editable installs included)
    gradients = "brainspresso/datasets/indi/abide/ii/gradients/NYU"
    for name in ("dti.bvals", "dti.bvecs_absolute"):
        assert (indi / "abide" / "ii" / "gradients" / "NYU" / name).exists()
        assert shipped(f"{gradients}/{name}", package_data_patterns()), name
    # Third-party data under a licence other than MIT is not in the
    # brainspresso package: it is in the data packages (`data-open`,
    # `data-nc` extras; `datasets.bundled`), excluded from it
    assert not list((root / "freesurfer").glob("lut/*"))
    assert not (root / "datasets" / "ixi" / "templates" / "IXI.xls").exists()
    assert not (bullitt / "participants.tsv").exists()
    assert not (indi / "fcon1000" / "templates" / "_participants.tsv").exists()
    for path in ("abide/i", "abide/ii"):
        assert not (indi / path / "templates" / "phenotype").exists()
    if not editable():
        assert not list((root / "utils").glob("schemas/*/*"))
    prime = indi / "prime"
    assert not [p for p in prime.rglob("*") if p.suffix in (".tsv", ".csv")]
    # the source tree (not the installed package, which is not next to
    # setup.cfg in a non-editable install)
    repo = Path(__file__).resolve().parent.parent
    cfg = (repo / "setup.cfg").read_text()
    assert "exclude =\n    packages\n" in cfg
    assert "data-open =\n    brainspresso-data-open>=" in cfg
    assert "data-nc =\n    brainspresso-data-nc>=" in cfg
    assert (
        "data =\n    brainspresso[data-open]\n    brainspresso[data-nc]\n"
    ) in cfg
    assert "prime-data =\n    brainspresso[data]\n" in cfg
    data = repo / "packages" / "brainspresso-data-nc"
    for site in ("ecnu", "ecnu-chen"):
        assert (
            data
            / "src"
            / "brainspresso_data_nc"
            / "prime"
            / site
            / "participants.tsv"
        ).exists()
    # the page tables as fetched (test fixtures) are not installed
    assert list((data / "pages").glob("*.csv"))
    assert "pages" not in (data / "pyproject.toml").read_text()
    # brainspresso-prime-data: an empty package that installs both
    prime_data = (
        repo / "packages" / "brainspresso-prime-data" / "pyproject.toml"
    ).read_text()
    assert "packages = []" in prime_data
    assert '"brainspresso-data-nc>=0.6.0"' in prime_data
    assert '"brainspresso-data-open>=0.1.0"' in prime_data
    # (it resolves only once they are on PyPI: the README says so, and
    # how to install them from a checkout)
    shim = (
        repo / "packages" / "brainspresso-prime-data" / "README.md"
    ).read_text(encoding="utf-8")
    assert "only resolves once both packages are published" in shim
    assert (
        "pip install ./packages/brainspresso-data-nc "
        "./packages/brainspresso-data-open"
    ) in shim
    for name in CATALOG:
        folder = load(name).template_dir
        if folder is not None and name != "natview":  # (none)
            assert folder.is_dir(), name
    # printouts are not shipped
    assert not list(root.rglob("*.pdf"))


# ----------------------------------------------------------------------
#   Licences: REUSE.toml, the metadata of each package (PEP 639)
# ----------------------------------------------------------------------

#: The repository (tests run from a checkout)
REPO = Path(__file__).resolve().parent.parent
#: The packages of the repository: name -> (folder, module)
DATA_PACKAGES = {
    "brainspresso-data-open": "brainspresso_data_open",
    "brainspresso-data-nc": "brainspresso_data_nc",
}
#: An SPDX licence identifier in an expression
SPDX_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*")


def editable() -> bool:
    """Whether brainspresso is imported from the checkout (editable)."""
    return Path(brainspresso.__file__).resolve().parent.parent == REPO


def licence_ids(expression: str) -> set[str]:
    """SPDX identifiers of an expression (`MIT AND CC-BY-4.0`)."""
    return {
        i
        for i in SPDX_ID.findall(expression)
        if i not in ("AND", "OR", "WITH")
    }


def _glob(pattern: str) -> re.Pattern:
    """A REUSE.toml path pattern (`*`: not `/`; `**`: anything)."""
    out = ""
    for part in re.split(r"(\*\*|\*)", pattern):
        out += {"**": ".*", "*": "[^/]*"}.get(part, re.escape(part))
    return re.compile(out)


def reuse_licences() -> list[tuple[re.Pattern, str]]:
    """The annotations of REUSE.toml: (pattern, licence expression)."""
    try:
        import tomllib  # noqa: PLC0415 (3.11+)
    except ImportError:  # (Python 3.10)
        import tomli as tomllib  # noqa: PLC0415
    data = tomllib.loads((REPO / "REUSE.toml").read_text(encoding="utf-8"))
    out = []
    for annotation in data["annotations"]:
        paths = annotation["path"]
        for path in [paths] if isinstance(paths, str) else paths:
            out.append((_glob(path), annotation["SPDX-License-Identifier"]))
    return out


def licence_of(path: str, annotations) -> str:
    """Licence expression of a file of the repository (the last
    annotation of REUSE.toml that matches it)."""
    found = None
    for pattern, expression in annotations:
        if pattern.fullmatch(path):
            found = expression
    assert found is not None, path
    return found


def module_licences(path: Path) -> dict[str, str]:
    """`LICENCES` of the module of a data package (read, not imported)."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and [t.id for t in node.targets] == [
            "LICENCES"
        ]:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{path}: no LICENCES")


def package_files(root: Path) -> list[Path]:
    """Files of an installed package (not the bytecode)."""
    return [
        p
        for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    ]


def shipped(path: str, patterns: list[str]) -> bool:
    """Whether setup.cfg ships a file of the source tree (`package_data`
    of `*`, relative to a package of brainspresso; `.py` files)."""
    if path.endswith(".py"):
        return True
    parts = path.split("/")
    for i in range(1, len(parts)):
        if not (REPO.joinpath(*parts[:i]) / "__init__.py").exists():
            continue
        rel = "/".join(parts[i:])
        if any(_glob(p).fullmatch(rel) for p in patterns):
            return True
    return False


def package_data_patterns() -> list[str]:
    """`[options.package_data]` of setup.cfg (`*`)."""
    import configparser  # noqa: PLC0415

    cfg = configparser.ConfigParser(inline_comment_prefixes=("#",))
    cfg.read(REPO / "setup.cfg", encoding="utf-8")
    return [
        line.strip()
        for line in cfg["options.package_data"]["*"].splitlines()
        if line.strip()
    ]


def core_expression() -> str:
    """`license_expression` of setup.cfg."""
    for line in (REPO / "setup.cfg").read_text(encoding="utf-8").splitlines():
        if line.startswith("license_expression ="):
            return line.split("=", 1)[1].strip()
    raise AssertionError("setup.cfg has no license_expression")


def test_core_licences():
    """The brainspresso package ships no file under a licence that its
    metadata does not declare (`License-Expression`): MIT, and the few
    files of REUSE.toml that stay in it; every declared licence has its
    text (`License-File`)"""
    root = Path(brainspresso.__file__).resolve().parent
    annotations = reuse_licences()
    patterns = package_data_patterns()
    found: dict[str, set[str]] = {}
    for path in package_files(root):
        rel = "brainspresso/" + path.relative_to(root).as_posix()
        if editable() and not shipped(rel, patterns):
            continue
        for i in licence_ids(licence_of(rel, annotations)):
            found.setdefault(i, set()).add(rel)
    expression = core_expression()
    assert set(found) == licence_ids(expression), {
        k: sorted(v)[:3] for k, v in found.items()
    }
    assert expression.startswith("MIT AND ")
    # (what is not MIT: the OASIS-3 dictionaries)
    assert {
        Path(p).parts[2] for i, v in found.items() if i != "MIT" for p in v
    } == {"oasis"}
    assert all("phenotype" in p for p in found["LicenseRef-NACC-UDS"])
    cfg = (REPO / "setup.cfg").read_text(encoding="utf-8")
    for i in licence_ids(expression):
        assert f"    LICENSES/{i}.txt\n" in cfg, i
        assert (REPO / "LICENSES" / f"{i}.txt").is_file(), i
    meta = importlib.metadata.metadata("brainspresso")
    assert meta["License-Expression"] == expression
    assert "License :: OSI Approved :: MIT License" not in (
        meta.get_all("Classifier") or []
    )


@pytest.mark.parametrize("name", sorted(DATA_PACKAGES))
def test_data_package_licences(name):
    """A data package declares the licences of its files (PEP 639
    `license`, REUSE.toml, `LICENCES` of its module) and ships their
    texts (`LICENSES/`, copies of those of the repository)"""
    folder = REPO / "packages" / name
    module = DATA_PACKAGES[name]
    pyproject = (folder / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^license = "(.*)"$', pyproject, re.M)
    declared = licence_ids(match[1])
    assert 'license-files = ["LICENSES/*.txt"]' in pyproject
    assert "License ::" not in pyproject
    annotations = reuse_licences()
    src = folder / "src" / module
    found = {"MIT"}  # (the code)
    licences = module_licences(src / "__init__.py")
    for path in package_files(src):
        rel = path.relative_to(REPO).as_posix()
        if path.suffix == ".py":
            assert licence_of(rel, annotations) == "MIT", rel
            continue
        expression = licence_of(rel, annotations)
        found |= licence_ids(expression)
        if path.name in ("DATA_LICENSE.md", "LICENSE.txt"):
            continue
        # the `LICENCES` of the module: the longest folder that holds it
        inner = path.relative_to(src).as_posix()
        folders = [f for f in licences if inner.startswith(f + "/")]
        assert folders, inner
        assert licences[max(folders, key=len)] == expression, inner
    assert found == declared
    texts = {p.stem for p in (folder / "LICENSES").glob("*.txt")}
    assert texts == declared
    for i in declared:
        assert (folder / "LICENSES" / f"{i}.txt").read_bytes() == (
            REPO / "LICENSES" / f"{i}.txt"
        ).read_bytes(), i
    # installed: the metadata is that of the checkout
    try:
        meta = importlib.metadata.metadata(name)
    except importlib.metadata.PackageNotFoundError:
        return
    assert meta["License-Expression"] == match[1]
    assert {Path(f).stem for f in meta.get_all("License-File")} == declared


def test_freesurfer_licence():
    """The FreeSurfer lookup tables carry every term of the FreeSurfer
    Software License, prefaced with the sentence of its Part B 1(b)"""
    text = (REPO / "LICENSES" / "LicenseRef-FreeSurfer.txt").read_text(
        encoding="utf-8"
    )
    assert text.startswith(
        "All or portions of this licensed product (such portions are the "
        '"Software") have been obtained under license from The General '
        'Hospital Corporation "MGH" and are subject to the following terms '
        "and conditions:\n"
    )
    assert "PART B. DOWNLOADING AGREEMENT" in text
    assert "Version 1.0 (February 2011)" in text
    data = (
        REPO
        / "packages"
        / "brainspresso-data-open"
        / "src"
        / "brainspresso_data_open"
        / "freesurfer"
    )
    assert (data / "LICENSE.txt").read_text(encoding="utf-8") == text
    assert len(list((data / "lut").glob("*.txt"))) == 4


def test_data_nc_readme():
    """The README of brainspresso-data-nc gives the provenance of every
    PRIME-DE table, with its licence"""
    from brainspresso.datasets.indi.prime.collections import (  # noqa: PLC0415
        COLLECTIONS,
    )

    folder = REPO / "packages" / "brainspresso-data-nc"
    readme = (folder / "README.md").read_text(encoding="utf-8")
    names = {
        "CC-BY-NC-SA-4.0": "CC BY-NC-SA 4.0",
        "LicenseRef-PRIME-DE-DUA": "`LicenseRef-PRIME-DE-DUA`",
    }
    tables = folder / "src" / "brainspresso_data_nc" / "prime"
    for site in sorted(p.name for p in tables.iterdir()):
        [line] = [
            line
            for line in readme.splitlines()
            if line.startswith(f"| `prime/{site}/`")
        ]
        assert names[COLLECTIONS[site].licence] in line, site
        assert COLLECTIONS[site].url in line, site
