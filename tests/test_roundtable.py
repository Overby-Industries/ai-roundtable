import copy
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import validate  # noqa: E402
from roundtable import (  # noqa: E402
    DEFAULT_AGENTS, DefaultHoldingBackend, NoRecommendation, RequestRejected,
    ScriptedBackend, run_session, select_participants, tally,
)

REQ = json.loads((ROOT / "examples/dock-contention-request.json").read_text())
SCRIPT = json.loads((ROOT / "examples/scripts/dock-contention.json").read_text())
NOW = datetime(2026, 11, 21, 12, 20, tzinfo=timezone.utc)
OPTS = ["default", "swap"]


def run(script=SCRIPT, request=REQ, **kw):
    return run_session(request, ScriptedBackend(script), now=NOW, **kw)


def test_scripted_session_produces_a_valid_recommendation():
    res = run()
    rec = res.recommendation
    assert validate.check(rec, REQ) == []
    assert rec["recommendation"] == "swap"
    assert rec["requiresHumanApproval"] is True
    assert set(rec["votes"]) == {"Logistics Officer", "Safety Officer", "Resource Economist"}
    assert "B's arrival ETA is less certain than A's" in rec["risks"]
    assert any("Safety Officer voted 'default'" in r for r in rec["risks"])
    assert rec["nextActions"][0].startswith("Operator approves 'swap'")
    assert res.problems == []


def test_flow_order_rounds_then_one_critique_then_votes():
    backend = ScriptedBackend(SCRIPT)
    run_session(REQ, backend, now=NOW, rounds=3)
    kinds = [c[0] for c in backend.calls]
    assert kinds.count("critique") == 1
    assert kinds.index("critique") > kinds.index("propose")
    assert ("critique", "Safety Officer") in backend.calls
    # the critic never proposes
    assert not any(c[0] == "propose" and c[1] == "Safety Officer" for c in backend.calls)
    assert kinds[-3:] == ["vote"] * 3


def test_topic_picks_participants():
    roles = {a.role for a in select_participants("navigation-conflict")}
    assert roles == {"Logistics Officer", "Safety Officer", "Navigation/Comms Officer"}
    roles = {a.role for a in select_participants("resource-allocation")}
    assert "Navigation/Comms Officer" not in roles


def test_participant_subset_must_keep_a_critic_and_a_proposer():
    with pytest.raises(ValueError):
        select_participants("resource-allocation", roles=["Logistics Officer"])
    with pytest.raises(ValueError):
        select_participants("resource-allocation", roles=["Safety Officer"])
    with pytest.raises(ValueError):
        select_participants("resource-allocation", roles=["Captain"])


def test_off_menu_votes_are_dropped_not_obeyed():
    s = copy.deepcopy(SCRIPT)
    s["vote"]["Logistics Officer"] = {"choice": "launch-everything", "confidence": 1.0}
    rec = run(s).recommendation
    assert "Logistics Officer" not in rec["votes"]
    assert any("Logistics Officer's vote was not counted" in r for r in rec["risks"])
    # 1 swap vs 1 default is a tie, and a split roundtable keeps the default
    assert rec["recommendation"] == "default"


def test_bad_confidence_is_dropped():
    s = copy.deepcopy(SCRIPT)
    s["propose"]["Resource Economist"] = [{"choice": "swap", "confidence": 80}]
    res = run(s)
    assert any("Resource Economist's round 1 proposal was dropped" in p for p in res.problems)
    assert all("Resource Economist" not in g["supporters"] for g in res.rounds[0])


def test_agent_outage_is_recorded_and_session_continues():
    s = copy.deepcopy(SCRIPT)
    del s["propose"]["Resource Economist"]
    res = run(s)
    assert any("Resource Economist did not answer" in p for p in res.problems)
    assert validate.check(res.recommendation, REQ) == []


def test_broken_critic_weakens_packet_visibly():
    s = copy.deepcopy(SCRIPT)
    s["critique"]["Safety Officer"] = "looks fine"
    rec = run(s).recommendation
    assert any("critique was dropped" in r for r in rec["risks"])


def test_no_quorum_means_no_recommendation():
    s = copy.deepcopy(SCRIPT)
    s["vote"] = {"Logistics Officer": SCRIPT["vote"]["Logistics Officer"]}
    with pytest.raises(NoRecommendation):
        run(s)


def test_requests_this_layer_must_not_take_are_rejected():
    urgent = copy.deepcopy(REQ)
    urgent["urgency"] = "immediate"
    with pytest.raises(RequestRejected):
        run(request=urgent)
    with pytest.raises(RequestRejected):
        run_session(REQ, DefaultHoldingBackend(),
                    now=datetime(2026, 11, 21, 13, 0, tzinfo=timezone.utc))
    with pytest.raises(RequestRejected):
        run(request=json.loads((ROOT / "examples/dock-contention-recommendation.json").read_text()))


def test_tally_rules():
    v = lambda c, k=0.5: {"choice": c, "confidence": k}  # noqa: E731
    assert tally({"a": v("swap"), "b": v("swap"), "c": v("default")}, "default", OPTS, 3) == "swap"
    assert tally({"a": v("swap", 0.9), "b": v("default", 0.1)}, "default", OPTS, 2) == "default"
    # tie that includes the default keeps the default, whatever the confidence
    assert tally({"a": v("swap", 0.9), "b": v("default", 0.1), "c": v("x"), "d": v("x")},
                 "default", OPTS + ["x"], 4) == "x"
    assert tally({"a": v("swap", 0.9), "b": v("default", 0.1), "c": v("swap"), "d": v("default")},
                 "default", OPTS, 4) == "default"
    # tie without the default: higher summed confidence
    assert tally({"a": v("swap", 0.9), "b": v("x", 0.2)}, "default", OPTS + ["x"], 3) == "swap"
    with pytest.raises(NoRecommendation):
        tally({"a": v("swap")}, "default", OPTS, 2)


def test_dry_run_keeps_default():
    rec = run_session(REQ, DefaultHoldingBackend(), now=NOW).recommendation
    assert rec["recommendation"] == "default"
    assert validate.check(rec, REQ) == []


def test_cli_output_is_valid_adv1(tmp_path):
    out = subprocess.run(
        [sys.executable, "-m", "roundtable", "examples/dock-contention-request.json",
         "--script", "examples/scripts/dock-contention.json", "--now", "2026-11-21T12:20:00Z"],
        cwd=ROOT, capture_output=True, text=True, check=True)
    rec = json.loads(out.stdout)
    assert validate.check(rec, REQ) == []


def test_default_agents_have_one_critic():
    assert sum(a.critic for a in DEFAULT_AGENTS) == 1


def test_script_call_order_matches_session_order():
    from roundtable.backends import script_call_order
    backend = ScriptedBackend(SCRIPT)
    run_session(REQ, backend, now=NOW)
    flat = script_call_order(SCRIPT, REQ)
    assert len(flat) == len(backend.calls)
    kinds = [c[0] for c in backend.calls]
    assert ["choice" in a or "issues" in a for a in flat] == [True] * len(flat)
    assert [("issues" in a) for a in flat] == [k == "critique" for k in kinds]
