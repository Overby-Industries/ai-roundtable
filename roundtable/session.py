"""The roundtable session: ADV-1 request in, ADV-1 recommendation out.

Flow (docs/roundtable-design.md):

1. check the request (schema + cross-field rules, and decideBy not passed)
2. pick participants for the request's topic
3. deliberation rounds: every proposing agent proposes one of the request's
   options; proposals are consolidated per option
4. critique phase, after round 1 only: the critic role reviews the
   consolidated proposals for failure modes
5. vote: every participant, critic included, votes for one option
6. tally and build the recommendation packet, validated before it leaves

Every agent answer is untrusted. An answer naming something other than one
of the request's options, or with a malformed confidence, is dropped and
recorded as a risk in the packet -- it never becomes the recommendation.
When the roundtable cannot reach a sound answer, ``NoRecommendation`` is
raised instead of guessing; the request's defaultChoice then stands, which
is exactly what ADV-1 specifies for an unanswered request.
"""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .agents import DEFAULT_AGENTS, AgentConfig, select_participants
from .backends import Backend

_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("_adv1_validate", _ROOT / "tools" / "validate.py")
_validate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_validate)

Request = Mapping[str, Any]


class RequestRejected(ValueError):
    """The request is not something this layer may deliberate on."""


class NoRecommendation(RuntimeError):
    """The roundtable could not reach a sound answer; the default stands."""


def _parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _fmt_ts(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _option_ids(request: Request) -> List[str]:
    return [o["id"] for o in request["options"]]


def check_request(request: Request, now: datetime) -> None:
    problems = _validate.check(dict(request))
    if request.get("kind") != "advisory-request":
        problems = problems or ["not an advisory-request"]
    if problems:
        raise RequestRejected("; ".join(problems))
    if now >= _parse_ts(request["decideBy"]):
        raise RequestRejected("decideBy has passed; the request's defaultChoice stands")


def _confidence(raw: Any) -> Optional[float]:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if not 0.0 <= float(raw) <= 1.0:
        return None
    return float(raw)


def _str_list(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    return [s.strip() for s in raw if isinstance(s, str) and s.strip()]


def sanitize_proposal(raw: Any, option_ids: Sequence[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Return (proposal, None) or (None, why it was dropped)."""
    if not isinstance(raw, Mapping):
        return None, "answer was not an object"
    choice = raw.get("choice", raw.get("proposal"))
    if choice not in option_ids:
        return None, f"proposed {choice!r}, which is not one of the request's options"
    conf = _confidence(raw.get("confidence"))
    if conf is None:
        return None, "confidence was missing or outside 0..1"
    return {
        "choice": choice,
        "rationale": raw.get("rationale", "") if isinstance(raw.get("rationale"), str) else "",
        "risks": _str_list(raw.get("risks")),
        "confidence": conf,
    }, None


def sanitize_vote(raw: Any, option_ids: Sequence[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(raw, Mapping):
        return None, "vote was not an object"
    choice = raw.get("choice")
    if choice not in option_ids:
        return None, f"voted {choice!r}, which is not one of the request's options"
    conf = _confidence(raw.get("confidence"))
    if conf is None:
        return None, "vote confidence was missing or outside 0..1"
    vote = {"choice": choice, "confidence": conf}
    if isinstance(raw.get("rationale"), str) and raw["rationale"].strip():
        vote["rationale"] = raw["rationale"].strip()
    return vote, None


def sanitize_critique(raw: Any) -> Tuple[Dict[str, Any], Optional[str]]:
    """A malformed critique becomes an empty one plus a recorded problem, so
    a broken critic weakens the packet visibly instead of stopping it."""
    if not isinstance(raw, Mapping):
        return {"issues": [], "test_matrix": []}, "critique was not an object"
    matrix = []
    for row in raw.get("test_matrix") or []:
        if isinstance(row, Mapping) and all(isinstance(row.get(k), str) for k in ("case", "risk", "mitigation")):
            matrix.append({k: row[k].strip() for k in ("case", "risk", "mitigation")})
    return {"issues": _str_list(raw.get("issues")), "test_matrix": matrix}, None


def consolidate(proposals: Iterable[Tuple[str, Dict[str, Any]]], option_ids: Sequence[str]) -> List[Dict[str, Any]]:
    """Group proposals by option. ADV-1 fixes the option set up front, so
    "grouped by similarity" in the design doc reduces to grouping by id."""
    groups: Dict[str, Dict[str, Any]] = {}
    for role, p in proposals:
        g = groups.setdefault(p["choice"], {"choice": p["choice"], "supporters": [],
                                            "rationales": [], "risks": [], "_conf": []})
        g["supporters"].append(role)
        if p["rationale"]:
            g["rationales"].append(f"{role}: {p['rationale']}")
        for r in p["risks"]:
            if r not in g["risks"]:
                g["risks"].append(r)
        g["_conf"].append(p["confidence"])
    out = []
    for oid in option_ids:
        if oid in groups:
            g = groups[oid]
            g["meanConfidence"] = round(sum(g["_conf"]) / len(g["_conf"]), 3)
            del g["_conf"]
            out.append(g)
    return out


def digest(consolidated: List[Dict[str, Any]], critique: Optional[Dict[str, Any]] = None) -> str:
    """Plain-text summary of the previous round, handed to every agent."""
    if not consolidated:
        return "No valid proposals yet."
    lines = []
    for g in consolidated:
        lines.append(f"- {g['choice']}: backed by {', '.join(g['supporters'])} "
                     f"(mean confidence {g['meanConfidence']})")
        lines.extend(f"    {r}" for r in g["rationales"])
        lines.extend(f"    risk: {r}" for r in g["risks"])
    if critique and (critique["issues"] or critique["test_matrix"]):
        lines.append("Critique:")
        lines.extend(f"- issue: {i}" for i in critique["issues"])
        lines.extend(f"- case: {t['case']} / risk: {t['risk']} / mitigation: {t['mitigation']}"
                     for t in critique["test_matrix"])
    return "\n".join(lines)


def tally(votes: Mapping[str, Dict[str, Any]], default_choice: str, option_ids: Sequence[str],
          participants: int) -> str:
    """Pick the winning option.

    * Fewer valid votes than a majority of participants: no recommendation.
    * Most votes wins. On a tie in votes, the defaultChoice wins if it is one
      of the tied options (a split roundtable is not a reason to change
      anything); otherwise higher summed confidence, then option order.
    """
    if len(votes) * 2 <= participants:
        raise NoRecommendation(f"only {len(votes)} of {participants} agents cast a valid vote")
    count: Dict[str, int] = {}
    conf: Dict[str, float] = {}
    for v in votes.values():
        count[v["choice"]] = count.get(v["choice"], 0) + 1
        conf[v["choice"]] = conf.get(v["choice"], 0.0) + v["confidence"]
    top = max(count.values())
    tied = [o for o in option_ids if count.get(o) == top]
    if len(tied) == 1:
        return tied[0]
    if default_choice in tied:
        return default_choice
    return max(tied, key=lambda o: (conf[o], -option_ids.index(o)))


def build_recommendation(request: Request, choice: str, votes: Mapping[str, Dict[str, Any]],
                         consolidated: List[Dict[str, Any]], critique: Dict[str, Any],
                         problems: List[str], now: datetime) -> Dict[str, Any]:
    summaries = {o["id"]: o["summary"] for o in request["options"]}
    default = request["defaultChoice"]
    backers = [r for r, v in votes.items() if v["choice"] == choice]
    summary = (f"{len(backers)} of {len(votes)} agents favour '{choice}' "
               f"({summaries[choice]}).")
    reasons = [votes[r]["rationale"] for r in backers if votes[r].get("rationale")]
    if reasons:
        summary += " " + reasons[0].rstrip(".") + "."

    risks: List[str] = []
    for item in critique["issues"]:
        risks.append(item)
    for g in consolidated:
        if g["choice"] == choice:
            risks.extend(g["risks"])
    for t in critique["test_matrix"]:
        risks.append(f"{t['case']}: {t['risk']}")
    dissent = [f"{r} voted '{v['choice']}'" + (f": {v['rationale']}" if v.get("rationale") else "")
               for r, v in votes.items() if v["choice"] != choice]
    risks.extend(dissent)
    risks.extend(problems)
    risks = list(dict.fromkeys(risks))

    if choice == default:
        next_actions = [f"No change needed: '{default}' stands unless an operator picks "
                        f"another option before {request['decideBy']}"]
    else:
        next_actions = [f"Operator approves '{choice}' before {request['decideBy']}, "
                        f"or '{default}' stands"]
    next_actions.extend(f"Mitigation for {t['case']}: {t['mitigation']}" for t in critique["test_matrix"])

    rec = {
        "version": "ADV-1",
        "kind": "advisory-recommendation",
        "timestamp": _fmt_ts(now),
        "requestId": request["id"],
        "recommendation": choice,
        "summary": summary,
        "risks": risks,
        "nextActions": list(dict.fromkeys(next_actions)),
        "votes": {r: dict(v) for r, v in votes.items()},
        "requiresHumanApproval": True,
    }
    bad = _validate.check(rec, dict(request))
    if bad:  # a bug in this module, never a model output problem
        raise AssertionError("built an invalid recommendation: " + "; ".join(bad))
    return rec


@dataclass
class SessionResult:
    recommendation: Dict[str, Any]
    participants: List[str]
    rounds: List[List[Dict[str, Any]]] = field(default_factory=list)  # consolidated, per round
    critique: Dict[str, Any] = field(default_factory=dict)
    problems: List[str] = field(default_factory=list)


def run_session(request: Request, backend: Backend, agents: Iterable[AgentConfig] = DEFAULT_AGENTS,
                roles: Optional[Iterable[str]] = None, rounds: int = 2,
                now: Optional[datetime] = None) -> SessionResult:
    """Run one roundtable. Raises RequestRejected or NoRecommendation."""
    if rounds < 1:
        raise ValueError("rounds must be at least 1")
    now = now or datetime.now(timezone.utc)
    check_request(request, now)
    option_ids = _option_ids(request)
    participants = select_participants(request["topic"], agents, roles)
    proposers = [a for a in participants if not a.critic]
    critic = next(a for a in participants if a.critic)

    problems: List[str] = []
    history: List[List[Dict[str, Any]]] = []
    critique: Dict[str, Any] = {"issues": [], "test_matrix": []}
    prev = "No previous round."

    for idx in range(rounds):
        round_props: List[Tuple[str, Dict[str, Any]]] = []
        for agent in proposers:
            try:
                raw = backend.propose(agent, request, prev, idx)
            except Exception as exc:  # a provider outage is one agent short, not a crash
                problems.append(f"{agent.role} did not answer in round {idx + 1} ({type(exc).__name__})")
                continue
            p, why = sanitize_proposal(raw, option_ids)
            if p is None:
                problems.append(f"{agent.role}'s round {idx + 1} proposal was dropped: {why}")
            else:
                round_props.append((agent.role, p))
        merged = consolidate(round_props, option_ids)
        history.append(merged)
        if idx == 0:
            try:
                critique, why = sanitize_critique(backend.critique(critic, request, merged))
            except Exception as exc:
                why = f"did not answer ({type(exc).__name__})"
            if why:
                problems.append(f"{critic.role}'s critique was dropped: {why}")
        prev = digest(merged, critique)

    final = history[-1]
    votes: Dict[str, Dict[str, Any]] = {}
    for agent in participants:
        try:
            raw = backend.vote(agent, request, final, critique)
        except Exception as exc:
            problems.append(f"{agent.role} did not vote ({type(exc).__name__})")
            continue
        v, why = sanitize_vote(raw, option_ids)
        if v is None:
            problems.append(f"{agent.role}'s vote was not counted: {why}")
        else:
            votes[agent.role] = v

    choice = tally(votes, request["defaultChoice"], option_ids, len(participants))
    rec = build_recommendation(request, choice, votes, final, critique, problems, now)
    return SessionResult(rec, [a.role for a in participants], history, critique, problems)
