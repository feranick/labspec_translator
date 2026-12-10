"""The operator's go-ahead answered in the chat (the MCP tool `confirm`, operator.chat_answers): study_status shows
the question as awaiting_confirmation with its question_id; confirm takes only the question still waiting; the
bridge records that the answer came from the chat."""
import json
import os
import threading
import time
from pathlib import Path

from helpers import SETUP, hold_lock, run_inline
from labspec_translator import api, config, runner
from labspec_translator import profile as P
from labspec_translator import sim as S
from labspec_translator.bridge import Bridge


def _request_waiting(text="ls6t: about to expose ... Continue?"):
    """A request holding the instrument and waiting for the operator, its bridge command really waiting."""
    f = config.out_dir() / "run_29991231_235959_confirm"
    f.mkdir(parents=True, exist_ok=True)
    (f / "request.json").write_text(json.dumps({"studies": ["s"], "created": time.time()}))
    (f / "studies.json").write_text(json.dumps({"s": {"kind": "spectrum"}}))
    (f / "state.json").write_text(json.dumps({"state": "running", "pid": os.getpid()}))
    (f / "waiting.json").write_text(json.dumps({"for": "operator", "verb": "confirm", "text": text,
                                                "since": time.time(), "answer_in": "the chat or LabSpec",
                                                "choices": ["yes", "no"]}))
    hold_lock(f)                     # the request holds the instrument (labt's lock; conftest releases it)
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")      # the sim operator is away from LabSpec
    got = {}
    th = threading.Thread(target=lambda: got.update(Bridge().call("confirm", timeout_s=60, remote=1, text=text,
                                                                  answer_where="the chat")), daemon=True)
    th.start()
    return f, got, th


def _awaiting(f):
    for _ in range(50):
        st = api.status(str(f))
        if st.get("awaiting_confirmation"):
            return st
        time.sleep(0.1)
    return st


def test_confirm_from_the_chat():
    S.ensure(config.active_bridge_dir())
    assert P.load()["operator"]["chat_answers"] is True                  # on by default (as on phnt)
    assert api.profile_set("operator.chat_answers", "false")["ok"]
    f, got, th = _request_waiting()
    # turned off by a person: study_status says to answer in LabSpec, and confirm refuses
    time.sleep(0.5)
    st = api.status(str(f))
    assert "awaiting_confirmation" not in st and "LabSpec" in st["next"]
    r = api.confirm(str(f), "yes", "1")
    assert not r["ok"] and "operator.chat_answers" in r["error"], r
    assert api.profile_set("operator.chat_answers", "true")["ok"]
    st = _awaiting(f)
    a = st["awaiting_confirmation"]
    assert a["question"].startswith("ls6t: about to expose") and a["choices"] == ["yes", "no"] and a["question_id"]
    assert "word for word" in st["next"] and "never on your own" in st["next"]
    # another question's id, an answer that is not a choice, another request: refused
    assert "no longer" in api.confirm(str(f), "yes", "0")["error"]
    assert not api.confirm(str(f), "sure", a["question_id"])["ok"]
    other = config.out_dir() / "run_29991231_235958_other"
    other.mkdir()
    (other / "request.json").write_text("{}")
    assert "not the request holding" in api.confirm(str(other), "yes", a["question_id"])["error"]
    r = api.confirm(str(f), "Yes", a["question_id"])
    assert r["ok"] and r["answered"] == "yes", r
    th.join(10)
    assert got.get("answer") == "yes" and got.get("answered_in") == "the chat", got
    (f / "waiting.json").unlink()
    assert "no question is waiting" in api.confirm(str(f), "yes", a["question_id"])["error"]


def test_a_run_goes_ahead_with_the_chats_yes():
    """By default (operator.chat_answers) the runner asks remotely (LabSpec's non-blocking window names the chat),
    and the request runs after the person's Yes given through confirm."""
    S.ensure(config.active_bridge_dir())
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")      # the sim operator is away from LabSpec
    res = {}
    sp = {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP),
          "acquire": {"center_cm1": 520.7, "exposure_s": 0.2}}
    th = threading.Thread(target=lambda: res.update(run_inline({"s": sp})), daemon=True)
    th.start()
    req = None
    for _ in range(300):
        lock = runner.read_json(runner.lock_path(), None)
        if lock and lock.get("request"):
            req = lock["request"]
            st = api.status(req)
            if st.get("awaiting_confirmation"):
                break
        time.sleep(0.1)
    assert req and st.get("awaiting_confirmation"), st
    w = json.loads((Path(req) / "waiting.json").read_text())
    assert w["answer_in"] == "the chat (Yes or No), or No in LabSpec"
    r = api.confirm(req, "yes", st["awaiting_confirmation"]["question_id"])
    assert r["ok"], r
    th.join(90)
    s = res["studies"]["s"]
    assert s["reliable"] and s.get("ok", True), s.get("unreliable_because")
    log_ = (Path(res["request"]) / "runner.log").read_text()
    assert "-> confirm" in log_
    # where the go-ahead was answered, in the result itself (T9.46, 2 Dec: only runner.log said)
    ga = s["checks"]["go_ahead"]
    assert ga["answer"] == "yes" and ga["answered_in"] == "the chat" and ga["waited_s"] >= 0, ga


def test_the_confirm_tool_is_offered():
    import pytest
    pytest.importorskip("mcp")
    from labspec_translator import mcp_server
    assert callable(mcp_server.confirm) and "awaiting_confirmation" in mcp_server.INSTRUCTIONS
    assert "never on your own" in (mcp_server.confirm.__doc__ or "")


def test_the_flat_tool_returns_the_question_at_once():
    """measure_spectrum (the flat tools) returns as soon as a question the chat can answer waits, with it in its
    answer (2026-12-01: the tool waited 90 s and its summary never showed the question)."""
    S.ensure(config.active_bridge_dir())
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")
    t0 = time.time()
    r = api.measure_spectrum(532, 520.7, exposure_s=0.2, accumulations=1, grating=1800, filter="10%",
                             objective="x100", peak_cm1=520.7, wait_total_s=60, inline=True)
    assert time.time() - t0 < 30 and not r["done"], r
    a = r["awaiting_confirmation"]
    assert a["question"].startswith("ls6t is about to expose") and "word for word" in r["next"]
    assert "the chat" in r["waiting_for"]
    assert api.confirm(r["request"], "yes", a["question_id"])["ok"]
    done = api.status(r["request"], wait_s=90)
    assert done["state"] == "done", done.get("why")
    assert api._summary(done)["studies"]["spectrum"]["go_ahead_answered_in"] == "the chat"


def test_a_cancel_while_the_go_ahead_waits_is_a_cancel():
    """T9.53, 2 Dec: a cancel from the chat while the go-ahead waited was recorded as "the operator declined in
    LabSpec" (stopped_by operator). It is a cancel, from where it came, with nothing exposed; the question says
    LabSpec can answer No only."""
    S.ensure(config.active_bridge_dir())
    (config.active_bridge_dir() / "sim_remote_wait").write_text("1")
    r = api.measure_spectrum(532, 520.7, exposure_s=0.2, accumulations=1, grating=1800, filter="10%",
                             objective="x100", peak_cm1=520.7, wait_total_s=60, inline=True)
    assert r["awaiting_confirmation"]["also_answerable_in"] == "the chat (Yes or No), or No in LabSpec", r
    api.cancel(r["request"], by="STOP in the ls6t session window")
    done = api.status(r["request"], wait_s=60)
    assert done["state"] == "cancelled", done.get("why")
    assert "cancelled while the go-ahead was waiting (STOP in the ls6t session window): nothing was exposed" in \
        done["why"] and "declined" not in done["why"], done.get("why")
    st = json.loads((Path(r["request"]) / "state.json").read_text())
    assert st["stopped_by"] == "cancel" and st["stopped_from"] == "STOP in the ls6t session window", st
