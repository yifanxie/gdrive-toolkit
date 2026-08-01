from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import TextIO

from .errors import DriveToolkitError
from .ids import extract_drive_id


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gdrive-toolkit",
        description="Authorize, list, upload, and transfer Google Drive files.",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=default_config_dir(),
        help="Config directory for local OAuth tokens. Default: ~/.config/gdrive-toolkit or GDRIVE_TOOLKIT_CONFIG.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    auth_parser = subparsers.add_parser("auth", help="Authorize a named Google Drive profile.")
    auth_parser.add_argument("profile", help="Local profile name, e.g. source or destination.")
    auth_parser.add_argument(
        "--client-secrets",
        type=Path,
        required=True,
        help="Path to a Google OAuth Desktop app client JSON file.",
    )
    auth_parser.add_argument(
        "--open-browser",
        action="store_true",
        help="Try to open the consent URL in a browser automatically.",
    )
    auth_parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Local OAuth callback port. Default: 0 picks a free port.",
    )
    auth_parser.set_defaults(func=cmd_auth)

    profiles_parser = subparsers.add_parser("profiles", help="List locally authorized profiles.")
    profiles_parser.set_defaults(func=cmd_profiles)

    whoami_parser = subparsers.add_parser("whoami", help="Show the Google account for a profile.")
    whoami_parser.add_argument("profile")
    whoami_parser.set_defaults(func=cmd_whoami)

    list_parser = subparsers.add_parser("list", help="List files and folders in Drive.")
    list_parser.add_argument("profile")
    list_parser.add_argument(
        "--folder-id",
        default="root",
        help="Drive folder ID or URL. Default: root.",
    )
    list_parser.add_argument(
        "--recursive",
        action="store_true",
        help="Recursively list folders.",
    )
    list_parser.add_argument(
        "--json",
        action="store_true",
        help="Print JSON instead of a tree.",
    )
    list_parser.set_defaults(func=cmd_list)

    upload_parser = subparsers.add_parser("upload", help="Upload a local file or directory to Drive.")
    upload_parser.add_argument("profile")
    upload_parser.add_argument("source", type=Path, help="Local file or directory to upload.")
    upload_parser.add_argument(
        "--parent-id",
        default="root",
        help="Destination Drive parent folder ID or URL. Default: root.",
    )
    upload_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned operations without uploading.",
    )
    upload_parser.add_argument(
        "--progress",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Show per-file upload progress. Default: enabled for interactive terminals.",
    )
    upload_parser.set_defaults(func=cmd_upload)

    transfer_parser = subparsers.add_parser(
        "transfer",
        help="Copy a Google Drive folder tree between authorized profiles.",
    )
    transfer_parser.add_argument("source_profile")
    transfer_parser.add_argument("source_folder_id", help="Source Drive folder ID or URL.")
    transfer_parser.add_argument("destination_profile")
    transfer_parser.add_argument(
        "--dest-parent-id",
        default="root",
        help="Destination Drive parent folder ID or URL. Default: root.",
    )
    transfer_parser.add_argument(
        "--copy-source-folder",
        action="store_true",
        help="Create a top-level destination folder named after the source folder.",
    )
    transfer_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned operations without copying.",
    )
    transfer_parser.set_defaults(func=cmd_transfer)

    return parser


def cmd_auth(args: argparse.Namespace) -> int:
    drive = load_drive_module()
    store = drive.ConfigStore(args.config_dir)
    token_path, about = drive.authorize_profile(
        store=store,
        profile=args.profile,
        client_secrets=args.client_secrets.expanduser(),
        open_browser=args.open_browser,
        port=args.port,
    )
    user = about.get("user", {})
    print(f"authorized profile: {args.profile}")
    print(f"google account: {user.get('emailAddress', 'unknown')}")
    print(f"token stored: {token_path}")
    return 0


def cmd_profiles(args: argparse.Namespace) -> int:
    drive = load_drive_module()
    store = drive.ConfigStore(args.config_dir)
    profiles = store.list_profiles()
    if not profiles:
        print("No profiles authorized yet.")
        return 0
    for profile in profiles:
        print(profile)
    return 0


def cmd_whoami(args: argparse.Namespace) -> int:
    drive = load_drive_module()
    store = drive.ConfigStore(args.config_dir)
    client = drive.DriveClient.from_profile(store, args.profile)
    about = client.about()
    user = about.get("user", {})
    quota = about.get("storageQuota", {})
    print(f"profile: {args.profile}")
    print(f"google account: {user.get('emailAddress', 'unknown')}")
    if quota.get("limit") and quota.get("usage"):
        print(f"storage usage: {quota['usage']} / {quota['limit']} bytes")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    drive = load_drive_module()
    store = drive.ConfigStore(args.config_dir)
    client = drive.DriveClient.from_profile(store, args.profile)
    folder_id = extract_drive_id(args.folder_id)
    items = list(client.iter_tree(folder_id, recursive=args.recursive))

    if args.json:
        print(json.dumps([item.as_dict() for item in items], indent=2))
        return 0

    if not items:
        print("No files found.")
        return 0

    for item in items:
        indent = "  " * item.depth
        suffix = "/" if item.is_folder else ""
        size = f" {item.size} bytes" if item.size else ""
        print(f"{indent}{item.name}{suffix} [{item.id}]{size}")
    return 0


def cmd_upload(args: argparse.Namespace) -> int:
    drive = load_drive_module()
    store = drive.ConfigStore(args.config_dir)
    client = None if args.dry_run else drive.DriveClient.from_profile(store, args.profile)
    parent_id = extract_drive_id(args.parent_id)
    progress = upload_progress_printer(args)
    try:
        stats = drive.upload_local_path(
            client=client,
            source=args.source,
            parent_id=parent_id,
            dry_run=args.dry_run,
            log=print,
            progress=progress,
        )
    finally:
        if progress is not None:
            progress.close()
    print(f"done: {stats.summary()}")
    return 0


def cmd_transfer(args: argparse.Namespace) -> int:
    drive = load_drive_module()
    store = drive.ConfigStore(args.config_dir)
    source_client = drive.DriveClient.from_profile(store, args.source_profile)
    dest_client = drive.DriveClient.from_profile(store, args.destination_profile)
    source_folder_id = extract_drive_id(args.source_folder_id)
    dest_parent_id = extract_drive_id(args.dest_parent_id)
    stats = drive.transfer_drive_folder(
        source_client=source_client,
        source_folder_id=source_folder_id,
        dest_client=dest_client,
        dest_parent_id=dest_parent_id,
        copy_source_folder=args.copy_source_folder,
        dry_run=args.dry_run,
        log=print,
    )
    print(f"done: {stats.summary()}")
    return 0


def default_config_dir() -> Path:
    return Path(os.environ.get("GDRIVE_TOOLKIT_CONFIG", "~/.config/gdrive-toolkit")).expanduser()


def load_drive_module():
    try:
        from . import drive
    except ModuleNotFoundError as error:
        if error.name and (
            error.name.startswith("google") or error.name.startswith("googleapiclient")
        ):
            raise DriveToolkitError(
                "Missing Google API dependencies. Install the toolkit first with: "
                "python -m pip install -e ."
            ) from error
        raise
    return drive


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except (DriveToolkitError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        if not is_http_error(error):
            raise
        print(f"google api error: {error}", file=sys.stderr)
        return 2


def is_http_error(error: Exception) -> bool:
    return (
        error.__class__.__name__ == "HttpError"
        and error.__class__.__module__.startswith("googleapiclient")
    )


def upload_progress_printer(args: argparse.Namespace) -> "UploadProgressPrinter | None":
    if args.dry_run:
        return None
    if args.progress is False:
        return None
    if args.progress is None and not sys.stderr.isatty():
        return None
    return UploadProgressPrinter(args.source.expanduser(), sys.stderr)


class UploadProgressPrinter:
    def __init__(self, source: Path, stream: TextIO):
        self.source = source
        self.base_path = source.parent
        self.stream = stream
        self.last_line_length = 0
        self.has_pending_line = False

    def __call__(self, path: Path, uploaded: int, total: int | None) -> None:
        label = self.display_path(path)
        if total == 0:
            line = f"uploading {label}: 100.0% (0 B/0 B)"
            done = True
        elif total:
            uploaded = min(uploaded, total)
            percent = uploaded / total * 100
            line = (
                f"uploading {label}: {percent:5.1f}% "
                f"({format_bytes(uploaded)}/{format_bytes(total)})"
            )
            done = uploaded >= total
        else:
            line = f"uploading {label}: {format_bytes(uploaded)}"
            done = False
        self.render(line, done=done)

    def close(self) -> None:
        if self.has_pending_line:
            self.stream.write("\n")
            self.stream.flush()
            self.has_pending_line = False
            self.last_line_length = 0

    def display_path(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.base_path.resolve()))
        except ValueError:
            return str(path)

    def render(self, line: str, done: bool) -> None:
        width = shutil.get_terminal_size((100, 20)).columns
        if width > 1 and len(line) >= width:
            line = truncate_middle(line, width - 1)
        padding = " " * max(0, self.last_line_length - len(line))
        self.stream.write(f"\r{line}{padding}")
        if done:
            self.stream.write("\n")
            self.has_pending_line = False
            self.last_line_length = 0
        else:
            self.has_pending_line = True
            self.last_line_length = len(line)
        self.stream.flush()


def format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(amount)} {unit}"
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TiB"


def truncate_middle(text: str, max_length: int) -> str:
    if max_length <= 3:
        return text[:max_length]
    if len(text) <= max_length:
        return text
    left_length = (max_length - 3) // 2
    right_length = max_length - 3 - left_length
    return f"{text[:left_length]}...{text[-right_length:]}"


if __name__ == "__main__":
    raise SystemExit(main())
