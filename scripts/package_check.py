#!/opt/homebrew/bin/python3
import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from dataclasses import asdict, dataclass, field
from io import BytesIO
from pathlib import Path
from typing import TypedDict, cast
from zipfile import ZipFile

NATIVE = {
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hpp",
    ".m",
    ".mm",
    ".s",
    ".asm",
    ".so",
    ".dylib",
    ".dll",
    ".node",
    ".a",
    ".wasm",
    ".pyd",
    ".lib",
    ".o",
    ".pyx",
}
SOURCE = NATIVE | {
    ".rs",
    ".swift",
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".cjs",
    ".mjs",
    ".sh",
    ".go",
    ".java",
    ".kt",
    ".rb",
}
BINARY = {".so", ".dylib", ".dll", ".node", ".a", ".wasm", ".pyd", ".lib", ".o"}
SKIP = {".git", ".build", "node_modules", "target", ".venv", "__pycache__"}
type Lock = dict[tuple[str, str], dict[str, str]]


class Pin(TypedDict):
    identity: str
    state: dict[str, str]


class Artifact(TypedDict):
    url: str
    filename: str
    upload_time: str
    packagetype: str
    digests: dict[str, str]


class Distribution(TypedDict):
    name: str
    version: str
    source: dict[str, str]


class NodeManifest(TypedDict, total=False):
    license: str
    scripts: dict[str, str]


class Arguments:
    session: str
    package: str
    compare: list[str]
    accept: str | None


def run(folder: Path, *args: str) -> str:
    result = subprocess.run(
        args, cwd=folder, check=False, capture_output=True, text=True
    )
    if result.returncode != 0:
        raise ValueError(f"{args[0]} failed. {result.stderr}")
    return result.stdout.strip()


def download(url: str) -> bytes:
    return subprocess.run(
        ["curl", "-fsSL", "--proto", "=https", "--max-time", "90", url],
        check=True,
        stdout=subprocess.PIPE,
    ).stdout


@dataclass
class Package:
    name: str
    version: str
    license: str = "unknown"
    release: str = "unknown"
    scripts: list[str] = field(default_factory=list)
    lines: int = 0
    native: bool = False
    unsafe: int = 0

    def scan(self, path: Path, data: bytes) -> None:
        ext = path.suffix.lower()
        if ext in NATIVE or path.name.endswith(".xcframework"):
            self.native = True
        if path.name in {
            "setup.py",
            "binding.gyp",
            "build.rs",
            "plugin.swift",
            "Makefile",
            "CMakeLists.txt",
        }:
            self.scripts.append(str(path))
        if ext not in SOURCE or ext in BINARY:
            return
        prefix = b"#" if ext in {".py", ".sh", ".rb"} else b"//"
        for row in data.splitlines():
            line = row.strip()
            if line == b"" or line.startswith(prefix):
                continue
            self.lines += 1
            if (
                ext in {".rs", ".swift"}
                and re.search(rb"\b(?:unsafe\b|Unsafe\w*|unsafe[A-Z]\w*)", line)
                is not None
            ):
                self.unsafe += 1

    def tree(self, folder: Path) -> None:
        for base, dirs, files in folder.walk():
            dirs[:] = sorted(set(dirs) - SKIP)
            for file in sorted(files):
                path = base / file
                if not path.is_symlink():
                    self.scan(path.relative_to(folder), path.read_bytes())


def cargo_lock(folder: Path) -> Lock:
    return {
        (p["name"], p["version"]): p
        for p in cast(
            "list[dict[str,str]]",
            tomllib.loads((folder / "Cargo.lock").read_text())["package"],
        )
        if "source" in p
    }


def cargo(folder: Path, spec: str) -> list[Package]:
    if not (folder / "Cargo.lock").exists():
        run(folder, "cargo", "generate-lockfile")
    before = cargo_lock(folder)
    run(folder, "cargo", "add", spec)
    run(folder, "cargo", "fetch", "--locked")
    after = cargo_lock(folder)
    registry = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")) / "registry"
    result = []
    for name, version in sorted(after.keys() - before.keys()):
        entry = after[name, version]
        if entry["source"] != "registry+https://github.com/rust-lang/crates.io-index":
            raise ValueError(f"Expected a crates.io release for {name}")
        crate = next(
            (registry / "src").glob(f"index.crates.io-*/{name}-{version}"), None
        )
        if crate is None:
            raise ValueError(f"Missing Cargo source for {name} {version}")
        manifest: dict[str, str] = tomllib.loads((crate / "Cargo.toml").read_text())[
            "package"
        ]
        pkg = Package(
            name,
            version,
            manifest.get("license", manifest.get("license-file", "unknown")),
        )
        index = registry / "index" / crate.parent.name / ".cache"
        records = next(index.rglob(name)).read_bytes().split(b"\0")
        releases: list[dict[str, str]] = [
            json.loads(record) for record in records if record.startswith(b"{")
        ]
        pkg.release = max(
            (row["pubtime"] for row in releases if "pubtime" in row), default="unknown"
        )[:10]
        if isinstance(build := manifest.get("build"), str):
            pkg.scripts.append(build)
        pkg.tree(crate)
        pkg.scripts = sorted(set(pkg.scripts))
        result.append(pkg)
    return result


def npm_lock(folder: Path) -> Lock:
    entries: dict[str, dict[str, str]] = json.loads(
        (folder / "package-lock.json").read_text()
    )["packages"]
    return {
        (path, record["version"]): record
        for path, record in entries.items()
        if "node_modules/" in path and "link" not in record
    }


def npm(folder: Path, spec: str) -> list[Package]:
    install = [
        "npm",
        "install",
        "--ignore-scripts",
        "--no-fund",
        "--no-audit",
        "--git=/usr/bin/false",
    ]
    if not (folder / "package-lock.json").exists():
        run(folder, *install, "--package-lock-only")
    before = npm_lock(folder)
    run(folder, *install, "--package-lock-only", spec)
    after = npm_lock(folder)
    result = []
    for key in sorted(after.keys() - before.keys()):
        path, version = key
        entry = after[key]
        name = entry.get("name", path.split("node_modules/")[-1])
        if not entry.get("resolved", "").startswith("https://registry.npmjs.org/"):
            raise ValueError(f"Expected an npm registry archive for {name}")
        archive = download(entry["resolved"])
        algorithm, digest = entry["integrity"].split("-", 1)
        if hashlib.new(algorithm, archive).digest() != base64.b64decode(digest):
            raise ValueError(f"Lock checksum mismatch for {name}")
        pkg = Package(name, version)
        scan_archive(pkg, archive)
        times: dict[str, str] = json.loads(
            run(folder, "npm", "view", name, "time", "--json", "--ignore-scripts")
        )
        pkg.release = max(
            v for k, v in times.items() if k not in {"created", "modified"}
        )[:10]
        result.append(pkg)
    return result


def scan_archive(pkg: Package, archive: bytes) -> None:
    if archive.startswith(b"PK"):
        with ZipFile(BytesIO(archive)) as wheel:
            for name in sorted(wheel.namelist()):
                pkg.scan(Path(name), wheel.read(name))
        return
    with tarfile.open(fileobj=BytesIO(archive)) as tar:
        for item in tar:
            if not item.isfile():
                continue
            stream = tar.extractfile(item)
            if stream is None:
                raise ValueError(f"Cannot read {item.name}")
            data = stream.read()
            path = Path(*Path(item.name).parts[1:])
            if str(path) == "package.json":
                manifest: NodeManifest = json.loads(data)
                pkg.license = manifest.get("license", "unknown")
                pkg.scripts.extend(
                    sorted(
                        set(manifest.get("scripts", {}))
                        & {
                            "preinstall",
                            "install",
                            "postinstall",
                            "prepare",
                            "prepack",
                            "build",
                        }
                    )
                )
            if str(path) == "pyproject.toml" and "build-system" in tomllib.loads(
                data.decode()
            ):
                pkg.scripts.append("build-system")
            pkg.scan(path, data)


def python_lock(manifest: Path) -> Lock:
    folder = manifest.parent
    if manifest.name == "pyproject.toml":
        lock = folder / "uv.lock"
        if not lock.exists():
            run(folder, "uv", "lock", "--no-build")
        return {
            (p["name"], p["version"]): p["source"]
            for p in cast(
                "list[Distribution]", tomllib.loads(lock.read_text())["package"]
            )
            if "registry" in p["source"]
        }
    lock = folder / "resolved.txt"
    run(
        folder,
        "uv",
        "pip",
        "compile",
        "--no-build",
        manifest.name,
        "-o",
        lock.name,
    )
    return {
        (name, version): {}
        for name, version in (
            m.group(1, 2)
            for m in re.finditer(
                r"^([\w.-]+)==([^\s;]+)", lock.read_text(), re.MULTILINE
            )
        )
    }


def python_packages(manifest: Path, spec: str) -> list[Package]:
    before = python_lock(manifest)
    if manifest.name == "pyproject.toml":
        run(manifest.parent, "uv", "add", "--no-sync", "--no-build", spec)
    else:
        with manifest.open("a") as output:
            print("", spec, sep="\n", file=output)
    after = python_lock(manifest)
    result = []
    for name, version in sorted(after.keys() - before.keys()):
        releases: dict[str, list[Artifact]] = json.loads(
            download(f"https://pypi.org/pypi/{name}/json")
        )["releases"]
        files = releases[version]
        source = next((f for f in files if f["packagetype"] == "sdist"), files[0])
        info: dict[str, str | None] = json.loads(
            download(f"https://pypi.org/pypi/{name}/{version}/json")
        )["info"]
        pkg = Package(
            name,
            version,
            next(
                value
                for value in (
                    info.get("license_expression"),
                    info.get("license"),
                    "unknown",
                )
                if isinstance(value, str) and value.strip() != ""
            ).splitlines()[0][:60],
        )
        pkg.release = max(
            f["upload_time"] for release in releases.values() for f in release
        )[:10]
        pkg.native = any(
            f["filename"].endswith(".whl") and not f["filename"].endswith("-any.whl")
            for f in files
        )
        archive = download(source["url"])
        if hashlib.sha256(archive).hexdigest() != source["digests"]["sha256"]:
            raise ValueError(f"PyPI digest mismatch for {name}")
        scan_archive(pkg, archive)
        result.append(pkg)
    return result


def swift_lock(folder: Path) -> Lock:
    lock = folder / "Package.resolved"
    if not lock.exists():
        return {}
    return {
        (p["identity"], p["state"].get("version", p["state"]["revision"])): p["state"]
        for p in cast("list[Pin]", json.loads(lock.read_text())["pins"])
    }


def swift(folder: Path, spec: str) -> list[Package]:
    url, _, version = spec.partition("@")
    if version == "":
        raise ValueError("Supply a Swift HTTPS URL@minimum-version")
    if not (folder / "Package.resolved").exists():
        run(folder, "swift", "package", "resolve")
    before = swift_lock(folder)
    run(folder, "swift", "package", "add-dependency", url, "--from", version)
    run(folder, "swift", "package", "resolve")
    after = swift_lock(folder)
    result = []
    for key in sorted(after.keys() - before.keys()):
        name, version = key
        revision = after[key]["revision"]
        checkout = next(
            d
            for d in (folder / ".build/checkouts").iterdir()
            if run(d, "git", "rev-parse", "HEAD") == revision
        )
        pkg = Package(name, version)
        tags = run(
            checkout,
            "git",
            "for-each-ref",
            "--sort=-creatordate",
            "--format=%(refname:short) %(creatordate:short)",
            "refs/tags",
        )
        pkg.release = next(
            (
                t.split()[-1]
                for t in tags.splitlines()
                if re.match(r"v?\d+\.", t) is not None
            ),
            "unknown",
        )
        license_file = next(
            (
                f
                for f in checkout.iterdir()
                if f.name.lower().startswith("license") and f.is_file()
            ),
            None,
        )
        if license_file is not None:
            pkg.license = license_file.read_text().strip().splitlines()[0].strip()[:70]
        pkg.tree(checkout)
        result.append(pkg)
    return result


def scratch(manifest: Path, folder: Path) -> Path:
    filenames = {
        manifest.name,
        "Cargo.lock",
        "package-lock.json",
        "Package.resolved",
        "uv.lock",
    }
    for base, dirs, files in manifest.parent.walk():
        dirs[:] = sorted(set(dirs) - SKIP)
        relative = base.relative_to(manifest.parent)
        for name in files:
            target = folder / relative / name
            if name in filenames or (
                name.startswith("requirements") and name.endswith(".txt")
            ):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base / name, target)
            elif manifest.name == "Cargo.toml" and name.endswith(".rs"):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
    return folder / manifest.name


def measure(manifest: Path, spec: str) -> list[Package]:
    with tempfile.TemporaryDirectory() as tmp:
        copy = scratch(manifest, Path(tmp))
        match copy.name:
            case "Cargo.toml":
                return cargo(copy.parent, spec)
            case "package.json":
                return npm(copy.parent, spec)
            case "Package.swift":
                return swift(copy.parent, spec)
            case "pyproject.toml":
                return python_packages(copy, spec)
            case _ if copy.match("requirements*.txt"):
                return python_packages(copy, spec)
            case _:
                raise ValueError(f"Unknown dependency manifest {manifest}")


def identity(spec: str, manifest: Path) -> str:
    if manifest.name == "Package.swift":
        if re.fullmatch(r"https://[\w./-]+@\d+\.\d+\.\d+", spec) is None:
            raise ValueError("Expected Swift HTTPS URL@minimum-version")
        return spec.partition("@")[0].removesuffix(".git").lower()
    if (
        re.fullmatch(r"(@[\w.-]+/)?[\w][\w.-]*(?:[@=~<>!^][\w.,=~<>!^-]+)?", spec)
        is None
    ):
        raise ValueError(f"Expected a registry package, got {spec!r}")
    name = re.split(r"[@=~<>!^]", spec[1:], maxsplit=1)[0]
    name = (spec[:1] + name).lower()
    if manifest.name == "pyproject.toml" or manifest.match("requirements*.txt"):
        return re.sub("[-_.]+", "-", name)
    return name


def summary(spec: str, packages: list[Package]) -> str:
    def labels(values: set[str]) -> str:
        return ", ".join(sorted(values)) if len(values) > 0 else "none"

    scripts = labels({p.name for p in packages if len(p.scripts) > 0})
    native = labels({p.name for p in packages if p.native})
    licenses = labels({p.license for p in packages})
    dates = labels({f"{p.name} {p.release}" for p in packages})
    noun = "package" if len(packages) == 1 else "packages"
    return f"{spec} adds {len(packages)} {noun} to this project ({sum(p.lines for p in packages):,} lines), build/install files in {scripts}, native {native}, unsafe lines {sum(p.unsafe for p in packages)}, licenses {licenses}, latest releases {dates}"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare lockfile additions. Pick a second package by function and explain the standard library or no-package option. For Swift use URL@minimum-version."
    )
    parser.add_argument("session")
    parser.add_argument("package")
    parser.add_argument(
        "--compare",
        nargs=4,
        required=True,
        metavar=("MANIFEST", "ALTERNATIVE", "JOB", "WITHOUT_PACKAGE"),
    )
    parser.add_argument("--accept")
    args = parser.parse_args(namespace=Arguments())
    path, other, job, without = args.compare
    manifest = Path(path).absolute()
    if not manifest.is_file():
        parser.error("Create the project manifest before comparing dependencies.")
    if not all(value.strip() != "" for value in args.compare) or identity(
        args.package, manifest
    ) == identity(other, manifest):
        parser.error(
            "Compare a different package for the same job and explain the standard library or no-package option."
        )
    print(f"Job {job}. Without a package {without}.", file=sys.stderr)
    choices: list[dict[str, object]] = []
    report: dict[str, object] = {
        "manifest": str(manifest),
        "job": job,
        "without": without,
        "choices": choices,
    }
    for spec in [args.package, other]:
        packages = measure(manifest, spec)
        print(summary(spec, packages), file=sys.stderr)
        choices.append({"spec": spec, "added": [asdict(p) for p in packages]})
    receipt = json.dumps(report, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(receipt.encode()).hexdigest()
    if args.accept is not None:
        if args.accept != digest:
            parser.error("Comparison changed. Review again before approving.")
        print(receipt)
    else:
        print(
            shlex.join(
                [
                    "approve-install",
                    args.session,
                    args.package,
                    "--compare",
                    str(manifest),
                    other,
                    job,
                    without,
                    "--accept",
                    digest,
                ]
            )
        )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"Cannot measure change. {error}")
    except (
        ValueError,
        OSError,
        StopIteration,
        KeyError,
    ) as error:
        sys.exit(f"Cannot measure dependency change ({error}). No grant recorded.")
