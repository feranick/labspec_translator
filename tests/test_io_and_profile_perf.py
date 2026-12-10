"""Tests for Audit Priority 5: bounded JSONL tail reading and discovery_latest.txt caching."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from labspec_translator import api, facility, io_util, profile as P, status_ui


def test_tail_lines_edge_cases(tmp_path: Path):
    missing = tmp_path / "missing.log"
    assert io_util.tail_lines(missing, 5) == []
    assert io_util.tail_jsonl(missing, 5) == []

    empty = tmp_path / "empty.log"
    empty.write_text("", encoding="utf-8")
    assert io_util.tail_lines(empty, 5) == []
    assert io_util.tail_jsonl(empty, 5) == []

    small = tmp_path / "small.log"
    small.write_text("line1\nline2\n", encoding="utf-8")
    assert io_util.tail_lines(small, 0) == []
    assert io_util.tail_lines(small, -3) == []
    assert io_util.tail_lines(small, 10) == ["line1", "line2"]
    assert io_util.tail_lines(small, 1) == ["line2"]

    no_nl = tmp_path / "no_nl.log"
    no_nl.write_text("\ufefffirst\nsecond", encoding="utf-8")
    assert io_util.tail_lines(no_nl, 2) == ["first", "second"]


def test_tail_lines_multichunk_blanks_and_utf8_boundaries(tmp_path: Path):
    # Mix ASCII, multi-byte UTF-8 (µm, cm⁻¹), and blank lines; verify every small chunk_size matches full splitlines.
    records = []
    for i in range(60):
        records.append(json.dumps({"i": i, "note": f"spot {i}: 520.7 cm⁻¹ @ 100 µm"}, ensure_ascii=False))
        if i % 7 == 0:
            records.append("   ")
            records.append("")
    p = tmp_path / "utf8.jsonl"
    p.write_text("\n".join(records) + "\n", encoding="utf-8")

    expected_lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for chunk_size in (7, 13, 29, 64, 256, 16384):
        for n in (1, 5, 15, 60, 100):
            got = io_util.tail_lines(p, n, chunk_size=chunk_size)
            assert got == expected_lines[-n:], f"mismatch for chunk_size={chunk_size}, n={n}"
            parsed = io_util.tail_jsonl(p, n, chunk_size=chunk_size)
            assert [r["i"] for r in parsed] == list(range(60))[-n:]
            assert all("cm⁻¹" in r["note"] and "µm" in r["note"] for r in parsed)


def test_tail_jsonl_skips_malformed_lines(tmp_path: Path):
    p = tmp_path / "mixed.jsonl"
    p.write_text(
        "\n".join([
            json.dumps({"i": 0}),
            "not valid json",
            json.dumps({"i": 1}),
            "{broken",
            json.dumps({"i": 2}),
        ]) + "\n",
        encoding="utf-8",
    )
    assert io_util.tail_jsonl(p, 5, chunk_size=16) == [{"i": 0}, {"i": 1}, {"i": 2}]
    assert io_util.tail_jsonl(p, 2, chunk_size=16) == [{"i": 2}]


def test_log_readers_preserve_ordering_contracts(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LS6T_HOME", str(tmp_path))

    # rejected_log: oldest first of the last n
    (tmp_path / "rejected_log.jsonl").write_text(
        "".join(json.dumps({"i": i}) + "\n" for i in range(15)), encoding="utf-8"
    )
    assert [r["i"] for r in api.rejected_log(4)] == [11, 12, 13, 14]

    # action_log: newest first of the last limit
    (tmp_path / "instrument_log.jsonl").write_text(
        "".join(json.dumps({"i": i, "action": "set"}) + "\n" for i in range(15)), encoding="utf-8"
    )
    assert [r["i"] for r in api.action_log(4)] == [14, 13, 12, 11]

    # policy_log: newest first of the last n
    monkeypatch.setattr(facility.FAC, "policy_log_path", lambda: tmp_path / "policy_log.jsonl")
    monkeypatch.setattr(facility.FAC, "folder", lambda: tmp_path)
    (tmp_path / "policy_log.jsonl").write_text(
        "".join(json.dumps({"i": i, "change": f"c{i}"}) + "\n" for i in range(15)), encoding="utf-8"
    )
    assert [r["i"] for r in facility.policy_log(4)] == [14, 13, 12, 11]

    # status_ui._tail_jsonl: oldest first of the last n
    ll = tmp_path / "laser_log.jsonl"
    ll.write_text("".join(json.dumps({"i": i}) + "\n" for i in range(10)), encoding="utf-8")
    assert [r["i"] for r in status_ui._tail_jsonl(ll, 3)] == [7, 8, 9]


def test_profile_dump_cache_hits_and_invalidates(tmp_path: Path, monkeypatch):
    P.clear_dump_cache()
    dump = tmp_path / "discovery_latest.txt"
    dump.write_text("time=2026-12-05T10:00:00\nmotor.Grating.present=1\n", encoding="utf-8")

    reads = {"n": 0}
    real_read_text = P.read_text

    def counted_read_text(path):
        reads["n"] += 1
        return real_read_text(path)

    monkeypatch.setattr(P, "read_text", counted_read_text)

    kv1 = P._read_dump_kv(dump)
    kv2 = P._read_dump_kv(dump)
    txt = P._read_dump_text(dump)
    assert reads["n"] == 1
    assert kv1 == kv2 == {"time": "2026-12-05T10:00:00", "motor.Grating.present": "1"}
    assert "motor.Grating.present=1" in txt

    # Returned dict is a copy: mutating it must not corrupt cache
    kv1["extra"] = "mutated"
    assert "extra" not in P._read_dump_kv(dump)
    assert reads["n"] == 1

    # Modifying the file invalidates the cache
    dump.write_text("time=2026-12-05T11:00:00\nmotor.Grating.present=1\n", encoding="utf-8")
    st = dump.stat()
    os.utime(dump, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    kv3 = P._read_dump_kv(dump)
    assert reads["n"] == 2
    assert kv3["time"] == "2026-12-05T11:00:00"

    # clear_dump_cache forces a fresh read
    P.clear_dump_cache()
    P._read_dump_kv(dump)
    assert reads["n"] == 3
    _ = time.time()
