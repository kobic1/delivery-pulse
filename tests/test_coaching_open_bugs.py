import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "coaching_bugs"))
import send_open_bugs as m  # noqa: E402


def data(overlap=0, tot=45):
    rows = [dict(name="Accessibility", n=15, url="u1", nv=7, vurl="v1"),
            dict(name="Lyra", n=20, url="u2", nv=5, vurl="v2"),
            dict(name="Functional (excluding Lyra and Accessibility)", n=10, url="u3", nv=2, vurl="v3")]
    return dict(rows=rows, total=tot, total_url="t", total_val=14, total_val_url="tv", overlap=overlap)


def test_check_accepts_reconciled_numbers():
    m.check(data())


def test_check_blocks_overlap():
    with pytest.raises(SystemExit):
        m.check(data(overlap=1))


def test_check_blocks_total_mismatch():
    with pytest.raises(SystemExit):
        m.check(data(tot=46))


def test_render_leads_with_the_bottom_line():
    subject, body = m.render(data(), datetime.date(2026, 12, 10), "Hi Ashish,")
    assert subject == "Coaching (CXCO) open bugs as of 10 Dec 2026: 45 open (20 Lyra, 15 Accessibility, 10 Functional)"
    assert body.index("45 open bugs") < body.index("<table")
    assert "Hi Ashish," in body and "the other 31 have no fix yet" in body
