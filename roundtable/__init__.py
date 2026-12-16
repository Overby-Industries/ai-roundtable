"""Tier 1 roundtable engine: turns an ADV-1 advisory request into an ADV-1
advisory recommendation by multi-agent deliberation, critique and vote.

This package holds the deterministic parts of the roundtable (request
checks, participant selection, sanitizing agent output, consolidation,
tallying and packet assembly) plus a reference orchestration,
``run_session``. The LLM calls themselves are behind the ``Backend``
protocol, so the whole flow runs and is tested offline with
``ScriptedBackend``; the Jac walker in ``jac/roundtable/`` drives the same
helpers over a Jaseci graph with byllm-backed agents.
"""
from .agents import AgentConfig, DEFAULT_AGENTS, select_participants
from .backends import Backend, ScriptedBackend, DefaultHoldingBackend
from .session import (
    NoRecommendation,
    RequestRejected,
    build_recommendation,
    check_request,
    consolidate,
    digest,
    run_session,
    sanitize_critique,
    sanitize_proposal,
    sanitize_vote,
    tally,
)

__all__ = [
    "AgentConfig", "DEFAULT_AGENTS", "select_participants",
    "Backend", "ScriptedBackend", "DefaultHoldingBackend",
    "NoRecommendation", "RequestRejected", "build_recommendation",
    "check_request", "consolidate", "digest", "run_session",
    "sanitize_critique", "sanitize_proposal", "sanitize_vote", "tally",
]
