"""Generate pip requirement files from pixi.lock, so they cannot drift from Pixi.

Usage (from FoamFlow_V1.0, inside the Pixi env: `pixi run gen-requirements`):
    python tools/deps/gen_requirements.py           # write the files
    python tools/deps/gen_requirements.py --check   # exit 1 if a file on disk differs

For each direct dependency in pixi.toml it takes the version that pixi.lock
resolved for environment "default" on win-64 and writes an exact `name==version`
pin under its PyPI name. [dependencies] + [pypi-dependencies] go to the runtime
file; [feature.test.dependencies] go to the dev file. python and libblas are
skipped (pip cannot install them), and so is the local foamflow-envhooks.

Output files: requirements.txt and requirements-dev.txt (CI installs both).
Every pin was checked on PyPI (2026-11-06) to allow Python 3.11..3.14 with
published wheels, so the same files serve CI (Python 3.11) and a pip install on
3.14. If a future pin drops 3.11 while CI still uses it, write the generated
files alongside instead (requirements-pixi*.txt) until CI moves to Pixi.
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ENV, PLATFORM = "default", "win-64"
# foamflow-envhooks: local path package (tools/deps/envhooks), the Pixi env's
# startup ICU preload; pip installs get it from foamflow/_win_icu.py instead.
SKIP = {"python", "libblas", "foamflow-envhooks"}
# conda-forge name -> PyPI name (names not listed are the same on both).
CONDA_TO_PYPI = {
    "matplotlib-base": "matplotlib",
    "pytables": "tables",
    "pyyaml": "PyYAML",
}
OUTPUTS = {
    "requirements.txt": ["dependencies", "pypi-dependencies"],
    "requirements-dev.txt": ["feature.test.dependencies", "feature.test.pypi-dependencies"],
}
HEADER = """\
# generated from pixi.lock by tools/deps/gen_requirements.py — do not edit.
# Regenerate: pixi run gen-requirements   (check: ... gen_requirements.py --check)
# Pins = environment "{env}" on {platform} (Python {python}): the Pixi set,
# for installing FoamFlow with pip (CI, machines without Pixi). Pixi is the
# reference environment; these exact versions are what it tested.
# PyPI allows every pin on Python {minpy}..3.14 (checked 2026-11-06).
"""
# Where PyPI has no wheel of the locked version for a newer Python (conda-forge
# builds its own), pip on that Python gets the named version instead; older
# Pythons (CI) keep the locked pin. Re-check each quarter; drop an entry when the
# locked version has the wheel or moves past this version.
#   PyPI name: (from Python, version, reason)
PIP_WHEEL_GAPS = {
    "tables": ("3.14", "3.11.1", "3.10.2 has no cp314 wheel on PyPI; sdist build needs HDF5"),
}
# Extra header lines per file.
NOTES = {
    "requirements.txt": "",
    "requirements-dev.txt": """# Test dependencies for CI (FF-H806); every CI job installs requirements.txt
# first. pytest-timeout supplies the --timeout= option every workflow pytest
# step passes; without it pytest exits 4 before collecting a test.
""",
}
# Lowest Python every pin allows (PyPI Requires-Python: numpy, scipy, pandas,
# tables need >= 3.11); only used in the header text.
MIN_PYTHON = "3.11"


def _section(toml: dict, dotted: str) -> dict:
    node = toml
    for part in dotted.split("."):
        node = node.get(part, {})
    return node


def _conda_name_version(url: str) -> tuple[str, str]:
    fname = url.rsplit("/", 1)[-1]
    for ext in (".conda", ".tar.bz2"):
        if fname.endswith(ext):
            fname = fname[: -len(ext)]
    name, version, _build = fname.rsplit("-", 2)
    return name, version


def _norm(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def locked_versions(lock: dict) -> dict[str, str]:
    """Normalised package name -> version, for ENV on PLATFORM."""
    records = {}
    for rec in lock["packages"]:
        if "pypi" in rec:
            # A local path package has no locked version (built from source).
            records[rec["pypi"]] = (rec["name"], str(rec.get("version", "")))
    out = {}
    for entry in lock["environments"][ENV]["packages"][PLATFORM]:
        if "conda" in entry:
            name, version = _conda_name_version(entry["conda"])
        else:
            name, version = records[entry["pypi"]]
        out[_norm(name)] = version
    return out


def render() -> dict[str, str]:
    toml = tomllib.loads((ROOT / "pixi.toml").read_text(encoding="utf8"))
    lock = yaml.safe_load((ROOT / "pixi.lock").read_text(encoding="utf8"))
    versions = locked_versions(lock)
    header = HEADER.format(env=ENV, platform=PLATFORM, python=versions["python"], minpy=MIN_PYTHON)
    files = {}
    for fname, sections in OUTPUTS.items():
        pins = []
        for sec in sections:
            for name in _section(toml, sec):
                if name in SKIP:
                    continue
                key = _norm(name)
                if key not in versions:
                    sys.exit(f"{name} (from [{sec}]) is not in pixi.lock {ENV}/{PLATFORM}; run pixi install")
                pypi = CONDA_TO_PYPI.get(name, name)
                gap = PIP_WHEEL_GAPS.get(pypi)
                if gap is None:
                    pins.append(f"{pypi}=={versions[key]}")
                else:
                    py, alt, why = gap
                    pins.append(f'{pypi}=={versions[key]}; python_version < "{py}"')
                    pins.append(f'{pypi}=={alt}; python_version >= "{py}"  # pip only: {why}')
        files[fname] = header + NOTES[fname] + "\n".join(sorted(pins, key=str.lower)) + "\n"
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if a file on disk differs")
    args = ap.parse_args()
    stale = []
    for fname, text in render().items():
        path = ROOT / fname
        if args.check:
            # Compare ignoring CR: git autocrlf may check the file out with CRLF.
            if not path.exists() or path.read_bytes().decode("utf8").replace("\r\n", "\n") != text:
                stale.append(fname)
        else:
            path.write_bytes(text.encode("utf8"))
            print(f"wrote {fname}")
    if stale:
        print("out of date (run: pixi run gen-requirements): " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
