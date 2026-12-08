"""Behavior tests for SemVer, changelog bumping, packaging, and idempotent deployment."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from build_bots_map import (  # noqa: E402
    parse_raw_objmods,
    patch_w3a_runtime_unlimited,
    patch_w3u_runtime_unlimited,
    patch_wts_title,
    serialize_raw_objmods,
)
import mpq_archive as ma  # noqa: E402
from project_config import (  # noqa: E402
    BASE_MAP_FILENAME,
    VARIANTS,
    SemVer,
    load_paths,
    resolve_variant_keys,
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

    def test_deprecated_unlimited_alias_emits_warning(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stderr", buf):
            keys = resolve_variant_keys("unlimited")
        self.assertEqual(keys, ("bots",))
        self.assertIn("deprecated", buf.getvalue().lower())

    def test_deploy_strict_pruning_delete_guard_case_and_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = self._make_fake_repo(root, "1.1.0")
            wc3_dir = paths.wc3_maps_dir

            # Must reject standalone --delete-old without --prune-old
            with self.assertRaises(ValueError):
                deploy_maps(("bots",), verify_before=False, prune_old=False, delete_old=True, paths=paths)

            # Custom user map with same stem prefix MUST NEVER be pruned
            custom_map = wc3_dir / "HolyWar_Unlimited_training.w3x"
            custom_map.write_bytes(b"user-custom-map")
            old_unlim = wc3_dir / "HolyWar_Unlimited_v1.0.0.w3x"
            old_unlim.write_bytes(b"old-unlim-v1")

            # Seed _archive collision with different SHA-256 -> both must be preserved
            arch_dir = wc3_dir / "_archive"
            arch_dir.mkdir(parents=True, exist_ok=True)
            prev_arch = arch_dir / "HolyWar_Unlimited_v1.0.0.w3x"
            prev_arch.write_bytes(b"previous-different-archive")

            # Pre-seed active target under different casing:
            # on Windows (nt) normcase matches HolyWars_v1.1.0.w3x, so only old_unlim is pruned;
            # on case-sensitive POSIX both are distinct paths unless normcase is folded.
            upper_active = wc3_dir / "HOLYWARS_v1.1.0.W3X"
            upper_active.write_bytes(b"old-active-content")

            report = deploy_maps(("bots",), verify_before=False, prune_old=True, paths=paths)
            self.assertTrue(custom_map.is_file(), "User map must not match prune regex")
            self.assertFalse(old_unlim.exists())
            self.assertEqual(prev_arch.read_bytes(), b"previous-different-archive")
            archived_copies = list(arch_dir.glob("HolyWar_Unlimited_v1.0.0*.w3x"))
            self.assertEqual(len(archived_copies), 2)
            self.assertEqual(len(report["pruned"]), 1 if os.name == "nt" else 2)

            # Verify normcase protection logic explicitly on all platforms
            from release import _find_prunable_files

            upper_active.write_bytes(b"case-variant")
            with mock.patch("release.os.path.normcase", side_effect=lambda s: s.lower()):
                prunable = _find_prunable_files(wc3_dir, ("bots",), {"HolyWars_v1.1.0.w3x"}, paths.base_map.resolve())
            self.assertEqual(prunable, [])

            # Concurrent lockfile blocks deploy cleanly
            lock_path = wc3_dir / ".holywar-deploy.lock"
            lock_path.write_text("99999\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                deploy_maps(("bots",), verify_before=False, paths=paths)
            lock_path.unlink()

    def test_package_rollback_and_bump_atomicity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = self._make_fake_repo(root, "1.0.0")
            # Initial release 1.0.0
            rdir = package_release(("bots",), skip_build=True, skip_verify=True, paths=paths)
            marker = rdir / "keep-marker.txt"
            marker.write_text("existing", encoding="utf-8")

            # Simulate os.replace failing only when moving staging -> release_dir (second replace)
            real_replace = os.replace
            calls = {"n": 0}

            def flaky_replace(src, dst):
                calls["n"] += 1
                if Path(dst) == rdir and Path(src).name.startswith(".staging-"):
                    raise OSError("simulated swap failure")
                return real_replace(src, dst)

            with mock.patch("release.os.replace", side_effect=flaky_replace):
                with self.assertRaises(OSError):
                    package_release(("bots",), skip_build=True, skip_verify=True, paths=paths)
            self.assertTrue(marker.is_file(), "Existing release directory must be restored on swap failure")

            # Duplicate version in CHANGELOG rejected
            paths.changelog_file.write_text(
                "# Changelog\n\n## [Unreleased]\n\n- Changes.\n\n## [1.1.0] - 2026-12-09\n\n- Already here.\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                bump_version_and_changelog("1.1.0", version_file=paths.version_file, changelog_file=paths.changelog_file)

            # Rollback CHANGELOG.md if write_version fails
            orig_cl = "# Changelog\n\n## [Unreleased]\n\n- Pending fix.\n\n## [1.0.0] - 2026-12-09\n\n- Init.\n"
            paths.changelog_file.write_text(orig_cl, encoding="utf-8")
            with mock.patch("release.write_version", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    bump_version_and_changelog("minor", version_file=paths.version_file, changelog_file=paths.changelog_file)
            self.assertEqual(paths.changelog_file.read_text(encoding="utf-8"), orig_cl)


class TestPatchersAndMPQ(unittest.TestCase):
    def test_mpq_roundtrip_and_hm3w_title_guard(self) -> None:
        prefix = bytearray(512)
        prefix[0:8] = b"HM3W\x00\x00\x00\x00"
        prefix[8:12] = b"Old\x00"
        struct.pack_into("<II", prefix, 12, 1, 24)
        updated = ma.update_hm3w_title(bytes(prefix), "Holy Wars v1.1.0")
        self.assertEqual(len(updated), 512)
        self.assertTrue(updated[8:].startswith(b"Holy Wars v1.1.0\x00"))
        with self.assertRaises(ValueError):
            ma.update_hm3w_title(bytes(prefix), "A" * 496)

        files = {
            "war3map.j": b"function main takes nothing returns nothing\nendfunction\n",
            "war3map.wts": b"STRING 1\n{\nHello\n}\n",
        }
        raw = ma.write_w3x(files, updated)
        arch = ma.MPQArchive(raw)
        self.assertEqual(arch.read("war3map.j"), files["war3map.j"])
        self.assertEqual(arch.read("war3map.wts"), files["war3map.wts"])

    def test_raw_objmods_w3u_w3a_and_wts_patchers(self) -> None:
        # Synthetic w3u v2: 1 custom 'h00Z', 1 custom 'hrdh', 1 custom 'h001' with ureq='h00Z', 1 unrelated 'h002'
        tbl0 = []
        tbl1 = [
            [b"hhou", b"h00Z", None, [[b"unam", 3, None, b"Blacksmith\x00", b"\x00\x00\x00\x00"]]],
            [b"hrdh", b"\x00\x00\x00\x00", None, [[b"uabi", 3, None, b"Avul,A01Z\x00", b"\x00\x00\x00\x00"]]],
            [b"hpea", b"h001", None, [[b"ureq", 3, None, b"h00Z,R001\x00", b"\x00\x00\x00\x00"]]],
            [b"hfoo", b"h002", None, [[b"uhpm", 0, None, struct.pack("<i", 500), b"\x00\x00\x00\x00"]]],
        ]
        # Move hrdh to tbl0 as standard unit override like WC3
        tbl0.append(tbl1.pop(1))
        raw_u = serialize_raw_objmods(2, [tbl0, tbl1])
        noop_u, st_noop = patch_w3u_runtime_unlimited(raw_u, apply=False)
        self.assertEqual(noop_u, raw_u)
        self.assertEqual(st_noop["udep_count"], 0)

        patched_u, st_u = patch_w3u_runtime_unlimited(raw_u, apply=True)
        self.assertEqual(st_u, {"udep_count": 1, "added_h99u": True, "updated_hrdh": True})
        _vu, tu = parse_raw_objmods(patched_u, levels=False)
        self.assertEqual(tu[0][0][3][0][3], b"Avul,A01Z,A99U\x00")
        self.assertEqual(tu[1][0][1], b"h00Z")
        self.assertEqual([m[0] for m in tu[1][0][3]], [b"unam", b"udep"])
        self.assertEqual(tu[1][2][3], [[b"uhpm", 0, None, struct.pack("<i", 500), b"\x00\x00\x00\x00"]])
        self.assertEqual(tu[1][-1][1], b"h99U")

        # Synthetic w3a v2 (levels=True): 'A01Z' + unrelated multi-level 'A001'
        lp = struct.pack("<ii", 1, 0)
        lp2 = struct.pack("<ii", 2, 0)
        a_tbl1 = [
            [b"AAns", b"A01Z", None, [[b"anam", 3, struct.pack("<ii", 0, 0), b"Old\x00", b"\x00\x00\x00\x00"]]],
            [b"AHhb", b"A001", None, [[b"amcs", 0, lp, struct.pack("<i", 50), b"\x00\x00\x00\x00"], [b"amcs", 0, lp2, struct.pack("<i", 75), b"\x00\x00\x00\x00"]]],
        ]
        raw_a = serialize_raw_objmods(2, [[], a_tbl1])
        patched_a, st_a = patch_w3a_runtime_unlimited(raw_a, apply=True)
        self.assertEqual(st_a, {"added_a99u": True})
        _va, ta = parse_raw_objmods(patched_a, levels=True)
        self.assertEqual(ta[1][:2], a_tbl1)
        self.assertEqual(ta[1][-1][1], b"A99U")

        # Synthetic WTS with 27 footers
        footers = "\n".join(
            f"STRING {9000 + i}\n{{\nUnit {i}|n|cffffcc00You can have only one unit at time.|r\n}}\n"
            for i in range(27)
        )
        wts_in = (
            "STRING 2334\n{\nOrig\n}\n"
            "STRING 1815\n{\nS\n}\nSTRING 1816\n{\nM\n}\nSTRING 1817\n{\nL\n}\n"
            "STRING 1849\n{\nT\n}\nSTRING 5327\n{\nDesc\n}\n"
            + footers
        )
        wts_out = patch_wts_title(wts_in, title="Holy Wars v1.1.0", version="1.1.0")
        self.assertEqual(wts_out.count("(Normal Mode)"), 27)
        self.assertIn("Holy Wars v1.1.0", wts_out)

    def test_live_test_modules_import_without_built_maps(self) -> None:
        import importlib

        for mod_name in ("live_test_131", "live_test_tournament_131", "live_test_unlimited_131"):
            mod = importlib.import_module(mod_name)
            self.assertTrue(hasattr(mod, "get_build_map"))


if __name__ == "__main__":
    unittest.main()
