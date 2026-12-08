"""Unified versioning, verification, packaging, and deployment CLI for Holy War."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_bots_map import build as build_map, write_build_manifest
from project_config import (
    BASE_MAP_FILENAME,
    BASE_MAP_SHA256,
    VARIANTS,
    VARIANT_CHOICES,
    ProjectPaths,
    SemVer,
    atomic_copy_file,
    atomic_write_text,
    file_sha256,
    git_info,
    is_prunable_map_name,
    load_paths,
    read_version,
    resolve_variant_keys,
    write_version,
)
from verify_map import verify_all


def _resolve_variants(variant_arg: str) -> tuple[str, ...]:
    return resolve_variant_keys(variant_arg)


def _resolve_version(version_arg: str | None, paths: ProjectPaths) -> SemVer:
    return SemVer.parse(version_arg) if version_arg else read_version(paths.version_file)


def extract_changelog_section(changelog_text: str, version: SemVer | str) -> str:
    ver_str = str(SemVer.parse(str(version)))
    lines = changelog_text.replace("\r\n", "\n").splitlines()
    hdr_pat = re.compile(rf"^##\s+\[{re.escape(ver_str)}\](?:\s+-\s+.+)?\s*$")
    start_idx: int | None = None
    for idx, line in enumerate(lines):
        if hdr_pat.match(line):
            start_idx = idx
            break
    if start_idx is None:
        raise ValueError(f"Missing CHANGELOG section for [{ver_str}]")

    end_idx = len(lines)
    for idx in range(start_idx + 1, len(lines)):
        if lines[idx].startswith("## "):
            end_idx = idx
            break
    section = "\n".join(lines[start_idx:end_idx]).strip()
    return section + "\n"


def bump_version_and_changelog(
    part_or_version: str,
    *,
    version_file: Path,
    changelog_file: Path,
    release_date: str | None = None,
    allow_empty: bool = False,
    dry_run: bool = False,
) -> tuple[SemVer, SemVer]:
    current = read_version(version_file)
    if part_or_version in ("patch", "minor", "major"):
        target = current.bump(part_or_version)
    else:
        target = SemVer.parse(part_or_version)
    if target <= current:
        raise ValueError(f"Target version {target} must be greater than current {current}")

    rdate = release_date or date.today().isoformat()
    orig_changelog = changelog_file.read_text(encoding="utf-8")
    text = orig_changelog.replace("\r\n", "\n")
    if re.search(rf"^##\s+\[{re.escape(str(target))}\](?:\s|$)", text, flags=re.M):
        raise ValueError(f"CHANGELOG already contains section for [{target}]")
    lines = text.splitlines()

    unrel_idx: int | None = None
    for i, line in enumerate(lines):
        if re.match(r"^##\s+\[Unreleased\]\s*$", line):
            unrel_idx = i
            break
    if unrel_idx is None:
        raise ValueError(f"Missing '## [Unreleased]' section in {changelog_file}")

    next_hdr = len(lines)
    for i in range(unrel_idx + 1, len(lines)):
        if lines[i].startswith("## "):
            next_hdr = i
            break

    body_lines = lines[unrel_idx + 1 : next_hdr]
    body_text = "\n".join(body_lines).strip()
    if not body_text:
        if not allow_empty:
            raise ValueError("CHANGELOG [Unreleased] section is empty; add notes or pass --allow-empty")
        body_text = "### Changed\n- Maintenance release."

    new_lines = (
        lines[: unrel_idx + 1]
        + ["", f"## [{target}] - {rdate}", ""]
        + body_text.splitlines()
        + [""]
        + lines[next_hdr:]
    )
    updated_changelog = "\n".join(new_lines).rstrip() + "\n"
    if not dry_run:
        atomic_write_text(changelog_file, updated_changelog)
        try:
            write_version(target, version_file)
        except Exception:
            atomic_write_text(changelog_file, orig_changelog)
            raise
    return current, target


class _DeployLock:
    """Exclusive file lock guarding deploy copy, prune, and deploy-state write."""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = lock_path
        self.acquired = False

    def __enter__(self) -> _DeployLock:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
        except FileExistsError as exc:
            raise RuntimeError(
                f"Concurrent deploy blocked by existing lockfile: {self.lock_path}"
            ) from exc
        try:
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        finally:
            os.close(fd)
        self.acquired = True
        return self

    def __exit__(self, *_args: object) -> None:
        if self.acquired:
            self.lock_path.unlink(missing_ok=True)


def _find_prunable_files(
    target_dir: Path,
    variant_keys: tuple[str, ...],
    keep_names: set[str],
    base_map_resolved: Path,
) -> list[Path]:
    if not target_dir.is_dir():
        return []
    keep_norm = {os.path.normcase(n) for n in keep_names}
    base_norm = os.path.normcase(BASE_MAP_FILENAME)
    candidates: dict[Path, Path] = {}
    for p in sorted(target_dir.iterdir()):
        if not p.is_file():
            continue
        if not is_prunable_map_name(p.name, variant_keys):
            continue
        name_norm = os.path.normcase(p.name)
        if name_norm in keep_norm or name_norm == base_norm:
            continue
        if p.resolve() == base_map_resolved:
            continue
        candidates[p.resolve()] = p
    return list(candidates.values())


def _unique_archive_dest(archive_dir: Path, old_path: Path, old_sha: str) -> tuple[Path, bool]:
    """Return (dest_path, should_move). Preserves distinct archives on hash mismatch."""
    candidate = archive_dir / old_path.name
    if not candidate.exists():
        return candidate, True
    if file_sha256(candidate) == old_sha:
        return candidate, False
    short = old_sha[:8]
    n = 1
    while True:
        suffix = f"_{short}" if n == 1 else f"_{short}_{n}"
        alt = archive_dir / f"{old_path.stem}{suffix}{old_path.suffix}"
        if not alt.exists():
            return alt, True
        if file_sha256(alt) == old_sha:
            return alt, False
        n += 1


def deploy_maps(
    variant_keys: tuple[str, ...],
    *,
    version: SemVer | str | None = None,
    build_dir: Path | None = None,
    target_dir: Path | None = None,
    prune_old: bool = False,
    delete_old: bool = False,
    verify_before: bool = True,
    dry_run: bool = False,
    base_map: Path | None = None,
    paths: ProjectPaths | None = None,
    skip_mcp: bool = False,
) -> dict:
    if delete_old and not prune_old:
        raise ValueError("--delete-old requires --prune-old")

    p = paths or load_paths(base_map=base_map)
    ver = _resolve_version(version, p)
    bdir = Path(build_dir) if build_dir else p.build_dir
    dest_dir = Path(target_dir) if target_dir else p.wc3_maps_dir
    orig_map = Path(base_map) if base_map else p.base_map
    base_resolved = orig_map.resolve()

    if verify_before and not dry_run:
        verify_all(variant_keys, version=ver, build_dir=bdir, base_map=orig_map, skip_mcp=skip_mcp, paths=p)

    lock_ctx = nullcontext() if dry_run else _DeployLock(dest_dir / ".holywar-deploy.lock")
    with lock_ctx:
        actions: list[dict[str, str]] = []
        keep_names: set[str] = set()
        for key in variant_keys:
            v = VARIANTS[key]
            src = bdir / v.filename(ver)
            if not src.is_file():
                raise FileNotFoundError(f"Missing built artifact for [{key}] v{ver}: {src}")
            dest = dest_dir / v.filename(ver)
            if os.path.normcase(dest.name) == os.path.normcase(BASE_MAP_FILENAME) or dest.resolve() == base_resolved:
                raise ValueError(f"Refusing to overwrite protected base map: {dest}")
            keep_names.add(dest.name)
            src_sha = file_sha256(src)
            if dest.is_file() and file_sha256(dest) == src_sha:
                status = "up-to-date"
            elif dry_run:
                status = "would-deploy"
            else:
                atomic_copy_file(src, dest)
                if file_sha256(dest) != src_sha:
                    raise RuntimeError(f"Post-copy SHA-256 mismatch at {dest}")
                status = "deployed"
            actions.append({
                "variant": key,
                "src": str(src),
                "dest": str(dest),
                "sha256": src_sha,
                "status": status,
            })

        pruned: list[dict[str, str]] = []
        if prune_old:
            archive_dir = dest_dir / "_archive"
            for old_path in _find_prunable_files(dest_dir, variant_keys, keep_names, base_resolved):
                if delete_old:
                    if dry_run:
                        pruned.append({"path": str(old_path), "action": "would-delete"})
                    else:
                        old_path.unlink()
                        pruned.append({"path": str(old_path), "action": "deleted"})
                else:
                    if dry_run:
                        archived_to = archive_dir / old_path.name
                        pruned.append({"path": str(old_path), "dest": str(archived_to), "action": "would-archive"})
                    else:
                        archive_dir.mkdir(parents=True, exist_ok=True)
                        old_sha = file_sha256(old_path)
                        archived_to, should_move = _unique_archive_dest(archive_dir, old_path, old_sha)
                        if should_move:
                            shutil.move(str(old_path), str(archived_to))
                        else:
                            old_path.unlink()
                        pruned.append({"path": str(old_path), "dest": str(archived_to), "action": "archived"})

        report = {
            "version": str(ver),
            "dry_run": dry_run,
            "target_dir": str(dest_dir),
            "deployed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "actions": actions,
            "pruned": pruned,
        }
        if not dry_run:
            atomic_write_text(bdir / "deploy-state.json", json.dumps(report, indent=2) + "\n")
        return report


def verify_checksums_file(sums_path: Path) -> list[tuple[str, str]]:
    if not sums_path.is_file():
        raise FileNotFoundError(f"Missing checksums file: {sums_path}")
    verified: list[tuple[str, str]] = []
    base_dir = sums_path.parent
    for raw_line in sums_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if not m:
            raise ValueError(f"Malformed checksum line in {sums_path}: {line!r}")
        expected_sha = m.group(1).lower()
        filename = m.group(2).strip()
        fpath = base_dir / filename
        if not fpath.is_file():
            raise FileNotFoundError(f"Checksum target missing: {fpath}")
        actual_sha = file_sha256(fpath)
        if actual_sha != expected_sha:
            raise ValueError(
                f"Checksum mismatch for {filename}: expected {expected_sha}, got {actual_sha}"
            )
        verified.append((filename, actual_sha))
    if not verified:
        raise ValueError(f"No checksum entries found in {sums_path}")
    return verified


def package_release(
    variant_keys: tuple[str, ...],
    *,
    version: SemVer | str | None = None,
    skip_build: bool = False,
    skip_verify: bool = False,
    paths: ProjectPaths | None = None,
    allow_unverified_base: bool = False,
    skip_mcp: bool = False,
) -> Path:
    p = paths or load_paths()
    ver = _resolve_version(version, p)
    built_paths: dict[str, Path] = {}

    if not skip_build:
        for key in variant_keys:
            built_paths[key] = build_map(
                key,
                version=ver,
                out_dir=p.build_dir,
                base_map=p.base_map,
                verify_base_hash=not allow_unverified_base,
                paths=p,
            )
        write_build_manifest(p.build_dir, ver, built_paths, p.base_map, p.root)
    else:
        for key in variant_keys:
            built_paths[key] = p.build_dir / VARIANTS[key].filename(ver)
            if not built_paths[key].is_file():
                raise FileNotFoundError(f"Missing built artifact for [{key}] v{ver}: {built_paths[key]}")

    if not skip_verify:
        verify_all(variant_keys, version=ver, build_dir=p.build_dir, base_map=p.base_map, skip_mcp=skip_mcp, paths=p)

    notes = extract_changelog_section(p.changelog_file.read_text(encoding="utf-8"), ver)
    release_dir = p.dist_dir / ver.tag
    p.dist_dir.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(prefix=f".staging-{ver.tag}-", dir=str(p.dist_dir)))
    backup_dir: Path | None = None

    try:
        checksum_lines: list[str] = []
        artifacts_meta: dict[str, dict[str, object]] = {}
        for key in variant_keys:
            v = VARIANTS[key]
            src = built_paths[key]
            dst = staging_dir / src.name
            shutil.copy2(src, dst)
            sha = file_sha256(dst)
            checksum_lines.append(f"{sha}  {dst.name}")
            artifacts_meta[key] = {
                "filename": dst.name,
                "size": dst.stat().st_size,
                "sha256": sha,
                "title": v.title(ver),
            }

        atomic_write_text(staging_dir / "RELEASE_NOTES.md", notes)
        atomic_write_text(staging_dir / "SHA256SUMS.txt", "\n".join(checksum_lines) + "\n")
        manifest = {
            "version": str(ver),
            "tag": ver.tag,
            "packaged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git": git_info(p.root),
            "base_map": {
                "filename": BASE_MAP_FILENAME,
                "sha256": file_sha256(p.base_map) if p.base_map.is_file() else BASE_MAP_SHA256,
            },
            "artifacts": artifacts_meta,
        }
        atomic_write_text(staging_dir / "release-manifest.json", json.dumps(manifest, indent=2) + "\n")
        verify_checksums_file(staging_dir / "SHA256SUMS.txt")

        if release_dir.exists():
            backup_dir = Path(tempfile.mkdtemp(prefix=f".backup-{ver.tag}-", dir=str(p.dist_dir)))
            backup_dir.rmdir()
            os.replace(release_dir, backup_dir)
        os.replace(staging_dir, release_dir)
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        if backup_dir is not None and backup_dir.exists() and not release_dir.exists():
            os.replace(backup_dir, release_dir)
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    return release_dir


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def create_git_tag(
    version: SemVer | str | None = None,
    *,
    paths: ProjectPaths | None = None,
    dry_run: bool = False,
) -> str:
    p = paths or load_paths()
    ver = _resolve_version(version, p)
    tag = ver.tag

    status = _run_git(["status", "--porcelain"], p.root)
    if status.returncode != 0:
        raise RuntimeError(f"git status failed: {status.stderr.strip()}")
    if status.stdout.strip():
        raise RuntimeError("Working tree is dirty; commit or stash changes before tagging")

    notes = extract_changelog_section(p.changelog_file.read_text(encoding="utf-8"), ver)

    head_sha = _run_git(["rev-parse", "HEAD"], p.root)
    if head_sha.returncode != 0:
        raise RuntimeError(f"Cannot resolve HEAD: {head_sha.stderr.strip()}")
    head_commit = head_sha.stdout.strip()

    existing = _run_git(["rev-list", "-n", "1", f"refs/tags/{tag}"], p.root)
    if existing.returncode == 0 and existing.stdout.strip():
        tag_commit = existing.stdout.strip()
        if tag_commit == head_commit:
            return "already-tagged"
        raise RuntimeError(f"Tag {tag} already exists at {tag_commit[:8]}, not HEAD ({head_commit[:8]})")

    if dry_run:
        return "would-tag"

    res = subprocess.run(
        ["git", "tag", "-a", tag, "-F", "-"],
        input=notes,
        cwd=str(p.root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"git tag failed: {res.stderr.strip()}")
    return "tagged"


def plan_github_publish(
    version: SemVer | str | None = None,
    *,
    paths: ProjectPaths | None = None,
    draft: bool = False,
    execute: bool = False,
) -> dict:
    p = paths or load_paths()
    ver = _resolve_version(version, p)
    release_dir = p.dist_dir / ver.tag
    if not release_dir.is_dir():
        raise FileNotFoundError(f"Release directory missing: {release_dir}")

    sums_path = release_dir / "SHA256SUMS.txt"
    verified_files = verify_checksums_file(sums_path)
    notes_path = release_dir / "RELEASE_NOTES.md"
    if not notes_path.is_file():
        raise FileNotFoundError(f"Missing release notes: {notes_path}")

    artifact_paths = [str(release_dir / fname) for fname, _sha in verified_files]
    artifact_paths.append(str(sums_path))
    manifest_path = release_dir / "release-manifest.json"
    if manifest_path.is_file():
        artifact_paths.append(str(manifest_path))

    origin_res = _run_git(["remote", "get-url", "origin"], p.root)
    origin_url = origin_res.stdout.strip() if origin_res.returncode == 0 else None

    tag_res = _run_git(["rev-list", "-n", "1", f"refs/tags/{ver.tag}"], p.root)
    tag_commit = tag_res.stdout.strip() if tag_res.returncode == 0 and tag_res.stdout.strip() else None

    remote_tag_commit: str | None = None
    if origin_url:
        ls_res = _run_git(
            ["ls-remote", "--tags", "origin", f"refs/tags/{ver.tag}", f"refs/tags/{ver.tag}^{{}}"],
            p.root,
        )
        if ls_res.returncode == 0:
            refs: dict[str, str] = {}
            for line in ls_res.stdout.splitlines():
                if "\t" in line:
                    sha, ref = line.split("\t", 1)
                    refs[ref.strip()] = sha.strip()
            remote_tag_commit = refs.get(f"refs/tags/{ver.tag}^{{}}") or refs.get(f"refs/tags/{ver.tag}")

    cmd = [
        "gh",
        "release",
        "create",
        ver.tag,
        *artifact_paths,
        "--title",
        f"Holy Wars {ver.tag}",
        "--notes-file",
        str(notes_path),
    ]
    if draft:
        cmd.append("--draft")

    plan = {
        "version": str(ver),
        "tag": ver.tag,
        "release_dir": str(release_dir),
        "verified_files": [{"filename": fn, "sha256": sha} for fn, sha in verified_files],
        "origin_url": origin_url,
        "tag_commit": tag_commit,
        "remote_tag_commit": remote_tag_commit,
        "command": cmd,
        "executed": False,
    }
    if execute:
        if not origin_url:
            raise RuntimeError("Cannot publish: git remote 'origin' is not configured")
        if not tag_commit:
            raise RuntimeError(f"Cannot publish: local git tag {ver.tag} does not exist")
        if not remote_tag_commit:
            raise RuntimeError(f"Cannot publish: git tag {ver.tag} is not pushed to origin")
        if remote_tag_commit != tag_commit:
            raise RuntimeError(
                f"Cannot publish: origin tag {ver.tag} ({remote_tag_commit}) differs from local tag ({tag_commit})"
            )
        subprocess.run(cmd, cwd=str(p.root), check=True)
        plan["executed"] = True
    return plan


def collect_status(paths: ProjectPaths | None = None) -> dict:
    p = paths or load_paths()
    ver = read_version(p.version_file)
    base_exists = p.base_map.is_file()
    base_sha = file_sha256(p.base_map) if base_exists else None
    base_ok = base_sha == BASE_MAP_SHA256 if base_sha else False

    variants_status: dict[str, dict[str, object]] = {}
    keep_names: set[str] = set()
    for key, v in VARIANTS.items():
        fname = v.filename(ver)
        keep_names.add(fname)
        b_path = p.build_dir / fname
        d_path = p.wc3_maps_dir / fname
        b_sha = file_sha256(b_path) if b_path.is_file() else None
        d_sha = file_sha256(d_path) if d_path.is_file() else None
        if not d_path.is_file():
            deploy_state = "missing"
        elif b_sha and d_sha == b_sha:
            deploy_state = "deployed"
        else:
            deploy_state = "outdated"
        variants_status[key] = {
            "filename": fname,
            "title": v.title(ver),
            "built": b_path.is_file(),
            "build_sha256": b_sha,
            "deploy_state": deploy_state,
            "deploy_path": str(d_path),
            "deploy_sha256": d_sha,
        }

    legacy_or_old = (
        [str(x) for x in _find_prunable_files(p.wc3_maps_dir, tuple(VARIANTS.keys()), keep_names, p.base_map.resolve())]
        if p.wc3_maps_dir.is_dir()
        else []
    )
    dist_tags = sorted(d.name for d in p.dist_dir.iterdir() if d.is_dir() and not d.name.startswith(".")) if p.dist_dir.is_dir() else []

    return {
        "version": str(ver),
        "git": git_info(p.root),
        "base_map": {"path": str(p.base_map), "exists": base_exists, "sha256_ok": base_ok, "sha256": base_sha},
        "variants": variants_status,
        "wc3_maps_dir": str(p.wc3_maps_dir),
        "old_or_legacy_deployed": legacy_or_old,
        "dist_packages": dist_tags,
    }


def _print_status(st: dict) -> None:
    g = st["git"]
    print(f"Version: {st['version']}")
    print(f"Git: branch={g['branch']} commit={g['commit']} dirty={g['dirty']}")
    bm = st["base_map"]
    bm_flag = "OK" if bm["sha256_ok"] else ("MISMATCH" if bm["exists"] else "MISSING")
    print(f"Base map: {bm['path']} [{bm_flag}]")
    print(f"WC3 deploy dir: {st['wc3_maps_dir']}")
    for key, info in st["variants"].items():
        b_tag = info["build_sha256"][:12] if info["build_sha256"] else "missing"
        print(f"  [{key}] {info['filename']} | build={b_tag} | deploy={info['deploy_state']}")
    if st["old_or_legacy_deployed"]:
        print("Old or legacy maps in WC3 dir:")
        for old_p in st["old_or_legacy_deployed"]:
            print(f"  - {old_p}")
    print(f"Dist packages: {', '.join(st['dist_packages']) if st['dist_packages'] else '(none)'}")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Holy War release, versioning, and deployment CLI.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show version, git, build, dist, and WC3 deploy status")

    p_build = sub.add_parser("build", help="Build version-stamped .w3x map")
    p_build.add_argument("--variant", choices=VARIANT_CHOICES, default="all")
    p_build.add_argument("--version", default=None)
    p_build.add_argument("--allow-unverified-base", action="store_true")

    p_ver = sub.add_parser("verify", help="Run read-only verification on built map")
    p_ver.add_argument("--variant", choices=VARIANT_CHOICES, default="all")
    p_ver.add_argument("--version", default=None)
    p_ver.add_argument("--skip-mcp", action="store_true")

    p_dep = sub.add_parser("deploy", help="Idempotently deploy verified map to WC3 Maps dir")
    p_dep.add_argument("--variant", choices=VARIANT_CHOICES, default="all")
    p_dep.add_argument("--version", default=None)
    p_dep.add_argument("--target-dir", type=Path, default=None)
    p_dep.add_argument("--prune-old", action="store_true")
    p_dep.add_argument("--delete-old", action="store_true")
    p_dep.add_argument("--no-verify", action="store_true")
    p_dep.add_argument("--dry-run", action="store_true")
    p_dep.add_argument("--skip-mcp", action="store_true")

    p_pkg = sub.add_parser("package", help="Build, verify, and package dist/vX.Y.Z/")
    p_pkg.add_argument("--variant", choices=VARIANT_CHOICES, default="all")
    p_pkg.add_argument("--version", default=None)
    p_pkg.add_argument("--skip-build", action="store_true")
    p_pkg.add_argument("--skip-verify", action="store_true")
    p_pkg.add_argument("--allow-unverified-base", action="store_true")
    p_pkg.add_argument("--skip-mcp", action="store_true")

    p_bump = sub.add_parser("bump", help="Bump VERSION and promote CHANGELOG [Unreleased]")
    p_bump.add_argument("target", help="patch, minor, major, or explicit X.Y.Z")
    p_bump.add_argument("--date", default=None, help="Release date YYYY-MM-DD")
    p_bump.add_argument("--allow-empty", action="store_true")
    p_bump.add_argument("--dry-run", action="store_true")

    p_tag = sub.add_parser("tag", help="Create annotated git tag vX.Y.Z from CHANGELOG")
    p_tag.add_argument("--version", default=None)
    p_tag.add_argument("--dry-run", action="store_true")

    p_pub = sub.add_parser("publish-github", help="Verify dist/vX.Y.Z and plan or run gh release create")
    p_pub.add_argument("--version", default=None)
    p_pub.add_argument("--draft", action="store_true")
    p_pub.add_argument("--execute", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    paths = load_paths()

    if args.cmd == "status":
        _print_status(collect_status(paths))
        return 0

    if args.cmd == "build":
        ver = _resolve_version(args.version, paths)
        keys = _resolve_variants(args.variant)
        built = {
            k: build_map(
                k,
                version=ver,
                out_dir=paths.build_dir,
                base_map=paths.base_map,
                verify_base_hash=not args.allow_unverified_base,
                paths=paths,
            )
            for k in keys
        }
        mpath = write_build_manifest(paths.build_dir, ver, built, paths.base_map, paths.root)
        print(f"Wrote build manifest: {mpath}")
        return 0

    if args.cmd == "verify":
        ver = _resolve_version(args.version, paths)
        verify_all(
            _resolve_variants(args.variant),
            version=ver,
            build_dir=paths.build_dir,
            base_map=paths.base_map,
            skip_mcp=args.skip_mcp,
            paths=paths,
        )
        return 0

    if args.cmd == "deploy":
        report = deploy_maps(
            _resolve_variants(args.variant),
            version=args.version,
            target_dir=args.target_dir,
            prune_old=args.prune_old,
            delete_old=args.delete_old,
            verify_before=not args.no_verify,
            dry_run=args.dry_run,
            paths=paths,
            skip_mcp=args.skip_mcp,
        )
        prefix = "[DRY-RUN] " if report["dry_run"] else ""
        for act in report["actions"]:
            print(f"{prefix}[{act['status']}] {act['variant']} -> {act['dest']} ({act['sha256'][:12]})")
        for pr in report["pruned"]:
            print(f"{prefix}[{pr['action']}] {pr['path']}")
        return 0

    if args.cmd == "package":
        rdir = package_release(
            _resolve_variants(args.variant),
            version=args.version,
            skip_build=args.skip_build,
            skip_verify=args.skip_verify,
            paths=paths,
            allow_unverified_base=args.allow_unverified_base,
            skip_mcp=args.skip_mcp,
        )
        print(f"Packaged release: {rdir}")
        return 0

    if args.cmd == "bump":
        old_v, new_v = bump_version_and_changelog(
            args.target,
            version_file=paths.version_file,
            changelog_file=paths.changelog_file,
            release_date=args.date,
            allow_empty=args.allow_empty,
            dry_run=args.dry_run,
        )
        prefix = "[DRY-RUN] " if args.dry_run else ""
        print(f"{prefix}Version bump: {old_v} -> {new_v}")
        return 0

    if args.cmd == "tag":
        res = create_git_tag(args.version, paths=paths, dry_run=args.dry_run)
        ver = _resolve_version(args.version, paths)
        print(f"[{res}] {ver.tag}")
        return 0

    if args.cmd == "publish-github":
        plan = plan_github_publish(args.version, paths=paths, draft=args.draft, execute=args.execute)
        print(f"Tag: {plan['tag']} (commit={plan['tag_commit'] or 'missing'})")
        print(f"Origin: {plan['origin_url'] or 'not configured'}")
        print(f"Verified artifacts: {len(plan['verified_files'])}")
        print("Command:")
        print("  " + subprocess.list2cmdline(plan["command"]))
        if not plan["executed"]:
            print("Dry-run only. Re-run with --execute after configuring origin and pushing main + tags.")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
