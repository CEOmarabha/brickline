"""Run metrics and input fingerprints for the warehouse and the app-data steps that read it (X8, docs/28 §2).

    uv run python -m engine.pipeline snapshot events lifecycles   # skip a step whose inputs are unchanged
    uv run python -m engine.pipeline --force snapshot             # run it anyway

A step's fingerprint is a hash of everything its output depends on: the warehouse fingerprint written by
`engine.warehouse build`, the engine modules the step imports (followed transitively), the declared input
files, the environment variables it reads and the DuckDB version. A step is skipped only when that fingerprint
matches the last successful run and every file the run wrote still has the md5 it had then.

Bookkeeping lives under data/ (gitignored): data/build-manifest.json holds file paths, sizes and md5s;
data/metrics/<kind>-<Chicago time>.json holds timings, row counts and byte sizes. Neither ever holds a record.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

from engine.db import DATA, WAREHOUSE

MANIFEST = DATA / "build-manifest.json"
METRICS_DIR = DATA / "metrics"
CHICAGO = ZoneInfo("America/Chicago")
ENGINE = Path(__file__).resolve().parent
MANIFEST_VERSION = 1


def chicago_now() -> datetime:
    return datetime.now(CHICAGO)


def digest(*parts: object) -> str:
    """sha256 of the parts, each written as JSON so ("ab", "c") and ("a", "bc") differ."""
    h = hashlib.sha256()
    for p in parts:
        h.update(json.dumps(p, sort_keys=True, default=str).encode())
        h.update(b"\0")
    return h.hexdigest()


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class FileHashes:
    """md5 per file, recomputed only when a file's size or mtime differs from the cached entry.

    Content hashes rather than mtimes: the weekly refresh deletes and re-downloads raw pages, so an unchanged
    page comes back with a new mtime but the same bytes.
    """

    def __init__(self, cache: dict[str, dict] | None = None) -> None:
        self.cache = dict(cache or {})
        self.used: set[str] = set()
        self.hashed_files = 0
        self.hashed_bytes = 0
        self.seconds = 0.0

    def md5(self, path: Path) -> str:
        key = str(path)
        st = path.stat()
        self.used.add(key)
        hit = self.cache.get(key)
        if hit and hit["size"] == st.st_size and hit["mtime_ns"] == st.st_mtime_ns:
            return hit["md5"]
        t0 = time.monotonic()
        value = md5_file(path)
        self.seconds += time.monotonic() - t0
        self.hashed_files += 1
        self.hashed_bytes += st.st_size
        self.cache[key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "md5": value}
        return value

    def files(self, paths: Iterable[Path]) -> tuple[list[list], int]:
        """[[path, md5], ...] in path order, and the total bytes."""
        entries, total = [], 0
        for p in sorted(paths):
            entries.append([str(p), self.md5(p)])
            total += p.stat().st_size
        return entries, total

    def to_manifest(self) -> dict[str, dict]:
        """Entries for files that still exist, so deleted pages drop out of the manifest."""
        return {k: v for k, v in sorted(self.cache.items()) if k in self.used or Path(k).exists()}

    def stats(self) -> dict:
        return {
            "files_hashed": self.hashed_files,
            "bytes_hashed": self.hashed_bytes,
            "hash_seconds": round(self.seconds, 3),
        }


def load_manifest(path: Path = MANIFEST) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": MANIFEST_VERSION}
    if data.get("version") != MANIFEST_VERSION:
        return {"version": MANIFEST_VERSION}
    return data


def save_manifest(data: dict, path: Path = MANIFEST) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def write_metrics(
    kind: str, metrics: dict, *, now: datetime | None = None, directory: Path = METRICS_DIR
) -> Path:
    """One JSON file per run. Callers pass timings, counts and sizes only, never record values."""
    now = now or chicago_now()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{kind}-{now.strftime('%Y-%m-%dT%H%M%S')}.json"
    path.write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def file_stat(path: Path) -> dict | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def warehouse_fingerprint(manifest: dict, path: Path = WAREHOUSE) -> str | None:
    """The fingerprint `build` recorded, if this is the file it wrote; else one made from the file's stat."""
    stat = file_stat(path)
    if stat is None:
        return None
    recorded = manifest.get("warehouse") or {}
    if recorded.get("file") == stat and recorded.get("fingerprint"):
        return recorded["fingerprint"]
    return digest("unrecorded-warehouse", stat)


def _module_path(name: str) -> Path | None:
    parts = name.split(".")
    if parts[0] != "engine":
        return None
    base = ENGINE.joinpath(*parts[1:])
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def engine_sources(module: str) -> list[Path]:
    """Source files of `module` and every engine module it imports, transitively (static, via ast)."""
    seen: dict[str, Path] = {}
    todo = [module]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        path = _module_path(name)
        if path is None:
            continue
        seen[name] = path
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        parents = name.split(".")
        todo.extend(".".join(parents[:i]) for i in range(1, len(parents)))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                todo.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package.split(".")
                    base = base[: len(base) - node.level + 1]
                    origin = ".".join([*base, node.module] if node.module else base)
                else:
                    origin = node.module or ""
                todo.append(origin)
                todo.extend(f"{origin}.{a.name}" for a in node.names)
    return sorted(set(seen.values()))


@dataclass(frozen=True)
class Step:
    """An app-data step that reads the warehouse. Its outputs are the files in `OUTPUT_DIRS` a run writes."""

    name: str
    module: str
    args: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()
    env: tuple[str, ...] = ()
    uses_warehouse: bool = True


# Steps whose output is a pure function of the warehouse, their code and these inputs. Left out on purpose:
# contacts (fetches company websites), the event scan (fetches the web daily), hosts (writes data/private/).
STEPS = {
    s.name: s
    for s in (
        Step("snapshot", "engine.leads.snapshot", env=("SNAPSHOT_GENERATED_AT",)),
        Step("events", "engine.leads.events"),
        Step("lifecycles", "engine.leads.lifecycles", inputs=("web/data/snapshot.json",)),
    )
}
# Top-level files in these folders that a run creates or rewrites are its outputs.
OUTPUT_DIRS = (Path("web/data"), DATA, Path("research/findings"))


def step_fingerprint(step: Step, manifest: dict, hashes: FileHashes) -> str:
    sources = [[p.relative_to(ENGINE.parent).as_posix(), hashes.md5(p)] for p in engine_sources(step.module)]
    inputs, _ = hashes.files(Path(p) for p in step.inputs if Path(p).exists())
    missing = [p for p in step.inputs if not Path(p).exists()]
    return digest(
        step.name,
        step.module,
        list(step.args),
        warehouse_fingerprint(manifest) if step.uses_warehouse else None,
        sources,
        inputs,
        missing,
        {k: os.environ.get(k) for k in step.env},
        duckdb.__version__,
    )


def _top_level_files(dirs: Iterable[Path]) -> dict[str, int]:
    out = {}
    for d in dirs:
        if d.is_dir():
            for p in d.iterdir():
                if p.is_file() and p != MANIFEST and not p.name.endswith(".tmp"):
                    out[str(p)] = p.stat().st_mtime_ns
    return out


def outputs_unchanged(recorded: dict[str, str], hashes: FileHashes) -> bool:
    return all(Path(p).is_file() and hashes.md5(Path(p)) == md5 for p, md5 in recorded.items())


@dataclass
class StepResult:
    name: str
    status: str  # ran | skipped | failed
    seconds: float
    outputs: dict[str, int] = field(default_factory=dict)  # path -> bytes
    returncode: int = 0

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "seconds": round(self.seconds, 3),
            "outputs": self.outputs,
            "returncode": self.returncode,
        }


def run_step(
    step: Step, manifest: dict, hashes: FileHashes, *, force: bool = False, runner=None
) -> StepResult:
    """Run `step` in a subprocess unless its fingerprint and outputs match the manifest; update `manifest`."""
    t0 = time.monotonic()
    fp = step_fingerprint(step, manifest, hashes)
    previous = (manifest.get("steps") or {}).get(step.name) or {}
    if (
        not force
        and previous.get("fingerprint") == fp
        and outputs_unchanged(previous.get("outputs") or {}, hashes)
    ):
        sizes = {p: Path(p).stat().st_size for p in previous["outputs"]}
        return StepResult(step.name, "skipped", time.monotonic() - t0, sizes)
    before = _top_level_files(OUTPUT_DIRS)
    runner = runner or (
        lambda s: subprocess.run([sys.executable, "-m", s.module, *s.args], check=False).returncode
    )
    code = runner(step)
    after = _top_level_files(OUTPUT_DIRS)
    written = sorted(p for p, mtime in after.items() if before.get(p) != mtime)
    if code != 0:
        manifest.setdefault("steps", {}).pop(step.name, None)
        return StepResult(step.name, "failed", time.monotonic() - t0, returncode=code)
    manifest.setdefault("steps", {})[step.name] = {
        "fingerprint": fp,
        "outputs": {p: hashes.md5(Path(p)) for p in written},
    }
    return StepResult(step.name, "ran", time.monotonic() - t0, {p: Path(p).stat().st_size for p in written})


def run(names: list[str], *, force: bool = False) -> int:
    started = chicago_now()
    manifest = load_manifest()
    hashes = FileHashes(manifest.get("file_hashes"))
    results: list[StepResult] = []
    for name in names:
        result = run_step(STEPS[name], manifest, hashes, force=force)
        results.append(result)
        manifest["file_hashes"] = hashes.to_manifest()
        save_manifest(manifest)
        print(f"step {name}: {result.status} in {result.seconds:.1f} s")
        if result.status == "failed":
            break
    path = write_metrics(
        "app-data",
        {
            "started_at": started.isoformat(timespec="seconds"),
            "force": force,
            "steps": {r.name: r.to_dict() for r in results},
            "fingerprints": hashes.stats(),
        },
        now=started,
    )
    print(f"metrics {path}")
    return next((r.returncode or 1 for r in results if r.status == "failed"), 0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("steps", nargs="+", choices=sorted(STEPS))
    ap.add_argument("--force", action="store_true", help="run every step even when its inputs are unchanged")
    args = ap.parse_args(argv)
    return run(args.steps, force=args.force)


if __name__ == "__main__":
    sys.exit(main())
