# ai-roundtable

**Overby Industries — multi-agent AI deliberation layer, built in Jaseci/Jac.**

This is the **Tier 1 (Deliberative Advisory)** layer described in
[`starlifter-os/docs/ai-advisory-layer-draft.md`](https://github.com/Overby-Industries/starlifter-os/blob/main/docs/ai-advisory-layer-draft.md):
a multi-agent "roundtable" that debates non-urgent fleet decisions
(resource-allocation conflicts, task prioritization, mission replanning) and
proposes a recommendation for human review. It is explicitly **not** part of
any safety-critical or time-critical response path -- see that doc for why
time-critical hazards (incoming debris, containment failure) are handled by
a separate, deterministic Tier 0 policy instead, with no AI or human
approval step in that loop.

## Status: first roundtable engine, offline-tested in Python and Jac

- **`roundtable/` (Python):** the session engine. It takes an ADV-1 advisory
  request, runs deliberation rounds, one critique phase and a vote, and
  returns an ADV-1 recommendation that is validated against the schema
  before it leaves. Agent calls sit behind a small backend interface, so the
  whole flow runs and is tested offline with scripted answers, with no API
  key and no LLM calls. Covered by `tests/test_roundtable.py` in CI.
- **`jac/roundtable/roundtable_walker.jac`:** the same session as a Jaseci graph
  (an `Agent` node per role linked to a `RoundtableSession` node), with
  byllm-backed agents. It reuses the Python package's rules for what counts.
  CI type-checks it and replays the example script through byllm's MockLLM,
  so the whole walker runs with no API key.
- **`jac/ai-walkers/` etc.:** the original single-agent chat graph migrated
  from the earlier personal prototype (`ai-chat-network`), kept as a
  verified Jaseci reference.

The agent roles are still the design doc's unreviewed starting set.

See [`docs/roundtable-design.md`](docs/roundtable-design.md) for the target
architecture and what's left to build.

## What's here

```
roundtable/            # session engine: request checks, rounds, critique,
                        # vote, tally, ADV-1 packet; `python -m roundtable`
jac/
  roundtable/          # the roundtable as a Jaseci graph with byllm agents
  ai-walkers/          # one walker per LLM provider (groq, anthropic, openai,
                        # together, ollama, huggingface) -- each delegates a
                        # response to that provider via Jac's `by <provider>()`
                        # ability syntax
  human-walkers/        # a human-in-the-loop conversational variant
  multi-chat-node/      # small node/edge graph example (many-to-one topology)
docs/
  roundtable-design.md  # target architecture for the actual roundtable
examples/scripts/      # canned agent answers for offline runs
```

Only the Jaseci/Jac engine came over from the original prototype. Its
Next.js chat UI and websocket relay server did not -- they were a chat
front-end, not part of the fleet decision-support problem this repo solves.

## Relationship to other repos

- **[`starlifter-os`](https://github.com/Overby-Industries/starlifter-os)**
  owns the Tier 0/Tier 1 boundary and the fleet coordinator this layer
  advises. Read that repo's `docs/ai-advisory-layer-draft.md` first --
  it's the reason this repo has the shape it does.
- **[`telemetry-protocol`](https://github.com/Overby-Industries/telemetry-protocol)**
  (OTF-1) is the likely source of the fleet-state context a roundtable
  session would reason over.
- **[`miner-automation`](https://github.com/Overby-Industries/miner-automation)**
  and **[`satnav-swarm`](https://github.com/Overby-Industries/satnav-swarm)**
  are examples of fleets whose non-urgent coordination questions this layer
  is meant to support -- not control.

## Running the existing walkers

Requires [`jaclang`](https://pypi.org/project/jaclang/) and
[`byllm`](https://pypi.org/project/byllm/) (the original prototype used
`mtllm`, which is now deprecated in favor of `byllm` upstream -- this repo
was ported to current jaclang/byllm syntax, not just copied over as-is),
plus an API key for whichever provider you're testing against (set as an
environment variable, e.g. `GROQ_API_KEY` -- never commit a `.env` file to
this repo):

```bash
pip install jaclang byllm
jac check jac/ai-walkers/ai_walker_groq.jac   # type-check, no API key needed
jac run jac/ai-walkers/ai_walker_groq.jac     # actually chat -- needs GROQ_API_KEY
```

## Running a roundtable offline

No API key and no LLM calls; agents' answers come from a script:

```bash
python -m roundtable examples/dock-contention-request.json \
    --script examples/scripts/dock-contention.json --now 2026-11-21T12:20:00Z
python -m roundtable examples/dock-contention-request.json --dry-run   # every agent backs the default

# the Jac walker, same script through byllm's MockLLM:
PYTHONPATH=. ROUNDTABLE_MOCK_SCRIPT=examples/scripts/dock-contention.json \
    ROUNDTABLE_NOW=2026-11-21T12:20:00Z jac run jac/roundtable/roundtable_walker.jac
```

Exit code 2 means the request was rejected (not a deliberative ADV-1
request, or its `decideBy` has passed). Exit code 3 means the roundtable
could not reach a sound answer (fewer than a majority of agents cast a valid
vote), so the request's `defaultChoice` stands.

How a session decides:

- An agent answer that names anything other than one of the request's
  options, or gives a confidence outside 0..1, is dropped and listed in the
  recommendation's `risks`. It never becomes the recommendation.
- An agent that errors (for example a provider outage) is one agent short,
  also listed in `risks`; the session carries on.
- Most votes wins. A tie that includes the `defaultChoice` keeps the
  default: a split roundtable is not a reason to change anything.
- `requiresHumanApproval` is always true; the packet is a proposal.

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) and
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md). Jaseci/Jac experience is niche --
if you know it, this is a good repo to help with.

## License

[Apache 2.0](LICENSE).

## Fleet integration (ADV-1)

The roundtable accepts non-urgent fleet questions as ADV-1 advisory requests and answers with a recommendation for human review. See `schemas/`, `examples/`, and `python tools/validate.py` (also checks cross-field rules like `defaultChoice` being a real option). Requests carry a `defaultChoice` that stands if no human approves in time, and recommendations are schema-locked to `requiresHumanApproval: true`. Producers: [`outpost-core`](https://github.com/Overby-Industries/outpost-core) today. The `roundtable` package consumes ADV-1 requests and produces ADV-1 recommendations; the Jac walker does the same over a Jaseci graph. **Not yet wired:** nothing returns a recommendation to the requesting node or an operator review queue yet.
