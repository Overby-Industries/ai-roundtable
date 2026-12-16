"""Agent roles for Tier 1 fleet deliberation.

Roles are data, not code: adding a role is a new AgentConfig, not a new
walker. The starting set comes from docs/roundtable-design.md and is NOT
final -- it is the "what agent roles make sense" open question in
starlifter-os/docs/ai-advisory-layer-draft.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence


@dataclass(frozen=True)
class AgentConfig:
    role: str
    system_prompt: str
    provider: str = "anthropic"
    model: str = "claude-sonnet-4-6"
    temperature: float = 0.2
    # The critic reviews other agents' proposals in the critique phase and
    # does not propose itself. It still votes.
    critic: bool = False
    # Topics this role takes part in. Empty means every topic.
    topics: Sequence[str] = field(default_factory=tuple)


LOGISTICS = AgentConfig(
    role="Logistics Officer",
    system_prompt=("You sequence tasks and resources across pods. Prefer options that "
                   "keep the fleet's schedule intact and avoid idle vehicles."),
)
SAFETY = AgentConfig(
    role="Safety Officer",
    system_prompt=("You look for failure modes, edge cases and uncertain assumptions in "
                   "other agents' proposals. When the evidence is thin, favour the "
                   "request's default choice."),
    critic=True,
)
ECONOMIST = AgentConfig(
    role="Resource Economist",
    system_prompt=("You weigh competing resource claims: propellant, power, time and "
                   "wear. Name the tradeoff you are making."),
    topics=("resource-allocation", "task-prioritization", "mission-replanning"),
)
NAVCOMMS = AgentConfig(
    role="Navigation/Comms Officer",
    system_prompt=("You judge feasibility given light-delay, current fleet positions "
                   "and comms windows."),
    topics=("navigation-conflict", "mission-replanning"),
)

DEFAULT_AGENTS: List[AgentConfig] = [LOGISTICS, SAFETY, ECONOMIST, NAVCOMMS]


def select_participants(topic: str, agents: Iterable[AgentConfig] = DEFAULT_AGENTS,
                        roles: Optional[Iterable[str]] = None) -> List[AgentConfig]:
    """Agents that take part in a session on ``topic``.

    ``roles`` optionally narrows the set (the design doc's
    ``participant_roles``). A session always needs at least one proposer and
    exactly one critic, so a selection without them is an error rather than
    a silently weaker roundtable.
    """
    agents = list(agents)
    picked = [a for a in agents if not a.topics or topic in a.topics]
    if roles is not None:
        wanted = set(roles)
        unknown = wanted - {a.role for a in agents}
        if unknown:
            raise ValueError(f"unknown roles: {sorted(unknown)}")
        picked = [a for a in picked if a.role in wanted]
    critics = [a for a in picked if a.critic]
    if len(critics) != 1:
        raise ValueError(f"a session needs exactly one critic role, got {len(critics)}")
    if not any(not a.critic for a in picked):
        raise ValueError("a session needs at least one proposing role")
    return picked
