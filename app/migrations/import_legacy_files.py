from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from app.assets import FileAssetStore, StoredFileAsset
from app.config import get_settings


def import_legacy_files(
    store: FileAssetStore,
    user_id: str,
    files: list[Path],
    *,
    apply: bool = False,
) -> list[StoredFileAsset | tuple[Path, int]]:
    """Validate explicit legacy file paths and optionally copy them to owner storage."""
    if not user_id.strip():
        raise ValueError("user_id must not be blank")
    if not files:
        raise ValueError("At least one explicit legacy file is required")

    results: list[StoredFileAsset | tuple[Path, int]] = []
    for source in files:
        path = source.expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"Legacy asset is not a file: {path}")
        size = path.stat().st_size
        if size > store.max_bytes:
            raise ValueError(f"Legacy asset exceeds the configured limit: {path.name}")
        if apply:
            results.append(store.save(user_id, path.read_bytes(), path.name))
        else:
            results.append((path, size))
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Preview or copy explicitly selected legacy files into owner storage."
    )
    parser.add_argument("--user-id", required=True, help="The explicit owner to assign")
    parser.add_argument(
        "--file", action="append", required=True, help="A legacy file path; repeat as needed"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="Validate only; this is the default")
    mode.add_argument(
        "--apply", action="store_true", help="Copy validated files into owned storage"
    )
    parser.add_argument(
        "--confirm-user-id",
        help="Must exactly match --user-id when --apply is selected",
    )
    args = parser.parse_args(argv)
    if args.apply and args.confirm_user_id != args.user_id:
        parser.error("--apply requires --confirm-user-id to exactly match --user-id")
    if not args.apply and args.confirm_user_id is not None:
        parser.error("--confirm-user-id is only valid with --apply")

    settings = get_settings()
    asset_root = settings.asset_root_dir
    if not asset_root.is_absolute():
        asset_root = Path(__file__).resolve().parents[2] / asset_root
    store = FileAssetStore(asset_root, max_bytes=settings.asset_max_bytes)
    results = import_legacy_files(
        store,
        args.user_id,
        [Path(value) for value in args.file],
        apply=args.apply,
    )
    for result in results:
        if isinstance(result, StoredFileAsset):
            print(f"{result.filename} ({result.size} bytes) -> {result.reference}")
        else:
            path, size = result
            print(f"{path} ({size} bytes)")
    print(
        "Files were copied; original files were not changed."
        if args.apply
        else "Preview only; no files were copied."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
