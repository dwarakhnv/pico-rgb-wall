# boot.py - runs before main.py on every start. Finishes GitHub updates and
# undoes one that doesn't work. Does nothing when no update is in progress.
#
# Updates never replace this file: it is the safety net. If it ever has to
# change, upload it over USB.
#
#   ota/new/   files downloaded and checked by updater.py
#   ota/old/   the files they replaced
#   ota/state.json   {"step": "ready" | "trial" | "undo", "files": [...], "tries": n}
#
# Every step can be cut off by a power failure and is simply redone.

import json
import os

STATE = "ota/state.json"
MAX_TRIES = 2               # starts a new version gets to prove itself
TRIAL_MS = 180000           # it must report "working" within this time


def _exists(p):
    try:
        os.stat(p)
        return True
    except OSError:
        return False


def _save(state):
    with open(STATE + ".tmp", "w") as f:
        json.dump(state, f)
    try:
        os.rename(STATE + ".tmp", STATE)
    except OSError:                     # desktop Windows (tests)
        os.remove(STATE)
        os.rename(STATE + ".tmp", STATE)


def _flat(path):
    return path.replace("/", "__")


def _mkdirs(path):
    parts = path.split("/")[:-1]
    for i in range(len(parts)):
        try:
            os.mkdir("/".join(parts[:i + 1]))
        except OSError:
            pass


def _install(files):
    for p in files:
        new, old = "ota/new/" + _flat(p), "ota/old/" + _flat(p)
        if not _exists(new):
            continue                    # done before the power went
        if _exists(p):
            if _exists(old):
                os.remove(p)            # can't happen, but never lose "old"
            else:
                os.rename(p, old)
        _mkdirs(p)
        os.rename(new, p)


def _undo(files, added):
    for p in files:
        old = "ota/old/" + _flat(p)
        if _exists(old):
            if _exists(p):
                os.remove(p)
            os.rename(old, p)
        elif p in added and _exists(p):
            os.remove(p)                # the update had added this file


def _guard():
    """Restart if the new version doesn't report in, even if it crashed."""
    global _timer               # kept, or it would be garbage collected
    import machine
    try:
        _timer = machine.Timer(-1)
        _timer.init(mode=machine.Timer.ONE_SHOT, period=TRIAL_MS,
                    callback=lambda t: _expired())
    except Exception as e:
        print("[ota] no trial timer:", repr(e))


def _expired():
    import machine
    if _exists(STATE):       # Updater.confirm() removes it
        machine.reset()


def run():
    try:
        with open(STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return
    step = state.get("step")
    files = state.get("files", [])
    if step == "ready":
        print("[ota] installing %d files" % len(files))
        _install(files)
        state["step"] = step = "trial"
        state["tries"] = 0
        _save(state)
    if step == "trial":
        if state["tries"] >= MAX_TRIES:
            state["step"] = step = "undo"
            _save(state)
        else:
            state["tries"] += 1
            _save(state)
            print("[ota] trying the new version, start %d of %d" % (state["tries"], MAX_TRIES))
            _guard()
    if step == "undo":
        print("[ota] the new version didn't work, putting the old one back")
        _undo(files, state.get("added", []))
        with open("ota/failed.json", "w") as f:
            json.dump({"commit": state.get("commit")}, f)
        os.remove(STATE)


if __name__ == "__main__":      # not when updater.py imports the helpers above
    try:
        run()
    except Exception as e:
        print("[ota] boot step failed:", repr(e))
