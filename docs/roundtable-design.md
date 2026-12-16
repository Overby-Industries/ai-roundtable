# Roundtable Design — Target Architecture

This describes where this repo is headed, not what's built yet. See
[`README.md`](../README.md) for what actually runs today (a single-agent
multi-provider chat graph, migrated from an earlier prototype).

The design below is distilled from exploratory design work done before this
repo existed (an AI-assisted scaffolding session for the earlier prototype).
That source material was a full chat-assistant scaffold -- FastAPI server,
GraphQL, a Discord bot, community "awards/badges" gamification. None of that
is relevant here and none of it is being carried over. What's worth keeping
is the underlying graph shape and deliberation flow, re-themed for fleet
decision support instead of a chat assistant.

## Graph model

```
node Agent {
    role: str            // e.g. "Logistics Officer", "Safety Officer"
    provider: str         // which LLM backend this agent calls
    model: str
    system_prompt: str    // persona / role framing
    temperature: float
}

node RoundtableSession {
    id: str
    question: str
    context: str
    topic: str
    round_idx: int
    transcripts: list      // per-round agent output
    proposals: list        // consolidated, deduplicated proposals
    votes: dict            // role -> {choice_id, rationale, confidence}
    participants: list     // refs to Agent
    summary: str
}

edge participates {}       // RoundtableSession -> Agent
```

Agents are graph nodes, not hardcoded personas -- the same node type is
configured differently per role. Adding a role is a config change, not new
`.jac` code.

## Deliberation flow

1. **`start_session`** -- spawns (or reuses) the configured `Agent` nodes,
   creates a `RoundtableSession`, links participants via `participates`.
   Supports an optional `participant_roles` subset so a session doesn't have
   to involve every agent (e.g. a routing question doesn't need a resource
   economist).
2. **`roundtable_deliberate`** (repeated per round) -- calls
   `agent_deliberate` for every participant. Each agent gets the question,
   context, and a digest of the *previous* round's transcripts, and returns
   structured JSON: `{proposal, rationale, risks, confidence, references}`.
   Proposals are then consolidated (grouped by similarity) into a
   deduplicated `sess.proposals` list.
3. **`critique_phase`** (after round 1 only) -- a dedicated critic role
   (the earlier prototype called it "Test Engineer"; for fleet use this
   should be a **Safety Officer** role) reviews the consolidated proposals
   for edge cases and failure modes, returning
   `{issues, test_matrix: [{case, risk, mitigation}]}`. This is deliberately
   a distinct role from the proposers, not a self-critique step.
4. **`vote_round`** -- every participant votes on the final proposal set,
   returning `{choice_id, rationale, confidence}`.
5. **Summary** -- a closing pass produces the human-facing briefing:
   `{exec_summary, decision, risks, next_actions, comm_plan}`. (The
   prototype's version also produced "awards" for a community-recognition
   feature -- that's chat-app-specific and dropped here.)

## Fleet-appropriate roles (replacing the prototype's civic/community set)

The prototype's default roles (drawn from a general-purpose civic assistant)
don't map to fleet decisions. A starting role set for Tier 1 fleet
deliberation -- **not finalized, needs real review before use**:

- **Logistics Officer** -- task/resource sequencing across pods.
- **Safety Officer** -- the critique-phase role; explicitly tasked with
  finding failure modes in other agents' proposals, not proposing itself.
- **Resource Economist** -- tradeoffs between competing resource claims
  (e.g. which site gets a refinery pod next).
- **Navigation/Comms Officer** -- feasibility given light-delay and current
  fleet positions.

This list is a starting point for the "what agent roles make sense" open
question in
[`starlifter-os/docs/ai-advisory-layer-draft.md`](https://github.com/Overby-Industries/starlifter-os/blob/main/docs/ai-advisory-layer-draft.md#not-decided-yet),
not a final answer.

## What's explicitly out of scope here

- **Tier 0 (time-critical hazard response).** This entire roundtable
  pattern is Tier 1 only -- deliberative, minutes-to-hours decisions. It
  never sits in the path of a time-critical physical threat (incoming
  debris, containment failure). See `ai-advisory-layer-draft.md` for why
  that split exists and why Tier 0 is deliberately *not* an AI decision at
  all, fast or slow.
- **Any pod-local safety/fault response.** This layer runs at the
  coordinator/ground tier, never on a pod, per the same design doc.
- The prototype's web/API/Discord-bot wrapper layer, and its
  community-gamification features (contributors, badges, awards). Neither
  is relevant to fleet decision support.

## What's built, and what isn't

Built:

- The flow above, steps 1 to 4, in `roundtable/session.py`, tested
  offline. Because ADV-1 fixes the option set up front, "consolidate by
  similarity" is grouping by option id, and agents choose among the
  request's options instead of writing free-form proposals.
- The same flow as a Jac walker, `jac/roundtable/roundtable_walker.jac`, with
  `Agent` and `RoundtableSession` nodes and byllm agents. Type-checked
  and replayed offline through byllm's MockLLM in CI.
- Step 5 as a deterministic packet: the ADV-1 recommendation's summary,
  risks (critique issues, the winning proposal's risks, dissenting votes,
  dropped answers) and next actions are assembled from the votes and the
  critique, not written by an LLM.

Not built yet:

- An LLM-written human briefing (`exec_summary`, `comm_plan`) on top of the
  deterministic packet.
- Per-agent provider/model selection in the Jac walker (every agent uses
  one model for now), and a typed `participates` edge.
- Returning the recommendation to the requester or an operator review
  queue, and the review timeout policy (still open in
  `ai-advisory-layer-draft.md`).
- A reviewed, final set of roles.
