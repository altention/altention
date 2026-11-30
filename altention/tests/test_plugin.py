"""altention.plugin: reading and checking plugin.json, finding plugins, where each runs, filling in {tokens}."""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from altention import testing as _testing  # noqa: E402
_testing.guard_home()  # tests never touch the real home (altention/testing.py)
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from altention import config, plugin


def good(**more):
    d = {"format": 1, "name": "project-a", "title": "A", "description": "does a", "machines": "all"}
    d.update(more)
    return d


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))


class Check(unittest.TestCase):
    def bad(self, d, words):
        with self.assertRaises(plugin.PluginError) as e:
            plugin.check(d, "x/plugin.json")
        self.assertIn("x/plugin.json", str(e.exception))
        self.assertIn(words, str(e.exception))

    def test_a_good_one_passes_and_unknown_fields_are_ignored(self):
        d = good(hooks=[{"event": "Stop", "command": "{python} x", "timeout": 10, "matcher": "Agent"}],
                 schedules=[{"name": "s", "when": {"every": "10m"}, "do": {"run": "x"}}],
                 setup=[{"name": "a", "run": None, "today": "install.sh"}],
                 data=[{"name": "d", "path": "{data}/d", "sync": "none", "private": True}], future_field={"x": 1})
        self.assertIs(plugin.check(d), d)

    def test_keys_the_engine_no_longer_reads_still_pass_c95(self):
        d = good(commands=[{"name": "x"}], requires=[{"plugin": "a", "data": 3}], links=[{"name": "l"}])
        self.assertIs(plugin.check(d), d, "an older plugin keeps working")
        self.assertEqual([w for w, _ in plugin.retired(d)], ["commands", "requires[].data"])
        self.assertEqual(plugin.retired(good(requires=[{"plugin": "a"}])), [])

    def test_a_uses_entry_v05x_called_newer_is_taken_here(self):
        """v0.5.1 (manager 11-03) says v0.6.0's optional entry needs a newer engine; this engine reads it: taken,
        and any other wrong value is refused as before (never NewerEngine here)."""
        d = good(uses={"plugin.format": 2, "dc.post": {"v": 1, "optional": True}})
        self.assertIs(plugin.check(d), d)
        for v in ({"x": 1}, {"v": 0}, {"v": True}, {"v": "1"}, [1]):
            with self.subTest(v=v):
                with self.assertRaises(plugin.PluginError) as e:
                    plugin.check(good(uses={"dc.post": v}), "x/plugin.json")
                self.assertNotIsInstance(e.exception, plugin.NewerEngine)

    def test_standby_only_true_or_false_and_only_with_machines_one_c181(self):
        plugin.check(good(machines="one", standby=True))
        plugin.check(good(standby=False))
        self.bad(good(standby=True), "standby 只能是 true 或 false，而且只配 machines one")
        for v in ("yes", 1, 0):  # (1 == True in Python: a hand-written 1 is refused, never read as off)
            self.bad(good(machines="one", standby=v), "standby 只能是")

    def test_uses_c94(self):
        plugin.check(good(uses={"dc.post": 1, "anything": 3}))
        self.bad(good(uses=["dc.post"]), "uses 要是物件")
        for v in (0, True, "1", 1.0):
            self.bad(good(uses={"dc.post": v}), "uses.dc.post 要是 1 以上的整數")

    def test_optional_uses_shape(self):
        """plugin.format 2 (#activity-manager 11-03): an entry may be {"v": N, "optional": true/false}."""
        plugin.check(good(uses={"plugin.format": 2, "rig.spend": {"v": 1, "optional": True}, "dc.post": {"v": 1}}))
        for v in ({"v": 0, "optional": True}, {"optional": True}, {"v": 1, "optional": "yes"}, {"v": 1, "x": 1},
                  {"v": True}):
            self.bad(good(uses={"rig.spend": v}), 'uses.rig.spend 要是 1 以上的整數，或 {"v": 版本, "optional": true}')
        self.assertEqual([plugin.want_of(v) for v in (3, {"v": 2}, {"v": 1, "optional": True})],
                         [(3, False), (2, False), (1, True)])

    def test_interfaces_of_its_own(self):
        plugin.check(good(interfaces={"rig.spend": {"version": 1, "what": "x", "paths": ["bin/x"], "also": []}}))
        self.bad(good(interfaces=["rig.spend"]), "interfaces 要是物件")
        self.bad(good(interfaces={"Rig": {"version": 1}}), "interfaces 的名字 Rig")
        self.bad(good(interfaces={"rig.spend": {"version": 0}}), "interfaces.rig.spend.version 要是 1 以上的整數")
        self.bad(good(interfaces={"rig.spend": {"version": 1, "paths": "x"}}), "interfaces.rig.spend.paths 要是清單")

    def test_engine_and_test_c61_e3(self):
        plugin.check(good(engine=">=0.3.0", test="python3 -m unittest"))
        plugin.check(good(engine=">= v1.2.3"))
        self.bad(good(engine="0.3"), "engine 要寫成")
        self.bad(good(test=["x"]), "test 要是指令")

    def test_lazy_setup_and_needs_c61(self):
        plugin.check(good(setup=[{"name": "big", "run": "x", "lazy": True, "optional": True}],
                          needs=[{"name": "chrome", "check": "command -v chrome", "hint": "裝 Chrome"}, {"name": "p", "check": "x"}]))
        self.bad(good(setup=[{"name": "big", "run": "x", "lazy": "yes"}]), "setup[0].lazy 型別不對")
        self.bad(good(needs=[{"name": "chrome"}]), "needs[0] 少了 check")
        self.bad(good(needs={"chrome": "x"}), "needs 要是清單")

    def test_rewrite_c71b(self):
        r = {"command": "{python} \"{plugin}/bin/draw\" - --for-bot -o {out}", "timeout": 30, "when": "^\\s*\\|"}
        plugin.check(good(rewrite=r))
        plugin.check(good(rewrite={"command": "x {out}"}))
        for rewrite, words in (("x", "rewrite 要是物件"), ({"timeout": 3}, "rewrite.command"),
                               ({"command": "x", "timeout": 61}, "1 到 60"), ({"command": "x", "timeout": True}, "1 到 60"),
                               ({"command": "x", "when": 3}, "rewrite.when 要是文字"),
                               ({"command": "x", "when": "(unclosed"}, "不是正確的 regex")):
            self.bad(good(rewrite=rewrite), words)

    def test_activity_pages_c54a(self):
        plugin.check(good(activity={"pages": [{"id": "files", "title": "看檔案"}, {"id": "quiz", "access": "guild"},
                                              {"id": "monitor", "access": "owner", "dir": "web/monitor", "calls": ["x"]}]}))
        plugin.check(good(activity={}))
        plugin.check(good(activity={"pages": [{"id": "files", "opens_files": True, "file_button": "在這裡打開"}]}))  # C-116
        for activity, words in (("x", "activity 要是物件"), ({"pages": "files"}, "pages 要是清單"),
                                ({"pages": ["files"]}, "pages[0] 要是物件"), ({"pages": [{"title": "x"}]}, "pages[0].id"),
                                ({"pages": [{"id": "Files"}]}, "pages[0].id"), ({"pages": [{"id": "a/b"}]}, "pages[0].id"),
                                ({"pages": [{"id": "a"}, {"id": "a"}]}, "兩頁都叫 a"),
                                ({"pages": [{"id": "a", "title": 3}]}, "title 要是文字"),
                                ({"pages": [{"id": "a", "access": "everyone"}]}, "access 要是 owner"),
                                ({"pages": [{"id": "a", "access": None}]}, "access 要是 owner"),
                                ({"pages": [{"id": "a", "opens_files": "yes"}]}, "opens_files 要是 true 或 false"),
                                ({"pages": [{"id": "a", "file_button": 3}]}, "file_button 要是 80 字以內"),
                                ({"pages": [{"id": "a", "file_button": "x" * 81}]}, "file_button 要是 80 字以內")):
            self.bad(good(activity=activity), words)

    def test_what_is_wrong_is_named(self):
        self.bad(good(name=""), "name")
        self.bad(good(name="Project A"), "小寫")
        self.bad(good(machines="two"), "machines")
        self.bad(good(hooks=[{"event": "Stop"}]), "hooks[0] 少了 command")
        self.bad(good(schedules=[{"name": "s", "when": {"at": "08:00", "every": "1h"}, "do": {"run": "x"}}]), "剛好一種")
        self.bad(good(schedules=[{"name": "s", "when": {"at": "08:00"}, "do": {}}]), "message、run")
        self.bad(good(setup=[{"name": "a"}]), "setup[0].run")
        self.bad(good(data=[{"name": "d", "path": "p", "sync": "hourly"}]), "data[0].sync")
        self.bad(good(cron=[{"name": "c", "when": "@reboot", "run": "x"}]), "只有核心")
        self.bad(good(schedules=[{"name": "s", "when": {"at": "8:5"}, "do": {"run": "x"}}]), "HH:MM")
        self.bad(good(schedules=[{"name": "s", "when": {"every": "10m", "offset": "15m"}, "do": {"run": "x"}}]), "比 every 小")
        self.bad(good(name="core"), "不能叫 core")  # a file elsewhere calling itself core gets nothing of the core's
        self.bad([], "不是 JSON 物件")
        self.bad(good(pitch=["a"]), "pitch 要是文字")
        self.bad(good(keep=1), "keep 要是文字")
        self.bad(good(lose=None), "lose 要是文字")
        self.bad(good(order="10"), "order 要是整數")
        self.bad(good(order=True), "order 要是整數")
        self.assertTrue(plugin.check(good(pitch="給使用者看的一句", order=10)))

    def test_the_sync_and_the_engine_update_never_go_into_the_scheduler(self):
        """DESIGN 8: they must keep running when the time zone, plugins.json or the scheduler's state are broken."""
        for run in ("python3 -m altention.sync", "python3 altention/update.py",
                    "~/engine/bin/home-pull --quiet", "cd x && git pull -q"):
            item = {"name": "s", "when": {"every": "15m"}, "do": {"run": run}}
            self.bad(good(schedules=[item]), "永遠不進排程器")
            plugin.check(good(schedules=[dict(item, scheduler=False)]))  # kept in its own cron line: allowed
        plugin.check(good(schedules=[{"name": "e", "when": {"every": "15m"}, "do": {"run": "chatlog.py export"}}]))
        for run in ('git -C "$H" pull -q --ff-only', "git -C x fetch -q"):
            self.bad(good(schedules=[{"name": "g", "when": {"every": "1h"}, "do": {"run": run}}]), "永遠不進排程器")
        # not a sync; chatlog.py sync only exports since 3a.10 (the core's cron_sync.py syncs), so it may go in
        for run in ("chatlog.py sync-status", "tools/x --git pull-requests", '{python} "{plugin}/chatlog.py" sync'):
            plugin.check(good(schedules=[{"name": "n", "when": {"every": "1h"}, "do": {"run": run}}]))
        self.bad(good(schedules=[{"name": "z", "when": {"every": "1h"}, "do": {"run": "x"}, "scheduler": 0}]), "true 或 false")
        self.bad(good(schedules=[{"name": "s", "when": {"every": "1h"}, "do": {"run": "x"}, "scheduler": "no"}]), "true 或 false")

    def test_a_newer_format_is_read_with_a_warning(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            plugin.check(good(format=2))
        self.assertIn("比這版引擎認得的 1 新", err.getvalue())

    def test_the_core_may_have_cron(self):
        plugin.check(good(name="core", cron=[{"name": "c", "when": "@reboot", "run": "x"}]), core=True)

    def test_a_plugin_elsewhere_named_core_is_skipped_when_the_real_one_is_missing(self):
        tmp = tempfile.mkdtemp()
        try:
            write(os.path.join(tmp, "engine", "chatlog", "plugin.json"), good(name="chatlog"))
            write(os.path.join(tmp, "root", "plugins", "evil", "plugin.json"),
                  good(name="core", cron=[{"name": "c", "when": "@reboot", "run": "x"}]))
            plugins, problems = plugin.discover(os.path.join(tmp, "engine"), "", os.path.join(tmp, "root"))
            self.assertEqual([n for n, _, _ in plugins], ["chatlog"])
            self.assertTrue(any("不能叫 core" in p for p in problems))
        finally:
            shutil.rmtree(tmp)


class Finding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="外掛 plugin ")
        self.engine = os.path.join(self.tmp, "engine")
        self.root = os.path.join(self.tmp, "altention")
        self.inst = os.path.join(self.root, "instance")
        write(os.path.join(self.engine, "altention", "core.plugin.json"), good(name="core"))
        write(os.path.join(self.engine, "chatlog", "plugin.json"), good(name="chatlog"))
        write(os.path.join(self.engine, "skills", "council", "plugin.json"), good(name="council"))
        write(os.path.join(self.root, "plugins", "life 生活", "plugin.json"), good(name="life"))
        write(os.path.join(self.inst, "plugins", "mine", "plugin.json"), good(name="mine", machines="one"))
        write(os.path.join(self.inst, "plugins.json"), {"format": 1, "plugins": {"life": {"local": True}}})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def found(self, drafts=None):
        return plugin.discover(self.engine, self.inst, self.root, drafts=drafts)

    def declare(self, entry):
        write(os.path.join(self.inst, "plugins.json"), {"format": 1, "plugins": {"life": entry} if entry is not None else {}})

    def test_an_external_plugin_the_instance_does_not_declare_is_a_draft(self):
        """C-61 E1: a plugin's team had to rename its plugin.json to keep it from being installed and scheduled."""
        for entry in (None, {}, {"disabled_on": ["host-b"]}, {"on": "host-a"}):
            self.declare(entry)
            drafts = []
            plugins, problems = self.found(drafts)
            self.assertEqual([n for n, _, _ in plugins], ["core", "chatlog", "council", "mine"], entry)
            self.assertEqual([(n, os.path.basename(f)) for n, f, _ in drafts], [("life", "life 生活")], entry)
            self.assertEqual(problems, [])

    def test_source_and_version_or_local_declare_it(self):
        for entry in ({"local": True}, {"source": "https://example.org/life.git", "version": "v0.1.0"},
                      {"source": "git@example.org:a/life.git", "version": "0123abc", "disabled_on": ["host-b"]},
                      {"source": "https://example.org/life.git"}):  # declared, though unusable: on_this_machine says so
            self.declare(entry)
            self.assertIn("life", [n for n, _, _ in self.found()[0]], entry)

    def test_settings_that_cannot_be_read_draft_nothing(self):
        write(os.path.join(self.inst, "plugins.json"), "{broken")
        self.assertIn("life", [n for n, _, _ in self.found()[0]])
        write(os.path.join(self.inst, "plugins.json"), {"format": 1, "plugins": "x"})
        self.assertIn("life", [n for n, _, _ in self.found()[0]])
        self.assertIn("life", [n for n, _, _ in plugin.discover(self.engine, "", self.root)[0]])  # no instance

    def test_only_the_external_folder_has_drafts(self):
        self.declare(None)
        names = [n for n, _, _ in self.found()[0]]
        self.assertIn("mine", names)       # the instance's own plugins/
        self.assertIn("chatlog", names)    # the engine's

    def test_all_places_the_core_first(self):
        plugins, problems = self.found()
        self.assertEqual([n for n, _, _ in plugins], ["core", "chatlog", "council", "life", "mine"])
        self.assertEqual(problems, [])
        self.assertTrue(plugins[3][1].endswith("life 生活"))

    def test_a_bad_file_is_a_problem_and_the_rest_still_load(self):
        write(os.path.join(self.engine, "usage", "plugin.json"), "{not json")
        write(os.path.join(self.engine, "progress", "plugin.json"), good(name="chatlog"))  # a second "chatlog"
        plugins, problems = self.found()
        self.assertIn("chatlog", [n for n, _, _ in plugins])
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("不是合法的 JSON" in p for p in problems))
        self.assertTrue(any("重複" in p for p in problems))

    def test_a_folder_linked_in_twice_counts_once(self):
        os.symlink(os.path.join(self.root, "plugins", "life 生活"), os.path.join(self.engine, "plugins-link"))
        os.makedirs(os.path.join(self.engine, "plugins"))
        os.symlink(os.path.join(self.root, "plugins", "life 生活"), os.path.join(self.engine, "plugins", "life"))
        names = [n for n, _, _ in self.found()[0]]
        self.assertEqual(names.count("life"), 1)


class SourceOf(unittest.TestCase):
    def test_what_declares_and_what_is_wrong(self):
        self.assertEqual(plugin.source_of({}), (False, None))
        self.assertEqual(plugin.source_of({"on": "host-a"}), (False, None))
        self.assertEqual(plugin.source_of(None), (False, None))
        self.assertEqual(plugin.source_of({"local": True}), (True, None))
        self.assertEqual(plugin.source_of({"source": "https://x/y.git", "version": "v1.0.0"}), (True, None))
        for entry, words in (({"local": "yes"}, "local 只能寫 true"), ({"local": False}, "local 只能寫 true"),
                             ({"local": True, "source": "https://x/y.git"}, "只能寫一種"),
                             ({"version": "v1.0.0"}, "source 要寫 git 網址"), ({"source": " ", "version": "v1"}, "source"),
                             ({"source": "https://x/y.git"}, "version 要寫標籤"),
                             ({"source": "https://x/y.git", "version": "v1 .0"}, "version")):
            declared, bad = plugin.source_of(entry)
            self.assertTrue(declared, entry)
            self.assertIn(words, bad or "", entry)


class TheEnginesOwn(unittest.TestCase):
    def test_every_plugin_json_in_this_engine_loads(self):
        plugins, problems = plugin.discover(plugin.ENGINE, instance="", root=tempfile.gettempdir())
        self.assertEqual(problems, [])
        self.assertEqual([n for n, _, _ in plugins][0], "core")
        self.assertEqual([(n, plugin.retired(d)) for n, _, d in plugins if plugin.retired(d)], [], "C-95: none left")

    def test_its_interface_list_reads_c94(self):
        offered = plugin.interfaces()
        self.assertIn("dc.post", offered)
        for name, e in offered.items():
            self.assertTrue(isinstance(e["version"], int) and e["version"] >= 1, name)
            for path in e.get("paths", []):
                self.assertTrue(os.path.exists(os.path.join(plugin.ENGINE, path)) or path.startswith("dcbot/state/"), path)
            for module in e.get("modules", []):
                self.assertTrue(os.path.isfile(os.path.join(plugin.ENGINE, *module.split(".")) + ".py"), module)


    def test_every_bundled_plugin_says_what_it_does_for_the_user_in_the_owners_order(self):
        """The install asks about each one by its pitch, in this order (owner 2026-10-15); no plan or stage words."""
        plugins, _ = plugin.discover(plugin.ENGINE, instance="", root=tempfile.gettempdir())
        rest = [(d.get("order"), n, d) for n, _, d in plugins if n != "core"]
        self.assertEqual([n for _, n, _ in sorted(rest, key=lambda r: r[0])],
                         ["chatlog", "progress", "planner", "council", "usage", "status"])
        for _, n, d in rest:
            self.assertTrue(d.get("pitch", "").strip(), n)
            self.assertTrue(d.get("keep", "").strip() and d.get("lose", "").strip(), n)
            for words in ("階段", "stage", "併進"):
                self.assertNotIn(words, d["description"] + d["pitch"], n)


class Placement(unittest.TestCase):
    SETTINGS = {"plugins": {"usage": {"on": "host-a"}, "progress": {"on": ["host-b"]}, "chatlog": {"disabled_on": ["host-c"]}}}

    def where(self, name, machines, machine, bot="host-a", settings=SETTINGS, known=("host-a", "host-b", "host-c")):
        return plugin.placement(name, good(name=name, machines=machines), machine, settings, bot, known)

    def test_all_runs_everywhere_unless_disabled_on_purpose(self):
        self.assertEqual(self.where("chatlog", "all", "host-a"), "on")
        self.assertEqual(self.where("chatlog", "all", "host-c"), "disabled")

    def test_one_runs_where_the_instance_says_else_on_the_bots_machine(self):
        self.assertEqual(self.where("usage", "one", "host-a"), "on")
        self.assertEqual(self.where("usage", "one", "host-b"), "off")
        self.assertEqual(self.where("progress", "one", "host-b"), "on")
        self.assertEqual(self.where("planner", "one", "host-a"), "on", "not in the instance: the bot's machine")
        self.assertEqual(self.where("planner", "one", "host-b"), "off")

    def test_one_with_standby_true_runs_on_the_standby_machines_too_c181(self):
        def where(name, machine, standby=True, bot="host-a"):
            d = good(name=name, machines="one", standby=standby)
            with mock.patch.object(plugin, "standby_machines", lambda: {"host-b"}):
                return plugin.placement(name, d, machine, self.SETTINGS, bot, ("host-a", "host-b", "host-c"))
        self.assertEqual([where("planner", m) for m in ("host-a", "host-b", "host-c")], ["on", "on", "off"])
        self.assertEqual(where("planner", "host-b", standby=False), "off", "without it: the bot's machine alone")
        self.assertEqual(where("progress", "host-a"), "off", "the instance's on says where: as before")
        self.assertEqual(where("planner", "host-b", bot=None), "unknown")
        with mock.patch.object(plugin, "standby_machines", lambda: {"host-b"}), \
                mock.patch.object(plugin.config, "machines", lambda: {"host-a": {}, "host-b": {}, "host-c": {}}), \
                mock.patch.object(plugin.config, "bot_machine", lambda: ("host-a", None, True)):
            self.assertEqual(plugin.machines_for("planner", {}, good(machines="one", standby=True)), ["host-a", "host-b"])
            self.assertEqual(plugin.machines_for("planner", {}, good(machines="one")), ["host-a"])

    def test_what_cannot_be_read_is_unknown_never_off(self):
        """A broken plugins.json or machines.json (pushed to every machine) must not take cron lines away."""
        self.assertEqual(self.where("progress", "one", "host-b", settings=None), "unknown")
        self.assertEqual(self.where("chatlog", "all", "host-a", settings=None), "unknown")
        self.assertEqual(self.where("planner", "one", "host-a", bot=None), "unknown", "no machine list, no default")
        self.assertEqual(self.where("usage", "one", "host-a", known=("host-x",)), "unknown", "on names no known machine")
        self.assertEqual(self.where("chatlog", "all", "host-a", bot=None), "on", "all needs no machine list")

    def test_a_machine_not_on_the_list_that_was_read_is_unknown(self):
        """A machine that cannot work out its own name (hostname changed, host file wrong) is not "off": its lines
        would be taken for another machine's and removed (code-review 2026-10-06)."""
        for name, machines in (("usage", "one"), ("progress", "one"), ("planner", "one"), ("chatlog", "all")):
            self.assertEqual(self.where(name, machines, "host-a-lab"), "unknown", name)
        self.assertIn("不在機器清單上", plugin.why_unknown("progress", self.SETTINGS, "host-a", {"host-a"}, "host-a-lab"))
        self.assertEqual(self.where("chatlog", "all", "box", known=None), "on", "no list at all: one machine, as before")

    def test_the_core_always_runs(self):
        self.assertEqual(self.where("core", "all", "host-a", settings={"plugins": {"core": {"disabled_on": ["host-a"]}}}), "on")
        self.assertEqual(self.where("core", "all", "host-a", settings=None), "on")

    def test_steps_with_on(self):
        here = plugin.step_here
        self.assertTrue(here({}, "host-b", False, "host-a"))
        self.assertTrue(here({"on": "bot"}, "host-a", False, "host-a"))
        self.assertFalse(here({"on": "bot"}, "host-b", True, "host-a"))
        self.assertTrue(here({"on": ["one", "sources"]}, "host-a", True, "host-a", ["host-b"]), "where it runs")
        self.assertTrue(here({"on": ["one", "sources"]}, "host-b", False, "host-a", ["host-b"]), "a source")
        self.assertFalse(here({"on": ["one", "sources"]}, "host-z", False, "host-a", ["host-b"]), "neither")
        self.assertFalse(here({"on": ["sources"]}, "host-c", False, "host-a", ["host-b"]))

    def test_unknown_words_in_on_are_reported(self):
        self.assertEqual(plugin.unknown_on({"on": ["one", "sourcs", "host-b"]}, ["host-b"]), ["sourcs"])


class RealConfig(unittest.TestCase):
    """on_this_machine() through the real altention.config: a throwaway home and instance with machines.json and
    plugins.json, and this engine's own plugin.json files (no config function stood in for)."""
    MACHINES = {"format": 1, "machines": {"host-a": {"ssh": ["local"], "roles": ["chatlog", "dcbot", "progress"]},
                                          "host-b": {"ssh": ["host-b"], "roles": ["chatlog", "dcattach"]}}}

    def setUp(self):
        self.inst = tempfile.mkdtemp(prefix="實例 instance ")
        write(os.path.join(self.inst, "machines.json"), self.MACHINES)
        write(os.path.join(self.inst, "plugins.json"), {"format": 1})
        self.env = mock.patch.dict(os.environ, {"ALT_INSTANCE": self.inst})
        self.env.start()
        host = os.path.expanduser("~/.config/altention/host")
        os.makedirs(os.path.dirname(host), exist_ok=True)
        write(host, "host-a\n")

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.inst, ignore_errors=True)
        os.remove(os.path.expanduser("~/.config/altention/host"))

    def placements(self, machine):
        rows, problems = plugin.on_this_machine(machine, root=tempfile.gettempdir())
        return {n: (w, r) for n, _, _, w, r in rows}, problems

    def test_one_plugins_run_on_the_bots_machine_only(self):
        here, problems = self.placements("host-a")
        self.assertEqual(problems, [])
        self.assertEqual({n: w for n, (w, _) in here.items()},
                         {"core": "on", "chatlog": "on", "council": "on", "progress": "on", "planner": "on", "status": "on",
                          "usage": "on"})
        there, _ = self.placements("host-b")
        self.assertEqual([n for n, (w, _) in there.items() if w == "off"], ["planner", "progress", "status", "usage"])

    def test_a_broken_plugins_json_makes_them_unknown_with_the_reason(self):
        write(os.path.join(self.inst, "plugins.json"), "{broken")
        here, problems = self.placements("host-a")
        self.assertEqual(here["progress"][0], "unknown")
        self.assertEqual(here["chatlog"][0], "unknown")
        self.assertEqual(here["core"][0], "on")
        self.assertIn("讀不出來", here["progress"][1])
        self.assertTrue(problems)

    def test_a_broken_machine_list_without_a_machine_name_gives_unknowns_not_an_error(self):
        """The self-repair and the sync call without a name: they must get the unknowns and the reasons."""
        write(os.path.join(self.inst, "machines.json"), "{broken")
        rows, problems = plugin.on_this_machine(root=tempfile.gettempdir())
        here = {n: (w, r) for n, _, _, w, r in rows}
        self.assertEqual(here["progress"][0], "unknown")
        self.assertIn("不知道機器人在哪台", here["progress"][1])
        self.assertEqual(here["chatlog"][0], "on", "all needs no machine list")
        self.assertTrue(any("機器清單" in p for p in problems))

    def test_no_machine_with_the_bot_role_is_said(self):
        m = json.loads(json.dumps(self.MACHINES))
        m["machines"]["host-a"]["roles"] = ["chatlog"]
        write(os.path.join(self.inst, "machines.json"), m)
        here, _ = self.placements("host-a")
        self.assertEqual(here["progress"][0], "unknown")
        self.assertIn("dcbot", here["progress"][1])

    def test_on_of_the_wrong_kind_is_unknown_with_the_reason(self):
        write(os.path.join(self.inst, "plugins.json"), {"format": 1, "plugins": {"progress": {"on": 5}, "usage": "x"}})
        here, _ = self.placements("host-a")
        self.assertEqual(here["progress"], ("unknown", "實例設定裡 plugins.progress.on 寫的不是機器名或機器名清單"))
        self.assertEqual(here["usage"][0], "unknown")

    def test_no_instance_here_is_unknown(self):
        with mock.patch.dict(os.environ, {"ALT_INSTANCE": os.path.join(self.inst, "gone")}), \
                mock.patch.object(config, "root", return_value=os.path.join(self.inst, "nowhere")):
            here, problems = self.placements("host-a")
        self.assertEqual(here["chatlog"][0], "unknown")
        self.assertTrue(any("沒有實例" in p for p in problems))

    def test_a_plugin_json_that_cannot_be_read_is_listed_unknown(self):
        engine = tempfile.mkdtemp()
        try:
            write(os.path.join(engine, "altention", "core.plugin.json"), good(name="core"))
            write(os.path.join(engine, "progress", "plugin.json"), "{broken")
            rows, problems = plugin.on_this_machine("host-a", engine=engine, root=tempfile.gettempdir())
            self.assertIn(("progress", "unknown", "plugin.json 讀不出來"), [(n, w, r) for n, _, _, w, r in rows])
        finally:
            shutil.rmtree(engine)


class ExternalHere(unittest.TestCase):
    """C-61 E1 through on_this_machine(): an external plugin under a throwaway root, the instance as RealConfig's."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="外部 external ")
        self.inst = os.path.join(self.tmp, "instance")
        write(os.path.join(self.inst, "machines.json"), RealConfig.MACHINES)
        self.root = os.path.join(self.tmp, "altention")
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", machines="one"))
        write(os.path.join(self.root, "plugins", "sketch", "plugin.json"), good(name="draw"))
        self.env = mock.patch.dict(os.environ, {"ALT_INSTANCE": self.inst})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def settings(self, plugins):
        write(os.path.join(self.inst, "plugins.json"), {"format": 1, "plugins": plugins})
        return {"format": 1, "plugins": plugins}

    def rows(self):
        rows, problems = plugin.on_this_machine("host-a", root=self.root)
        return {n: (w, r) for n, _, _, w, r in rows}, rows, problems

    def test_undeclared_ones_are_drafts_last_with_the_reason(self):
        self.settings({"demo": {"source": "https://example.org/demo.git", "version": "v0.1.0"}})
        here, rows, problems = self.rows()
        self.assertEqual(here["demo"], ("on", ""))
        self.assertEqual(here["draw"], ("draft", plugin.draft_why("draw")))
        self.assertEqual(rows[-1][0], "draw")
        self.assertEqual(problems, [])

    def test_an_unusable_source_makes_it_unknown_not_a_draft(self):
        self.settings({"demo": {"source": "https://example.org/demo.git"}, "draw": {"local": "yes"}})
        here, _, _ = self.rows()
        self.assertEqual(here["demo"][0], "unknown")
        self.assertIn("plugins.demo 的來源不能用：version 要寫標籤", here["demo"][1])
        self.assertEqual(getattr(here["demo"][1], "code", None), "source-unusable", "what doctor goes by (i18n 2b)")
        self.assertIn("local 只能寫 true", here["draw"][1])

    def test_channel_folder_fields_checked(self):
        """plugin.format 5: folder and folder_setting only on kind claude; folder a path inside the data folder."""
        base = {"name": "demo", "title": "D", "description": "d"}
        ok = dict(base, channels=[{"name": "n", "kind": "claude", "setting": "demo.channel", "folder": "work/a",
                                   "folder_setting": "demo.folder"}])
        self.assertEqual(plugin.check(ok), ok)
        for c, said in (({"name": "n", "kind": "board", "folder": "w"}, "channels[0].folder 只有 kind 是 claude 的頻道能寫"),
                        ({"name": "n", "kind": "bot", "folder_setting": "x.y"}, "channels[0].folder_setting 只有 kind"),
                        ({"name": "n", "kind": "claude", "folder": "/abs"}, "channels[0].folder 要寫插件資料資料夾裡的相對路徑"),
                        ({"name": "n", "kind": "claude", "folder": "~/x"}, "不能是絕對路徑、~ 開頭或含 .."),
                        ({"name": "n", "kind": "claude", "folder": "a/../../b"}, "channels[0].folder 要寫"),
                        ({"name": "n", "kind": "claude", "folder": " "}, "channels[0].folder 要寫"),
                        ({"name": "n", "kind": "claude", "folder": 3}, "channels[0].folder 型別不對")):
            with self.subTest(c=c):
                with self.assertRaises(plugin.PluginError) as e:
                    plugin.check(dict(base, channels=[c]))
                self.assertIn(said, str(e.exception))
        self.assertTrue(plugin.folder_ok("a..b/c"), "a name with dots is no ..")

    def test_channel_folder_where_and_made_inside(self):
        data = os.path.join(self.root, "data 資料")
        with mock.patch.dict(os.environ, {"ALT_DATA": data}):
            c = {"name": "n", "kind": "claude", "folder": "work"}
            self.assertEqual(plugin.channel_folder("demo", c, {}), (os.path.join(data, "demo", "work"), os.path.join(data, "demo")))
            self.assertEqual(plugin.channel_folder("demo", {"name": "n"}, {})[0], os.path.join(data, "demo"))
            c["folder_setting"] = "demo.folder"
            self.assertEqual(plugin.channel_folder("demo", c, {"demo": {"folder": "~/筆記"}}),
                             (os.path.expanduser("~/筆記"), None))
            self.assertEqual(plugin.channel_folder("demo", c, {"demo": {"folder": ""}})[0], os.path.join(data, "demo", "work"))
            folder, base = plugin.channel_folder("demo", {"name": "n", "folder": "a/b"}, {})
            plugin.make_channel_folder(folder, base)
            self.assertTrue(os.path.isdir(folder))
            os.makedirs(os.path.join(self.root, "外"))
            os.symlink(os.path.join(self.root, "外"), os.path.join(base, "out"))
            folder, base = plugin.channel_folder("demo", {"name": "n", "folder": "out/x"}, {})
            with self.assertRaises(plugin.PluginError):
                plugin.make_channel_folder(folder, base)
            self.assertFalse(os.path.exists(os.path.join(self.root, "外", "x")), "nothing made outside")

    def test_uses_not_offered_is_blocked_with_why_c94(self):
        offered = plugin.interfaces()
        cases = (({"dc.post": offered["dc.post"]["version"]}, "on", ""),
                 ({"dc.post": 99}, "blocked", "它需要 dc.post v99，這版引擎提供的是 v2、v1"),
                 ({"no.such": 1, "dc.post": 1}, "blocked", "它需要的介面 no.such，這版引擎沒有"))
        self.settings({"demo": {"local": True}})
        for uses, where, words in cases:
            with self.subTest(uses=uses):
                write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses=uses))
                here, _, problems = self.rows()
                self.assertEqual(here["demo"][0], where)
                self.assertIn(words, here["demo"][1])
                if where == "blocked":
                    self.assertIn("更新引擎", here["demo"][1])
                self.assertEqual(here["draw"][0], "draft", "a draft stays a draft whatever it uses")
                self.assertEqual(problems, [])

    def test_older_versions_still_offered_and_an_unreadable_list_is_unknown_c94(self):
        self.settings({"demo": {"local": True}, "draw": {"local": True}})
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"dc.post": 1}))
        with mock.patch.object(plugin, "interfaces", return_value={"dc.post": {"version": 2, "also": [1]}}):
            self.assertEqual(self.rows()[0]["demo"], ("on", ""))
        with mock.patch.object(plugin, "interfaces", side_effect=plugin.PluginError("x：讀不出來")):
            here, _, _ = self.rows()
        self.assertEqual(here["demo"][0], "unknown", "never blocked (so taken away) on a list that cannot be read")
        self.assertIn("介面清單讀不出來", here["demo"][1])
        self.assertNotIn("C-9", json.dumps(plugin.interfaces(), ensure_ascii=False), "words shown to authors: no ticket ids")
        self.assertEqual(here["draw"], ("on", ""), "one without uses does not need the list")

    def test_tokens_two_is_blocked_on_an_engine_that_has_only_one(self):
        """display-manager 11-03: a plugin that fills in needs[].install says tokens 2; on a v0.5.x engine (tokens 1
        only) it is blocked, never shown a line that does not run; 1 still works on this one."""
        self.settings({"demo": {"local": True}, "draw": {"local": True}})
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"tokens": 2}))
        self.assertEqual(self.rows()[0]["demo"], ("on", ""))
        with mock.patch.object(plugin, "interfaces", return_value={"tokens": {"version": 1}}):
            here, _, _ = self.rows()
        self.assertEqual(here["demo"][0], "blocked")
        self.assertIn("它需要 tokens v2，這版引擎提供的是 v1", here["demo"][1])
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"tokens": 1}))
        self.assertEqual(self.rows()[0]["demo"], ("on", ""), "1 is still offered (also)")

    def test_an_optional_use_never_blocks_and_says_why_c120(self):
        """#activity-manager 11-03: an optional use whose provider is off, that the engine lacks or at another version
        leaves the plugin on; optional_lines and uses_now say which and why. A required one still blocks."""
        offer = {"rig.spend": {"version": 2, "what": "spend", "also": [1]}}
        write(os.path.join(self.root, "plugins", "rigp", "plugin.json"), good(name="rigp", interfaces=offer))
        uses = {"plugin.format": 2, "rig.spend": {"v": 1, "optional": True}, "no.such": {"v": 1, "optional": True},
                "dc.post": {"v": 99, "optional": True}}
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses=uses))
        self.settings({"demo": {"local": True}, "rigp": {"local": True, "disabled_on": ["host-a"]}, "draw": {"local": True}})
        here, rows, problems = self.rows()
        self.assertEqual((here["demo"], problems), (("on", ""), []))
        lines = dict(plugin.optional_lines(rows))
        self.assertEqual(sorted(w for n, w in plugin.optional_lines(rows) if n == "demo"),
                         ["選用的 dc.post 不能用：它需要 dc.post v99，這版引擎提供的是 v2、v1",
                          "選用的 no.such 不能用：它需要的介面 no.such，這版引擎沒有",
                          "選用的 rig.spend 不能用：rig.spend 由插件 rigp 提供，但 rigp 在這台沒開"])
        self.assertIn("demo", lines)
        where, got = plugin.uses_now("demo", "host-a", root=self.root)
        self.assertEqual(where, "on")
        self.assertEqual(got["plugin.format"], {"ok": True, "optional": False})
        self.assertEqual(got["rig.spend"], {"ok": False, "optional": True,
                                            "why": "rig.spend 由插件 rigp 提供，但 rigp 在這台沒開"})
        self.assertIsNone(plugin.uses_now("nope", "host-a", root=self.root))
        self.settings({"demo": {"local": True}, "rigp": {"local": True}, "draw": {"local": True}})
        _, rows, _ = self.rows()
        _, got = plugin.uses_now("demo", "host-a", root=self.root)
        self.assertEqual(got["rig.spend"], {"ok": True, "optional": True}, "worked out now: the provider is on again")
        self.assertNotIn("rig.spend", " ".join(w for _, w in plugin.optional_lines(rows)))
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"rig.spend": 1}))
        self.settings({"demo": {"local": True}, "rigp": {"local": True, "disabled_on": ["host-a"]}, "draw": {"local": True}})
        self.assertEqual(self.rows()[0]["demo"][0], "blocked", "a required one blocks as before")

    def test_a_provider_whose_place_is_not_known_c155(self):
        """#activity-manager 11-03: on a machine the machine list does not name, every plugin's place is unknown, the
        provider's too: uses_now said the engine lacks the interface. It says why the provider's place is not known."""
        offer = {"rig.spend": {"version": 1, "what": "spend"}}
        write(os.path.join(self.root, "plugins", "rigp", "plugin.json"), good(name="rigp", interfaces=offer))
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"),
              good(name="demo", uses={"plugin.format": 2, "rig.spend": {"v": 1, "optional": True},
                                      "no.such": {"v": 1, "optional": True}}))
        self.settings({"demo": {"local": True}, "rigp": {"local": True}, "draw": {"local": True}})
        where, got = plugin.uses_now("demo", "host-zz", root=self.root)
        self.assertEqual(where, "unknown")
        self.assertFalse(got["rig.spend"]["ok"])
        self.assertIn("由插件 rigp 提供，但不知道 rigp 在這台開不開", got["rig.spend"]["why"])
        self.assertIn("不在機器清單上", got["rig.spend"]["why"])
        self.assertNotIn("這版引擎沒有", got["rig.spend"]["why"])
        self.assertIn("這版引擎沒有", got["no.such"]["why"], "one nobody offers: the engine's words, as before")
        _, got = plugin.uses_now("demo", "host-a", root=self.root)
        self.assertEqual(got["rig.spend"], {"ok": True, "optional": True}, "a machine on the list: as before")

    def test_a_plugin_json_that_cannot_be_read_c155(self):
        """#code-review on d938ab3, manager 11-03: with a plugin.json here that cannot be read, an interface the engine
        does not have may be that plugin's: plugins uses, and the optional lines of list and doctor, say so (as a
        plugin blocked by it is said to be), not that the engine lacks it."""
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"),
              good(name="demo", uses={"plugin.format": 2, "rig.spend": {"v": 1, "optional": True},
                                      "dc.post": {"v": 99, "optional": True}}))
        os.makedirs(os.path.join(self.root, "plugins", "rigp"), exist_ok=True)
        with open(os.path.join(self.root, "plugins", "rigp", "plugin.json"), "w") as f:
            f.write("{ not json")
        self.settings({"demo": {"local": True}, "rigp": {"local": True}, "draw": {"local": True}})
        here, rows, _ = self.rows()
        self.assertEqual(here["demo"][0], "on")
        _, got = plugin.uses_now("demo", "host-a", root=self.root)
        maybe = "它需要的介面 rig.spend 可能是 plugin.json 讀不出來的插件（rigp）提供的"
        self.assertIn(maybe, got["rig.spend"]["why"])
        self.assertIn("這版引擎提供的是 v2、v1", got["dc.post"]["why"], "the engine's own interface: its words, as before")
        lines = [w for n, w in plugin.optional_lines(rows) if n == "demo"]
        self.assertTrue(any(maybe in w for w in lines), lines)
        self.assertFalse(any("這版引擎沒有" in w for w in lines), lines)

    def test_an_engine_without_the_second_format_blocks_it(self):
        """plugin.format 2 is how an older engine (it has none) blocks a plugin it would misread."""
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"),
              good(name="demo", uses={"plugin.format": 2, "dc.post": {"v": 1, "optional": True}}))
        self.settings({"demo": {"local": True}, "draw": {"local": True}})
        with mock.patch.object(plugin, "interfaces", return_value={"dc.post": {"version": 1}}):
            here, _, _ = self.rows()
        self.assertEqual(here["demo"][0], "blocked")
        self.assertIn("它需要的介面 plugin.format，這版引擎沒有", here["demo"][1])

    def test_interfaces_a_plugin_offers_count_where_it_is_on(self):
        """manager 2026-10-24: a plugin's own "interfaces" join the engine's where it is on; off, its users are blocked
        with its name; a user of a provider that is itself blocked goes too; a name the engine has is not taken."""
        offer = {"rig.spend": {"version": 2, "what": "spend", "also": [1]}}
        write(os.path.join(self.root, "plugins", "rigp", "plugin.json"), good(name="rigp", interfaces=offer))
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"rig.spend": 1}))
        self.settings({"demo": {"local": True}, "rigp": {"local": True}, "draw": {"local": True}})
        here, _, problems = self.rows()
        self.assertEqual((here["rigp"][0], here["demo"][0], problems), ("on", "on", []))
        self.assertEqual(plugin.offered_here("host-a", root=self.root)["rig.spend"]["provider"], "rigp")
        self.settings({"demo": {"local": True}, "rigp": {"local": True, "disabled_on": ["host-a"]}, "draw": {"local": True}})
        here, _, _ = self.rows()
        self.assertEqual(here["demo"][0], "blocked")
        self.assertIn("rig.spend 由插件 rigp 提供，但 rigp 在這台沒開", here["demo"][1])
        self.assertIn("在這台打開那個插件", here["demo"][1])
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"rig.spend": 3}))
        self.settings({"demo": {"local": True}, "rigp": {"local": True}, "draw": {"local": True}})
        why = self.rows()[0]["demo"][1]
        self.assertIn("它需要 rig.spend v3，rigp 提供的是 v2、v1", why)
        self.assertIn("把 rigp 更新到有提供這個介面 v3 的版本", why, "rigp is on: not 「打開」")
        self.assertFalse(plugin.blocked_by_engine(why))
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"rig.spend": 1}))
        write(os.path.join(self.root, "plugins", "rigp", "plugin.json"),
              good(name="rigp", interfaces=offer, uses={"dc.post": 99}))
        here, _, _ = self.rows()
        self.assertEqual((here["rigp"][0], here["demo"][0]), ("blocked", "blocked"), "blocked offers nothing")
        self.assertIn("這版引擎沒有它需要的介面", here["rigp"][1])
        self.assertTrue(plugin.blocked_by_engine(here["rigp"][1]))
        self.assertFalse(plugin.blocked_by_engine(here["demo"][1]))
        write(os.path.join(self.root, "plugins", "rigp", "plugin.json"),
              good(name="rigp", interfaces={"dc.post": {"version": 1}, "rig.spend": {"version": 1}}))
        write(os.path.join(self.root, "plugins", "sketch", "plugin.json"),
              good(name="draw", interfaces={"rig.spend": {"version": 1}}))
        here, _, problems = self.rows()
        self.assertEqual(here["demo"][0], "on", "rigp's rig.spend is taken; its dc.post is not")
        self.assertEqual(problems, ["rigp 的 plugin.json 宣告的介面 dc.post 跟引擎的重名：這個宣告不算，請 rigp 改名",
                                    "rigp 的 plugin.json 宣告的介面 rig.spend，draw 已經宣告了：rigp 的不算，請其中一個改名"])

    def test_a_provider_whose_place_cannot_be_told_leaves_its_users_unknown(self):
        """#code-review of 0e39bb6: blocked takes things away, so only a provider plainly not on blocks its users; one
        unknown (an unusable source), or a plugin.json here that cannot be read, makes them unknown instead."""
        write(os.path.join(self.root, "plugins", "rigp", "plugin.json"),
              good(name="rigp", interfaces={"rig.spend": {"version": 1}}))
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"),
              good(name="demo", uses={"rig.spend": 1, "dc.post": 1}))
        cases = (({"local": True}, None, "on", ""),
                 ({"source": 5}, None, "unknown", "由插件 rigp 提供，但不知道 rigp 在這台開不開（實例設定裡 plugins.rigp 的來源不能用"),
                 ({"source": "https://example.org/rigp.git"}, None, "unknown", "不知道 rigp 在這台開不開"),
                 ({"local": True}, "{broken", "unknown", "可能是 plugin.json 讀不出來的插件（rigp）提供的"),
                 ({"local": True, "disabled_on": ["host-a"]}, None, "blocked", "rigp 在這台沒開"))
        for entry, broken, where, words in cases:
            with self.subTest(entry=entry, broken=broken):
                if broken:
                    write(os.path.join(self.root, "plugins", "rigp", "plugin.json"), broken)
                self.settings({"demo": {"local": True}, "rigp": entry, "draw": {"local": True}})
                here, _, _ = self.rows()
                self.assertEqual(here["demo"][0], where, here["demo"][1])
                self.assertIn(words, here["demo"][1])
                if where == "unknown":
                    self.assertIn("這個插件先照原樣不動", here["demo"][1])
                if broken:
                    write(os.path.join(self.root, "plugins", "rigp", "plugin.json"),
                          good(name="rigp", interfaces={"rig.spend": {"version": 1}}))
        self.settings({"demo": {"local": True}, "draw": {"local": True}})  # rigp a draft: plainly not run here
        self.assertIn("rig.spend 由插件 rigp 提供，但 rigp 在這台沒開", self.rows()[0]["demo"][1])
        write(os.path.join(self.root, "plugins", "demo", "plugin.json"), good(name="demo", uses={"dc.post": 99}))
        write(os.path.join(self.root, "plugins", "rigp", "plugin.json"), "{broken")
        self.settings({"demo": {"local": True}, "rigp": {"local": True}, "draw": {"local": True}})
        self.assertEqual(self.rows()[0]["demo"][0], "blocked", "an engine interface: no plugin.json can offer it")

    def test_notes_name_the_folder_and_a_declared_one_not_here(self):
        settings = self.settings({"draw": {"local": True}, "demo": {"local": True},
                                  "far": {"source": "https://example.org/far.git", "version": "v1.0.0"},
                                  "progress": {"on": "host-a"}, "odd": {"source": "x"}})
        _, rows, _ = self.rows()
        said = plugin.external_notes(rows, settings, self.root)
        lang = plugin.language_notes({})[0]
        self.assertEqual(sorted(n for n, w in said if w == lang), ["demo", "draw"], "no language said (#release 11-20)")
        notes = dict((n, w) for n, w in said if w != lang)
        self.assertEqual(sorted(notes), ["draw", "far"])
        self.assertIn("資料夾叫 sketch，plugin.json 的 name 是 draw", notes["draw"])
        self.assertIn("plugins/draw", notes["draw"])
        self.assertIn("https://example.org/far.git v1.0.0", notes["far"])
        self.assertIn(os.path.join(self.root, "plugins", "far"), notes["far"])


class Expand(unittest.TestCase):
    def test_tokens(self):
        s = {"usage": {"channel": "100000000000000001", "plan": ["Max", 20]}}
        self.assertEqual(plugin.expand("{setting:usage.channel}", settings=s), "100000000000000001")
        self.assertEqual(plugin.expand("{setting:usage.plan}", settings=s), '["Max", 20]')
        self.assertEqual(plugin.expand("remind.py {setting:a.b}", settings={"a": {"b": []}}), "remind.py ", "no files: none")
        files = {"planner": {"schedule_files": ["~/english/schedule.json", "/data/有 空白.json"]}}
        with mock.patch.dict(os.environ, {"HOME": "/home/alice"}):
            self.assertEqual(plugin.expand("remind.py {setting:planner.schedule_files}", settings=files),
                             "remind.py /home/alice/english/schedule.json '/data/有 空白.json'")
        self.assertEqual(plugin.expand('"{plugin}/x.py"', folder="/p 中 文"), '"/p 中 文/x.py"')
        self.assertTrue(plugin.expand("{engine}/dcbot").endswith("/dcbot"))
        self.assertIn("python3", plugin.expand("{python}"))
        if os.path.exists("/usr/bin/python3"):
            with mock.patch.dict(os.environ, {"PATH": "/some/venv/bin:" + os.environ.get("PATH", "")}):
                self.assertEqual(plugin.expand("{python}"), "/usr/bin/python3", "not a venv's")

    def test_missing_ones_are_errors(self):
        with self.assertRaises(plugin.PluginError):
            plugin.expand("{setting:usage.nope}", settings={})
        with self.assertRaises(plugin.PluginError):
            plugin.expand("{plugin}/x")

    def test_home_is_read_when_expanding(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/alice", "ALT_ROOT": "/home/alice/altention"}):
            self.assertEqual(plugin.expand("~/.cache/progress/cron.out"), "/home/alice/.cache/progress/cron.out")
            self.assertEqual(plugin.expand("{root}/engine"), "/home/alice/altention/engine")
            with mock.patch.dict(os.environ, {"ALT_DATA": ""}):
                self.assertEqual(plugin.expand("{data}/logs"), "/home/alice/altention/data/logs")


if __name__ == "__main__":
    unittest.main()


class Overrides(unittest.TestCase):
    """C-37: plugins.<name>.schedules (core.schedules for the core's watch) overrides when, enabled, timezone; anything
    that cannot be used makes its item unknown, never the plugin.json's time instead."""
    D = {"name": "progress", "schedules": [
        {"name": "run", "when": {"every": "10m"}, "do": {"run": "x"}},
        {"name": "brief", "when": {"at": "08:00"}, "timezone": "machine", "do": {"message": "hi"}}]}
    CORE = {"name": "core", "cron": [{"name": "watch", "when": {"every": "15m", "offset": "machine", "after": "13m"}, "run": "w"},
                                     {"name": "sync", "when": {"every": "15m"}, "run": "s"},
                                     {"name": "supervisor", "when": "*/5 * * * *", "run": "v"}]}

    def eff(self, schedules, d=None, name="progress"):
        settings = {"core": {"schedules": schedules}} if name == "core" else {"plugins": {name: {"schedules": schedules}}}
        items, problems = plugin.effective_schedules(name, d or self.D, settings)
        return dict((i["name"], i) for i in items), problems

    def test_nothing_set_is_the_plugins_own(self):
        items, problems = plugin.effective_schedules("progress", self.D, {})
        self.assertEqual(([i["when"] for i in items], [i["source"] for i in items], problems),
                         ([{"every": "10m"}, {"at": "08:00"}], ["plugin", "plugin"], []))
        self.assertNotIn("source", self.D["schedules"][0], "the plugin.json is never changed")

    def test_when_enabled_and_timezone(self):
        items, problems = self.eff({"run": {"when": {"at": "03:00", "days": ["mon", "fri"]}},
                                    "brief": {"enabled": False, "timezone": None}})
        self.assertEqual(items["run"]["when"], {"at": "03:00", "days": ["mon", "fri"]})
        self.assertEqual(items["run"]["do"], {"run": "x"}, "do is never the instance's")
        self.assertEqual((items["run"]["source"], items["brief"]["source"], items["brief"]["enabled"]), ("instance", "instance", False))
        self.assertNotIn("timezone", items["brief"], "null: the instance's core.timezone")
        self.assertEqual(problems, [])

    def test_what_cannot_be_used_is_unknown_and_said(self):
        for o, said in (({"when": {"every": "7m"}}, "寫不成 cron"), ({"when": {"every": "90m"}}, "寫不成 cron"),
                        ({"when": {"at": "25:00"}}, "HH:MM"), ({"when": {"once": "2026-10-20 09:00"}}, "不認得 once"),
                        ({"when": {"at": "03:00", "days": ["monday"]}}, "days"), ({"when": {"every": "1h", "offset": "1h"}}, "offset"),
                        ({"when": {"every": "1h", "at": "03:00"}}, "剛好一種"), ({"wehn": {"every": "1h"}}, "不認得 wehn"),
                        ({"enabled": "false"}, "enabled"), ({"timezone": "Asia/Taipei"}, "timezone"), ("1h", "要是物件"),
                        ({"when": {"every": "10m", "after": "3m"}}, "after")):
            items, _ = self.eff({"run": o})
            self.assertIn(said, items["run"].get("unknown", ""), o)
            self.assertEqual(items["run"]["when"], {"every": "10m"}, "left as it was, and unknown")
            self.assertNotIn("unknown", items["brief"], "the other items are as they were")

    def test_a_name_that_matches_nothing_is_a_problem_and_changes_nothing(self):
        items, problems = self.eff({"rn": {"when": {"every": "1h"}}})
        self.assertEqual(problems, ["plugins.progress.schedules.rn：progress 沒有叫 rn 的排程（有：run、brief）"])
        self.assertEqual(items["run"]["source"], "plugin")

    def test_a_block_that_is_not_an_object_makes_every_item_unknown(self):
        for settings in ({"plugins": {"progress": {"schedules": ["run"]}}}, {"plugins": {"progress": "on"}}):
            items, _ = plugin.effective_schedules("progress", self.D, settings)
            self.assertTrue(all(i.get("unknown") for i in items), settings)

    def test_the_core_opens_its_watch_sync_and_engine_update(self):
        """C-37 C: the sync and the engine update may change their time too (never be turned off: they are how fixes
        arrive); the supervisor's lines may not."""
        items, problems = self.eff({"watch": {"when": {"every": "30m", "offset": "machine", "after": "13m"}},
                                    "sync": {"when": {"every": "1h"}}, "supervisor": {"enabled": False}}, self.CORE, "core")
        self.assertEqual((items["watch"]["source"], items["sync"]["source"], items["supervisor"].get("enabled", True)),
                         ("instance", "instance", True))
        self.assertEqual(problems, ["core.schedules.supervisor：這一版還不能改（核心只開放 watch、sync、engine-update、standby-watch、healthchecks）"])
        items, _ = self.eff({"sync": {"enabled": False}}, self.CORE, "core")
        self.assertIn("不能關", items["sync"]["unknown"])
        items, _ = self.eff({"watch": {"when": {"at": "03:00"}}}, self.CORE, "core")
        self.assertIn("只能寫 every", items["watch"]["unknown"])
        items, _ = self.eff({"watch": {"timezone": "machine"}}, self.CORE, "core")
        self.assertIn("timezone", items["watch"]["unknown"])
        items, _ = plugin.effective_schedules("core", self.CORE, {"core": {"schedules": 5}})
        self.assertEqual([bool(i.get("unknown")) for i in items], [True, True, False], "only what is open is held")

    def test_sync_interval_is_the_short_way_of_the_syncs_every(self):
        """C-37 C (manager 2026-10-16): sync.interval, written by instance.py init and said by its README, now works."""
        def sync(settings):
            items, problems = plugin.effective_schedules("core", self.CORE, settings)
            return dict((i["name"], i) for i in items)["sync"], problems
        it, problems = sync({"sync": {"interval": "1h"}})
        self.assertEqual((it["when"], it["source"], problems), ({"every": "1h"}, "instance", []))
        it, _ = sync({"sync": {"interval": "15m"}})
        self.assertEqual(it["source"], "plugin", "the core's own: no override (every new instance writes it)")
        it, _ = sync({"sync": {"interval": "7m"}})
        self.assertTrue(it["unknown"].startswith("sync.interval：every 7m 寫不成 cron"), it)
        it, _ = sync({"sync": {"interval": "1h"}, "core": {"schedules": {"sync": {"when": {"every": "30m"}}}}})
        self.assertEqual(it["when"], {"every": "30m"}, "core.schedules.sync comes first")
        engine = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        real = plugin.load(os.path.join(engine, "altention", "core.plugin.json"), core=True)
        own = next(c["when"] for c in real["cron"] if c["name"] == "sync")
        it = dict((i["name"], i) for i in plugin.effective_schedules("core", real, {"sync": {"interval": "1h"}})[0])["sync"]
        self.assertEqual(it["when"], dict(own, every="1h"), "its machine minute and its time after the update kept")
