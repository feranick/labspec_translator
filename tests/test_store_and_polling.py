"""Tests for Priority 1 performance & efficiency improvements:
- store.read() stat-keyed caching, deep-copy isolation, and invalidation
- bridge.Bridge.call() throttled heartbeat polling
- panel.state() reusing heartbeat/lock/question from status_ui.collect()
"""
from __future__ import annotations

import threading
import time

from labspec_translator import bridge, panel, store


def test_store_read_caches_by_stat_and_invalidates(tmp_path, monkeypatch):
    monkeypatch.setenv("LS6T_HOME", str(tmp_path))
    monkeypatch.setenv("LS6T_MODE", "labspec")
    store.clear_cache()

    calls = []
    orig_load = store._load

    def counting_load(p):
        calls.append(str(p))
        return orig_load(p)

    monkeypatch.setattr(store, "_load", counting_load)

    # Missing file returns {} without reading it
    assert store.read("sample.json") == {}
    assert calls == []

    # First read after write hits disk once; second read hits cache
    store.write("sample.json", {"a": 1, "nested": {"x": 2}})
    d1 = store.read("sample.json")
    assert d1 == {"a": 1, "nested": {"x": 2}}
    assert len(calls) == 1

    # Mutating returned dict does not corrupt cache
    d1["nested"]["x"] = 999
    d2 = store.read("sample.json")
    assert d2 == {"a": 1, "nested": {"x": 2}}
    assert len(calls) == 1

    # Writing invalidates cache and next read fetches updated data
    store.write("sample.json", {"a": 2, "nested": {"x": 3}})
    d3 = store.read("sample.json")
    assert d3 == {"a": 2, "nested": {"x": 3}}
    assert len(calls) == 2

    # Deleting the file clears cache entry and returns {}
    store.path("sample.json").unlink()
    assert store.read("sample.json") == {}


def test_a_failed_read_is_not_cached(tmp_path, monkeypatch):
    """Review of 2026.12.05.1 (5 Dec): one failed read (Windows holding the file during a replace, an antivirus scan)
    returned {} and was cached under the file's real signature: the learned values read as missing until the file
    next changed. Only a successful read is cached now."""
    monkeypatch.setenv("LS6T_HOME", str(tmp_path))
    monkeypatch.setenv("LS6T_MODE", "labspec")
    store.clear_cache()
    store.write("xcal.json", {"532@1800": {"a": 1.23}})
    orig_load = store._load
    monkeypatch.setattr(store, "_load", lambda p: None)          # the file cannot be read this moment
    assert store.read("xcal.json") == {}
    monkeypatch.setattr(store, "_load", orig_load)
    assert store.read("xcal.json") == {"532@1800": {"a": 1.23}}  # the next read, file unchanged
    # a file being written (half a JSON text) is not cached either
    p = store.path("xcal.json")
    good = p.read_text(encoding="utf-8")
    st = p.stat()
    p.write_text(good[: len(good) // 2], encoding="utf-8")
    assert store.read("xcal.json") == {}
    p.write_text(good, encoding="utf-8")
    import os
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert store.read("xcal.json") == {"532@1800": {"a": 1.23}}


def test_bridge_call_throttles_heartbeat_polling(tmp_path, monkeypatch):
    b = bridge.Bridge(tmp_path)
    (tmp_path / "heartbeat.txt").write_text("state=idle\nprotocol=1\nversion=test\n", encoding="utf-8")

    hb_calls = 0
    orig_hb = b.heartbeat

    def counting_hb():
        nonlocal hb_calls
        hb_calls += 1
        return orig_hb()

    monkeypatch.setattr(b, "heartbeat", counting_hb)

    def responder():
        # Wait ~0.35 s (> 15 polls at poll_s=0.02, < 0.5 s throttle) before answering
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cmds = list(b.inbox.glob("*.cmd"))
            if cmds:
                seq = cmds[0].stem
                time.sleep(0.35)
                (b.outbox / f"{seq}.res").write_text(f"seq={seq}\nok=1\n", encoding="utf-8")
                return
            time.sleep(0.01)

    t = threading.Thread(target=responder, daemon=True)
    t.start()
    res = b.call("ping", timeout_s=5.0, poll_s=0.02)
    t.join(timeout=2.0)

    assert res["ok"] is True
    # Only the pre-call alive() check ran; the ~17 inner poll iterations did not re-read heartbeat.txt
    assert hb_calls <= 2


def test_panel_state_reuses_collect_heartbeat_and_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("LS6T_HOME", str(tmp_path))
    monkeypatch.setenv("LS6T_OUT", str(tmp_path / "out"))
    monkeypatch.setenv("LS6T_MODE", "sim")

    hb_calls = 0
    orig_hb = bridge.Bridge.heartbeat

    me = threading.get_ident()

    def counting_hb(self):
        nonlocal hb_calls
        if threading.get_ident() == me:     # this test's reads only (a panel's refresh thread may still run)
            hb_calls += 1
        return orig_hb(self)

    monkeypatch.setattr(bridge.Bridge, "heartbeat", counting_hb)
    # Stub session_context so its internal heartbeat read does not conflate with panel.state()'s
    monkeypatch.setattr(bridge, "session_context", lambda: {})

    s = panel.state(read_status=False)
    assert "bridge" in s and "question" in s
    # status_ui.collect() reads heartbeat once; panel.state() must not read it a second time
    assert hb_calls == 1
    # Internal keys from collect() must not leak into page_state()
    ps = panel.page_state(s)
    assert not any(k.startswith("_") for k in ps)
