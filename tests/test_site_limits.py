"""Unit test: per-site concurrency limit and cooldown in TaskStore.claim_next (no workers)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sky.tasks import TaskStore

import time


def run():
    db = Path(__file__).parent / "_test_site_limits.db"
    for f in db.parent.glob("_test_site_limits.db*"):
        f.unlink()
    st = TaskStore(db)
    st.enqueue("goal a", "p1", "scripted", site="example.com")
    st.enqueue("goal b", "p2", "scripted", site="example.com")
    st.enqueue("goal c", "p3", "scripted", site="other.com")

    a = st.claim_next("w1", max_per_site=1)
    assert a and a["profile"] == "p1"
    # 同站只能 1 个并发 → 只能拿到另一站的 c
    c = st.claim_next("w2", max_per_site=1)
    assert c and c["profile"] == "p3"
    # 两站都在跑 → 第三个拿不到
    assert st.claim_next("w3", max_per_site=1) is None

    st.finish(a["id"], "done", "ok", assignment_id=a["assignment_id"])
    # 冷却期内 example.com 仍不能跑
    assert st.claim_next("w4", max_per_site=1, site_cooldown=5.0) is None
    st.conn.execute("UPDATE site_state SET last_finished=? WHERE site='example.com'", (time.time() - 10,))
    st.conn.commit()
    b = st.claim_next("w5", max_per_site=1, site_cooldown=5.0)
    assert b and b["profile"] == "p2"
    st.close()
    for f in db.parent.glob("_test_site_limits.db*"):
        f.unlink()
    print("site limits test ok")


if __name__ == "__main__":
    run()
