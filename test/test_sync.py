#!/usr/bin/env python3
"""Two simulated machines (separate HOME dirs) syncing through a local bare repo."""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in the checkout
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fscrypt_util

BIN = Path(__file__).resolve().parent.parent / "bin" / "claude-sync"


def make_project(m, where, remote):
    """A checkout at ~/<where> with `remote`, plus its ~/.claude/projects dir."""
    d = m.home / where
    d.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    subprocess.run(["git", "-C", str(d), "remote", "add", "origin", remote], check=True)
    pdir = m.path("projects/" + str(d).replace("/", "-"))
    pdir.mkdir(parents=True)
    (pdir / "s.jsonl").write_text(json.dumps({"cwd": str(d)}) + "\n")
    return pdir


def remote_blobs(remote):
    out = subprocess.run(["git", "--git-dir", remote, "ls-tree", "-r", "--name-only", "data"],
                         capture_output=True, text=True).stdout
    return out.count("blobs/")


class Machine:
    def __init__(self, root, name):
        self.home = Path(root) / name
        self.name = name
        (self.home / ".claude").mkdir(parents=True)
        self.env = {**os.environ, "HOME": str(self.home), "CLAUDE_SYNC_NO_NOTIFY": "1"}
        self.bin = BIN

    def cs(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(self.bin), *args], env=self.env,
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
    parent = None  # where machine homes live (FscryptTest: an fscrypt-capable mount)

    def setUp(self):
        self.td = tempfile.TemporaryDirectory(dir=self.parent)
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

    def test_daemon_logs_failure_then_recovery(self):
        """A cycle that succeeds after a failure logs it, so the log does not
        end on a failure that is over."""
        import time
        cfg_file = self.a.home / ".config/claude-sync/config.json"
        cfg = json.loads(cfg_file.read_text())
        cfg["interval"] = 1
        cfg_file.write_text(json.dumps(cfg))
        log = self.a.home / ".local/state/claude-sync/log"
        moved = self.remote + ".away"
        os.rename(self.remote, moved)
        d = subprocess.Popen([sys.executable, str(BIN), "daemon"], env=self.a.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            def wait_for(text):
                for _ in range(60):
                    if log.exists() and text in log.read_text():
                        return True
                    time.sleep(0.5)
                return False
            self.assertTrue(wait_for("sync failed"), log.read_text() if log.exists() else "no log")
            os.rename(moved, self.remote)
            self.assertTrue(wait_for("sync recovered"), log.read_text())
            self.assertEqual(log.read_text().splitlines()[-1].split(" ", 2)[2], "sync recovered")
        finally:
            d.terminate()
            d.wait(10)

    def test_unapproved_machine_cannot_sync(self):
        c = Machine(self.td.name, "c")
        c.cs("join", self.remote, "--name", "c")
        r = c.cs("sync", ok=False)
        self.assertNotEqual(r.returncode, 0)

    def test_roundtrip_and_encryption(self):
        self.a.write("CLAUDE.md", "secret-marker-123\n")
        self.a.write("agents/x.md", "skill\n")
        self.sync_both()
        self.assertEqual(self.b.read("CLAUDE.md"), "secret-marker-123\n")
        self.assertEqual(self.b.read("agents/x.md"), "skill\n")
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

    def test_mass_deletion_is_refused_unless_allowed(self):
        for i in range(4):
            self.a.write(f"rules/r{i}.md", f"{i}\n")
        self.a.write("CLAUDE.md", "keep\n")
        self.sync_both()
        n = remote_blobs(self.remote)
        shutil.rmtree(self.a.path("rules"))  # 4 of 5 synced files vanish
        r = self.a.cs("sync", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--allow-mass-delete", r.stderr)
        self.assertEqual(remote_blobs(self.remote), n)
        self.b.cs("sync")
        self.assertEqual(self.b.read("rules/r0.md"), "0\n")
        self.a.cs("sync", "--allow-mass-delete")
        self.b.cs("sync")
        self.assertFalse(self.b.path("rules/r0.md").exists())
        self.assertEqual(self.b.read("CLAUDE.md"), "keep\n")

    def snapshot(self, m):
        """Every file under a machine's home, store and state included, by content."""
        return {str(p.relative_to(m.home)): p.read_bytes()
                for p in sorted(m.home.rglob("*")) if p.is_file() and not p.is_symlink()}

    def remote_head(self):
        return subprocess.run(["git", "--git-dir", self.remote, "rev-parse", "data"],
                              capture_output=True, text=True).stdout

    def dry_lines(self, m, *args):
        out = m.cs("sync", "--dry-run", *args).stdout
        return {" ".join(l.split()[:2]) + " " + l.split()[-1]
                for l in out.splitlines() if l.split() and l.split()[0] in ("pull", "push", "refuse")}, out

    def test_dry_run_lists_both_sides_and_changes_nothing(self):
        self.a.write("CLAUDE.md", "one\n")
        self.a.write("rules/r.md", "keep\n")
        self.a.write("rules/s.md", "keep\n")
        self.sync_both()
        self.a.write("CLAUDE.md", "two\n"); self.a.cs("sync")   # remote change for b
        self.b.write("commands/n.md", "s\n")                # new on b
        self.b.path("rules/r.md").unlink()                      # deleted on b
        before, head = self.snapshot(self.b), self.remote_head()
        lines, out = self.dry_lines(self.b)
        self.assertEqual(lines, {"pull update CLAUDE.md", "push new commands/n.md",
                                 "push delete rules/r.md"}, out)
        self.assertEqual(self.snapshot(self.b), before)
        self.assertEqual(self.remote_head(), head)
        self.b.cs("sync")  # the real cycle does what the dry run said
        self.assertEqual(self.b.read("CLAUDE.md"), "two\n")
        self.a.cs("sync")
        self.assertEqual(self.a.read("commands/n.md"), "s\n")
        self.assertFalse(self.a.path("rules/r.md").exists())

    def test_dry_run_reports_merge_and_mass_delete_refusal(self):
        for i in range(3):
            self.a.write(f"rules/r{i}.md", f"{i}\n")
        self.a.write("CLAUDE.md", "base\n")
        self.sync_both()
        self.a.write("CLAUDE.md", "from a\n"); self.a.cs("sync")
        self.b.write("CLAUDE.md", "from b\n")
        shutil.rmtree(self.b.path("rules"))  # 3 of 4 synced files vanish
        before = self.snapshot(self.b)
        lines, out = self.dry_lines(self.b)
        self.assertIn("pull merge CLAUDE.md", lines, out)
        self.assertIn("push delete rules/r0.md", lines, out)
        self.assertTrue(any(l.startswith("refuse mass-del") for l in lines), out)
        self.assertEqual(self.snapshot(self.b), before)
        self.assertEqual(self.b.read("CLAUDE.md"), "from b\n")  # merge not run, no .conflict file

    def test_dry_run_on_unconfigured_machine_shows_first_push(self):
        c = Machine(self.td.name, "c")
        c.write("CLAUDE.md", "x\n")
        c.write("skills/s/SKILL.md", "s\n")
        c.write("commands/c.md", "c\n")
        c.write("hooks/h.sh", "h\n")              # skills/ and hooks/ are not synced
        c.write("output-styles/s.md", "s\n")
        c.write("reference/r.md", "r\n")
        c.write("auth-recipes/a.md", "a\n")
        for rel in ("plans/p.md", "bin/b", "history.jsonl", "session-colors/green",
                    "settings.json.bak-x", "CLAUDE.md.bak", "voice-decision-pipeline/x.json"):
            c.write(rel, "x\n")                   # per machine, never synced
        c.write("settings.local.json", "{}")       # never synced
        c.write("projects/-p/t.jsonl", "{}\n")     # transcripts never synced
        lines, out = self.dry_lines(c)
        self.assertIn("not configured", out)
        self.assertEqual(lines, {"push new CLAUDE.md", "push new commands/c.md",
                                 "push new output-styles/s.md", "push new reference/r.md",
                                 "push new auth-recipes/a.md"}, out)
        self.assertFalse((c.home / ".config").exists())
        self.assertFalse((c.home / ".local").exists())

    def test_settings_sync_except_machine_local_keys(self):
        a_local = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "a-hook"}]}]},
                   "statusLine": {"type": "command", "command": "a-status"}}
        self.a.write("settings.json", json.dumps({
            "model": "opus", **a_local,
            "sandbox": {"enabled": True, "network": {"allowedDomains": ["a.local"]},
                        "filesystem": {"allowWrite": ["/a"]}, "excludedCommands": ["a *"]}}))
        self.b.write("settings.json", json.dumps({
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "b-hook"}]}]},
            "sandbox": {"network": {"allowedDomains": ["b.local"]}}}))
        self.a.cs("sync"); self.b.cs("sync")
        b = json.loads(self.b.read("settings.json"))
        self.assertEqual(b["model"], "opus")                     # shared keys arrive
        self.assertTrue(b["sandbox"]["enabled"])
        self.assertEqual(b["hooks"]["Stop"][0]["hooks"][0]["command"], "b-hook")  # b's own kept
        self.assertEqual(b["sandbox"]["network"]["allowedDomains"], ["b.local"])
        self.assertNotIn("statusLine", b)                         # a's local keys never arrive
        self.assertNotIn("filesystem", b["sandbox"])
        self.assertNotIn("excludedCommands", b["sandbox"])
        self.b.write("settings.json", json.dumps({**b, "theme": "dark"}))
        self.b.cs("sync"); self.a.cs("sync")
        a = json.loads(self.a.read("settings.json"))
        self.assertEqual(a["theme"], "dark")
        self.assertEqual({k: a[k] for k in a_local}, a_local)     # a's own kept
        self.assertEqual(a["sandbox"]["network"]["allowedDomains"], ["a.local"])
        out = subprocess.run(["git", "--git-dir", self.remote, "grep", "-a", "-e", "a-hook",
                              "-e", "b-hook", "data"], capture_output=True)
        self.assertEqual(out.returncode, 1)

    def test_plugin_records_are_not_synced(self):
        self.a.write("plugins/installed_plugins.json", "{}")
        self.a.write("plugins/known_marketplaces.json", "{}")
        self.a.write("CLAUDE.md", "x\n")
        self.sync_both()
        self.assertEqual(self.b.read("CLAUDE.md"), "x\n")
        self.assertFalse(self.b.path("plugins").exists())

    def _mods_settings(self, tools):
        return {"extraKnownMarketplaces": {
                    "gsd-plugin": {"source": {"source": "github", "repo": "x/gsd-plugin"}},
                    "id-notes": {"source": {"source": "directory", "path": f"{tools}/id-notes"}}},
                "enabledPlugins": {"gsd@gsd-plugin": True, "id-notes@id-notes": True}}

    def test_mods_from_a_local_marketplace_stay_on_each_machine(self):
        self.a.write("settings.json", json.dumps({"model": "opus", **self._mods_settings("/a/tools")}))
        self.a.write("plugins/known_marketplaces.json", json.dumps(
            {"dev": {"source": {"source": "file", "path": "/a/dev/marketplace.json"}}}))
        s = json.loads(self.a.read("settings.json"))
        s["enabledPlugins"]["devmod@dev"] = True         # marketplace known only to Claude Code
        self.a.write("settings.json", json.dumps(s))
        self.b.write("settings.json", json.dumps({"extraKnownMarketplaces": {
            "id-notes": {"source": {"source": "directory", "path": "/b/tools/id-notes"}}},
            "enabledPlugins": {"id-notes@id-notes": False}}))
        self.a.cs("sync"); self.b.cs("sync")
        b = json.loads(self.b.read("settings.json"))
        self.assertEqual(b["model"], "opus")
        self.assertEqual(b["extraKnownMarketplaces"], {         # GitHub arrives, b's own mod kept
            "gsd-plugin": {"source": {"source": "github", "repo": "x/gsd-plugin"}},
            "id-notes": {"source": {"source": "directory", "path": "/b/tools/id-notes"}}})
        self.assertEqual(b["enabledPlugins"], {"gsd@gsd-plugin": True, "id-notes@id-notes": False})
        b["theme"] = "dark"
        self.b.write("settings.json", json.dumps(b))
        self.b.cs("sync"); self.a.cs("sync")
        a = json.loads(self.a.read("settings.json"))
        self.assertEqual(a["theme"], "dark")
        self.assertEqual(a["extraKnownMarketplaces"]["id-notes"]["source"]["path"],
                         "/a/tools/id-notes")                  # a's own mod kept
        self.assertEqual(a["enabledPlugins"], {"gsd@gsd-plugin": True,
                                               "id-notes@id-notes": True, "devmod@dev": True})

    def test_mod_entries_pushed_by_an_older_version_are_not_applied(self):
        old = Path(self.td.name) / "claude-sync-old"  # a version that synced them
        old.write_text(BIN.read_text().replace(
            'LOCAL_MARKETPLACE_SOURCES = {"directory", "file"}', "LOCAL_MARKETPLACE_SOURCES = set()"))
        self.a.bin = old
        self.a.write("settings.json", json.dumps(self._mods_settings("/a/tools")))
        self.b.write("settings.json", json.dumps({"model": "opus"}))
        self.a.cs("sync"); self.b.cs("sync")
        b = json.loads(self.b.read("settings.json"))
        self.assertEqual(b["extraKnownMarketplaces"], {
            "gsd-plugin": {"source": {"source": "github", "repo": "x/gsd-plugin"}}})
        self.assertEqual(b["enabledPlugins"], {"gsd@gsd-plugin": True})

    def test_memory_without_transcripts_is_matched_by_its_folder_name(self):
        def clone(m, where):
            d = m.home / where
            d.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            subprocess.run(["git", "-C", str(d), "remote", "add", "origin",
                            "git@bitbucket.org:me/some-api.git"], check=True)
            return d
        da = clone(self.a, "dev/team_app-x/some-api")  # "_" and "-" both become "-"
        pa = self.a.path("projects/" + re.sub(r"[^A-Za-z0-9]", "-", str(da)))
        (pa / "memory").mkdir(parents=True)                    # no transcript in it
        (pa / "memory" / "m.md").write_text("from a\n")
        db = clone(self.b, "repos/some-api")
        pb = self.b.path("projects/" + re.sub(r"[^A-Za-z0-9]", "-", str(db)))
        pb.mkdir(parents=True)
        (pb / "s.jsonl").write_text(json.dumps({"cwd": str(db)}) + "\n")
        self.sync_both()
        self.assertEqual((pb / "memory" / "m.md").read_text(), "from a\n")

    def test_skills_and_hooks_from_an_older_version_are_left_alone(self):
        old = Path(self.td.name) / "claude-sync-old"  # a version that still synced them
        old.write_text(BIN.read_text().replace(
            'INCLUDE_DIRS = ["rules", "agents", "commands", "output-styles", "reference", "auth-recipes"]',
            'INCLUDE_DIRS = ["rules", "skills", "agents", "commands", "hooks"]'))
        self.a.bin = old
        self.a.write("CLAUDE.md", "x\n")
        self.a.write("skills/k/SKILL.md", "k\n")
        self.a.write("hooks/h.sh", "h\n")
        self.a.cs("sync")
        n = remote_blobs(self.remote)
        self.b.cs("sync")
        self.assertEqual(self.b.read("CLAUDE.md"), "x\n")
        self.assertFalse(self.b.path("skills/k").exists())   # not applied
        self.assertFalse(self.b.path("hooks/h.sh").exists())
        self.a.bin = BIN                                     # a upgrades
        self.a.cs("sync"); self.b.cs("sync")
        self.assertEqual(remote_blobs(self.remote), n)       # not deleted from the store
        self.assertEqual(self.a.read("skills/k/SKILL.md"), "k\n")
        self.a.write("skills/k/SKILL.md", "k2\n")            # later edits are not pushed
        before = subprocess.run(["git", "--git-dir", self.remote, "rev-parse", "data"],
                                capture_output=True, text=True).stdout
        self.a.cs("sync")
        self.assertEqual(before, subprocess.run(["git", "--git-dir", self.remote, "rev-parse",
                                                 "data"], capture_output=True, text=True).stdout)


def _fscrypt_mount():
    """Mount a small ext4 image with the encrypt feature (needs root + loop devices)."""
    if sys.platform != "linux" or os.geteuid() != 0 or not shutil.which("mkfs.ext4"):
        return None, None
    td = tempfile.mkdtemp()
    img, mnt = f"{td}/fs.img", f"{td}/mnt"
    os.mkdir(mnt)
    try:
        subprocess.run(["truncate", "-s", "64M", img], check=True)
        subprocess.run(["mkfs.ext4", "-q", "-O", "encrypt", img], check=True, capture_output=True)
        subprocess.run(["mount", "-o", "loop", img, mnt], check=True, capture_output=True)
        probe = os.urandom(64)
        fscrypt_util.remove_key(mnt, fscrypt_util.add_key(mnt, probe))
    except (subprocess.CalledProcessError, OSError):
        subprocess.run(["umount", mnt], capture_output=True)
        shutil.rmtree(td, ignore_errors=True)
        return None, None
    return td, mnt

    def test_edit_through_a_login_syncs(self):
        """A file edited through a login's link is the shared file, and syncs."""
        self.a.write("CLAUDE.md", "one\n")
        self.a.cs("login", "add", "x", "--no-login")
        (self.a.home / ".claude-x" / "CLAUDE.md").write_text("two\n")
        (self.a.home / ".claude-x" / "rules" / "r.md").write_text("rule\n")
        (self.a.home / ".claude-x" / "history.jsonl").write_text("own\n")
        self.sync_both()
        self.assertEqual(self.b.read("CLAUDE.md"), "two\n")
        self.assertEqual(self.b.read("rules/r.md"), "rule\n")
        self.assertFalse(self.b.path("history.jsonl").exists())
        self.assertTrue((self.a.home / ".claude-x" / "CLAUDE.md").is_symlink())

    def test_login_made_before_join_sees_synced_files(self):
        """On a new machine, a login made before the first sync links the
        synced files, which appear through the links once they arrive."""
        self.a.write("settings.json", '{"model": "m"}')
        self.a.write("rules/r.md", "rule\n")
        self.a.cs("sync")
        c = Machine(self.td.name, "c")
        shutil.rmtree(c.home / ".claude")
        c.cs("login", "add", "x", "--no-login")
        c.cs("join", self.remote, "--name", "c")
        self.a.cs("approve", "c", "--yes")
        self.b.cs("trust", "--yes")
        c.cs("trust", "--yes")
        c.cs("sync")
        lx = c.home / ".claude-x"
        self.assertEqual(json.loads((lx / "settings.json").read_text()), {"model": "m"})
        self.assertEqual((lx / "rules" / "r.md").read_text(), "rule\n")


class FscryptTest(SyncTest):
    """Real fscrypt: directories locked by removing their key from the filesystem.
    Re-runs every SyncTest case on the mount as well."""

    @classmethod
    def setUpClass(cls):
        cls.ftd, cls.parent = _fscrypt_mount()
        if not cls.parent:
            raise unittest.SkipTest("needs root, loop devices and ext4 with fscrypt")

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["umount", cls.parent], capture_output=True)
        shutil.rmtree(cls.ftd, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.raw = os.urandom(64)
        self.key = fscrypt_util.add_key(self.parent, self.raw)

    def encrypt(self, d):
        d.mkdir(parents=True)
        fscrypt_util.set_policy(str(d), self.key)

    def lock(self):
        fscrypt_util.remove_key(self.parent, self.key)

    def unlock(self):
        fscrypt_util.add_key(self.parent, self.raw)

    def memory_pair(self, encrypt):
        """Project 'proj' on both machines with a synced MEMORY.md; on a, `encrypt`
        is 'memory' (only the memory dir) or 'project' (transcripts + memory)."""
        remote = "git@github.com:me/proj.git"
        if encrypt == "project":
            d = self.a.home / "src/proj"
            d.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            subprocess.run(["git", "-C", str(d), "remote", "add", "origin", remote], check=True)
            pa = self.a.path("projects/" + str(d).replace("/", "-"))
            self.encrypt(pa)
            (pa / "s.jsonl").write_text(json.dumps({"cwd": str(d)}) + "\n")
            (pa / "memory").mkdir()
        else:
            pa = make_project(self.a, "src/proj", remote)
            self.encrypt(pa / "memory")
        pb = make_project(self.b, "elsewhere/proj", remote)
        (pa / "memory" / "MEMORY.md").write_text("remember\n")
        (pa / "memory" / "other.md").write_text("other\n")
        self.sync_both()
        self.assertEqual((pb / "memory" / "MEMORY.md").read_text(), "remember\n")
        return pa, pb

    def check_locked_memory_survives(self, encrypt):
        pa, pb = self.memory_pair(encrypt)
        n = remote_blobs(self.remote)
        self.lock()
        self.assertFalse((pa / "memory" / "MEMORY.md").exists())  # really locked
        self.a.cs("sync")
        self.assertEqual(remote_blobs(self.remote), n)  # nothing deleted remotely
        # remote edit + remote delete arrive while a is locked: deferred, no errors
        (pb / "memory" / "MEMORY.md").write_text("edited on b\n")
        (pb / "memory" / "other.md").unlink()
        self.b.cs("sync")
        self.a.cs("sync")
        self.assertIn("locked (fscrypt)", self.a.cs("status").stdout)
        self.unlock()
        self.a.cs("sync")
        self.assertEqual((pa / "memory" / "MEMORY.md").read_text(), "edited on b\n")
        self.assertFalse((pa / "memory" / "other.md").exists())
        self.b.cs("sync")
        self.assertEqual((pb / "memory" / "MEMORY.md").read_text(), "edited on b\n")
        self.assertFalse((pb / "memory" / "other.md").exists())

    def test_locked_memory_dir_is_not_a_deletion(self):
        self.check_locked_memory_survives("memory")

    def test_locked_project_dir_is_not_a_deletion(self):
        self.check_locked_memory_survives("project")

    def test_locked_include_dir_is_not_a_deletion(self):
        self.encrypt(self.a.path("rules"))
        self.a.write("rules/r.md", "rule\n")
        self.sync_both()
        self.lock()
        self.a.cs("sync")
        self.b.cs("sync")
        self.assertEqual(self.b.read("rules/r.md"), "rule\n")
        self.b.write("rules/new.md", "new\n")
        self.b.cs("sync"); self.a.cs("sync")
        self.unlock()
        self.a.cs("sync")
        self.assertEqual(self.a.read("rules/new.md"), "new\n")

    def test_locked_claude_dir_aborts_sync(self):
        self.td2 = tempfile.TemporaryDirectory(dir=self.parent)
        c = Machine(self.td2.name, "c")
        shutil.rmtree(c.home / ".claude")
        self.encrypt(c.home / ".claude")
        c.write("CLAUDE.md", "c\n")
        c.cs("join", self.remote, "--name", "c")
        self.a.cs("approve", "c", "--yes")
        self.b.cs("trust", "--yes")
        c.cs("trust", "--yes")
        c.cs("sync"); self.a.cs("sync")
        self.assertEqual(self.a.read("CLAUDE.md"), "c\n")
        self.lock()
        r = c.cs("sync", ok=False)
        self.assertIn("locked", r.stderr)
        self.a.cs("sync")
        self.assertEqual(self.a.read("CLAUDE.md"), "c\n")
        self.unlock()
        self.td2.cleanup()

    def test_login_folder_encrypted_like_claude_dir(self):
        self.td2 = tempfile.TemporaryDirectory(dir=self.parent)
        c = Machine(self.td2.name, "c")
        shutil.rmtree(c.home / ".claude")
        self.encrypt(c.home / ".claude")
        c.write("history.jsonl", "secret\n")
        c.write(".credentials.json", "{}")
        c.write("CLAUDE.md", "shared\n")
        c.cs("login", "migrate", "x")
        lx = c.home / ".claude-x"
        self.assertEqual((lx / "history.jsonl").read_text(), "secret\n")
        self.assertEqual((lx / "CLAUDE.md").read_text(), "shared\n")
        new = lx / "new-file"
        new.write_text("written after the move\n")
        self.lock()
        self.assertFalse(new.exists())  # encrypted: its name is hidden once locked
        r = c.cs("login", "add", "y", "--no-login", ok=False)
        self.assertIn("locked", r.stderr)
        self.unlock()
        c.cs("login", "add", "y", "--no-login")
        self.td2.cleanup()


FAKE_CLAUDE = """#!/bin/sh
echo "dir=$CLAUDE_CONFIG_DIR gh=${GH_CONFIG_DIR:-} bin=$0"
for x in "$@"; do echo "arg=$x"; done
"""


class LoginTest(unittest.TestCase):
    """`claude-sync login`: one HOME, no sync set up (logins do not need it)."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.m = Machine(self.td.name, "m")
        self.h = self.m.home
        fake = Path(self.td.name) / "fakebin"
        fake.mkdir()
        (fake / "claude").write_text(FAKE_CLAUDE)
        (fake / "claude").chmod(0o755)
        self.fake = fake / "claude"
        self.m.env["PATH"] = f"{self.h}/.local/bin:{fake}:" + os.environ["PATH"]

    def tearDown(self):
        self.td.cleanup()

    def login(self, *args, ok=True):
        return self.m.cs("login", *args, ok=ok)

    def run_launcher(self, name, *args):
        return subprocess.run([str(self.h / ".local/bin" / f"claude-{name}"), *args],
                              env=self.m.env, capture_output=True, text=True).stdout.splitlines()

    def guard(self, cmd, env=None):
        e = {**self.m.env, **(env or {})}
        return subprocess.run(["bash", "-c", f". ~/.bashrc; {cmd}"], env=e,
                              capture_output=True, text=True)

    def test_add_on_new_machine(self):
        shutil.rmtree(self.h / ".claude")
        r = self.login("add", "a", "--no-login")
        self.assertIn("claude-a auth login", r.stdout)
        la = self.h / ".claude-a"
        self.assertEqual(la.stat().st_mode & 0o777, 0o700)
        for n in ("settings.json", "CLAUDE.md", "rules", "projects", "plugins", "login-settings"):
            self.assertEqual(os.readlink(la / n), str(self.h / ".claude" / n), n)
        self.assertTrue((self.h / ".claude/rules").is_dir())
        self.assertFalse((self.h / ".claude/settings.json").exists())  # linked ahead of sync
        self.assertFalse(os.path.lexists(la / ".credentials.json"))
        self.assertTrue(os.access(self.h / ".local/bin/claude-a", os.X_OK))
        self.login("add", "b", "--no-login")
        self.login("add", "b", "--no-login")  # re-running is safe
        self.assertEqual((self.h / ".bashrc").read_text().count("# claude-sync logins"), 1)
        self.assertEqual(self.login("list").stdout.count("\n"), 2)

    def test_add_refuses_a_path_in_the_way(self):
        self.m.write("rules/r.md", "shared\n")
        la = self.h / ".claude-a"
        (la / "rules").mkdir(parents=True)
        r = self.login("add", "a", "--no-login", ok=False)
        self.assertIn("in the way", r.stderr)
        self.assertIn("rules", r.stderr)
        self.assertFalse(os.path.lexists(la / "CLAUDE.md"))
        self.assertFalse((self.h / ".local/bin/claude-a").exists())
        self.assertEqual(self.login("list").stdout, "")

    def test_add_refuses_bad_names_and_foreign_launchers(self):
        for bad in ("sync", "A", "../x", "-x"):
            self.assertNotEqual(self.login("add", bad, "--no-login", ok=False).returncode, 0, bad)
        (self.h / ".local/bin").mkdir(parents=True)
        (self.h / ".local/bin/claude-a").write_text("#!/bin/sh\n")
        r = self.login("add", "a", "--no-login", ok=False)
        self.assertIn("not written by claude-sync", r.stderr)

    def test_launcher_flags_env_and_wrapper(self):
        self.login("add", "a", "--no-login", "--env", "GH_CONFIG_DIR=~/.config/gh-a")
        out = self.run_launcher("a", "-p", "hi")
        self.assertEqual(out[0], f"dir={self.h}/.claude-a gh={self.h}/.config/gh-a bin={self.fake}")
        self.assertEqual(out[1:], ["arg=-p", "arg=hi"])
        ls = self.h / ".claude/login-settings"
        (ls / "a.json").write_text("{}")
        (ls / "a.md").write_text("text\n")
        self.assertEqual(self.run_launcher("a", "-p", "hi")[1:],
                         [f"arg=--settings", f"arg={ls}/a.json",
                          "arg=--append-system-prompt-file", f"arg={ls}/a.md", "arg=-p", "arg=hi"])
        self.assertEqual(self.run_launcher("a", "plugin", "list")[1:], ["arg=plugin", "arg=list"])
        self.assertEqual(self.run_launcher("a", "remote-control", "--name", "r")[1:],
                         ["arg=remote-control", "arg=--settings", f"arg={ls}/a.json",
                          "arg=--name", "arg=r"])
        other = Path(self.td.name) / "vscode" / "claude"  # VS Code's claudeProcessWrapper
        other.parent.mkdir()
        other.write_text(FAKE_CLAUDE)
        other.chmod(0o755)
        out = self.run_launcher("a", str(other), "--x")
        self.assertTrue(out[0].endswith(f"bin={other}"), out)
        self.assertEqual(out[-1], "arg=--x")

    def test_guard_refuses_claude_with_no_login(self):
        self.login("add", "a", "--no-login")
        r = self.guard("claude -p hi")
        self.assertEqual(r.returncode, 1)
        self.assertIn("claude-a", r.stderr)
        self.assertIn("arg=list", self.guard("claude plugin list").stdout)
        self.assertIn("arg=hi", self.guard("claude -p hi",
                                           {"CLAUDE_CONFIG_DIR": str(self.h / ".claude-a")}).stdout)
        self.assertIn("arg=hi", self.guard("claude-a -p hi").stdout)
        self.login("remove", "a")
        self.assertIn("arg=hi", self.guard("claude -p hi").stdout)  # no logins, no guard

    def make_single_login(self):
        self.m.write(".credentials.json", '{"t": 1}')
        self.m.write("history.jsonl", "h\n")
        self.m.write("sessions/1.json", "{}")
        self.m.write("policy-limits.json", "{}")
        self.m.write("CLAUDE.md", "mine\n")
        self.m.write("rules/r.md", "r\n")
        self.m.write("projects/-p/s.jsonl", "{}\n")
        self.m.write("skills/s/SKILL.md", "s\n")
        (self.h / ".claude.json").write_text('{"userID": "u"}')

    def test_migrate(self):
        self.make_single_login()
        before = sorted(p.name for p in (self.h / ".claude").iterdir())
        r = self.login("migrate", "a", "--dry-run")
        self.assertIn(f"would move {self.h}/.claude/.credentials.json", r.stdout)
        self.assertIn("would link", r.stdout)
        self.assertEqual(sorted(p.name for p in (self.h / ".claude").iterdir()), before)
        self.assertFalse((self.h / ".claude-a").exists())
        self.login("migrate", "a")
        la, sh = self.h / ".claude-a", self.h / ".claude"
        for n in (".credentials.json", "history.jsonl", "sessions", "policy-limits.json", ".claude.json"):
            self.assertTrue((la / n).exists() and not (la / n).is_symlink(), n)
            self.assertFalse(os.path.lexists(sh / n), n)
        self.assertFalse((self.h / ".claude.json").exists())
        for n in ("CLAUDE.md", "rules", "projects", "skills"):
            self.assertTrue((la / n).is_symlink(), n)
        self.assertEqual((la / "CLAUDE.md").read_text(), "mine\n")
        self.assertEqual(json.loads((la / ".claude.json").read_text()), {"userID": "u"})
        backups = list((self.h / ".local/state/claude-sync/backups").iterdir())
        self.assertEqual(len(backups), 1)
        import tarfile
        with tarfile.open(backups[0]) as t:
            names = t.getnames()
        self.assertIn(".claude/.credentials.json", names)
        self.assertIn(".claude.json", names)
        self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600)
        r = self.login("migrate", "b", ok=False)  # ~/.claude is no longer a login
        self.assertNotIn("Traceback", r.stderr)

    def test_migrate_refuses_when_login_folder_has_own_files(self):
        self.make_single_login()
        (self.h / ".claude-a").mkdir()
        (self.h / ".claude-a/history.jsonl").write_text("other\n")
        r = self.login("migrate", "a", ok=False)
        self.assertIn("already in the login folder", r.stderr)
        self.assertTrue((self.h / ".claude/.credentials.json").exists())

    def test_check_links_new_entries_and_reports_others(self):
        self.m.write("CLAUDE.md", "c\n")
        self.login("add", "a", "--no-login")
        la = self.h / ".claude-a"
        self.m.write("output-styles/o.md", "o\n")
        self.m.write("newthing/x", "x\n")
        self.m.write("login-settings/shared.txt", "# package folders\nnewthing\n")
        (la / "CLAUDE.md").unlink()
        (la / "CLAUDE.md").write_text("c\n")  # replaced by a copy: re-linked
        self.login("check")
        self.assertTrue((la / "newthing").is_symlink())
        self.assertTrue((la / "CLAUDE.md").is_symlink())
        (la / "CLAUDE.md").unlink()
        (la / "CLAUDE.md").write_text("different\n")
        r = self.login("check", ok=False)
        self.assertIn(f"{la}/CLAUDE.md is a file", r.stdout)
        self.assertEqual((la / "CLAUDE.md").read_text(), "different\n")  # not touched
        r = self.login("check", "--dry-run", ok=False)
        self.assertEqual(r.returncode, 1)

    def test_unlisted_entries_are_reported_not_linked(self):
        self.m.write("CLAUDE.md", "c\n")
        self.m.write("pkg-a/x", "x\n")
        self.m.write("pkg-b/x", "x\n")
        self.m.write("unknown.json", "{}")
        self.m.write("settings.json.bak-pkg", "{}")
        self.m.write("CLAUDE.md.bak", "old\n")
        self.m.write("login-settings/shared.txt", "pkg-*  # packages\nhistory.jsonl\n")
        self.m.write("history.jsonl", "h\n")
        r = self.login("add", "a", "--no-login", ok=False)
        la = self.h / ".claude-a"
        self.assertIn(f"{self.h}/.claude/unknown.json is on no list", r.stdout)
        self.assertTrue((la / "pkg-a").is_symlink())
        self.assertTrue((la / "pkg-b").is_symlink())
        self.assertTrue((la / "CLAUDE.md").is_symlink())
        for d in ("bin", "dev-mods"):  # built in, made empty when missing
            self.assertTrue((la / d).is_symlink(), d)
            self.assertTrue((self.h / ".claude" / d).is_dir(), d)
        self.assertFalse(os.path.lexists(la / "unknown.json"))
        for b in ("settings.json.bak-pkg", "CLAUDE.md.bak"):  # backups: skipped, not reported
            self.assertFalse(os.path.lexists(la / b), b)
            self.assertNotIn(b, r.stdout)
        self.assertFalse(os.path.lexists(la / "history.jsonl"))  # a login's own wins over the list
        r = self.login("check", ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown.json is on no list", r.stdout)
        (self.h / ".claude/login-settings/shared.txt").write_text("pkg-*\nunknown.json\n")
        self.login("check")
        self.assertTrue((la / "unknown.json").is_symlink())

    @unittest.skipUnless(sys.platform == "linux", "elsewhere any running claude counts, the real one included")
    def test_migrate_with_claude_running(self):
        self.make_single_login()
        fake = subprocess.Popen(["bash", "-c", "exec -a claude sleep 60"],
                                env={**self.m.env, "CLAUDE_CONFIG_DIR": str(self.h / ".claude")})
        try:
            r = self.login("migrate", "a", "--dry-run")
            lines = r.stdout.splitlines()
            self.assertTrue(lines[0].startswith("warning: Claude Code is running"), lines[:2])
            self.assertIn(str(fake.pid), lines[0])
            self.assertIn(f"would move {self.h}/.claude/.credentials.json", r.stdout)
            r = self.login("migrate", "a", ok=False)
            self.assertIn("quit it first", r.stderr)
            self.assertTrue((self.h / ".claude/.credentials.json").exists())
            self.assertFalse((self.h / ".claude-a").exists())
        finally:
            fake.kill()
            fake.wait()

    def test_migrate_dry_run_names_unlisted_entries(self):
        self.make_single_login()
        self.m.write("leftover/x", "x\n")
        r = self.login("migrate", "a", "--dry-run")
        self.assertIn(f"would not link: {self.h}/.claude/leftover is on no list", r.stdout)
        self.assertNotIn("would link " + str(self.h / ".claude-a/leftover"), r.stdout)

    def test_check_rewrites_plugin_paths(self):
        self.login("add", "a", "--no-login")
        la, sh = self.h / ".claude-a", self.h / ".claude"
        rec = {"version": 2, "plugins": {"p@m": [
            {"scope": "user", "installPath": f"{la}/plugins/cache/m/p/1.0"}]}}
        (sh / "plugins/installed_plugins.json").write_text(json.dumps(rec))
        (sh / "plugins/known_marketplaces.json").write_text(json.dumps(
            {"m": {"installLocation": f"{la}/plugins/marketplaces/m", "source": {"source": "github"}}}))
        self.login("check")
        got = json.loads((sh / "plugins/installed_plugins.json").read_text())
        self.assertEqual(got["plugins"]["p@m"][0]["installPath"], f"{sh}/plugins/cache/m/p/1.0")
        got = json.loads((sh / "plugins/known_marketplaces.json").read_text())
        self.assertEqual(got["m"]["installLocation"], f"{sh}/plugins/marketplaces/m")

    def test_remove(self):
        self.m.write("CLAUDE.md", "c\n")
        self.login("add", "a", "--no-login")
        self.login("add", "b", "--no-login")
        la = self.h / ".claude-a"
        (la / ".credentials.json").write_text("{}")
        (self.h / ".claude/plugins/installed_plugins.json").write_text(json.dumps(
            {"plugins": {"p@m": [{"installPath": f"{la}/plugins/cache/p"}]}}))
        r = self.login("remove", "a")  # not confirmed: own files kept
        self.assertIn("kept", r.stdout)
        self.assertEqual([p.name for p in la.iterdir()], [".credentials.json"])
        self.assertFalse((self.h / ".local/bin/claude-a").exists())
        self.assertEqual((self.h / ".claude/CLAUDE.md").read_text(), "c\n")
        self.assertIn(f"{self.h}/.claude/plugins/cache/p",
                      (self.h / ".claude/plugins/installed_plugins.json").read_text())
        self.assertNotIn("claude-a", (self.h / ".config/claude-sync/logins.sh").read_text())
        self.login("remove", "b", "--yes")
        self.assertFalse((self.h / ".claude-b").exists())
        self.assertEqual(self.login("remove", "b", ok=False).returncode, 1)


@unittest.skipUnless(sys.platform == "linux", "systemd user environment is Linux only")
class ServiceEnvTest(SyncTest):
    """The daemon as a user service runs it: a bare PATH, no prompts, nobody
    watching. Each fault has to end in a log line and in `status`."""

    def set_cfg(self, m, **kw):
        f = m.home / ".config/claude-sync/config.json"
        cfg = json.loads(f.read_text())
        cfg.update(kw)
        f.write_text(json.dumps(cfg))

    def log_of(self, m):
        f = m.home / ".local/state/claude-sync/log"
        return f.read_text() if f.exists() else ""

    def daemon(self, m, env=None):
        d = subprocess.Popen([sys.executable, str(BIN), "daemon"], env=env or m.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (d.terminate(), d.wait(10)))
        return d

    def wait_log(self, m, text, tries=60):
        import time
        for _ in range(tries):
            if text in self.log_of(m):
                return True
            time.sleep(0.5)
        self.fail(f"no {text!r} in log:\n{self.log_of(m)}")

    def bare_path(self):
        """A service's PATH: has git, lacks age. Skips where age is there too."""
        bare = "/usr/bin:/bin"
        if shutil.which("git", path=bare) is None or shutil.which("age", path=bare):
            self.skipTest("needs git and no age in /usr/bin:/bin")
        for d in ("/opt/homebrew/bin", "/usr/local/bin"):
            if os.access(f"{d}/age", os.X_OK):
                self.skipTest(f"age in {d}, which claude-sync searches")
        return bare

    def test_age_in_local_bin_found_with_a_bare_path(self):
        env = {**self.a.env, "PATH": self.bare_path()}
        lb = self.a.home / ".local/bin"
        lb.mkdir(parents=True, exist_ok=True)
        for t in ("age", "age-keygen"):
            (lb / t).symlink_to(shutil.which(t))
        self.a.write("CLAUDE.md", "from a bare PATH\n")
        r = subprocess.run([sys.executable, str(BIN), "sync"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.b.cs("sync")
        self.assertEqual(self.b.read("CLAUDE.md"), "from a bare PATH\n")

    def test_missing_age_is_named_in_log_and_status(self):
        env = {**self.a.env, "PATH": self.bare_path()}
        self.set_cfg(self.a, interval=1)
        self.daemon(self.a, env)
        self.wait_log(self.a, "age not found on PATH")
        st = self.a.cs("status").stdout
        self.assertIn("failing since", st)
        self.assertIn("age not found on PATH", st)

    def test_install_writes_the_tools_path_into_the_service(self):
        shim = Path(self.td.name) / "session-shims"
        shim.mkdir()
        env = {**self.a.env, "PATH": f"{shim}:{os.environ['PATH']}"}
        r = subprocess.run([sys.executable, str(BIN), "install"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        unit = (self.a.home / "Library/LaunchAgents/com.claude-sync.plist" if sys.platform == "darwin"
                else self.a.home / ".config/systemd/user/claude-sync.service").read_text()
        m = re.search(r'Environment="PATH=([^"]*)"', unit) or \
            re.search(r"<key>PATH</key><string>([^<]*)</string>", unit)
        self.assertTrue(m, unit)
        dirs = m.group(1).split(":")
        for t in ("git", "age", "age-keygen"):
            self.assertIn(str(Path(shutil.which(t)).parent), dirs, (t, r.stdout))
        self.assertNotIn(str(shim), dirs)
        self.assertIn("/usr/bin", dirs)

    def test_hung_fetch_times_out(self):
        hang = Path(self.td.name) / "hang-ssh"
        hang.write_text("#!/bin/sh\nexec sleep 20\n")
        hang.chmod(0o755)
        store = self.a.home / ".local/state/claude-sync/store"
        subprocess.run(["git", "-C", str(store), "remote", "set-url", "origin", "nohost:x.git"], check=True)
        self.set_cfg(self.a, interval=1, net_timeout=2)
        self.daemon(self.a, {**self.a.env, "GIT_SSH_COMMAND": str(hang)})
        self.wait_log(self.a, "git fetch timed out after 2s")

    def test_held_lock_times_out_naming_the_holder(self):
        import fcntl
        lockf = open(self.a.home / ".local/state/claude-sync/lock", "w")
        self.addCleanup(lockf.close)
        fcntl.flock(lockf, fcntl.LOCK_EX)
        lockf.write("424242")
        lockf.flush()
        self.set_cfg(self.a, interval=1, lock_timeout=1)
        self.daemon(self.a)
        self.wait_log(self.a, "(pid 424242) has held the lock")

    def test_long_failure_is_reported_once(self):
        self.set_cfg(self.a, interval=1, stale_after=2)
        os.rename(self.remote, self.remote + ".away")
        self.addCleanup(lambda: os.path.exists(self.remote + ".away")
                        and os.rename(self.remote + ".away", self.remote))
        self.daemon(self.a)
        self.wait_log(self.a, "no successful sync since")
        import time
        time.sleep(4)
        self.assertEqual(self.log_of(self.a).count("no successful sync since"), 1, self.log_of(self.a))

    def test_status_shows_last_sync_then_failure(self):
        self.a.cs("sync")
        st = self.a.cs("status").stdout
        self.assertRegex(st, r"last synced: \d{4}-\d\d-\d\d .* ago\)")
        self.assertNotIn("failing since", st)
        os.rename(self.remote, self.remote + ".away")
        self.a.cs("sync", ok=False)
        st = self.a.cs("status").stdout
        self.assertIn("failing since", st)
        self.assertRegex(st, r"service: \S")

    def broken_login(self):
        """Login x with a plugin path recorded through it and its CLAUDE.md
        link removed: two things for a repair to fix."""
        self.a.cs("login", "add", "x", "--no-login")
        lx, sh = self.a.home / ".claude-x", self.a.home / ".claude"
        rec = sh / "plugins/installed_plugins.json"
        rec.parent.mkdir(parents=True, exist_ok=True)
        rec.write_text(json.dumps({"version": 2, "plugins": {"p@m": [
            {"scope": "user", "installPath": f"{lx}/plugins/cache/m/p/1.0"}]}}))
        (lx / "rules").unlink()
        return lx, sh, rec

    def test_status_reports_login_repairs_and_changes_nothing(self):
        self.a.cs("sync")
        lx, sh, rec = self.broken_login()
        before = rec.read_text()
        st = self.a.cs("status").stdout
        self.assertIn(f"would rewrite plugin paths through a login in {rec}", st)
        self.assertIn(f"would link {lx / 'rules'}", st)
        self.assertEqual(rec.read_text(), before)
        self.assertFalse(os.path.lexists(lx / "rules"))

    def test_daemon_repairs_logins_and_logs_it(self):
        lx, sh, rec = self.broken_login()
        self.set_cfg(self.a, interval=1)
        self.daemon(self.a)
        self.wait_log(self.a, f"login repair: rewrote plugin paths through a login in {rec}")
        self.wait_log(self.a, f"login repair: linked {lx / 'rules'}")
        self.assertIn(f"{sh}/plugins/cache/m/p/1.0", rec.read_text())
        self.assertTrue((lx / "rules").is_symlink())
        import time
        time.sleep(3)  # later cycles find nothing to repair and log nothing more
        self.assertEqual(self.log_of(self.a).count("login repair: rewrote"), 1, self.log_of(self.a))


class SshAgentTest(unittest.TestCase):
    """The daemon picks up SSH_AUTH_SOCK that systemd gained after it started."""

    def setUp(self):
        from importlib.machinery import SourceFileLoader
        import importlib.util
        loader = SourceFileLoader("claude_sync", str(BIN))
        spec = importlib.util.spec_from_loader("claude_sync", loader)
        self.cs = importlib.util.module_from_spec(spec)
        loader.exec_module(self.cs)
        self.td = tempfile.TemporaryDirectory()
        self.sock = Path(self.td.name) / "agent.sock"
        self.sock.touch()
        bindir = Path(self.td.name) / "bin"
        bindir.mkdir()
        fake = bindir / "systemctl"
        fake.write_text(f"#!/bin/sh\necho PATH=/usr/bin\necho SSH_AUTH_SOCK={self.sock}\n")
        fake.chmod(0o755)
        self.saved = {k: os.environ.get(k) for k in ("PATH", "SSH_AUTH_SOCK")}
        os.environ["PATH"] = f"{bindir}:{os.environ['PATH']}"

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def test_missing_is_taken_from_systemd(self):
        os.environ.pop("SSH_AUTH_SOCK", None)
        self.cs.refresh_ssh_agent()
        self.assertEqual(os.environ.get("SSH_AUTH_SOCK"), str(self.sock))

    def test_stale_socket_is_replaced(self):
        os.environ["SSH_AUTH_SOCK"] = str(Path(self.td.name) / "gone.sock")
        self.cs.refresh_ssh_agent()
        self.assertEqual(os.environ.get("SSH_AUTH_SOCK"), str(self.sock))

    def test_live_socket_is_kept(self):
        live = Path(self.td.name) / "live.sock"
        live.touch()
        os.environ["SSH_AUTH_SOCK"] = str(live)
        self.cs.refresh_ssh_agent()
        self.assertEqual(os.environ.get("SSH_AUTH_SOCK"), str(live))

    def test_systemd_socket_that_does_not_exist_is_ignored(self):
        self.sock.unlink()
        os.environ.pop("SSH_AUTH_SOCK", None)
        self.cs.refresh_ssh_agent()
        self.assertIsNone(os.environ.get("SSH_AUTH_SOCK"))


class ReadmeTest(unittest.TestCase):
    def test_readme_lists_every_own_entry(self):
        """The README's not-synced rows for working files, per-account files
        and credentials name exactly the entries in OWN_ENTRIES."""
        import ast
        own = None
        for node in ast.parse(BIN.read_text()).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "OWN_ENTRIES":
                own = set(ast.literal_eval(node.value))
        self.assertTrue(own)
        rows = [l for l in (BIN.parent.parent / "README.md").read_text().splitlines()
                if l.startswith(("| | Claude Code's working files:", "| | Per account:", "| | Credentials"))]
        self.assertEqual(len(rows), 3, rows)
        named = {re.sub(r"^~/", "", t.rstrip("/")) for row in rows for t in re.findall(r"`([^`]+)`", row)}
        named -= {"~/.claude", ".claude", "settings.local.json", "*.conflict-*"}
        self.assertEqual(named, own)


if __name__ == "__main__":
    unittest.main(verbosity=2)
