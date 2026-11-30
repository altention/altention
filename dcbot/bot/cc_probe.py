"""The probe (C-162, design section 2.1 and 5.3): is a Claude Code version itself broken, or was it the channels?

A fresh conversation, opened exactly as a channel's is (the same file, settings and hooks, the installation's
permission mode, the same startup-dialog answers), in a fixed empty folder of the bot's state, on the bot's own tmux
server, with Haiku. Four steps:
  1 it comes up and shows its prompt box;
  2 one message, and its Stop hook;
  3 the prompt box again after the reply (a common break: it opens, and after one turn the box is not one the bot
    knows);
  4 closed, opened again with --resume, asked what it was told: it says it (--resume broken otherwise).
Its hook events carry DCBOT_CHANNEL=PROBE: the pump hands them here and nowhere else (not posted, not in #audit).
ALTENTION_BACKGROUND=1 keeps chatlog (and progress) away; ALT_PROBE=1 keeps `dchook --global` away.
The real HOME and the one login are used, as every channel does (section 5.3: never a second copy of the login).
The session it made is removed by its own transcript path afterwards; the folder is emptied before each run.
"""
import asyncio
import json
import os
import re
import secrets
import shutil
import time

from altention import background
from altention import text as alt_text
from altention.connectors.claude_code import launch as cc_launch
from altention.connectors.claude_code import screen
from altention.connectors.claude_code import sessions as cc_sessions

from . import cc_health, config, tmuxio
from .childwait import reap

PROBE = "probe"            # the DCBOT_CHANNEL of its events
SESSION = "cc-probe"       # its tmux session, on the bot's own server
MODEL = "haiku"
START_SECS = 90
REPLY_SECS = 180
# The reason of each step, when nothing more particular is known: (kind, words). A kind is the same in every language
# (cc_watch compares the kinds of two failures); the words are looked up when said (plain words, #release 11-07).
STEPS = {1: ("no_box", "cc_probe.step_no_box"), 2: ("no_reply", "cc_probe.step_no_reply"),
         3: ("no_box", "cc_probe.step_no_box_after"), 4: ("forgot", "cc_probe.step_forgot")}
WORD = re.compile(r"\bw[0-9a-f]{6}\b")  # the word step 2 asks it to remember (cc_drill's fake API looks for it)


def new_word():
    return "w" + secrets.token_hex(3)


def folder():
    return os.path.join(config.STATE, "cc-probe")


def attachments():
    """The folder the probe's conversation reads without asking, as a channel reads its attachments folder."""
    return os.path.join(folder(), "attachments")


class Probe(object):
    def __init__(self, settings_file, permission_of):
        self.settings_file, self.permission_of = settings_file, permission_of
        self.lock = asyncio.Lock()
        self.session_id = self.transcript = None
        self.stopped = None
        self.said = ""

    def event(self, ev):
        """An event of the probe's conversation (the pump's, channel PROBE)."""
        if ev.get("session_id"):
            self.session_id = ev["session_id"]
        if ev.get("transcript_path"):
            self.transcript = ev["transcript_path"]
        if ev.get("hook_event_name") == "Stop" and self.stopped is not None:
            self.said = ev.get("last_assistant_message") or ""
            self.stopped.set()

    def env(self):
        return background.env(dict(tmuxio_env(), DCBOT_ROOT=config.ROOT, DCBOT_CHANNEL=PROBE, ALT_PROBE="1",
                                   DISABLE_AUTOUPDATER="1"))  # (an older version probed must not install the new one)

    async def opened(self, binary, permission, resume):
        """Open it (`resume`: the conversation to go on with) until its prompt box shows: None, or (kind, words) of
        why not."""
        await tmuxio.kill(SESSION)
        os.makedirs(attachments(), exist_ok=True)  # a folder handed as a channel's attachments folder is (in the
        # engine's repository, as theirs: a question about trusting it fails the probe as it would stop a channel)
        argv = cc_launch.command(binary, alt_text.t("cc_probe.launch_note"), MODEL, permission,
                                 settings=self.settings_file, resume=resume, dirs=[attachments()])
        if not await tmuxio.start(SESSION, folder(), argv, self.env()):
            return "no_window", alt_text.t("cc_probe.no_window")
        t0 = time.time()
        while time.time() - t0 < START_SECS:
            end = await tmuxio.ended(SESSION)
            if end:
                how = (alt_text.t("cc_probe.end_status", status=end["status"]) if end["status"] else
                       alt_text.t("cc_probe.end_signal", signal=end["signal"]) if end["signal"] else
                       alt_text.t("cc_probe.end_unknown"))
                return "ended", alt_text.t("cc_probe.ended", how=how)
            view = await tmuxio.raw_screen(SESSION)
            key = screen.startup_key(view)
            if key:
                await tmuxio.keys(SESSION, key)
            elif screen.has_prompt(view):
                return None
            await asyncio.sleep(0.5)
        return "no_box", alt_text.t("cc_probe.no_box_timeout", start_secs=START_SECS)

    async def ask(self, text):
        self.stopped, self.said = asyncio.Event(), ""
        await tmuxio.type_text(SESSION, text)
        await asyncio.sleep(0.3)
        await tmuxio.keys(SESSION, "Enter")
        try:
            await asyncio.wait_for(self.stopped.wait(), REPLY_SECS)
        except asyncio.TimeoutError:
            return False
        return True

    async def screen_now(self):
        try:
            return await tmuxio.raw_screen(SESSION)
        except Exception:
            return ""

    async def run(self, binary):
        """Probe the Claude Code file `binary`: {"ok": bool, "step": 1-4 (the one that failed), "why": words,
        "kind": the kind of reason, the same in every language (STEPS, opened()), "screen": what the pane showed
        then}; {"ok": None, "why": …} when it could not be run at all (no permission
        mode set: nothing is opened without one, C-121)."""
        async with self.lock:
            try:
                permission = self.permission_of({})
            except Exception as e:
                return {"ok": None, "why": str(e)}
            shutil.rmtree(folder(), ignore_errors=True)
            os.makedirs(folder(), exist_ok=True)
            self.session_id = self.transcript = None
            cc_health.note_probe_session(SESSION)
            word = new_word()
            try:
                return await self.steps(binary, permission, word)
            finally:
                await tmuxio.kill(SESSION)
                self.forget_session()
                cc_health.note_probe_session(None)

    async def steps(self, binary, permission, word):
        def failed(step, reason=None, view=""):
            kind, why = reason or (STEPS[step][0], alt_text.t(STEPS[step][1]))
            return {"ok": False, "step": step, "kind": kind, "why": why, "screen": view}
        reason = await self.opened(binary, permission, None)
        if reason:
            return failed(1, reason, await self.screen_now())
        if not await self.ask(alt_text.t("cc_probe.ask_remember", word=word)):
            return failed(2, view=await self.screen_now())
        await asyncio.sleep(1)
        view = await self.screen_now()
        if not screen.has_prompt(view):
            return failed(3, view=view)
        if not self.session_id:
            return failed(4, ("no_session", alt_text.t("cc_probe.no_session")))
        reason = await self.opened(binary, permission, self.session_id)
        if reason:
            return failed(4, (reason[0], alt_text.t("cc_probe.on_resume", why=reason[1])), await self.screen_now())
        if not await self.ask(alt_text.t("cc_probe.ask_word")) or word not in self.said:
            return failed(4, view=await self.screen_now())
        return {"ok": True}

    async def print_check(self, binary):
        """stream-json on its own (C-162, manager 11-07): one `claude -p --output-format stream-json` turn in the
        probe's folder, as a print channel's is (the same settings, the installation's permission mode, Haiku).
        {"ok": True} when a result event came that is not an error; {"ok": False, "why": …}; {"ok": None, …} when
        it could not be run (no permission mode)."""
        async with self.lock:
            try:
                permission = self.permission_of({})
            except Exception as e:
                return {"ok": None, "why": str(e)}
            os.makedirs(folder(), exist_ok=True)
            self.transcript = None
            cmd = [binary, "-p", "--model", MODEL, "--output-format", "stream-json", "--verbose",
                   "--permission-mode", permission, "--settings", self.settings_file]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    cwd=folder(), env=dict(os.environ, **self.env()))  # (this process's environment, and the probe's marks)
                out, err = await asyncio.wait_for(proc.communicate(alt_text.t("cc_probe.ask_ok").encode()), REPLY_SECS)
            except asyncio.TimeoutError:
                await reap(proc)
                return {"ok": False, "why": alt_text.t("cc_probe.reply_timeout", reply_secs=REPLY_SECS)}
            except OSError as e:
                return {"ok": False, "why": alt_text.t("cc_probe.cannot_run", error=e)}
            finally:
                for _ in range(20):  # its hooks' events name its conversation file (the pump hands them here)
                    if self.transcript:
                        break
                    await asyncio.sleep(0.2)
                self.forget_session()
            for line in out.decode("utf-8", "replace").splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("type") == "result" and not ev.get("is_error"):
                    return {"ok": True}
            why = cc_health.tail(err.decode("utf-8", "replace"), 3) or alt_text.t("cc_probe.no_result", returncode=proc.returncode)
            return {"ok": False, "why": why}

    async def text_check(self, binary):
        """`claude -p --output-format text` gives words (layer 3; !cctest only)."""
        async with self.lock:
            try:
                permission = self.permission_of({})
            except Exception as e:
                return {"ok": None, "why": str(e)}
            os.makedirs(folder(), exist_ok=True)
            self.transcript = None
            cmd = [binary, "-p", "--model", MODEL, "--output-format", "text", "--permission-mode", permission,
                   "--settings", self.settings_file]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    cwd=folder(), env=dict(os.environ, **self.env()))  # (this process's environment, and the probe's marks)
                out, err = await asyncio.wait_for(proc.communicate(alt_text.t("cc_probe.ask_ok").encode()), REPLY_SECS)
            except asyncio.TimeoutError:
                await reap(proc)
                return {"ok": False, "why": alt_text.t("cc_probe.reply_timeout", reply_secs=REPLY_SECS)}
            except OSError as e:
                return {"ok": False, "why": alt_text.t("cc_probe.cannot_run", error=e)}
            finally:
                for _ in range(20):
                    if self.transcript:
                        break
                    await asyncio.sleep(0.2)
                self.forget_session()
            if proc.returncode == 0 and out.strip():
                return {"ok": True}
            return {"ok": False, "why": cc_health.tail(err.decode("utf-8", "replace"), 3) or alt_text.t("cc_probe.no_output", returncode=proc.returncode)}

    def forget_session(self):
        """Remove the probe's conversation file: only the one its own events named, and only where Claude Code
        keeps its conversations."""
        path = self.transcript
        if not path or not path.endswith(".jsonl"):
            return
        projects = os.path.realpath(os.path.join(cc_sessions.config_dir(), "projects"))
        real = os.path.realpath(path)
        if real.startswith(projects + os.sep):
            try:
                os.remove(real)
            except OSError:
                pass


def tmuxio_env():
    from .tmux_bridge import RESUME_ENV  # (the bridge imports this module's users: no import at the top)
    env = dict(RESUME_ENV)
    if not (os.environ.get("LC_ALL") or os.environ.get("LANG")):
        env["LANG"] = "C.UTF-8"
    return env
