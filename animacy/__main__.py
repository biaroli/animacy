"""Command line: `python -m animacy serve | check | version`."""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import logging
import pkgutil
import platform
import sys
from pathlib import Path

import animacy
from animacy import __version__

log = logging.getLogger("animacy")


def _modules() -> list[str]:
    names = ["animacy"]
    for info in pkgutil.walk_packages(animacy.__path__, prefix="animacy."):
        if info.name != "animacy.__main__":
            names.append(info.name)
    return names


def check() -> int:
    """Import every module and parse every bundled JSON file."""
    import aiohttp

    for name in _modules():
        try:
            importlib.import_module(name)
        except Exception as error:
            print(f"animacy check FAILED: cannot import {name}: {error!r}")
            return 1
    data_root = Path(animacy.__file__).parent / "data"
    for path in sorted(data_root.rglob("*.json")):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            print(f"animacy check FAILED: {path.relative_to(data_root)} is not valid JSON: {error}")
            return 1
    print(f"animacy check OK {__version__} python {platform.python_version()} aiohttp {aiohttp.__version__}")
    return 0


async def _serve(data_dir: Path, host: str | None, port: int | None) -> int:
    from aiohttp import web

    from animacy.app import Services, create_app
    from animacy.core.log import say, set_language, setup_logging
    from animacy.core.paths import is_loopback
    from animacy.core.secrets import resolve
    from animacy.core.settings import Settings

    data_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(data_dir / "settings.json")
    set_language(settings["ui_language"])
    log_file = setup_logging(data_dir)
    host = host or settings["server_host"]
    port = port or settings["server_port"]
    if not is_loopback(host) and not resolve(settings["access_token"], data_dir):
        log.error(say(f"监听地址 {host} 不是本机，必须先设置访问口令（access_token）",
                      f"{host} is not a loopback address; set access_token first"))
        return 2
    services = Services(settings, data_dir, host=host)
    app = create_app(services)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        site = web.TCPSite(runner, host, port)
        try:
            await site.start()
        except OSError as error:
            log.error(say(f"端口 {port} 打不开（{error.strerror or error}）。请检查它是否已被占用。",
                          f"Cannot open port {port} ({error.strerror or error}). Check what is listening on it."))
            return 3
        log.info(say(f"Animacy {__version__} 已启动：http://{host}:{port}  数据文件夹：{data_dir}  日志：{log_file}",
                     f"Animacy {__version__} is running at http://{host}:{port}  data: {data_dir}  log: {log_file}"))
        while True:
            await asyncio.sleep(1)
    finally:
        await runner.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="animacy", description="AI NPC service for open-world games")
    sub = parser.add_subparsers(dest="command", metavar="{serve,check,version,import}")
    serve = sub.add_parser("serve", help="run the server")
    serve.add_argument("--data-dir", help="data folder (default: ANIMACY_DATA_DIR or Documents/My Games/Animacy)")
    serve.add_argument("--host", help="listen address (default from settings: 127.0.0.1)")
    serve.add_argument("--port", type=int, help="port (default from settings: 4999)")
    sub.add_parser("check", help="import every module and validate bundled data")
    sub.add_parser("version", help="print the version")
    importer = sub.add_parser("import", help="bring characters, memories and voice settings from an earlier setup",
                              description="Copy characters, memories and voice settings from an earlier setup. "
                                          "The source folders are only read.")
    importer.add_argument("--from", dest="sources", type=Path, default=[], action="append",
                          help="user data folder or server folder of the earlier setup. Repeat to import both.")
    importer.add_argument("--data-dir", help="destination Animacy data folder")
    importer.add_argument("--game", default="skyrim", choices=("skyrim", "skyrimvr", "fallout4", "fallout4vr"))
    importer.add_argument("--world", help="import memories from this world only")
    importer.add_argument("--register-csv", type=Path, action="append", help="use an existing CSV by reference")
    importer.add_argument("--voice-config", type=Path, help="reuse the ElevenLabs settings of an earlier config.ini")
    importer.add_argument("--dry-run", action="store_true", help="show what would change")
    args = parser.parse_args(argv)

    if args.command == "check":
        return check()
    if args.command == "version":
        print(__version__)
        return 0
    if args.command == "import":
        from animacy.core.paths import resolve_data_dir
        from animacy.games.importer import import_setup

        if not (args.sources or args.register_csv or args.voice_config):
            importer.error("specify --from, --register-csv or --voice-config")
        try:
            counts = import_setup(args.sources, resolve_data_dir(args.data_dir), args.game,
                                     world=args.world, dry_run=args.dry_run, register_csv=args.register_csv,
                                     voice_config=args.voice_config)
        except (OSError, ValueError) as error:
            print(f"import failed: {error}", file=sys.stderr)
            return 2
        print(json.dumps({"dry_run": args.dry_run, **counts.as_dict()}, ensure_ascii=False))
        return 0
    if args.command == "serve":
        from animacy.core.paths import resolve_data_dir

        try:
            return asyncio.run(_serve(resolve_data_dir(args.data_dir), args.host, args.port))
        except KeyboardInterrupt:
            return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
