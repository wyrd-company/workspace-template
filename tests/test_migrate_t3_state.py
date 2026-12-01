"""scripts/migrate-t3-state.py: migrate state/t3 -> state/t3/{userdata,scratch,worktrees}."""

import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/migrate-t3-state.py"
spec = importlib.util.spec_from_file_location("migrate_t3_state", SCRIPT)
migrator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migrator)


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(["docker"], returncode, stdout=stdout, stderr=stderr)


class MigrateT3StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="migrate-t3-test-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def make_workspace(self, name="alpha", *, legacy_files=True, t3_mode=0o700, container_name=None):
        ws = self.root / name
        t3 = ws / "state" / "t3"
        t3.mkdir(parents=True)
        (t3 / ".gitignore").write_text("# Credentials\n/*\n!/.gitignore\n", encoding="utf-8")
        if legacy_files:
            (t3 / "statev2.sqlite").write_bytes(b"sqlite-db")
            (t3 / "statev2.sqlite-wal").write_bytes(b"wal-bytes")
            (t3 / ".hidden-marker").write_text("keep-me\n", encoding="utf-8")
            (t3 / "providers").mkdir()
            (t3 / "providers" / "config.json").write_text("{}\n", encoding="utf-8")
            (t3 / "link").symlink_to("providers/config.json")
        os.chmod(t3, t3_mode)
        if container_name is not None:
            dc_dir = ws / ".devcontainer"
            dc_dir.mkdir()
            (dc_dir / "devcontainer.json").write_text(
                f'{{\n  // comment\n  "runArgs": ["--name", "{container_name}",],\n}}\n',
                encoding="utf-8",
            )
        return ws

    def run_cli(self, argv, docker_side_effect=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        patches = [
            mock.patch("sys.stdout", stdout),
            mock.patch("sys.stderr", stderr),
        ]
        if docker_side_effect is not None:
            patches.append(mock.patch.object(migrator, "run_docker", side_effect=docker_side_effect))
        with patches[0], patches[1]:
            if len(patches) == 3:
                with patches[2]:
                    code = migrator.main(argv)
            else:
                code = migrator.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_migrates_legacy_state_and_preserves_gitignore_permissions_and_symlinks(self):
        ws = self.make_workspace("alpha", t3_mode=0o700)
        code, out, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("created state/t3/{userdata,scratch,worktrees}", out)
        self.assertIn("moved 5 item(s) into state/t3/userdata", out)

        t3 = ws / "state" / "t3"
        self.assertEqual(sorted(p.name for p in t3.iterdir()), [".gitignore", "scratch", "userdata", "worktrees"])
        self.assertEqual(stat.S_IMODE((t3 / "userdata").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((t3 / "scratch").stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((t3 / "worktrees").stat().st_mode), 0o755)

        userdata = t3 / "userdata"
        self.assertEqual((userdata / "statev2.sqlite").read_bytes(), b"sqlite-db")
        self.assertEqual((userdata / "statev2.sqlite-wal").read_bytes(), b"wal-bytes")
        self.assertEqual((userdata / ".hidden-marker").read_text(), "keep-me\n")
        self.assertEqual((userdata / "providers" / "config.json").read_text(), "{}\n")
        self.assertTrue((userdata / "link").is_symlink())
        self.assertEqual(os.readlink(userdata / "link"), "providers/config.json")

        # Idempotent second run.
        code2, out2, err2 = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code2, 0, err2)
        self.assertIn("already migrated", out2)

    def test_dry_run_makes_no_changes(self):
        ws = self.make_workspace("dry")
        code, out, err = self.run_cli(["--dry-run", "--skip-docker-check", "--json", str(ws)])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data[0]["status"], "would-migrate")
        self.assertEqual(data[0]["created"], ["userdata", "scratch", "worktrees"])
        self.assertEqual(len(data[0]["moved"]), 5)

        t3 = ws / "state" / "t3"
        self.assertFalse((t3 / "userdata").exists())
        self.assertTrue((t3 / "statev2.sqlite").exists())

    def test_handles_post_upgrade_empty_subdirs_with_gitignore(self):
        for slug, legacy_mode in (("post-upgrade-0700", 0o700), ("post-upgrade-0770", 0o770)):
            with self.subTest(legacy_mode=oct(legacy_mode)):
                ws = self.make_workspace(slug, t3_mode=legacy_mode)
                t3 = ws / "state" / "t3"
                for sub in ("userdata", "scratch", "worktrees"):
                    (t3 / sub).mkdir()
                    os.chmod(t3 / sub, 0o755)
                    (t3 / sub / ".gitignore").write_text("/*\n!/.gitignore\n", encoding="utf-8")

                code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
                self.assertEqual(code, 0, err)
                self.assertTrue((t3 / "userdata" / ".gitignore").is_file())
                self.assertEqual(stat.S_IMODE((t3 / "userdata").stat().st_mode), legacy_mode)
                self.assertEqual(stat.S_IMODE((t3 / "scratch").stat().st_mode), 0o755)
                self.assertEqual(stat.S_IMODE((t3 / "worktrees").stat().st_mode), 0o755)
                self.assertEqual((t3 / "userdata" / "statev2.sqlite").read_bytes(), b"sqlite-db")
                self.assertFalse((t3 / "statev2.sqlite").exists())

    def test_refuses_when_nonempty_userdata_mode_mismatches_legacy_dir(self):
        ws = self.make_workspace("nonempty-mode-mismatch", t3_mode=0o700)
        t3 = ws / "state" / "t3"
        (t3 / "userdata").mkdir()
        os.chmod(t3 / "userdata", 0o755)
        (t3 / "userdata" / "existing.txt").write_text("existing\n", encoding="utf-8")

        code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 1)
        self.assertIn("0755", err)
        self.assertIn("0700", err)
        self.assertTrue((t3 / "statev2.sqlite").is_file())
        self.assertFalse((t3 / "scratch").exists())

    def test_refuses_when_preexisting_userdata_owner_mismatches_as_non_root(self):
        ws = self.make_workspace("owner-mismatch", t3_mode=0o700)
        t3 = ws / "state" / "t3"
        (t3 / "userdata").mkdir()
        real_lstat = os.lstat

        def fake_lstat(path, *args, **kwargs):
            st = real_lstat(path, *args, **kwargs)
            if Path(path) == t3 / "userdata":
                fake = list(st)
                fake[stat.ST_UID] = st.st_uid + 1
                return os.stat_result(fake)
            return st

        with mock.patch("os.geteuid", return_value=1000), mock.patch("os.lstat", side_effect=fake_lstat):
            code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 1)
        self.assertIn("owned by", err)
        self.assertTrue((t3 / "statev2.sqlite").is_file())
        self.assertFalse((t3 / "scratch").exists())

    def test_chowns_and_tightens_preexisting_userdata_when_run_as_root(self):
        ws = self.make_workspace("root-preexisting", t3_mode=0o700)
        t3 = ws / "state" / "t3"
        (t3 / "userdata").mkdir()
        os.chmod(t3 / "userdata", 0o755)
        real_lstat = os.lstat
        t3_stat = real_lstat(t3)

        def fake_lstat(path, *args, **kwargs):
            st = real_lstat(path, *args, **kwargs)
            if Path(path) == t3 / "userdata":
                fake = list(st)
                fake[stat.ST_UID] = st.st_uid + 1
                return os.stat_result(fake)
            return st

        with mock.patch("os.geteuid", return_value=0), mock.patch("os.lstat", side_effect=fake_lstat), \
                mock.patch("os.chown") as chown_mock:
            code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 0, err)
        self.assertEqual(stat.S_IMODE((t3 / "userdata").stat().st_mode), 0o700)
        self.assertIn(mock.call(t3 / "userdata", t3_stat.st_uid, t3_stat.st_gid), chown_mock.call_args_list)

    def test_refuses_when_destination_collides_without_moving_anything(self):
        ws = self.make_workspace("collision")
        t3 = ws / "state" / "t3"
        (t3 / "userdata").mkdir()
        (t3 / "userdata" / "statev2.sqlite").write_bytes(b"fresh-db")

        code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 1)
        self.assertIn("statev2.sqlite", err)
        # Nothing was moved or overwritten.
        self.assertEqual((t3 / "statev2.sqlite").read_bytes(), b"sqlite-db")
        self.assertEqual((t3 / "userdata" / "statev2.sqlite").read_bytes(), b"fresh-db")
        self.assertTrue((t3 / "providers").is_dir())

    def test_refuses_when_destination_is_a_broken_symlink(self):
        ws = self.make_workspace("symlink-collision")
        t3 = ws / "state" / "t3"
        (t3 / "userdata").mkdir()
        (t3 / "userdata" / "statev2.sqlite").symlink_to("does-not-exist")

        code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 1)
        self.assertIn("statev2.sqlite", err)
        self.assertTrue((t3 / "statev2.sqlite").is_file())

    def test_refuses_when_target_subdir_is_a_file(self):
        ws = self.make_workspace("file-at-subdir")
        (ws / "state" / "t3" / "scratch").write_text("not a dir\n", encoding="utf-8")

        code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 1)
        self.assertIn("not a directory", err)
        self.assertTrue((ws / "state" / "t3" / "statev2.sqlite").is_file())

    def test_refuses_when_named_container_is_running(self):
        ws = self.make_workspace("running", container_name="devcontainer-custom")

        def fake_docker(args):
            if args[:2] == ["inspect", "--format"]:
                self.assertEqual(args[3], "devcontainer-custom")
                return completed(0, stdout="true\n")
            return completed(0, stdout="")

        code, _, err = self.run_cli([str(ws)], docker_side_effect=fake_docker)
        self.assertEqual(code, 1)
        self.assertIn("devcontainer-custom", err)
        self.assertTrue((ws / "state" / "t3" / "statev2.sqlite").is_file())

    def test_refuses_when_labeled_container_is_running(self):
        ws = self.make_workspace("labeled")

        def fake_docker(args):
            if args[0] == "inspect":
                return completed(1, stderr="Error: No such object: devcontainer-labeled\n")
            if args[0] == "ps":
                return completed(0, stdout="legacy-container\n")
            raise AssertionError(f"unexpected docker call: {args}")

        code, _, err = self.run_cli([str(ws)], docker_side_effect=fake_docker)
        self.assertEqual(code, 1)
        self.assertIn("legacy-container", err)
        self.assertTrue((ws / "state" / "t3" / "statev2.sqlite").is_file())

    def test_succeeds_when_container_is_stopped(self):
        ws = self.make_workspace("stopped")

        def fake_docker(args):
            if args[0] == "inspect":
                return completed(0, stdout="false\n")
            if args[0] == "ps":
                return completed(0, stdout="")
            raise AssertionError(f"unexpected docker call: {args}")

        code, out, err = self.run_cli([str(ws)], docker_side_effect=fake_docker)
        self.assertEqual(code, 0, err)
        self.assertIn("moved 5 item(s) into state/t3/userdata", out)

    def test_refuses_when_docker_daemon_errors(self):
        ws = self.make_workspace("daemon-down")

        def fake_docker(_args):
            return completed(1, stderr="Cannot connect to the Docker daemon\n")

        code, _, err = self.run_cli([str(ws)], docker_side_effect=fake_docker)
        self.assertEqual(code, 1)
        self.assertIn("--skip-docker-check", err)
        self.assertTrue((ws / "state" / "t3" / "statev2.sqlite").is_file())

    def test_continues_across_multiple_workspaces_and_returns_nonzero_on_partial_failure(self):
        ws_ok = self.make_workspace("ok")
        ws_missing = self.root / "missing"

        code, out, err = self.run_cli(["--skip-docker-check", "--json", str(ws_missing), str(ws_ok)])
        self.assertEqual(code, 1)
        self.assertIn("missing", err)
        results = json.loads(out)
        self.assertEqual([r["status"] for r in results], ["error", "migrated"])
        self.assertTrue((ws_ok / "state" / "t3" / "userdata" / "statev2.sqlite").is_file())

    def test_chowns_created_subdirs_to_t3_owner_when_run_as_root(self):
        ws = self.make_workspace("root-run", legacy_files=False)
        t3_stat = os.lstat(ws / "state" / "t3")
        with mock.patch("os.geteuid", return_value=0), mock.patch("os.chown") as chown_mock:
            code, _, err = self.run_cli(["--skip-docker-check", str(ws)])
        self.assertEqual(code, 0, err)
        expected = [
            mock.call(ws / "state" / "t3" / sub, t3_stat.st_uid, t3_stat.st_gid)
            for sub in ("userdata", "scratch", "worktrees")
        ]
        self.assertEqual(chown_mock.call_args_list, expected)


if __name__ == "__main__":
    unittest.main()
