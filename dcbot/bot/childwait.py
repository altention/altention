"""A child process ended without waiting on it for ever (restart hang 2026-11-20).

Python 3.12's Process.wait() wakes only once the process has exited AND its stdout/stderr pipes are closed. A pipe
kept open by another process (ssh's ControlMaster: a mux client hands its fds to the master, or ControlPersist forks
one that keeps stderr) makes a wait() after kill() never return: the task waiting is never done, and asyncio.run's
end waits on it, so the bot never exits. reap() waits a few seconds at most, then closes the pipes itself (which
wakes the waiters). Standard library only: dcremote's copy of the bot modules imports remote.py, which uses this."""
import asyncio

SECS = 5  # what a process killed is given to be gone (pipes and all) before its pipes are closed here


async def reap(proc, secs=None, kill=True):
    """Its exit code, or None when it never said one. `kill`: killed first; otherwise waited on `secs`, then killed.
    Never longer than about twice `secs` (SECS) in all; never raises (but a cancel of the caller, as any await)."""
    secs = SECS if secs is None else secs
    if not kill:
        try:
            return await asyncio.wait_for(proc.wait(), secs)
        except asyncio.TimeoutError:
            pass
    try:
        proc.kill()
    except (ProcessLookupError, OSError):
        pass
    try:
        return await asyncio.wait_for(proc.wait(), secs)
    except asyncio.TimeoutError:
        pass
    transport = getattr(proc, "_transport", None)  # (asyncio.subprocess.Process: its pipes' only owner)
    if transport is not None:
        try:
            transport.close()  # its pipes closed: the waiters are woken, nothing is left for the loop's end
        except Exception:
            pass
    print("reap: pid %s still had its pipes open %d s after it was killed: closed them" % (getattr(proc, "pid", "?"), secs),
          flush=True)
    return proc.returncode
