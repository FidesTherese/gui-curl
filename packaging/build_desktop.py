"""Build a native, self-contained GUI Curl folder and a matching archive."""

import argparse
import hashlib
from importlib.metadata import PackageNotFoundError, distribution
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
PRODUCT = "gui-curl"
LICENSE_PACKAGES = (
    "pyinstaller",
    "pycurl",
    "certifi",
    "idna",
    "shiboken6",
    "PySide6",
    "PySide6_Essentials",
    "PySide6_Addons",
    "PySide6_WebEngine",
    "PySide6_Pdf",
)


def copy_notices(bundle: Path) -> None:
    """Include project notices and license texts supplied by installed dependencies.

    The libraries remain in separate, replaceable files in the app folder.
    Packages without separate license metadata are covered by the manual notices.

    Args:
        bundle: Published app directory, which already contains the launcher.

    Raises:
        OSError: If a required notice or installed license cannot be copied.
    """
    shutil.copy2(PACKAGING / "NOTICES.txt", bundle / "NOTICES.txt")
    for name in LICENSE_PACKAGES:
        try:
            package = distribution(name)
        except PackageNotFoundError:
            continue
        for entry in package.files or ():
            parts = entry.parts
            if not any(part.endswith(".dist-info") for part in parts):
                continue
            if "licenses" not in parts and not entry.name.upper().startswith(
                ("LICENSE", "COPYING", "NOTICE")
            ):
                continue
            source = package.locate_file(entry)
            if source.is_file():
                target = bundle / "licenses" / name / entry.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        licenses = bundle / "licenses"
        licenses.mkdir(exist_ok=True)
        shutil.copy2(python_license, licenses / "Python-LICENSE.txt")


def build_vue_assets(skip_web: bool) -> None:
    """Build Vue or verify that a production build is already available.

    No browser or network service is started; npm only installs the pinned build
    tools and writes local static files.

    Args:
        skip_web: Use a previously built `web/dist` when true.

    Raises:
        RuntimeError: If npm or the compiled interface is missing.
        subprocess.CalledProcessError: If npm cannot complete the build.
    """
    if not skip_web:
        npm = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
        if npm is None:
            raise RuntimeError(
                "Install Node.js and npm before building the desktop release."
            )
        for args in (["ci"], ["run", "build"]):
            subprocess.run([npm, "--prefix", "web", *args], cwd=ROOT, check=True)
    if not (ROOT / "web" / "dist" / "index.html").is_file():
        raise RuntimeError(
            "The Vue build is missing. Run npm --prefix web run build first."
        )


def freeze_workbench(folder: Path, work: Path, windows: bool) -> None:
    """Bundle the native launcher, runtime libraries, and Vue interface.

    A folder release preserves the shared Qt libraries and starts without
    extracting them every time. PyInstaller's WebEngine hooks collect the helper
    executable, resources, and platform plugins.

    Args:
        folder: Destination parent for the generated `gui-curl` app folder.
        work: Build-only directory for the spec and PyInstaller work files.
        windows: True to expect Windows executable names; false on Linux.

    Raises:
        RuntimeError: If the build lacks key runtime files.
        subprocess.CalledProcessError: If PyInstaller exits with an error.
    """
    work.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")}
    if windows:
        # PyInstaller searches PATH for DLLs. Qt uses the ICU DLL from Windows,
        # not the incompatible DLL of the same name from another toolchain.
        system = Path(env["SYSTEMROOT"])
        env["PATH"] = os.pathsep.join(
            map(str, (Path(sys.base_prefix), system / "System32", system))
        )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onedir",
            "--windowed",
            "--noupx",
            "--name",
            PRODUCT,
            "--paths",
            str(ROOT),
            "--specpath",
            str(work),
            "--workpath",
            str(work),
            "--distpath",
            str(folder),
            "--exclude-module",
            "PySide6.QtQml",
            "--exclude-module",
            "PySide6.QtQuick",
            "--exclude-module",
            "PySide6.QtQuickWidgets",
            "--exclude-module",
            "PySide6.QtPositioning",
            "--add-data",
            f"{ROOT / 'web' / 'dist'}:web/dist",
            str(ROOT / "gui_curl" / "__main__.py"),
        ],
        cwd=ROOT,
        check=True,
        env=env,
    )
    bundle = folder / PRODUCT
    suffix = ".exe" if windows else ""
    assets = bundle / "_internal" / "web" / "dist"
    if not (
        (bundle / (PRODUCT + suffix)).is_file()
        and any(bundle.rglob("QtWebEngineProcess" + suffix))
        and (assets / "index.html").is_file()
        and any((assets / "assets").glob("*.js"))
    ):
        raise RuntimeError(
            "PyInstaller did not collect the launcher, WebEngine helper, or interface files."
        )
    copy_notices(bundle)


def archive_workbench(folder: Path, tag: str, windows: bool) -> Path:
    """Write a platform archive and an accompanying SHA-256 checksum.

    Linux uses a tar archive so the launcher's executable permission survives.

    Args:
        folder: Directory containing the finished `gui-curl` folder.
        tag: Platform suffix such as `linux-x86_64` or `windows-x86_64`.
        windows: True for ZIP; false for gzip-compressed tar.

    Returns:
        Path to the archive. The checksum has the same filename plus `.sha256`.

    Raises:
        OSError: If the bundle cannot be read or archived to the output directory.
    """
    archive = Path(
        shutil.make_archive(
            str(PACKAGING / "release" / f"{PRODUCT}-{tag}"),
            "zip" if windows else "gztar",
            root_dir=folder,
            base_dir=PRODUCT,
        )
    )
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    archive.with_name(archive.name + ".sha256").write_text(
        f"{digest}  {archive.name}\n",
        encoding="ascii",
        newline="\n",
    )
    return archive


def run_build() -> int:
    """Build one release using the current platform's native interpreter.

    Windows and Linux x86-64 are intentionally separate targets. This command
    builds local files only; it does not publish or modify the operating system.

    Returns:
        Zero after writing the archive and checksum, otherwise one.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-web", action="store_true", help="Use an existing web/dist build"
    )
    args = parser.parse_args()
    if (
        sys.platform not in {"win32", "linux"}
        or platform.machine().lower() not in {"amd64", "x86_64"}
        or sys.maxsize < 2**32
    ):
        parser.error(
            "Run this builder on 64-bit x86 Windows or Linux with a matching Python interpreter."
        )
    windows = sys.platform == "win32"
    tag = "windows-x86_64" if windows else "linux-x86_64"
    folder = PACKAGING / "release" / tag
    try:
        build_vue_assets(args.skip_web)
        freeze_workbench(folder, PACKAGING / "build" / tag, windows)
        archive = archive_workbench(folder, tag, windows)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Desktop build failed: {error}", file=sys.stderr)
        return 1
    print(f"Launcher: {folder / PRODUCT / (PRODUCT + ('.exe' if windows else ''))}")
    print(f"Archive: {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_build())
