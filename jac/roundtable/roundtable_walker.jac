# jac/roundtable/roundtable_walker.jac
# Tier 1 roundtable over a Jaseci graph: an ADV-1 advisory request goes in,
# an ADV-1 advisory recommendation comes out, for a human to approve.
#
# The graph and the LLM calls live here. Everything that decides whether an
# answer counts (request checks, dropping off-menu answers, consolidation,
# the tally and the final packet, which is validated against the ADV-1
# schema) lives in the Python package `roundtable/`, so the Jac and the
# offline Python path (`python -m roundtable`) apply exactly the same rules.
#
# Checked with jaclang 0.16.7 / byllm 0.6.19 (`jac check` passes; CI runs it).
# The values that come back from the Python package are untyped to the Jac
# checker, hence the str()/cast() wrappers where they meet typed fields.
#
# Run from the repo root so the `roundtable` package imports:
#   PYTHONPATH=. jac check jac/roundtable/roundtable_walker.jac
#   # offline, through byllm's MockLLM -- no API key, no LLM calls:
#   PYTHONPATH=. ROUNDTABLE_MOCK_SCRIPT=examples/scripts/dock-contention.json \
#       ROUNDTABLE_NOW=2026-11-21T12:20:00Z jac run jac/roundtable/roundtable_walker.jac
#   # live (needs ANTHROPIC_API_KEY, spends money):
#   PYTHONPATH=. ROUNDTABLE_REQUEST=path/to/request.json \
#       jac run jac/roundtable/roundtable_walker.jac
#
# Known gaps, deliberately left for a follow-up:
#   * every agent uses the one model below; per-agent provider/model is
#     stored on each Agent node but not yet used to pick a backend
#   * agents are linked to the session with plain edges, not a typed
#     `participates` edge as in docs/roundtable-design.md

import json;
import os;
import from datetime { datetime, timezone }
import from typing { cast }
import from byllm.lib { Model, MockRawResponse }
import from roundtable.backends { script_call_order }
import from roundtable.agents { select_participants }
import from roundtable.session {
    check_request,
    sanitize_proposal,
    sanitize_critique,
    sanitize_vote,
    consolidate,
    digest,
    tally,
    build_recommendation
}

# ROUNDTABLE_MOCK_SCRIPT=examples/scripts/dock-contention.json replays a
# script through byllm's MockLLM: the whole walker runs, with no API key and
# no LLM calls. Otherwise ROUNDTABLE_MODEL picks the live model.
def make_llm() -> Model {
    script_path = os.environ.get("ROUNDTABLE_MOCK_SCRIPT", "");
    if script_path {
        script: dict = dict(json.loads(open(script_path, encoding="utf-8").read()));
        request: dict = dict(json.loads(open(request_path(), encoding="utf-8").read()));
        outputs = [MockRawResponse(content=json.dumps(a))
                   for a in script_call_order(script, request)];
        return Model(model_name="mockllm", config={"outputs": outputs});
    }
    return Model(model_name=os.environ.get("ROUNDTABLE_MODEL", "claude-sonnet-4-6"));
}

def request_path() -> str {
    return os.environ.get("ROUNDTABLE_REQUEST", "examples/dock-contention-request.json");
}

# ROUNDTABLE_NOW (RFC 3339) runs the session as of that time, so the example
# request, whose decideBy is in the past, can still be replayed.
def run_time() -> datetime {
    fixed = os.environ.get("ROUNDTABLE_NOW", "");
    if fixed {
        return datetime.fromisoformat(fixed.replace("Z", "+00:00"));
    }
    return datetime.now(timezone.utc);
}

glob roundtable_llm: Model = make_llm();

obj Proposal {
    has choice: str,
        rationale: str,
        risks: list[str],
        confidence: float;
}

obj TestCase {
    has case: str,
        risk: str,
        mitigation: str;
}

obj Critique {
    has issues: list[str],
        test_matrix: list[TestCase];
}

obj Vote {
    has choice: str,
        rationale: str,
        confidence: float;
}

def agent_propose(role: str, persona: str, question: str, options: str,
                  context: str, previous_round: str) -> Proposal by roundtable_llm();
sem agent_propose = "Speaking as the given fleet advisory role, propose exactly one of the listed option ids for this non-urgent fleet decision. Never invent an option. Confidence is between 0 and 1.";
sem agent_propose.role = "Your role on the roundtable.";
sem agent_propose.persona = "How this role reasons.";
sem agent_propose.question = "The decision the fleet asked about.";
sem agent_propose.options = "The only allowed answers, one per line as 'id: summary'.";
sem agent_propose.context = "Facts from the requesting node, as JSON.";
sem agent_propose.previous_round = "What the other agents proposed last round, and any critique.";

def agent_critique(role: str, persona: str, question: str, options: str,
                   context: str, proposals: str) -> Critique by roundtable_llm();
sem agent_critique = "Speaking as the critic role, find failure modes, edge cases and weak assumptions in the proposals. Do not propose an option yourself.";
sem agent_critique.proposals = "The consolidated proposals from round 1.";

def agent_vote(role: str, persona: str, question: str, options: str,
               context: str, proposals: str) -> Vote by roundtable_llm();
sem agent_vote = "Speaking as the given role, vote for exactly one of the listed option ids after reading the proposals and the critique. Confidence is between 0 and 1.";
sem agent_vote.proposals = "The final proposals and the critique.";

node Agent {
    has role: str,
        provider: str,
        model: str,
        system_prompt: str,
        temperature: float,
        critic: bool;
}

node RoundtableSession {
    has request: dict,
        rounds: int,
        round_idx: int,
        transcripts: list,
        critique: dict,
        votes: dict,
        problems: list,
        summary: dict;
}

walker run_roundtable {
    has request: dict,
        rounds: int = 2;

    can start with Root entry {
        check_request(self.request, run_time());
        sess = RoundtableSession(request=self.request, rounds=self.rounds,
                                 round_idx=0, transcripts=[], critique={},
                                 votes={}, problems=[], summary={});
        here ++> sess;
        for c in select_participants(str(self.request["topic"])) {
            sess ++> Agent(role=str(c.role), provider=str(c.provider),
                           model=str(c.model), system_prompt=str(c.system_prompt),
                           temperature=cast(float, c.temperature), critic=bool(c.critic));
        }
        visit sess;
    }

    can deliberate with RoundtableSession entry {
        req = here.request;
        question = str(req["question"]);
        option_ids = [o["id"] for o in req["options"]];
        options_text = "\n".join([str(o["id"]) + ": " + str(o["summary"]) for o in req["options"]]);
        context_text = json.dumps(req.get("context", {}));
        participants = [-->[?:Agent]];
        proposers = [a for a in participants if not a.critic];
        critics = [a for a in participants if a.critic];
        here.critique = {"issues": [], "test_matrix": []};
        previous = "No previous round.";

        for idx in range(here.rounds) {
            here.round_idx = idx;
            round_props = [];
            for a in proposers {
                try {
                    p = agent_propose(a.role, a.system_prompt, question,
                                      options_text, context_text, previous);
                    raw = {"choice": p.choice, "rationale": p.rationale,
                           "risks": p.risks, "confidence": p.confidence};
                } except Exception {
                    here.problems.append(a.role + " did not answer in round " + str(idx + 1));
                    continue;
                }
                checked = sanitize_proposal(raw, option_ids);
                if checked[0] is None {
                    here.problems.append(a.role + "'s round " + str(idx + 1) + " proposal was dropped: " + str(checked[1]));
                } else {
                    round_props.append((a.role, checked[0]));
                }
            }
            merged = consolidate(round_props, option_ids);
            here.transcripts.append(merged);
            if idx == 0 {
                critic = critics[0];
                raw_c: dict | None = None;
                critic_failed = False;
                try {
                    c = agent_critique(critic.role, critic.system_prompt, question,
                                       options_text, context_text, digest(merged));
                    raw_c = {"issues": c.issues,
                             "test_matrix": [{"case": t.case, "risk": t.risk,
                                              "mitigation": t.mitigation} for t in c.test_matrix]};
                } except Exception {
                    critic_failed = True;
                }
                if critic_failed {
                    here.problems.append(critic.role + " did not answer the critique");
                } else {
                    checked_c = sanitize_critique(raw_c);
                    here.critique = dict(checked_c[0]);
                    if checked_c[1] is not None {
                        here.problems.append(critic.role + "'s critique was dropped: " + str(checked_c[1]));
                    }
                }
            }
            previous = digest(merged, here.critique);
        }

        final = here.transcripts[-1];
        for a in participants {
            try {
                v = agent_vote(a.role, a.system_prompt, question, options_text,
                               context_text, digest(final, here.critique));
                raw_v = {"choice": v.choice, "rationale": v.rationale,
                         "confidence": v.confidence};
            } except Exception {
                here.problems.append(a.role + " did not vote");
                continue;
            }
            checked_v = sanitize_vote(raw_v, option_ids);
            if checked_v[0] is None {
                here.problems.append(a.role + "'s vote was not counted: " + str(checked_v[1]));
            } else {
                here.votes[a.role] = checked_v[0];
            }
        }

        # tally raises NoRecommendation when too few valid votes came in;
        # that leaves the request's defaultChoice standing, as ADV-1 intends.
        choice = tally(here.votes, str(req["defaultChoice"]), option_ids, len(participants));
        here.summary = dict(build_recommendation(req, choice, here.votes, final, here.critique,
                                            here.problems, run_time()));
        print(json.dumps(here.summary, indent=2));
        report here.summary;
    }
}

with entry:__main__ {
    request: dict = dict(json.loads(open(request_path(), encoding="utf-8").read()));
    root spawn run_roundtable(request=request);
}
