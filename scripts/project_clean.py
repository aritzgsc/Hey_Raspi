"""Retira únicamente cachés regenerables; conserva configuración, datos y modelos."""

import argparse
import os
import shutil
from pathlib import Path

ROOT_CACHES = (".pytest_cache", ".mypy_cache", ".ruff_cache")
SOURCE_FOLDERS = ("src", "tests", "scripts", "bench", "simulators", "plugins", "deploy")


def linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def folders(root: Path):
    for name in ROOT_CACHES:
        cache = root / name
        if cache.is_dir() and not linked(cache):
            yield cache
    for name in SOURCE_FOLDERS:
        source = root / name
        if not source.is_dir() or linked(source):
            continue
        for current, names, _ in os.walk(source, followlinks=False):
            for child in names[:]:
                candidate = Path(current) / child
                if linked(candidate):
                    names.remove(child)
                elif child == "__pycache__":
                    names.remove(child)
                    yield candidate


def raise_walk_error(error: OSError) -> None:
    raise error


def cache_size(folder: Path) -> int:
    size = 0
    for current, names, files in os.walk(folder, followlinks=False, onerror=raise_walk_error):
        names[:] = [name for name in names if not linked(Path(current) / name)]
        for name in files:
            file = Path(current) / name
            if not linked(file):
                size += file.stat().st_size
    return size


def clean_project(root: Path, *, dry_run: bool = False) -> list[dict]:
    root = root.resolve()
    if not (root / "pyproject.toml").is_file() or not (root / "src").is_dir():
        raise ValueError("La carpeta no es la raíz de un proyecto")
    targets = sorted(folders(root))
    # Se comprueban todas las rutas absolutas antes del primer borrado.
    for target in targets:
        if linked(target) or not target.resolve().is_relative_to(root):
            raise ValueError("Una caché queda fuera del proyecto")
    report = []
    for target in targets:
        item = {"path": target.relative_to(root).as_posix(), "bytes": None, "status": "planned"}
        try:
            item["bytes"] = cache_size(target)
            if not dry_run:
                if linked(target) or target.resolve() != target:
                    raise ValueError("La ruta de una caché cambió durante la limpieza")
                shutil.rmtree(target)
                item["status"] = "removed"
        except OSError as error:
            item.update(status="kept", reason=str(error))
        report.append(item)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Mostrar lo que se limpiaría")
    args = parser.parse_args(argv)
    try:
        result = clean_project(Path(__file__).resolve().parents[1], dry_run=args.dry_run)
    except (OSError, ValueError) as error:
        parser.exit(1, f"No se pudo completar la limpieza: {error}\n")
    for item in result:
        if item["status"] == "kept":
            print(f"Conservada {item['path']}: {item['reason']}")
        else:
            print(item["path"])
    done = [item for item in result if item["status"] != "kept"]
    verb = "Detectadas" if args.dry_run else "Retiradas"
    print(f"{verb} {len(done)} carpetas de caché ({sum(item['bytes'] for item in done)} bytes).")
    return 1 if len(done) != len(result) else 0


if __name__ == "__main__":
    raise SystemExit(main())
