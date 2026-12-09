from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from app.assets import AssetStore, StoredAsset
from app.config import get_settings


def import_legacy_assets(
    store: AssetStore,
    user_id: str,
    files: list[Path],
    *,
    bucket: str = "inputs",
    apply: bool = False,
) -> list[StoredAsset | tuple[Path, int, str]]:
    """Validate explicit legacy image paths and optionally copy them into owned storage."""
    if not user_id.strip():
        raise ValueError("user_id must not be blank")
    if not files:
        raise ValueError("At least one explicit legacy file is required")
    results: list[StoredAsset | tuple[Path, int, str]] = []
    for source in files:
        path = source.expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"Legacy asset is not a file: {path}")
        size = path.stat().st_size
        if size > store.max_bytes:
            raise ValueError(f"Legacy asset exceeds the configured limit: {path.name}")
        data = path.read_bytes()
        content_type, _ = store.detect_image(data)
        if apply:
            results.append(store.save(user_id, data, bucket=bucket))
        else:
            results.append((path, size, content_type))
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Preview or copy explicitly selected legacy image files into owner storage."
    )
    parser.add_argument("--user-id", required=True, help="The explicit owner to assign")
    parser.add_argument("--bucket", choices=["inputs", "outputs"], default="inputs")
    parser.add_argument(
        "--file", action="append", required=True, help="A legacy image path; repeat as needed"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="Validate only; this is the default")
    mode.add_argument(
        "--apply", action="store_true", help="Copy validated images into owned storage"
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
    store = AssetStore(asset_root, max_bytes=settings.asset_max_bytes)
    results = import_legacy_assets(
        store,
        args.user_id,
        [Path(value) for value in args.file],
        bucket=args.bucket,
        apply=args.apply,
    )
    for result in results:
        if isinstance(result, StoredAsset):
            print(f"{result.content_type} {result.size} bytes -> {result.reference}")
        else:
            path, size, content_type = result
            print(f"{content_type} {size} bytes: {path}")
    print(
        "Files were copied; original files were not changed."
        if args.apply
        else "Preview only; no files were copied."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
