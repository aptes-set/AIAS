"""B2-04 regression suite: compaction/coldgraph/worker fan-out wiring."""
from __future__ import annotations

import inspect

from app.runtime import coldgraph, compaction
from app.runtime import reasoner as reasoner_mod
from app.runtime import worker as worker_mod


def test_compaction_and_coldgraph_public_api():
    for name in ("compress_view", "should_compact", "liveness", "check_state",
                 "empty_state"):
        assert callable(getattr(compaction, name))
    assert callable(coldgraph.compress)
    state = compaction.empty_state(task_id="t1", step=1, budget=2400)
    checked = compaction.check_state(state)
    assert checked["task_id"] == "t1"
    live = compaction.liveness(state, budget=2400)
    assert isinstance(live, dict)


def test_reasoner_and_worker_wire_compaction_and_fanout():
    reasoner_src = inspect.getsource(reasoner_mod)
    assert "compaction.compress_view" in reasoner_src
    assert "coldgraph.compress" in reasoner_src
    assert "compaction.should_compact" in reasoner_src
    assert "context_budget" in reasoner_src

    worker_src = inspect.getsource(worker_mod)
    assert "intent_parallel" in worker_src
    assert "topology" in worker_src
    assert "step_many" in worker_src
