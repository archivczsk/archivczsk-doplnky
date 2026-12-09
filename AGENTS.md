# ArchivCZSK Addons Agent Instructions

This repository contains official addon plugins for the ArchivCZSK Enigma2 plugin.

## What this project is

- Addon root: `archivczsk-doplnky`
- Contains addon plugin directories such as `plugin_video_aktualne/`, `plugin_video_jojplay/`, and many others.
- Addons do not provide content directly; they simulate browser access to publicly available web sites or mobile apps.
- The repository also contains addon packaging and translation tooling.

## Important workflow and tooling

- Packaging and release scripts live in the root:
  - `make_release.py` prepares addon repository metadata and release artifacts
  - `rebuild_lang.sh` regenerates translation templates
- Translation extraction is also supported via `addon_settings2pot.py`.
- The repository includes a `repo/` directory for addon repository metadata, and `tools_archivczsk/`, `tools_cenc/`, `tools_xbmc/` for helper tooling.

## What agents should know

- This repo is not a standard Python package; it is a collection of Enigma2 addon modules.
- Keep changes limited to addon logic, metadata, or tooling; do not assume typical `setup.py` or `requirements.txt` packaging.
- Translation strings are managed via `.po` files and extracted from addon sources.
- The project is multilingual and uses Czech/Slovak documentation and code comments.

## Recommended files to inspect first

- `README.md` — repo overview
- `make_release.py` — release flow
- `rebuild_lang.sh` — translation extraction
- `addon_settings2pot.py` — translation template generation
- `addons.xml` — addon repository metadata
- `repo/` — stored repository manifests
- Example addon directories such as `plugin_video_aktualne/` and `plugin_video_jojplay/`

## Guidance for code changes

- Prefer minimal, safe edits for addon compatibility and translation updates.
- Do not alter generated repository metadata except via the supported release scripts.
- When updating strings, preserve localization workflows and update matching `.po` translations if needed.

## If you need more help

The core plugin repository has more detailed Enigma2 development context: https://github.com/archivczsk/archivczsk
