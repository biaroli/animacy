"""Package the Fallout 4 DLL with the same native service used by Skyrim."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from clients.skyrim.tools.package import freeze_service

CLIENT = Path(__file__).resolve().parent
ROOT = CLIENT.parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dll", required=True, type=Path)
    parser.add_argument("--installed", required=True, type=Path, help="vcpkg triplet directory")
    parser.add_argument("--commonlib", required=True, type=Path, help="CommonLibF4 checkout")
    parser.add_argument("--mmio-license", type=Path, help="license when mmio was built outside vcpkg")
    parser.add_argument("--backend", type=Path, help="reuse a current AnimacyService onedir build")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as temporary:
        work = Path(temporary)
        service = args.backend or freeze_service(work.resolve())
        if not (service / "AnimacyService.exe").is_file():
            parser.error("backend must contain AnimacyService.exe")
        archive = work / "package.zip"
        plugins = "F4SE/Plugins/"
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=5) as zip_file:
            zip_file.write(args.dll, plugins + "AnimacyFallout4.dll")
            zip_file.write(args.dll.with_name("AnimacyFallout4Runtime.dll"), plugins + "Animacy/AnimacyFallout4Runtime.dll")
            zip_file.write(CLIENT / "AnimacyFallout4.ini", plugins + "AnimacyFallout4.ini")
            for path in sorted(service.rglob("*")):
                if path.is_file():
                    zip_file.write(path, plugins + "Animacy/Service/" + path.relative_to(service).as_posix())
            zip_file.write(CLIENT / "README.md", "README.md")
            zip_file.write(ROOT / "LICENSE", "LICENSE")
            zip_file.write(args.commonlib / "LICENSE", "Licenses/CommonLibF4.txt")
            for name in ("rsm-mmio", "rapidcsv", "spdlog", "fmt", "nlohmann-json"):
                notice = args.installed / "share" / name / "copyright"
                if name == "rsm-mmio" and args.mmio_license:
                    notice = args.mmio_license
                zip_file.write(notice, f"Licenses/{name}.txt")
        archive.replace(args.output)
    print(args.output.resolve())


if __name__ == "__main__":
    main()
