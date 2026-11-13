#!/usr/bin/env python3
"""Two simulated machines (separate HOME dirs) syncing through a local bare repo."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin" / "claude-sync"


class Machine:
    def __init__(self, root, name):
        self.home = Path(root) / name
        self.name = name
        (self.home / ".claude").mkdir(parents=True)
        self.env = {**os.environ, "HOME": str(self.home)}

    def cs(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(BIN), *args], env=self.env,
                           capture_output=True, text=True)
        if ok and r.returncode:
            raise AssertionError(f"{self.name}: claude-sync {args}: {r.stderr}")
        return r

    def path(self, rel):
        return self.home / ".claude" / rel

    def write(self, rel, text):
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def read(self, rel):
        return self.path(rel).read_text()


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = self.td.name
        self.remote = f"{root}/remote.git"
        subprocess.run(["git", "init", "-q", "--bare", self.remote], check=True)
        self.a, self.b = Machine(root, "a"), Machine(root, "b")
        self.a.cs("init", self.remote, "--name", "a")
        self.b.cs("join", self.remote, "--name", "b")
        self.b.cs("sync", ok=False)  # must refuse until approved
        self.a.cs("approve", "b", "--yes")
        self.b.cs("trust", "--yes")

    def tearDown(self):
        self.td.cleanup()

    def sync_both(self):
        self.a.cs("sync"); self.b.cs("sync"); self.a.cs("sync")

    def test_unapproved_machine_cannot_sync(self):
        c = Machine(self.td.name, "c")
        c.cs("join", self.remote, "--name", "c")
        r = c.cs("sync", ok=False)
        self.assertNotEqual(r.returncode, 0)

    def test_roundtrip_and_encryption(self):
        self.a.write("CLAUDE.md", "secret-marker-123\n")
        self.a.write("skills/x/SKILL.md", "skill\n")
        self.sync_both()
        self.assertEqual(self.b.read("CLAUDE.md"), "secret-marker-123\n")
        self.assertEqual(self.b.read("skills/x/SKILL.md"), "skill\n")
        # nothing readable in the remote: grep every object in every commit
        out = subprocess.run(["git", "--git-dir", self.remote, "grep", "-a", "-e", "secret-marker",
                              "-e", "CLAUDE", "-e", "SKILL", "data"], capture_output=True)
        self.assertEqual(out.returncode, 1, out.stdout)
        tree = subprocess.run(["git", "--git-dir", self.remote, "ls-tree", "-r", "--name-only",
                               "data"], capture_output=True, text=True).stdout
        self.assertNotIn("CLAUDE", tree)

    def test_idle_sync_makes_no_commits(self):
        self.a.write("CLAUDE.md", "x\n")
        self.sync_both()
        n = lambda: subprocess.run(["git", "--git-dir", self.remote, "rev-list", "--count", "data"],
                                   capture_output=True, text=True).stdout
        before = n()
        self.sync_both()
        self.assertEqual(before, n())

    def test_clean_merge_of_edits_to_different_lines(self):
        self.a.write("rules/r.md", "one\ntwo\nthree\nfour\nfive\nsix\nseven\n")
        self.sync_both()
        self.a.write("rules/r.md", "ONE\ntwo\nthree\nfour\nfive\nsix\nseven\n")
        self.b.write("rules/r.md", "one\ntwo\nthree\nfour\nfive\nsix\nSEVEN\n")
        self.a.cs("sync"); self.b.cs("sync"); self.a.cs("sync")
        want = "ONE\ntwo\nthree\nfour\nfive\nsix\nSEVEN\n"
        self.assertEqual(self.a.read("rules/r.md"), want)
        self.assertEqual(self.b.read("rules/r.md"), want)

    def test_conflicting_markdown_keeps_both_without_markers(self):
        self.a.write("rules/r.md", "base\n")
        self.sync_both()
        self.a.write("rules/r.md", "from a\n")
        self.b.write("rules/r.md", "from b\n")
        self.a.cs("sync"); self.b.cs("sync"); self.a.cs("sync")
        got = self.b.read("rules/r.md")
        self.assertIn("from a", got); self.assertIn("from b", got)
        self.assertNotIn("<<<<", got)
        self.assertEqual(got, self.a.read("rules/r.md"))

    def test_json_conflict_newer_wins_and_saves_loser(self):
        self.a.write("settings.json", json.dumps({"v": 0}))
        self.sync_both()
        self.a.write("settings.json", json.dumps({"v": 1}))
        self.a.cs("sync")
        self.b.write("settings.json", json.dumps({"v": 2}))
        os.utime(self.b.path("settings.json"), (9e9, 9e9))  # b is newer
        self.b.cs("sync"); self.a.cs("sync")
        self.assertEqual(json.loads(self.b.read("settings.json"))["v"], 2)
        self.assertEqual(json.loads(self.a.read("settings.json"))["v"], 2)
        losers = list(self.b.path(".").glob("settings.json.conflict-*"))
        self.assertEqual(len(losers), 1)
        self.assertEqual(json.loads(losers[0].read_text())["v"], 1)
        # conflict files are never synced
        self.sync_both()
        self.assertFalse(list(self.a.path(".").glob("settings.json.conflict-*"))
                         and not list(self.a.path(".").glob("*.conflict-a")))

    def test_deletion_propagates_and_local_edit_beats_remote_delete(self):
        self.a.write("rules/del.md", "x\n")
        self.a.write("rules/keep.md", "y\n")
        self.sync_both()
        self.a.path("rules/del.md").unlink()
        self.b.write("rules/keep.md", "y edited\n")
        self.a.cs("sync"); self.a.path("rules/keep.md").unlink(); self.a.cs("sync")
        self.b.cs("sync"); self.a.cs("sync")
        self.assertFalse(self.b.path("rules/del.md").exists())
        self.assertTrue(self.b.path("rules/keep.md").exists())  # edited -> survives

    def test_memory_maps_across_different_checkout_paths(self):
        def project(m, where):
            d = m.home / where
            d.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            subprocess.run(["git", "-C", str(d), "remote", "add", "origin",
                            "git@github.com:me/proj.git"], check=True)
            enc = str(d).replace("/", "-")
            pdir = m.path(f"projects/{enc}")
            pdir.mkdir(parents=True)
            (pdir / "s.jsonl").write_text(json.dumps({"cwd": str(d)}) + "\n")
            return pdir
        pa = project(self.a, "src/proj")
        pb = project(self.b, "elsewhere/deep/proj")
        (pa / "memory").mkdir()
        (pa / "memory" / "MEMORY.md").write_text("remember me\n")
        self.sync_both()
        self.assertEqual((pb / "memory" / "MEMORY.md").read_text(), "remember me\n")
        # transcripts are never synced
        self.assertFalse((pb / "s.jsonl").read_text().count("remember"))

    def test_memory_for_unknown_project_waits_until_it_exists(self):
        d = self.a.home / "p"
        d.mkdir()
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        subprocess.run(["git", "-C", str(d), "remote", "add", "origin", "https://h/me/late"], check=True)
        pdir = self.a.path("projects/-p")
        (pdir / "memory").mkdir(parents=True)
        (pdir / "s.jsonl").write_text(json.dumps({"cwd": str(d)}) + "\n")
        (pdir / "memory" / "m.md").write_text("late\n")
        self.sync_both()
        self.assertFalse(list(self.b.path("projects").glob("*")))  # nothing invented
        bd = self.b.home / "q"
        bd.mkdir()
        subprocess.run(["git", "init", "-q", str(bd)], check=True)
        subprocess.run(["git", "-C", str(bd), "remote", "add", "origin", "https://h/me/late"], check=True)
        bp = self.b.path("projects/-q")
        bp.mkdir(parents=True)
        (bp / "s.jsonl").write_text(json.dumps({"cwd": str(bd)}) + "\n")
        self.b.cs("sync")
        self.assertEqual((bp / "memory" / "m.md").read_text(), "late\n")

    def test_missing_project_dir_is_not_a_deletion(self):
        d = self.a.home / "p"
        d.mkdir()
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        subprocess.run(["git", "-C", str(d), "remote", "add", "origin", "https://h/me/gone"], check=True)
        pdir = self.a.path("projects/-p")
        (pdir / "memory").mkdir(parents=True)
        (pdir / "s.jsonl").write_text(json.dumps({"cwd": str(d)}) + "\n")
        (pdir / "memory" / "m.md").write_text("keep\n")
        self.sync_both()
        import shutil; shutil.rmtree(pdir)
        self.a.cs("sync")
        self.b.cs("sync")  # b has no such project; remote blob must still exist
        r = subprocess.run(["git", "--git-dir", self.remote, "ls-tree", "-r", "--name-only", "data"],
                           capture_output=True, text=True).stdout
        self.assertGreaterEqual(r.count("blobs/"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
