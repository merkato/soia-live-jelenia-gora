from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from .generator import DATA_RELEASE, generate_jst_report
from .pipeline import load_pipeline_config, run_pipeline
from .release import ReleaseError, fetch_release, load_manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="soia", description="Analizy zasięgu syren SOIA")
    commands = parser.add_subparsers(dest="command", required=True)

    data = commands.add_parser("data", help="zarządzanie snapshotami danych")
    data_commands = data.add_subparsers(dest="data_command", required=True)
    fetch = data_commands.add_parser("fetch", help="pobierz i zweryfikuj paczkę Zenodo")
    fetch.add_argument("--release", required=True)
    fetch.add_argument("--manifest", type=Path, default=Path("data/manifests/data-manifest.json"))
    fetch.add_argument("--data-dir", type=Path, default=Path("data"))
    fetch.add_argument("--force", action="store_true")
    fetch.add_argument("--role", choices=["quickstart", "sources", "derived"], default="quickstart")

    analyze = commands.add_parser("analyze", help="wygeneruj pakiet raportowy JST")
    analyze.add_argument("--teryt", required=True)
    analyze.add_argument("--release", default=DATA_RELEASE)
    analyze.add_argument("--data-dir", type=Path)
    analyze.add_argument("--inventory-updates", type=Path)
    analyze.add_argument("--output", type=Path, required=True)
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--skip-pdf", action="store_true")

    pipeline = commands.add_parser("pipeline", help="pełne odtworzenie V9–V13")
    pipeline_commands = pipeline.add_subparsers(dest="pipeline_command", required=True)
    full = pipeline_commands.add_parser("full", help="wykonaj wszystkie etapy")
    full.add_argument("--config", type=Path, required=True)
    full.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True)
    full.add_argument("--force", action="store_true")

    live = commands.add_parser("live", help="interaktywny model powiatu lub kilku powiatów")
    live_commands = live.add_subparsers(dest="live_command", required=True)
    prepare = live_commands.add_parser("prepare", help="przygotuj dane powiatu")
    prepare.add_argument(
        "--teryt", nargs="+", default=["0206", "0261"], help="kod powiatu albo kilku sąsiednich powiatów"
    )
    prepare.add_argument("--name", help="nazwa obszaru w nagłówku, np. KM PSP Jelenia Góra")
    prepare.add_argument("--release", default=DATA_RELEASE)
    prepare.add_argument("--manifest", type=Path, default=Path("data/manifests/data-manifest.json"))
    prepare.add_argument("--data-dir", type=Path, default=Path("data"))
    prepare.add_argument("--output", type=Path, help="domyślnie DATA_DIR/live/TERYT")
    prepare.add_argument("--terrain", choices=["auto", "gugik", "copernicus"], default="auto")
    for name, text in (
        ("check", "sprawdź dostęp do danych GUGiK"),
        ("terrain", "podmień teren gotowego zestawu na NMT GUGiK"),
        ("cover", "podmień las i zabudowę w powiecie na BDOT10k"),
        ("models", "dodaj dane do V10 z BDOT10k, V13 i doboru miejsc"),
        ("noise", "dodaj rodzaj hałasu tła z BDOT10k"),
    ):
        step = live_commands.add_parser(name, help=text)
        step.add_argument("--data", type=Path, default=Path("data/live/0206-0261"))
        step.add_argument("--cache", type=Path, default=Path("data/cache/live"))
        if name == "models":
            step.add_argument(
                "--manifest", type=Path, default=Path("data/manifests/data-manifest.json")
            )
    step = live_commands.add_parser("sirens", help="nałóż trwałe poprawki ewidencji na gotowy zestaw")
    step.add_argument("--data", type=Path, default=Path("data/live/0206-0261"))
    step.add_argument("--manifest", type=Path, default=Path("data/manifests/data-manifest.json"))
    step.add_argument("--data-dir", type=Path, default=Path("data"), help="katalog z wydaniem danych")
    step.add_argument("--corrections", type=Path, default=Path("data/corrections/live"))
    serve = live_commands.add_parser("serve", help="uruchom interfejs WWW")
    serve.add_argument("--data", type=Path, default=Path("data/live/0206-0261"))
    serve.add_argument("--state", type=Path, default=Path("outputs/live-state"))
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    return parser


def _live(args: argparse.Namespace) -> None:
    try:
        if args.live_command == "serve":
            import uvicorn

            from .live.app import create_app

            uvicorn.run(create_app(args.data, args.state), host=args.host, port=args.port)
            return
        from .live.prepare import (
            add_national_models,
            add_noise,
            check_sources,
            dataset_code,
            prepare,
            replace_cover,
            replace_sirens,
            replace_terrain,
        )
    except ImportError as error:
        raise RuntimeError(f"brak zależności ({error.name}); zainstaluj dodatek 'live'") from error
    steps = {"check": check_sources, "terrain": replace_terrain, "cover": replace_cover,
             "noise": add_noise}
    if args.live_command == "sirens":
        release = fetch_release(load_manifest(args.manifest), args.data_dir, role="quickstart")
        result = replace_sirens(args.data, release, args.corrections)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.live_command == "models":
        result = add_national_models(args.data, args.cache, args.manifest)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.live_command in steps:
        print(json.dumps(steps[args.live_command](args.data, args.cache), ensure_ascii=False, indent=2))
        return
    manifest = load_manifest(args.manifest)
    if str(manifest.get("release")) != args.release:
        raise ReleaseError(f"Manifest opisuje wydanie {manifest.get('release')}, nie {args.release}")
    result = prepare(
        args.teryt,
        data_root=fetch_release(manifest, args.data_dir, role="quickstart", force=False),
        manifest_path=args.manifest,
        cache=args.data_dir / "cache/live",
        output=args.output or args.data_dir / "live" / dataset_code(args.teryt),
        name=args.name,
        terrain_source=args.terrain,
    )
    print(json.dumps(result, ensure_ascii=False))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "data":
            manifest = load_manifest(args.manifest)
            if str(manifest.get("release")) != args.release:
                raise ReleaseError(
                    f"Manifest opisuje wydanie {manifest.get('release')}, nie {args.release}"
                )
            result = fetch_release(manifest, args.data_dir, role=args.role, force=args.force)
            print(json.dumps({"release": args.release, "role": args.role, "data_root": str(result)}, ensure_ascii=False))
        elif args.command == "analyze":
            data_root = args.data_dir or Path("data/releases") / args.release
            result = generate_jst_report(
                data_root,
                args.teryt,
                args.output,
                inventory_updates=args.inventory_updates,
                force=args.force,
                skip_pdf=args.skip_pdf,
            )
            print(json.dumps({
                "teryt": args.teryt,
                "unit_name": result.unit_name,
                "output": str(args.output.resolve()),
                "metrics": result.metrics,
            }, ensure_ascii=False))
        elif args.command == "live":
            _live(args)
        else:
            config = load_pipeline_config(args.config)
            data_config = config.get("data")
            if data_config:
                manifest = load_manifest(Path(data_config["manifest"]))
                for role in data_config.get("roles", ["sources"]):
                    fetch_release(
                        manifest, Path(data_config.get("data_dir", "data")),
                        role=role, force=False,
                    )
            results = run_pipeline(config, resume=args.resume, force=args.force)
            print(json.dumps([
                {"stage": item.name, "status": item.status, "elapsed_seconds": item.elapsed_seconds}
                for item in results
            ], ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f"soia: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
