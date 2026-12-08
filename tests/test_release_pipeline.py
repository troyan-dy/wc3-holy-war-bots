"""Behavior tests for SemVer, changelog bumping, packaging, and idempotent deployment."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from project_config import (  # noqa: E402
    BASE_MAP_FILENAME,
    VARIANTS,
    SemVer,
    load_paths,
    write_version,
)
from release import (  # noqa: E402
    bump_version_and_changelog,
    deploy_maps,
    extract_changelog_section,
    package_release,
    plan_github_publish,
    verify_checksums_file,
)


class TestSemVerAndVariants(unittest.TestCase):
    def test_parse_bump_and_ordering(self) -> None:
        v = SemVer.parse("v1.2.3")
        self.assertEqual(str(v), "1.2.3")
        self.assertEqual(v.tag, "v1.2.3")
        self.assertEqual(str(v.bump("patch")), "1.2.4")
        self.assertEqual(str(v.bump("minor")), "1.3.0")
        self.assertEqual(str(v.bump("major")), "2.0.0")

        self.assertLess(SemVer.parse("1.0.0-alpha.1"), SemVer.parse("1.0.0-alpha.2"))
        self.assertLess(SemVer.parse("1.0.0-rc.1"), SemVer.parse("1.0.0"))
        self.assertLess(SemVer.parse("1.2.9"), SemVer.parse("1.10.0"))

    def test_invalid_semver_rejected(self) -> None:
        for bad in ("", "1.2", "01.0.0", "1.2.3.4", "latest"):
            with self.assertRaises(ValueError):
                SemVer.parse(bad)

    def test_variant_filenames_and_wc3_length(self) -> None:
        ver = SemVer.parse("1.0.0")
        for v in VARIANTS.values():
            fname = v.filename(ver)
            self.assertTrue(fname.endswith(f"_v{ver}.w3x"))
            self.assertEqual(fname, f"HolyWars_v{ver}.w3x")
            self.assertLess(len(fname), 64)
            self.assertEqual(v.title(ver), f"Holy Wars v{ver}")


class TestChangelogAndBump(unittest.TestCase):
    def test_bump_promotes_unreleased_and_rejects_empty_or_downgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vf = root / "VERSION"
            cf = root / "CHANGELOG.md"
            write_version("1.0.0", vf)
            cf.write_text(
                "# Changelog\n\n## [Unreleased]\n\n### Added\n- New AI build.\n\n## [1.0.0] - 2026-12-09\n\n- Initial.\n",
                encoding="utf-8",
            )

            old_v, new_v = bump_version_and_changelog(
                "minor",
                version_file=vf,
                changelog_file=cf,
                release_date="2026-12-10",
            )
            self.assertEqual((str(old_v), str(new_v)), ("1.0.0", "1.1.0"))
            self.assertEqual(vf.read_text(encoding="utf-8").strip(), "1.1.0")
            section = extract_changelog_section(cf.read_text(encoding="utf-8"), "1.1.0")
            self.assertIn("## [1.1.0] - 2026-12-10", section)
            self.assertIn("- New AI build.", section)

            with self.assertRaises(ValueError):
                bump_version_and_changelog("patch", version_file=vf, changelog_file=cf)

            with self.assertRaises(ValueError):
                bump_version_and_changelog("1.0.9", version_file=vf, changelog_file=cf, allow_empty=True)


class TestDeployAndPackage(unittest.TestCase):
    def _make_fake_repo(self, root: Path, ver: str = "1.0.0"):
        (root / "VERSION").write_text(f"{ver}\n", encoding="utf-8")
        (root / "CHANGELOG.md").write_text(
            f"# Changelog\n\n## [Unreleased]\n\n## [{ver}] - 2026-12-09\n\n### Added\n- Bots release.\n",
            encoding="utf-8",
        )
        bdir = root / "build"
        bdir.mkdir(parents=True, exist_ok=True)
        for key, v in VARIANTS.items():
            (bdir / v.filename(ver)).write_bytes(f"fake-w3x-{key}-{ver}".encode("utf-8"))
        base_map = root / "wc3" / BASE_MAP_FILENAME
        base_map.parent.mkdir(parents=True, exist_ok=True)
        base_map.write_bytes(b"original-base-map")
        return load_paths(root=root, base_map=base_map, wc3_maps_dir=base_map.parent)

    def test_deploy_idempotent_dry_run_and_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = self._make_fake_repo(root, "1.0.0")
            wc3_dir = paths.wc3_maps_dir
            (wc3_dir / VARIANTS["bots"].legacy_filename).write_bytes(b"legacy-hw")
            (wc3_dir / VARIANTS["bots"].filename("0.9.0")).write_bytes(b"old-hw")
            (wc3_dir / "HolyWarAnniversaryFinal_Bots.w3x").write_bytes(b"legacy-bots")
            (wc3_dir / "HolyWarAnniversaryFinal_Bots_v1.0.0.w3x").write_bytes(b"old-bots")
            (wc3_dir / "HolyWar_Unlimited.w3x").write_bytes(b"legacy-unlimited")
            (wc3_dir / "HolyWar_Unlimited_v1.0.0.w3x").write_bytes(b"old-unlimited")
            (wc3_dir / "SomeOtherMap.w3x").write_bytes(b"keep-me")

            dry = deploy_maps(
                ("bots",),
                verify_before=False,
                dry_run=True,
                prune_old=True,
                paths=paths,
            )
            self.assertEqual([a["status"] for a in dry["actions"]], ["would-deploy"])
            self.assertEqual(len(dry["pruned"]), 6)
            self.assertFalse((wc3_dir / VARIANTS["bots"].filename("1.0.0")).exists())
            self.assertFalse((paths.build_dir / "deploy-state.json").exists())

            first = deploy_maps(
                ("bots",),
                verify_before=False,
                prune_old=True,
                paths=paths,
            )
            self.assertEqual([a["status"] for a in first["actions"]], ["deployed"])
            self.assertTrue((wc3_dir / VARIANTS["bots"].filename("1.0.0")).is_file())
            self.assertTrue((wc3_dir / "_archive" / VARIANTS["bots"].legacy_filename).is_file())
            self.assertTrue((wc3_dir / "_archive" / VARIANTS["bots"].filename("0.9.0")).is_file())
            self.assertTrue((wc3_dir / "_archive" / "HolyWarAnniversaryFinal_Bots.w3x").is_file())
            self.assertTrue((wc3_dir / "_archive" / "HolyWarAnniversaryFinal_Bots_v1.0.0.w3x").is_file())
            self.assertTrue((wc3_dir / "_archive" / "HolyWar_Unlimited.w3x").is_file())
            self.assertTrue((wc3_dir / "_archive" / "HolyWar_Unlimited_v1.0.0.w3x").is_file())
            self.assertTrue((wc3_dir / BASE_MAP_FILENAME).is_file())
            self.assertTrue((wc3_dir / "SomeOtherMap.w3x").is_file())
            self.assertTrue((paths.build_dir / "deploy-state.json").is_file())

            second = deploy_maps(
                ("bots",),
                verify_before=False,
                prune_old=True,
                paths=paths,
            )
            self.assertEqual([a["status"] for a in second["actions"]], ["up-to-date"])
            self.assertEqual(second["pruned"], [])

    def test_deploy_refuses_to_overwrite_base_map(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = self._make_fake_repo(root, "1.0.0")
            bot_file = paths.build_dir / VARIANTS["bots"].filename("1.0.0")
            conflict_base = paths.wc3_maps_dir / VARIANTS["bots"].filename("1.0.0")
            conflict_base.write_bytes(b"protected")
            bad_paths = load_paths(root=root, base_map=conflict_base, wc3_maps_dir=paths.wc3_maps_dir)
            self.assertTrue(bot_file.is_file())
            with self.assertRaises(ValueError):
                deploy_maps(("bots",), verify_before=False, paths=bad_paths, base_map=conflict_base)

    def test_package_checksums_and_publish_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = self._make_fake_repo(root, "1.0.0")
            rdir = package_release(
                ("bots",),
                skip_build=True,
                skip_verify=True,
                paths=paths,
            )
            self.assertEqual(rdir.name, "v1.0.0")
            sums = rdir / "SHA256SUMS.txt"
            manifest = json.loads((rdir / "release-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], "1.0.0")
            verified = verify_checksums_file(sums)
            self.assertEqual(len(verified), 1)

            plan = plan_github_publish("1.0.0", paths=paths, execute=False)
            self.assertFalse(plan["executed"])
            self.assertEqual(plan["command"][:4], ["gh", "release", "create", "v1.0.0"])

            target_w3x = rdir / VARIANTS["bots"].filename("1.0.0")
            target_w3x.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                verify_checksums_file(sums)


if __name__ == "__main__":
    unittest.main()
