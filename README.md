# Holy War Bots Release Pipeline

Build, verify, package, and deploy `HolyWarAnniversaryFinal_Bots` and `HolyWar_Unlimited` from the unmodified `HolyWarAnniversaryFinal.w3x` base map.

## Prerequisites

- Python 3.12 with `Pillow` installed
- `wc3mcp` cached in `AppData\Local\uv\cache\archive-v0`
- Node.js with `npx` for `wc3-mcp` validation (`--skip-mcp` bypasses it)
- Original `HolyWarAnniversaryFinal.w3x` matching SHA-256 `66bbd7bafa313a6cae14b003654a9e69331f9317373527d91a6e674f25c9bfc0`

## Workflow

Check current version, git state, build artifacts, and Warcraft III deploy status:

```powershell
python tools/release.py status
```

Build and verify both map variants at the version in `VERSION`:

```powershell
python tools/release.py build --variant all
python tools/release.py verify --variant all
```

Deploy verified maps into your Warcraft III `Maps\Download` folder and archive older versions:

```powershell
python tools/release.py deploy --prune-old --dry-run
python tools/release.py deploy --prune-old
```

Create a versioned release directory under `dist/v<version>/` with `SHA256SUMS.txt`, `release-manifest.json`, and `RELEASE_NOTES.md`:

```powershell
python tools/release.py package
```

Prepare the next release:

1. Add entries under `## [Unreleased]` in `CHANGELOG.md`.
2. Run `python tools/release.py bump patch` (`minor`, `major`, or `X.Y.Z`).
3. Run `python tools/release.py package`.
4. Commit the updated `VERSION` and `CHANGELOG.md`.
5. Run `python tools/release.py tag` to create annotated tag `vX.Y.Z`.
6. Inspect the GitHub release command with `python tools/release.py publish-github`, then pass `--execute` once `origin` is pushed.

Run the pipeline unit tests:

```powershell
python -m unittest discover -s tests -v
```

## Configuration overrides

`tools/project_config.py` resolves external paths in this order: explicit CLI arguments, environment variables, `.holywar.local.json` (gitignored), and default Windows paths.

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
| `data/` | Bot archetypes JSON and source art | Yes |
| `tools/` | Build, verification, MPQ, and release scripts | Yes |
| `tests/` | Release pipeline unit tests | Yes |
| `build/` | Built `.w3x` maps, JASS dumps, manifests | No |
| `dist/` | Packaged `vX.Y.Z/` release bundles | No |
