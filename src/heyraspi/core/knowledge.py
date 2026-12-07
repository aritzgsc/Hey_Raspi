"""Indexación y recuperación local de documentación Markdown, texto y reStructuredText."""

import re
from collections.abc import Iterator
from pathlib import Path

from heyraspi.memory.store import Store

MAX_FILES = 200
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 12_000_000
CHUNK_CHARS = 1600
CHUNK_OVERLAP = 180


def split_document(text: str) -> list[str]:
    """Divide un documento en fragmentos acotados con solapamiento para no perder contexto."""
    normalized = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()
    if not normalized:
        return []
    chunks = []
    start = 0
    while start < len(normalized):
        end = min(start + CHUNK_CHARS, len(normalized))
        if end < len(normalized):
            boundary = max(
                normalized.rfind("\n\n", start + CHUNK_CHARS // 2, end),
                normalized.rfind(". ", start + CHUNK_CHARS // 2, end),
                normalized.rfind(" ", start + CHUNK_CHARS // 2, end),
            )
            if boundary > start:
                end = boundary + (2 if normalized[boundary : boundary + 2] == ". " else 0)
        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(normalized):
            break
        start = max(end - CHUNK_OVERLAP, start + 1)
    return chunks


def _title(path: Path, text: str) -> str:
    heading = re.search(r"(?m)^#\s+(.+?)\s*$", text)
    return (heading.group(1).strip() if heading else path.stem.replace("_", " "))[:240]


def _walk_documents(
    root: Path, suffixes: set[str], errors: list[OSError]
) -> Iterator[Path]:
    """Recorre documentos sin seguir enlaces y registra errores de lectura de directorios."""
    for directory, directories, filenames in root.walk(
        follow_symlinks=False, on_error=errors.append
    ):
        directories[:] = [
            name for name in directories if not (directory / name).is_symlink()
        ]
        for filename in filenames:
            path = directory / filename
            if path.suffix.casefold() in suffixes and path.is_file():
                yield path


def index_project_knowledge(
    store: Store, root: Path, extra_dir: Path | None = None
) -> dict[str, int]:
    """Indexa README, documentación del proyecto y archivos locales añadidos por el usuario."""
    root = root.resolve()
    candidates = []
    readme = root / "README.md"
    if readme.is_file():
        candidates.append(readme)
    docs = root / "docs"
    walk_errors: list[OSError] = []
    if docs.is_dir() and not docs.is_symlink():
        candidates.extend(sorted(_walk_documents(docs, {".md"}, walk_errors)))
    extra_root = extra_dir.resolve() if extra_dir is not None else None
    if extra_root is not None and extra_root.is_dir():
        candidates.extend(
            sorted(_walk_documents(extra_root, {".md", ".txt", ".rst"}, walk_errors))
        )
    candidates = list(dict.fromkeys(candidates))

    seen = set()
    indexed = changed = chunks_total = total_bytes = 0
    skipped = len(walk_errors)
    for path in candidates[:MAX_FILES]:
        try:
            # La carpeta de conocimiento es compartida. No sigas enlaces simbólicos
            # hacia archivos privados fuera del directorio que la persona eligió.
            if path.is_symlink():
                skipped += 1
                continue
            remaining = MAX_TOTAL_BYTES - total_bytes
            if remaining <= 0:
                skipped += 1
                continue
            read_limit = min(MAX_FILE_BYTES, remaining)
            with path.open("rb") as source_file:
                raw = source_file.read(read_limit + 1)
            if len(raw) > read_limit:
                skipped += 1
                continue
            content = raw.decode("utf-8")
            total_bytes += len(raw)
        except (OSError, UnicodeDecodeError):
            skipped += 1
            continue
        if extra_root is not None and path.is_relative_to(extra_root):
            source = "local/" + path.relative_to(extra_root).as_posix()
        else:
            source = path.relative_to(root).as_posix()
        if source in seen:
            continue
        seen.add(source)
        chunks = split_document(content)
        title = _title(path, content)
        changed_source = store.replace_knowledge_source(source, title, chunks)
        indexed += 1
        chunks_total += len(chunks)
        changed += int(changed_source)
    complete_scan = len(candidates) <= MAX_FILES and skipped == 0
    removed = store.prune_knowledge_sources(seen) if complete_scan else 0
    return {
        "files": indexed,
        "chunks": chunks_total,
        "changed_sources": changed,
        "removed_sources": removed,
        "skipped": skipped + max(0, len(candidates) - MAX_FILES),
    }
