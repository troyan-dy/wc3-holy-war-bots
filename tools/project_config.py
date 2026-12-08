"""Single source of truth for Holy War map variants, SemVer, paths, and atomic I/O."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

BASE_MAP_FILENAME = "HolyWarAnniversaryFinal.w3x"
BASE_MAP_SHA256 = "66bbd7bafa313a6cae14b003654a9e69331f9317373527d91a6e674f25c9bfc0"

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


@dataclass(frozen=True)
class SemVer:
    """Semantic version value object with strict parsing and ordering."""

    major: int
    minor: int
    patch: int
    prerelease: str | None = None

    @classmethod
    def parse(cls, raw: str) -> SemVer:
        text = raw.strip()
        if text.startswith("v"):
            text = text[1:]
        m = SEMVER_RE.match(text)
        if not m:
            raise ValueError(f"Invalid SemVer string: {raw!r}")
        return cls(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4))

    def bump(self, part: str) -> SemVer:
        if part == "patch":
            return SemVer(self.major, self.minor, self.patch + 1)
        if part == "minor":
            return SemVer(self.major, self.minor + 1, 0)
        if part == "major":
            return SemVer(self.major + 1, 0, 0)
        raise ValueError(f"Unknown bump part: {part!r}")

    @property
    def sort_key(self) -> tuple:
        if self.prerelease is None:
            pre_key: tuple = (1, ())
        else:
            parts = tuple(
                (0, int(seg)) if seg.isdigit() else (1, seg)
                for seg in self.prerelease.split(".")
            )
            pre_key = (0, parts)
        return (self.major, self.minor, self.patch, pre_key)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self.sort_key < other.sort_key

    def __le__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self.sort_key <= other.sort_key

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self.sort_key > other.sort_key

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self.sort_key >= other.sort_key

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        return f"{base}-{self.prerelease}" if self.prerelease else base

    @property
    def tag(self) -> str:
        return f"v{self}"


@dataclass(frozen=True)
class MapVariant:
    """Build specification for one map edition."""

    key: str
    filename_stem: str
    base_title: str
    script_dump: str

    def filename(self, version: SemVer | str) -> str:
        return f"{self.filename_stem}_v{version}.w3x"

    def title(self, version: SemVer | str) -> str:
        return f"{self.base_title} v{version}"

    @property
    def legacy_filename(self) -> str:
        return f"{self.filename_stem}.w3x"


VARIANTS: dict[str, MapVariant] = {
    "bots": MapVariant(
        key="bots",
        filename_stem="HolyWars",
        base_title="Holy Wars",
        script_dump="war3map_patched.j",
    ),
}

VARIANT_CHOICES: tuple[str, ...] = ("bots", "unlimited", "all")

LEGACY_VERSION_STEMS: tuple[str, ...] = (
    "HolyWarAnniversaryFinal_Bots",
    "HolyWar_Unlimited",
)

LEGACY_EXACT_FILENAMES: tuple[str, ...] = (
    "HolyWarAnniversaryFinal_Bots.w3x",
    "HolyWar_Unlimited.w3x",
)

_SEMVER_SUFFIX = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"


def resolve_variant_keys(variant_arg: str) -> tuple[str, ...]:
    """Resolve CLI --variant selector, keeping 'unlimited' as a deprecated alias."""
    if variant_arg == "all":
        return tuple(VARIANTS.keys())
    if variant_arg == "unlimited":
        print(
            "Warning: '--variant unlimited' is deprecated; Holy Wars unified both editions into '--variant bots'.",
            file=sys.stderr,
        )
        return ("bots",)
    if variant_arg not in VARIANTS:
        raise ValueError(f"Unknown variant: {variant_arg!r}")
    return (variant_arg,)


def is_prunable_map_name(filename: str, variant_keys: tuple[str, ...] | list[str]) -> bool:
    """Match only exact versioned/legacy filenames safe to prune during deploy."""
    stems = [VARIANTS[k].filename_stem for k in variant_keys] + list(LEGACY_VERSION_STEMS)
    exact_names = {os.path.normcase(VARIANTS[k].legacy_filename) for k in variant_keys} | {
        os.path.normcase(name) for name in LEGACY_EXACT_FILENAMES
    }
    if os.path.normcase(filename) in exact_names:
        return True
    stem_alt = "|".join(re.escape(s) for s in stems)
    pat = re.compile(rf"^(?:{stem_alt})_v{_SEMVER_SUFFIX}\.w3x$", re.IGNORECASE)
    return bool(pat.match(filename))


@dataclass(frozen=True)
class ProjectPaths:
    """Resolved workspace and external Warcraft III directories."""

    root: Path
    version_file: Path
    changelog_file: Path
    data_dir: Path
    arch_json: Path
    art_dir: Path
    loading_png: Path
    preview_png: Path
    tools_dir: Path
    jass_dir: Path
    build_dir: Path
    dist_dir: Path
    base_map: Path
    wc3_maps_dir: Path
    wc3_exe: Path
    wc3_custom_data: Path


def _read_local_config(root: Path) -> dict[str, str]:
    cfg_path = root / ".holywar.local.json"
    if not cfg_path.is_file():
        return {}
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {cfg_path}")
    return {str(k): str(v) for k, v in raw.items() if v is not None}


def _resolve_path(
    explicit: Path | str | None,
    env_key: str,
    local_cfg: dict[str, str],
    cfg_key: str,
    default: Path,
) -> Path:
    if explicit is not None:
        return Path(explicit).expanduser()
    env_val = os.environ.get(env_key)
    if env_val:
        return Path(env_val).expanduser()
    if cfg_key in local_cfg and local_cfg[cfg_key]:
        return Path(local_cfg[cfg_key]).expanduser()
    return default


def load_paths(
    root: Path | None = None,
    *,
    base_map: Path | str | None = None,
    wc3_maps_dir: Path | str | None = None,
    wc3_exe: Path | str | None = None,
) -> ProjectPaths:
    repo_root = (root or Path(__file__).resolve().parents[1]).resolve()
    local_cfg = _read_local_config(repo_root)
    wc3_docs = Path.home() / "Documents" / "Warcraft III"
    default_maps_dir = wc3_docs / "Maps" / "Download"
    resolved_maps_dir = _resolve_path(
        wc3_maps_dir, "HOLYWAR_WC3_MAPS_DIR", local_cfg, "wc3_maps_dir", default_maps_dir
    )
    resolved_base_map = _resolve_path(
        base_map,
        "HOLYWAR_BASE_MAP",
        local_cfg,
        "base_map",
        resolved_maps_dir / BASE_MAP_FILENAME,
    )
    resolved_wc3_exe = _resolve_path(
        wc3_exe,
        "HOLYWAR_WC3_EXE",
        local_cfg,
        "wc3_exe",
        Path(r"C:\Program Files (x86)\wc3_2025\x86\Warcraft III.exe"),
    )
    resolved_custom_data = _resolve_path(
        None,
        "HOLYWAR_WC3_CUSTOM_DATA",
        local_cfg,
        "wc3_custom_data",
        wc3_docs / "CustomMapData" / "hwbot_test",
    )
    data_dir = repo_root / "data"
    art_dir = data_dir / "art"
    tools_dir = repo_root / "tools"
    return ProjectPaths(
        root=repo_root,
        version_file=repo_root / "VERSION",
        changelog_file=repo_root / "CHANGELOG.md",
        data_dir=data_dir,
        arch_json=data_dir / "bot_archetypes.json",
        art_dir=art_dir,
        loading_png=art_dir / "loading_screen.png",
        preview_png=art_dir / "map_preview.png",
        tools_dir=tools_dir,
        jass_dir=tools_dir / "jass",
        build_dir=repo_root / "build",
        dist_dir=repo_root / "dist",
        base_map=resolved_base_map,
        wc3_maps_dir=resolved_maps_dir,
        wc3_exe=resolved_wc3_exe,
        wc3_custom_data=resolved_custom_data,
    )


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(dest: Path, text: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(dest, text.encode(encoding))


def atomic_copy_file(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def read_version(version_file: Path | None = None) -> SemVer:
    vf = version_file or load_paths().version_file
    if not vf.is_file():
        raise FileNotFoundError(f"Missing VERSION file: {vf}")
    return SemVer.parse(vf.read_text(encoding="utf-8").strip())


def write_version(version: SemVer | str, version_file: Path | None = None) -> SemVer:
    ver = version if isinstance(version, SemVer) else SemVer.parse(version)
    vf = version_file or load_paths().version_file
    atomic_write_text(vf, f"{ver}\n")
    return ver


def import_wc3mcp_modules():
    uv_root = Path.home() / "AppData" / "Local" / "uv" / "cache" / "archive-v0"
    for p in sorted(uv_root.glob("*/wc3mcp/formats/blp.py")):
        pkg_root = str(p.parents[2])
        if pkg_root not in sys.path:
            sys.path.insert(0, pkg_root)
        from wc3mcp.formats import blp
        from wc3mcp.mpq.reader import Archive as Wc3Reader
        return blp, Wc3Reader
    raise RuntimeError(f"Could not find wc3mcp under {uv_root}")


def find_built_map(
    variant_key: str,
    version: SemVer | str | None = None,
    paths: ProjectPaths | None = None,
) -> Path:
    p = paths or load_paths()
    v = VARIANTS[variant_key]
    ver = (
        version
        if isinstance(version, SemVer)
        else (SemVer.parse(version) if version else read_version(p.version_file))
    )
    candidate = p.build_dir / v.filename(ver)
    if candidate.is_file():
        return candidate
    legacy = p.build_dir / v.legacy_filename
    if legacy.is_file():
        return legacy
    raise FileNotFoundError(f"Built map not found for [{variant_key}] v{ver}: {candidate}")


def git_info(root: Path | None = None) -> dict[str, object]:
    repo_root = root or load_paths().root
    if not (repo_root / ".git").exists():
        return {"branch": None, "commit": None, "dirty": None}
    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(repo_root),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_root),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain"],
                cwd=str(repo_root),
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        )
        return {"branch": branch, "commit": commit, "dirty": dirty}
    except (subprocess.SubprocessError, OSError):
        return {"branch": None, "commit": None, "dirty": None}
