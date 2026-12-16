"""What an agent call looks like to the session, and two offline backends.

A real backend calls an LLM (the Jac walker in jac/roundtable/ does this
through byllm). The session treats every backend answer as untrusted: it is
sanitized against the request's options before it counts for anything.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Protocol

from .agents import AgentConfig

Request = Mapping[str, Any]


class Backend(Protocol):
    def propose(self, agent: AgentConfig, request: Request, digest: str,
                round_idx: int) -> Dict[str, Any]:
        """Return {choice, rationale, risks, confidence} for one round."""

    def critique(self, agent: AgentConfig, request: Request,
                 proposals: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Return {issues, test_matrix: [{case, risk, mitigation}]}."""

    def vote(self, agent: AgentConfig, request: Request,
             proposals: List[Dict[str, Any]],
             critique: Dict[str, Any]) -> Dict[str, Any]:
        """Return {choice, rationale, confidence}."""


class ScriptedBackend:
    """Replays canned answers, keyed by role. For tests and dry runs; never
    calls a network service.

    script = {
      "propose":  {role: [round0_answer, round1_answer, ...]},
      "critique": {role: answer},
      "vote":     {role: answer},
    }
    A propose list shorter than the number of rounds repeats its last entry.
    A missing role raises KeyError, which the session records as that
    agent failing, the same as a provider outage.
    """

    def __init__(self, script: Mapping[str, Any]):
        self.script = script
        self.calls: List[tuple] = []

    def propose(self, agent, request, digest, round_idx):
        self.calls.append(("propose", agent.role, round_idx))
        answers = self.script["propose"][agent.role]
        return dict(answers[min(round_idx, len(answers) - 1)])

    def critique(self, agent, request, proposals):
        self.calls.append(("critique", agent.role))
        return dict(self.script["critique"][agent.role])

    def vote(self, agent, request, proposals, critique):
        self.calls.append(("vote", agent.role))
        return dict(self.script["vote"][agent.role])


class DefaultHoldingBackend:
    """Every agent backs the request's defaultChoice at zero confidence.

    Useful to exercise the full pipeline end to end with no script and no
    API key; its recommendation is always "keep the default".
    """

    def propose(self, agent, request, digest, round_idx):
        return {"choice": request["defaultChoice"], "rationale": "dry run",
                "risks": [], "confidence": 0.0}

    def critique(self, agent, request, proposals):
        return {"issues": [], "test_matrix": []}

    def vote(self, agent, request, proposals, critique):
        return {"choice": request["defaultChoice"], "rationale": "dry run",
                "confidence": 0.0}


def script_call_order(script: Mapping[str, Any], request: Request, rounds: int = 2,
                      agents=None) -> List[Dict[str, Any]]:
    """The answers in ``script`` flattened into the order a session asks for
    them: each round's proposers, the critique after round 1, then every
    participant's vote. Lets the Jac walker replay a script through byllm's
    MockLLM, which hands out canned outputs in call order."""
    from .agents import DEFAULT_AGENTS, select_participants

    participants = select_participants(request["topic"], agents or DEFAULT_AGENTS)
    proposers = [a for a in participants if not a.critic]
    critic = next(a for a in participants if a.critic)
    out: List[Dict[str, Any]] = []
    for idx in range(rounds):
        for a in proposers:
            answers = script["propose"][a.role]
            out.append(dict(answers[min(idx, len(answers) - 1)]))
        if idx == 0:
            out.append(dict(script["critique"][critic.role]))
    for a in participants:
        out.append(dict(script["vote"][a.role]))
    return out
