"""ADOPTING_LABT step 12, item 5: every facility limit ls6t gives labt (labt_instrument.LIMITS) refuses a study over it
for a facility user, in the policy's words, while the same study within it passes. dsxt found two of its profile's
limits that nothing checked; this test fails when a Limit is added without a case here."""
import pytest

from helpers import SETUP
from labspec_translator import api, facility as FA
from labspec_translator.labt_instrument import INSTRUMENT
import test_facility
from test_facility import _as_user

fac = test_facility.fac                      # the facility folder fixture, found by pytest under this name


def _sp(**acq):
    return {"kind": "spectrum", "sample": {"name": "Si"}, "setup": dict(SETUP, filter="1%"),
            "acquire": dict({"center_cm1": 520.7, "exposure_s": 0.2}, **acq)}


# limit key: (the user's own cap, a study within it, the same study over it)
CASES = {
    "laser_power_pct_max": (10, {**_sp(), "setup": dict(SETUP, filter="10%")},
                            {**_sp(), "setup": dict(SETUP, filter="25%")}),
    "acq_s_max": (5, _sp(exposure_s=5), _sp(exposure_s=10)),
    "accumulations_max": (3, _sp(accumulations=3), _sp(accumulations=5)),
    "map_points_max": (4, {**_sp(), "points": [{"x_um": 5.0 * i, "y_um": 0.0} for i in range(4)]},
                       {**_sp(), "points": [{"x_um": 5.0 * i, "y_um": 0.0} for i in range(6)]}),
    "request_hours_max": (0.05, _sp(exposure_s=1),
                          {"kind": "series", "sample": {"name": "Si"}, "setup": dict(SETUP, filter="1%"),
                           "acquire": {"center_cm1": 520.7, "exposure_s": 10, "accumulations": 2},
                           "series": {"count": 40, "interval_s": 0}}),
}


def test_every_limit_has_a_case():
    assert set(CASES) == {x.key for x in INSTRUMENT.limits}, "a Limit without a case in tests/test_limits.py"


@pytest.mark.parametrize("key", sorted(CASES))
def test_a_study_over_each_limit_is_refused(fac, monkeypatch, key):
    cap, within, over = CASES[key]
    kinds = ["spectrum", "series"]
    _as_user(monkeypatch, allowed=True, kinds=kinds, limits={key: cap})
    ok = api.validate({"s": within})["s"]
    assert ok["ok"], (key, ok["errors"])
    v = api.validate({"s": over})["s"]
    assert not v["ok"], (key, "a study over the account's cap passed")
    text = " ".join(v["errors"])
    assert "ask the instrument's admin" in text, (key, text)
    assert "limits." not in text and "ls6t profile" not in text and "LS6T_" not in text, (key, text)
    # and the same study for an admin (the instrument's own limits): it passes
    monkeypatch.setattr(FA.FAC, "is_windows_admin", lambda: not FA.FAC.forced_user())
    assert FA.access()["mode"] == "admin"
    assert api.validate({"s": over})["s"]["ok"], key
