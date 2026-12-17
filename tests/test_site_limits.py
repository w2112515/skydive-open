"""Unit test: per-site concurrency limit and cooldown in TaskStore.claim_next (no workers)."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sky.tasks import TaskStore  # noqa: E402


def test_site_limits(tmp_path: Path) -> None:
    db = tmp_path / "site_limits.db"
    st = TaskStore(db)
    st.enqueue("goal a", "p1", "scripted", site="example.com")
    st.enqueue("goal b", "p2", "scripted", site="example.com")
    st.enqueue("goal c", "p3", "scripted", site="other.com")

    a = st.claim_next("w1", max_per_site=1)
    assert a and a["profile"] == "p1"
    # Only 1 concurrent task per site -> claims `other.com` next
    c = st.claim_next("w2", max_per_site=1)
    assert c and c["profile"] == "p3"
    # Both sites busy -> third worker gets None
    assert st.claim_next("w3", max_per_site=1) is None

    st.finish(a["id"], "done", "ok", assignment_id=a["assignment_id"])
    # Still within site cooldown -> None
    assert st.claim_next("w4", max_per_site=1, site_cooldown=5.0) is None
    with st._lock:
        st.conn.execute("UPDATE site_state SET last_finished=? WHERE site='example.com'", (time.time() - 10,))
        st.conn.commit()
    b = st.claim_next("w5", max_per_site=1, site_cooldown=5.0)
    assert b and b["profile"] == "p2"
    st.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td:
        test_site_limits(Path(td))
    print("site limits test ok")
