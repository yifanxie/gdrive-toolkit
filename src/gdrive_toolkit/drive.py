from __future__ import annotations

import mimetypes
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

from .errors import DriveToolkitError


DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
SCOPES = [DRIVE_SCOPE]
FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
GOOGLE_NATIVE_PREFIX = "application/vnd.google-apps."
CHUNK_SIZE = 8 * 1024 * 1024

PROFILE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

GOOGLE_EXPORTS: dict[str, tuple[str, str]] = {
    "application/vnd.google-apps.document": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".docx",
    ),
    "application/vnd.google-apps.spreadsheet": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsx",
    ),
    "application/vnd.google-apps.presentation": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pptx",
    ),
    "application/vnd.google-apps.drawing": ("image/png", ".png"),
}


@dataclass
class DriveItem:
    id: str
    name: str
    mime_type: str
    path: str
    depth: int
    size: str | None = None
    modified_time: str | None = None
    web_view_link: str | None = None

    @property
    def is_folder(self) -> bool:
        return self.mime_type == FOLDER_MIME

    @classmethod
    def from_api(cls, item: dict[str, Any], path: str, depth: int) -> "DriveItem":
        return cls(
            id=item["id"],
            name=item.get("name", ""),
            mime_type=item.get("mimeType", ""),
            path=path,
            depth=depth,
            size=item.get("size"),
            modified_time=item.get("modifiedTime"),
            web_view_link=item.get("webViewLink"),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "mimeType": self.mime_type,
            "type": "folder" if self.is_folder else "file",
            "size": self.size,
            "modifiedTime": self.modified_time,
            "webViewLink": self.web_view_link,
        }


@dataclass
class CopyStats:
    folders_created: int = 0
    files_uploaded: int = 0
    files_exported: int = 0
    skipped: int = 0

    def summary(self) -> str:
        return (
            f"folders={self.folders_created}, files={self.files_uploaded}, "
            f"exports={self.files_exported}, skipped={self.skipped}"
        )


class ConfigStore:
    def __init__(self, root: Path):
        self.root = root.expanduser()
        self.tokens_dir = self.root / "tokens"

    def prepare(self) -> None:
        self.tokens_dir.mkdir(parents=True, exist_ok=True)
        _chmod_private(self.root, 0o700)
        _chmod_private(self.tokens_dir, 0o700)

    def token_path(self, profile: str) -> Path:
        validate_profile(profile)
        return self.tokens_dir / f"{profile}.json"

    def list_profiles(self) -> list[str]:
        if not self.tokens_dir.exists():
            return []
        return sorted(path.stem for path in self.tokens_dir.glob("*.json"))

    def write_credentials(self, profile: str, credentials: Credentials) -> Path:
        self.prepare()
        token_path = self.token_path(profile)
        token_path.write_text(credentials.to_json(), encoding="utf-8")
        _chmod_private(token_path, 0o600)
        return token_path


class DriveClient:
    def __init__(self, service: Any):
        self.service = service

    @classmethod
    def from_profile(cls, store: ConfigStore, profile: str) -> "DriveClient":
        token_path = store.token_path(profile)
        if not token_path.exists():
            raise DriveToolkitError(
                f"Profile '{profile}' is not authorized. Run: gdrive-toolkit auth {profile} --client-secrets /path/to/credentials.json"
            )

        credentials = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        if not credentials.has_scopes(SCOPES):
            raise DriveToolkitError(
                f"Profile '{profile}' was authorized without full Drive access. Re-run auth for that profile."
            )

        if not credentials.valid:
            if credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
                store.write_credentials(profile, credentials)
            else:
                raise DriveToolkitError(
                    f"Profile '{profile}' cannot refresh its token. Re-run auth for that profile."
                )

        return cls.from_credentials(credentials)

    @classmethod
    def from_credentials(cls, credentials: Credentials) -> "DriveClient":
        return cls(build("drive", "v3", credentials=credentials, cache_discovery=False))

    def about(self) -> dict[str, Any]:
        return (
            self.service.about()
            .get(fields="user(emailAddress,displayName),storageQuota")
            .execute()
        )

    def get_metadata(self, file_id: str) -> dict[str, Any]:
        return (
            self.service.files()
            .get(
                fileId=file_id,
                supportsAllDrives=True,
                fields="id,name,mimeType,size,modifiedTime,webViewLink",
            )
            .execute()
        )

    def list_children(self, folder_id: str) -> list[dict[str, Any]]:
        query = f"{quote_query_value(folder_id)} in parents and trashed = false"
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            response = (
                self.service.files()
                .list(
                    q=query,
                    spaces="drive",
                    corpora="allDrives",
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    pageSize=1000,
                    pageToken=page_token,
                    orderBy="folder,name_natural",
                    fields=(
                        "nextPageToken,files("
                        "id,name,mimeType,size,modifiedTime,webViewLink,md5Checksum)"
                    ),
                )
                .execute()
            )
            items.extend(response.get("files", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                return items

    def iter_tree(
        self,
        folder_id: str,
        recursive: bool,
        base_path: str = "",
        depth: int = 0,
    ) -> Iterable[DriveItem]:
        for item in self.list_children(folder_id):
            name = item.get("name", "")
            item_path = f"{base_path}/{name}" if base_path else name
            drive_item = DriveItem.from_api(item, path=item_path, depth=depth)
            yield drive_item
            if recursive and drive_item.is_folder:
                yield from self.iter_tree(
                    drive_item.id,
                    recursive=True,
                    base_path=item_path,
                    depth=depth + 1,
                )

    def create_folder(self, name: str, parent_id: str) -> dict[str, Any]:
        body: dict[str, Any] = {"name": name, "mimeType": FOLDER_MIME}
        if parent_id:
            body["parents"] = [parent_id]
        return (
            self.service.files()
            .create(
                body=body,
                supportsAllDrives=True,
                fields="id,name,mimeType,webViewLink",
            )
            .execute()
        )

    def upload_file(
        self,
        local_path: Path,
        parent_id: str,
        name: str | None = None,
        mime_type: str | None = None,
        progress: Callable[[int, int | None], None] | None = None,
    ) -> dict[str, Any]:
        upload_name = name or local_path.name
        guessed_mime = mime_type or mimetypes.guess_type(upload_name)[0]
        total_size = local_path.stat().st_size
        media = MediaFileUpload(
            str(local_path),
            mimetype=guessed_mime,
            chunksize=CHUNK_SIZE,
            resumable=True,
        )
        body: dict[str, Any] = {"name": upload_name}
        if parent_id:
            body["parents"] = [parent_id]
        request = self.service.files().create(
            body=body,
            media_body=media,
            supportsAllDrives=True,
            fields="id,name,mimeType,webViewLink",
        )
        return execute_chunked_request(request, progress=progress, total_size=total_size)

    def download_for_upload(self, item: dict[str, Any]) -> tuple[Path, str, str | None, bool]:
        file_id = item["id"]
        name = item.get("name", file_id)
        mime_type = item.get("mimeType", "")
        exported = False
        upload_mime: str | None = mime_type or None

        if mime_type.startswith(GOOGLE_NATIVE_PREFIX):
            export = GOOGLE_EXPORTS.get(mime_type)
            if not export:
                raise DriveToolkitError(f"Cannot export Google-native type: {mime_type}")
            upload_mime, extension = export
            name = ensure_suffix(name, extension)
            request = self.service.files().export_media(fileId=file_id, mimeType=upload_mime)
            exported = True
        else:
            request = self.service.files().get_media(
                fileId=file_id,
                supportsAllDrives=True,
            )

        temp_file = tempfile.NamedTemporaryFile(delete=False, prefix="gdrive-toolkit-")
        temp_path = Path(temp_file.name)
        try:
            downloader = MediaIoBaseDownload(temp_file, request, chunksize=CHUNK_SIZE)
            done = False
            while not done:
                _, done = downloader.next_chunk()
        except Exception:
            temp_file.close()
            temp_path.unlink(missing_ok=True)
            raise
        else:
            temp_file.close()

        return temp_path, name, upload_mime, exported


def authorize_profile(
    store: ConfigStore,
    profile: str,
    client_secrets: Path,
    open_browser: bool,
    port: int,
) -> tuple[Path, dict[str, Any]]:
    if not client_secrets.exists():
        raise DriveToolkitError(f"Client secrets file does not exist: {client_secrets}")

    store.prepare()
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), SCOPES)
    credentials = flow.run_local_server(
        host="127.0.0.1",
        port=port,
        open_browser=open_browser,
        authorization_prompt_message=(
            "Open this URL in a browser for the Google Drive account you want "
            "to authorize:\n{url}\n"
        ),
        success_message="Authorization complete. You can close this browser tab.",
        access_type="offline",
        prompt="consent select_account",
        include_granted_scopes="true",
    )
    token_path = store.write_credentials(profile, credentials)
    about = DriveClient.from_credentials(credentials).about()
    return token_path, about


def upload_local_path(
    client: DriveClient | None,
    source: Path,
    parent_id: str,
    dry_run: bool,
    log: Callable[[str], None],
    progress: Callable[[Path, int, int | None], None] | None = None,
) -> CopyStats:
    source = source.expanduser()
    if not source.exists():
        raise DriveToolkitError(f"Local source path does not exist: {source}")

    stats = CopyStats()
    if source.is_file():
        _upload_one_local_file(client, source, parent_id, dry_run, log, stats, progress)
        return stats

    if not source.is_dir():
        raise DriveToolkitError(f"Local source path is not a regular file or directory: {source}")

    destination_folder_id = parent_id
    if dry_run:
        log(f"mkdir {source.name}/ under {parent_id}")
    else:
        folder = client.create_folder(source.name, parent_id)
        destination_folder_id = folder["id"]
        log(f"created folder {source.name}/ ({folder['id']})")
    stats.folders_created += 1

    _upload_directory_contents(client, source, destination_folder_id, dry_run, log, stats, progress)
    return stats


def count_local_upload_files(source: Path) -> int:
    source = source.expanduser()
    if not source.exists():
        raise DriveToolkitError(f"Local source path does not exist: {source}")

    if source.is_file():
        return 1

    if not source.is_dir():
        raise DriveToolkitError(f"Local source path is not a regular file or directory: {source}")

    return _count_directory_upload_files(source)


def transfer_drive_folder(
    source_client: DriveClient,
    source_folder_id: str,
    dest_client: DriveClient,
    dest_parent_id: str,
    copy_source_folder: bool,
    dry_run: bool,
    log: Callable[[str], None],
) -> CopyStats:
    source_meta = source_client.get_metadata(source_folder_id)
    if source_meta.get("mimeType") != FOLDER_MIME:
        raise DriveToolkitError(
            f"Transfer source must be a folder, got {source_meta.get('mimeType')}: {source_meta.get('name')}"
        )

    stats = CopyStats()
    destination_root = dest_parent_id
    if copy_source_folder:
        if dry_run:
            log(f"mkdir {source_meta['name']}/ under {dest_parent_id}")
        else:
            folder = dest_client.create_folder(source_meta["name"], dest_parent_id)
            destination_root = folder["id"]
            log(f"created folder {source_meta['name']}/ ({folder['id']})")
        stats.folders_created += 1

    _transfer_folder_contents(
        source_client,
        source_folder_id,
        dest_client,
        destination_root,
        dry_run,
        log,
        stats,
        prefix="",
    )
    return stats


def validate_profile(profile: str) -> None:
    if not PROFILE_RE.match(profile):
        raise ValueError("Profile names may contain only letters, numbers, dot, dash, and underscore")


def default_config_dir() -> Path:
    return Path(os.environ.get("GDRIVE_TOOLKIT_CONFIG", "~/.config/gdrive-toolkit"))


def quote_query_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def ensure_suffix(name: str, suffix: str) -> str:
    if name.lower().endswith(suffix.lower()):
        return name
    return f"{name}{suffix}"


def execute_chunked_request(
    request: Any,
    progress: Callable[[int, int | None], None] | None = None,
    total_size: int | None = None,
) -> dict[str, Any]:
    response = None
    last_uploaded: int | None = None
    while response is None:
        status, response = request.next_chunk()
        if progress is not None and status is not None:
            uploaded = getattr(status, "resumable_progress", None)
            reported_total = getattr(status, "total_size", total_size)
            if reported_total is None:
                reported_total = total_size
            if uploaded is not None:
                uploaded = int(uploaded)
                if total_size is not None:
                    uploaded = min(uploaded, total_size)
                progress(uploaded, _coerce_optional_int(reported_total))
                last_uploaded = uploaded
    if progress is not None and total_size is not None and last_uploaded != total_size:
        progress(total_size, total_size)
    return response


def _upload_directory_contents(
    client: DriveClient | None,
    directory: Path,
    parent_id: str,
    dry_run: bool,
    log: Callable[[str], None],
    stats: CopyStats,
    progress: Callable[[Path, int, int | None], None] | None,
) -> None:
    for child in sorted(directory.iterdir(), key=lambda path: (not path.is_dir(), path.name.lower())):
        if child.is_symlink():
            stats.skipped += 1
            log(f"skip symlink {child}")
            continue
        if child.is_dir():
            child_dest_id = parent_id
            if dry_run:
                log(f"mkdir {child.name}/ under {parent_id}")
            else:
                folder = client.create_folder(child.name, parent_id)
                child_dest_id = folder["id"]
                log(f"created folder {child.name}/ ({folder['id']})")
            stats.folders_created += 1
            _upload_directory_contents(client, child, child_dest_id, dry_run, log, stats, progress)
        elif child.is_file():
            _upload_one_local_file(client, child, parent_id, dry_run, log, stats, progress)
        else:
            stats.skipped += 1
            log(f"skip unsupported local path {child}")


def _count_directory_upload_files(directory: Path) -> int:
    count = 0
    for child in sorted(directory.iterdir(), key=lambda path: (not path.is_dir(), path.name.lower())):
        if child.is_symlink():
            continue
        if child.is_dir():
            count += _count_directory_upload_files(child)
        elif child.is_file():
            count += 1
    return count


def _upload_one_local_file(
    client: DriveClient | None,
    local_path: Path,
    parent_id: str,
    dry_run: bool,
    log: Callable[[str], None],
    stats: CopyStats,
    progress: Callable[[Path, int, int | None], None] | None,
) -> None:
    if dry_run:
        log(f"upload {local_path} under {parent_id}")
    else:
        if client is None:
            raise DriveToolkitError("A Drive client is required when upload is not a dry-run.")
        file_progress = None
        if progress is not None:
            file_progress = lambda uploaded, total: progress(local_path, uploaded, total)
        uploaded = client.upload_file(local_path, parent_id, progress=file_progress)
        log(f"uploaded {local_path.name} ({uploaded['id']})")
    stats.files_uploaded += 1


def _transfer_folder_contents(
    source_client: DriveClient,
    source_folder_id: str,
    dest_client: DriveClient,
    dest_parent_id: str,
    dry_run: bool,
    log: Callable[[str], None],
    stats: CopyStats,
    prefix: str,
) -> None:
    for item in source_client.list_children(source_folder_id):
        name = item.get("name", item["id"])
        path = f"{prefix}/{name}" if prefix else name
        mime_type = item.get("mimeType", "")

        if mime_type == FOLDER_MIME:
            child_dest_id = dest_parent_id
            if dry_run:
                log(f"mkdir {path}/ under {dest_parent_id}")
            else:
                folder = dest_client.create_folder(name, dest_parent_id)
                child_dest_id = folder["id"]
                log(f"created folder {path}/ ({folder['id']})")
            stats.folders_created += 1
            _transfer_folder_contents(
                source_client,
                item["id"],
                dest_client,
                child_dest_id,
                dry_run,
                log,
                stats,
                prefix=path,
            )
            continue

        if mime_type == SHORTCUT_MIME or (
            mime_type.startswith(GOOGLE_NATIVE_PREFIX) and mime_type not in GOOGLE_EXPORTS
        ):
            stats.skipped += 1
            log(f"skip unsupported Drive-native item {path} ({mime_type})")
            continue

        if dry_run:
            exported_note = " as export" if mime_type in GOOGLE_EXPORTS else ""
            log(f"copy {path}{exported_note} under {dest_parent_id}")
            stats.files_uploaded += 1
            if mime_type in GOOGLE_EXPORTS:
                stats.files_exported += 1
            continue

        temp_path: Path | None = None
        try:
            temp_path, upload_name, upload_mime, exported = source_client.download_for_upload(item)
            uploaded = dest_client.upload_file(
                temp_path,
                dest_parent_id,
                name=upload_name,
                mime_type=upload_mime,
            )
            stats.files_uploaded += 1
            if exported:
                stats.files_exported += 1
            export_note = " exported and" if exported else ""
            log(f"{export_note} uploaded {path} -> {uploaded['id']}")
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


def _chmod_private(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError:
        pass


def _coerce_optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)
