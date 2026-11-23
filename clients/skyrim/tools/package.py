"""Build a single Skyrim mod archive with the native client and its local service."""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .build_plugin import DIALOGUE_QUEST, build
from .plugin_file import u32


CLIENT = Path(__file__).resolve().parents[1]
REPO = CLIENT.parents[1]
NATIVE_LICENSES = ("commonlibsse-ng", "directxmath", "directxtk", "fmt", "freetype", "imgui",
                   "nlohmann-json", "spdlog", "xbyak", "zlib", "bzip2", "libpng", "brotli")


def freeze_service(work: Path) -> Path:
    entry = CLIENT / "tools" / "service_entry.py"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--name", "AnimacyService", "--onedir", "--noconsole",
        "--noconfirm", "--log-level", "WARN", "--distpath", str(work / "dist"),
        "--workpath", str(work / "work"), "--specpath", str(work), "--paths", str(REPO),
        "--collect-data", "animacy", "--collect-submodules", "animacy",
        "--exclude-module", "IPython", "--exclude-module", "matplotlib", "--exclude-module", "scipy",
        "--exclude-module", "torch", "--exclude-module", "pandas", "--exclude-module", "tkinter",
        str(entry),
    ], cwd=REPO, check=True)
    return work / "dist" / "AnimacyService"


def package(dll: Path, backend: Path, installed: Path, output: Path, language: str) -> None:
    if not dll.is_file() or not (backend / "AnimacyService.exe").is_file():
        raise FileNotFoundError("Build Animacy.dll and AnimacyService.exe before creating the mod archive")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="animacy-mod-", dir=output.parent) as staging:
        scratch = Path(staging)
        root = scratch / "Animacy"
        skse = root / "SKSE" / "Plugins"
        licenses = root / "Licenses"
        skse.mkdir(parents=True)
        licenses.mkdir()
        shutil.copy2(dll, skse / "Animacy.dll")
        ini = (CLIENT / "Animacy.ini").read_text(encoding="utf-8")
        (skse / "Animacy.ini").write_text(ini.replace("Language=auto", f"Language={language}"), encoding="utf-8")
        shutil.copytree(backend, skse / "Animacy" / "Service")
        (root / "Animacy.esp").write_bytes(build(language))
        (root / "SEQ").mkdir()
        (root / "SEQ" / "Animacy.seq").write_bytes(u32(DIALOGUE_QUEST))
        shutil.copy2(REPO / "LICENSE", root / "LICENSE")
        for dependency in NATIVE_LICENSES:
            notice = installed / "share" / dependency / "copyright"
            if notice.is_file():
                shutil.copy2(notice, licenses / f"{dependency}.txt")
        archive = scratch / output.name
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=5) as zip_file:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    zip_file.write(path, path.relative_to(root).as_posix())
        archive.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dll", type=Path, required=True)
    parser.add_argument("--installed", type=Path, required=True, help="vcpkg triplet directory for native licenses")
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--language", choices=("en", "zh"), default="zh")
    parser.add_argument("--backend", type=Path, help="reuse an existing PyInstaller onedir build")
    args = parser.parse_args()
    work = args.work_dir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    backend = args.backend or freeze_service(work)
    package(args.dll, backend, args.installed, args.output.resolve(), args.language)
    print(args.output.resolve())


if __name__ == "__main__":
    main()
