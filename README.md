<div align="center">

# Warcraft III: Holy War Bots & Unlimited

[![Release](https://img.shields.io/github/v/release/troyan-dy/wc3-holy-war-bots?style=flat-square)](https://github.com/troyan-dy/wc3-holy-war-bots/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/troyan-dy/wc3-holy-war-bots/test.yml?branch=main&label=tests&style=flat-square)](https://github.com/troyan-dy/wc3-holy-war-bots/actions/workflows/test.yml)
![Warcraft III](https://img.shields.io/badge/Warcraft%20III-1.31.1-blue?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.12-blue?style=flat-square)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

<img src="data/art/loading_screen.png" alt="Holy War Bots loading screen" width="760">

</div>

Automated build, verification, and release pipeline for custom Warcraft III `Holy War: Anniversary Edition Final` maps. The repository patches the unmodified original `.w3x` archive into a single unified map with 22-archetype AI bots, deterministic tournament scheduling, runtime Unlimited Mode, custom art, and SemVer releases.

## Unified map & Unlimited Mode

| In-game lobby title | Release filename | Unlimited Mode activation |
| --- | --- | --- |
| `Holy War: Anniversary Edition Final (Bots) v1.1.0` | `HolyWarAnniversaryFinal_Bots_v1.1.0.w3x` | Walk into the Unlimited Circle of Power, press `[U]` on the selector hero, or type `-unlim` / `-unlimited` |

- **Normal mode by default.** Standard unit caps and tech requirements remain active unless Unlimited Mode is toggled on.
- **Pre-game toggle.** During Mode Select, walk into the Unlimited Circle of Power, cast `[U] Unlimited Mode` (`A99U`) on the selector hero, or type `-unlim` / `-unlimited` in host chat.
- **Mid-game activation.** Typing `-unlim` or `-unlimited` in host chat after confirmation unlocks all unit caps, warrior prerequisites (`udep='h99U'` + `'R006'`/`'R010'`), and Blacksmith 250-value limits without restarting.

## Key features

- **Bot AI across 22 archetypes.** Computer players pick from 22 extracted race and build archetypes across Easy, Normal, and Insane difficulties.
- **Deterministic tournament schedule.** Supports 2 to 6 players across Short (15 rounds), Medium (30 rounds), and Long (45 rounds) modes with `-em` adding 45 rounds and 1-cycle tie overtime.
- **Runtime Unlimited without DarkGift regressions.** Wires `udep='h99U'` across 68 unit prerequisites in `war3map.w3u`, adds `[U] Unlimited Mode` (`A99U`) to `war3map.w3a`, leaves `war3map.w3q` untouched, and guards JASS unit caps with `udg_hwUnlimitedMode` while keeping `udg_UniqueUnits` intact for DarkGift.
- **Custom loading screen and map preview.** Encodes a 512x512 BLP1 loading screen (`fullscreen.blp`) and a 256x256 TGA preview (`war3mappreview.tga`).
- **Read-only verification and atomic release pipeline.** Checks `pjass.exe` syntax, byte-level MPQ parity on untouched files, `wc3-map-tools` validation, economy simulation, SemVer stamping, and `SHA256SUMS.txt` integrity.

## Download and play

1. Download `HolyWarAnniversaryFinal_Bots_v*.w3x` from the [latest GitHub release](https://github.com/troyan-dy/wc3-holy-war-bots/releases/latest).
2. Copy the downloaded map into `Documents\Warcraft III\Maps\Download\`.
3. Launch Warcraft III 1.31.1, open **Local Area Network** or **Single Player**, and select **Holy War: Anniversary Edition Final (Bots)**.
4. Optionally enable Unlimited Mode in Mode Select (`[U]` or Circle of Power) or anytime in chat with `-unlim`.

## Build, verify, and release

### Prerequisites

- Python 3.12 with `Pillow`
- `wc3mcp` cached in `AppData\Local\uv\cache\archive-v0` (used by BLP encoding and MPQ parity checks)
- Node.js with `npx` for `wc3-mcp` validation (`--skip-mcp` bypasses it)
- Unmodified `HolyWarAnniversaryFinal.w3x` matching SHA-256 `66bbd7bafa313a6cae14b003654a9e69331f9317373527d91a6e674f25c9bfc0`

### Common commands

Check version, git state, build hashes, and Warcraft III deploy status:

```powershell
python tools/release.py status
```

Build and verify the unified map at the active version in `VERSION`:

```powershell
python tools/release.py build --variant all
python tools/release.py verify --variant all
```

Deploy the verified map into your local Warcraft III `Maps\Download` directory and move older or forked maps to `_archive`:

```powershell
python tools/release.py deploy --prune-old --dry-run
python tools/release.py deploy --prune-old
```

Create a versioned release bundle in `dist/v<version>/` with `SHA256SUMS.txt`, `release-manifest.json`, and `RELEASE_NOTES.md`:

```powershell
python tools/release.py package
```

Run the pipeline unit test suite:

```powershell
python -m unittest discover -s tests -v
```

### Release workflow

1. Add release notes under `## [Unreleased]` in `CHANGELOG.md`.
2. Run `python tools/release.py bump patch` (`minor`, `major`, or `X.Y.Z`).
3. Run `python tools/release.py package` to build, verify, and bundle `dist/vX.Y.Z/`.
4. Commit `VERSION` and `CHANGELOG.md`.
5. Run `python tools/release.py tag` to create annotated git tag `vX.Y.Z`.
6. Inspect the release command with `python tools/release.py publish-github`, push `main` and the tag, and pass `--execute`.

## Configuration overrides

`tools/project_config.py` resolves local paths in this order: explicit CLI arguments, environment variables, `.holywar.local.json` (gitignored), and default Windows paths.

| Setting | Environment variable | Local JSON key |
| --- | --- | --- |
| Base map file | `HOLYWAR_BASE_MAP` | `base_map` |
| WC3 deploy directory | `HOLYWAR_WC3_MAPS_DIR` | `wc3_maps_dir` |
| WC3 1.31 executable | `HOLYWAR_WC3_EXE` | `wc3_exe` |
| WC3 CustomMapData directory | `HOLYWAR_WC3_CUSTOM_DATA` | `wc3_custom_data` |

## Directory layout

| Path | Role | Tracked in Git |
| --- | --- | --- |
| `VERSION` | Active SemVer string | Yes |
| `CHANGELOG.md` | Release notes source | Yes |
| `data/` | Bot archetypes JSON and source artwork | Yes |
| `tools/` | Build, verification, MPQ, live test, and release scripts | Yes |
| `tests/` | Release pipeline unit tests | Yes |
| `.github/workflows/` | GitHub Actions CI test workflow | Yes |
| `build/` | Built `.w3x` maps, JASS dumps, build and deploy manifests | No |
| `dist/` | Packaged `vX.Y.Z/` release bundles and checksums | No |

## Credits and legal

The Python MPQ repacker, JASS bot scripts, verification checks, and release tooling in this repository are licensed under the [MIT License](LICENSE). Original `HolyWarAnniversaryFinal.w3x` map content and Warcraft III assets remain the property of their respective creators and Blizzard Entertainment.
