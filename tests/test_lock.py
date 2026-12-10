"""ADOPTING_LABT 11.1, item 3 (2026.12.10.8): ls6t's instrument lock is labt's InstrumentLock. A request waits in the
queue while another process holds the instrument (the queued state says who) and runs when it is freed; a STOP ends
the wait; a record whose process is gone is no holder."""
import json
import os
import time

from helpers import SETUP, hold_lock, lock_held_elsewhere
from labspec_translator import api, config, runner
from labspec_translator import sim as S

SP = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP), "acquire": {"center_cm1": 520.7,
                                                                                     "exposure_s": 0.2}}


def _until(fn, s=30.0):
    end = time.time() + s
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    return fn()


def _queued(f):
    """The request's state when it is 'queued' (read once), else None."""
    st = runner.read_json(os.path.join(f, "state.json"), {}) or {}
    return st if st.get("state") == "queued" and st.get("reason") else None     # the runner's, saying why


def test_a_request_queues_while_another_process_holds_the_instrument_then_runs():
    S.ensure(config.active_bridge_dir())
    other = lock_held_elsewhere("action:shutter_verify", action="shutter_verify")
    try:
        r = api.start({"s": SP}, inline=True)
        f = r["request"]
        st = _until(lambda: _queued(f))
        assert st and st["state"] == "queued" and "busy with shutter_verify" in st["reason"], st
        assert runner.current_lock()["action"] == "shutter_verify"
    finally:
        other.release()
    done = api.status(f, wait_s=90)
    assert done["state"] == "done", done.get("why") or done.get("state")
    assert runner.current_lock() is None                         # released at the end


def test_a_stop_ends_the_wait_in_the_queue():
    S.ensure(config.active_bridge_dir())
    with lock_held_elsewhere("C:\\\\other\\\\run_x", user="LAB\\\\other"):
        r = api.start({"s": SP}, inline=True)
        f = r["request"]
        assert _until(lambda: _queued(f))
        api.cancel(f, by="the chat (cancel)")
        st = api.status(f, wait_s=30)
    assert st["state"] == "cancelled" and "while queued" in (st.get("why") or ""), st


def test_a_record_left_by_a_gone_process_is_no_holder():
    lp = runner.lock_path()
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(json.dumps({"request": "C:\\\\gone\\\\run_y", "pid": os.getpid(), "time": time.time()}))
    assert runner.current_lock() is None and runner.other_lock() is None
    assert not runner.lock_alive(json.loads(lp.read_text()))
    with hold_lock("C:\\\\mine\\\\run_z"):                          # whoever takes the lock replaces the record
        assert runner.current_lock()["request"] == "C:\\\\mine\\\\run_z"
        assert json.loads(lp.read_text())["took_over_from"]["request"] == "C:\\\\gone\\\\run_y"
    assert runner.current_lock() is None and not lp.exists()
