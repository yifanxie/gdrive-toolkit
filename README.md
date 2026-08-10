# gdrive-toolkit

`gdrive-toolkit` is a small Python command-line tool for working with one or
more Google Drive accounts.

It can:

- authorize named Google Drive profiles with OAuth
- list files and folders, optionally recursively
- upload local files and directories to Google Drive
- transfer a Google Drive folder tree between two authorized profiles

The tool cannot grant Drive access silently. Each Google account must complete a
browser-based OAuth consent flow before the CLI can use it. After authorization,
refresh tokens are stored locally under the configured token directory.

## Install

From the project directory:

```bash
python -m venv .venv
.venv/bin/python -m pip install -e .
```

If using Conda:

```bash
conda create -n gdrive-toolkit python=3.11
conda activate gdrive-toolkit
python -m pip install -e .
```

After installation, the CLI command is:

```bash
gdrive-toolkit --help
```

## OAuth Setup

Create a Google OAuth client before authorizing profiles:

1. Open Google Cloud Console.
2. Create or select a project.
3. Enable the Google Drive API.
4. Configure the OAuth consent screen.
5. Create an OAuth client ID with application type `Desktop app`.
6. Download the client secret JSON file.

The same client secret file can be reused to authorize multiple Google accounts
as separate local profiles.

Keep OAuth client secrets and generated token files private. Do not commit them
to version control.

## Authorize Profiles

Authorize a profile:

```bash
gdrive-toolkit auth source --client-secrets /path/to/client-secrets.json
```

Authorize another profile:

```bash
gdrive-toolkit auth destination --client-secrets /path/to/client-secrets.json
```

Each command prints an authorization URL. Open it in a browser, sign in with the
intended Google account, approve access, and return to the CLI.

By default, tokens are stored under:

```text
~/.config/gdrive-toolkit/tokens/
```

Use `--config-dir` or `GDRIVE_TOOLKIT_CONFIG` to choose a different local
configuration directory.

List authorized profiles:

```bash
gdrive-toolkit profiles
```

Check which account a profile uses:

```bash
gdrive-toolkit whoami destination
```

## List Drive Files

List the root folder:

```bash
gdrive-toolkit list source
```

List recursively:

```bash
gdrive-toolkit list source --recursive
```

List a specific folder by ID or URL:

```bash
gdrive-toolkit list source --folder-id "https://drive.google.com/drive/folders/FOLDER_ID" --recursive
```

Print JSON output for scripts:

```bash
gdrive-toolkit list source --recursive --json
```

## Upload Local Files

Dry-run a directory upload:

```bash
gdrive-toolkit upload destination /path/to/local/folder --parent-id DEST_FOLDER_ID --dry-run
```

Upload the directory:

```bash
gdrive-toolkit upload destination /path/to/local/folder --parent-id DEST_FOLDER_ID
```

The `--parent-id` value can be a Drive folder ID or a Drive folder URL. If it is
omitted, uploads go to the destination profile's Drive root.

Upload progress is shown automatically in interactive terminals. For local file
and directory uploads, progress is based on the total number of uploadable files
under the selected source, with current-file byte progress shown while a file is
in flight. Use `--progress` to force progress output when stderr is redirected,
or `--no-progress` for quieter logs.

## Transfer Between Drives

Dry-run copying a Drive folder from one profile to another:

```bash
gdrive-toolkit transfer source SOURCE_FOLDER_ID destination --dest-parent-id DEST_FOLDER_ID --dry-run
```

Run the transfer:

```bash
gdrive-toolkit transfer source SOURCE_FOLDER_ID destination --dest-parent-id DEST_FOLDER_ID
```

By default, `transfer` copies the contents of `SOURCE_FOLDER_ID` into the
destination folder. To create a top-level folder named after the source folder,
add `--copy-source-folder`.

## Notes and Limits

- The CLI requests full Drive scope because uploads and Drive-to-Drive transfers
  require read and write access.
- Shared Drive folders work when the authorized account has permission to create
  files there.
- Google Docs, Sheets, Slides, and Drawings are exported before upload as
  `.docx`, `.xlsx`, `.pptx`, and `.png`.
- Other Google-native objects such as Forms, Sites, Apps Script projects, and
  shortcuts are skipped during transfer.
- Permissions, comments, revisions, labels, and sharing settings are not copied.
- OAuth tokens provide ongoing Drive access. Keep the token directory private and
  revoke access from Google Account security settings when it is no longer
  needed.

## References

- Google Drive API Python quickstart: https://developers.google.com/workspace/drive/api/quickstart/python
- Google OAuth 2.0 for desktop apps: https://developers.google.com/identity/protocols/oauth2/native-app
- Google Drive uploads guide: https://developers.google.com/workspace/drive/api/guides/manage-uploads
- Google Drive search/list guide: https://developers.google.com/workspace/drive/api/guides/search-files
- Google Drive API scopes: https://developers.google.com/workspace/drive/api/guides/api-specific-auth
