---
name: phase-gate
description: Run the end-of-phase quality gate for the hindsight project — review the phase's changes against its exit gate in PLAN.md, the risk register, edge cases, and code quality (SOLID, colocation, YAGNI, KISS, DRY), verify the VERIFIED.md citation rules held, run the smoke tests, then commit and begin the next phase without asking. Use this whenever a phase of hindsight looks finished, whenever the user says a phase is done, says "run the gate", "next phase", "phase N complete", or asks to check and commit phase work — and also proactively when you have just finished the last task of a phase and are about to tell the user it is done. Do not use it for mid-phase commits or for reviewing a single file.
---

# Phase gate

This project ships in 16 days with one deadline and no second chance. The gate exists so
that "Phase 1 is done" means something verifiable rather than something hoped. It is also
the only thing standing between a confident-sounding agent and a graph full of invented
edges.

Read `PLAN.md` and `VERIFIED.md` at the repo root before starting. They are the contract;
this skill only enforces it.

## The problem this skill is designed around

You will usually be running this gate on code **you just wrote**. An agent reviewing its
own work passes it — not from dishonesty, but because the same assumptions that produced
the bug also produce the review. Two countermeasures run on every gate, and neither is
optional:

1. **Deterministic checks** (Step 2) — scripted, not judgment. A script cannot be
   convinced that an un-cited API call is probably fine.
2. **An independent reviewer** (Step 3) — a subagent that receives the diff and the
   rubric, and never receives your reasoning about why the code is correct. Telling it
   what you think it should find destroys the only value it has.

If you catch yourself writing "this is fine because I intended…", that is the failure
mode. Intent is not evidence.

## Procedure

Work through these in order. Do not skip ahead to the commit because the code looks right.

### Step 1 — Establish what is being gated

- Identify the current phase from `PLAN.md` §3 (the one whose checkboxes are filled but
  which is not yet marked ✅).
- Extract that phase's **exit gate** verbatim. This is the pass condition. A phase whose
  exit gate is not met does not pass, however good the code is.
- Collect the diff: `git diff HEAD` plus `git diff --stat` since the last phase commit.
- If the working tree is clean and nothing was built, stop — there is nothing to gate.

### Step 2 — Deterministic checks

Run the bundled script:

```bash
make gate      # = python3 -I .claude/skills/phase-gate/scripts/gate_checks.py
```

It verifies the things that must never be matters of opinion:

- **Every Relate API call in the source appears in `VERIFIED.md`.** This is rule 2 of the
  anti-hallucination protocol. An un-cited call means someone wrote Relate code from
  memory, which is exactly how this project dies.
- **No LLM client is imported anywhere in the ingest path.** Graph edges come from
  `ts-morph`, coverage output and `git log`. An edge that an LLM guessed at is worse than
  a missing edge, because it looks the same as a real one.
- **Causal edges carry a `confidence` property.** Heuristic and measured edges must stay
  distinguishable — a judge who finds them conflated is right to discount the whole graph.
- Smoke tests in `phase0/` still pass.

Any failure here blocks the gate. Fix and re-run; do not reason around it.

### Step 3 — Independent review

Spawn **one subagent** with the diff and the rubric below. Give it the code and the exit
gate. Do **not** give it your explanation of the design, your conclusion about whether the
code is correct, or a summary of what you think it does — those anchor it onto your own
blind spots and you get your opinion back with a second signature.

Ask it to report findings as: `severity` (blocking / should-fix / nit), `file:line`,
what breaks, and a concrete failure case. Findings without a concrete failure case are
speculation and rank as nits.

Have it check, in this order of value:

**Correctness and edge cases** — the things that actually lose the hackathon:
- Empty inputs: a repo with no tests, a file with no symbols, a commit touching no tracked file
- A symbol defined twice, or re-exported under another name
- Cyclic `CALLS` edges — traversals must terminate
- Unicode and very long paths in file names
- Batch boundaries in `UNWIND` loads (the last partial batch is the usual bug)
- Store lifecycle: is the single-writer lease respected, is `flush()` called before a
  reader expects data, is the handle closed on the error path

**Quality** — each with its reason, because a rule without a reason gets applied wrongly:
- **YAGNI** — the deadline is the constraint. Code for a feature in the scope-cut ladder
  is code that may be deleted; abstraction for a second target repo you do not have is
  waste. Flag speculative generality.
- **KISS** — you will debug this at midnight on Dec 9. Prefer the boring construction.
- **DRY** — but only for genuine duplication. Two Cypher queries that look alike but
  answer different questions are not duplication, and merging them makes both harder to
  change. Flag copy-paste, not coincidence.
- **Colocation** — things that change together live together. The Cypher for a query
  belongs beside the code that interprets its rows, not in a distant constants file.
- **SOLID** — mostly single-responsibility here: a parser that also writes to the store
  cannot be tested without a store. Watch the seam at `facts.json` especially; it exists
  so each side stays independently runnable.

**Against `PLAN.md` §5** — does this change activate, worsen or retire any listed risk?

### Step 4 — Triage

- **Blocking**: wrong output, a violated exit gate, a broken anti-hallucination rule, or
  an edge case that produces silently incorrect graph data. Fix before committing. Silent
  wrongness outranks loud failure — a crash gets noticed, a missing edge does not.
- **Should-fix**: real but contained. Fix if it is quick; otherwise record it in `PLAN.md`
  §5 so it is visible rather than forgotten.
- **Nit**: note and move on. Polish is not what is scarce here; time is.

Re-run Steps 2–3 after fixes. If the gate fails **three times** on the same issue, stop
and tell the user what is stuck — repeated failure means the design is wrong, and looping
further burns the budget that Phase 4 needs.

### Step 5 — Commit

Only once Steps 2–4 are clean. Stage and commit with this shape:

```
Phase <N>: <what the phase produced>

<what now works, in plain terms>

Gate: <deterministic checks result> · <reviewer findings: N blocking, N should-fix>
<anything deferred, and where it was recorded>

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>
```

Then tick the phase's checkboxes in `PLAN.md`, mark it ✅, and update §5 and §7 if the
gate changed any risk or date.

**Never push, force-push, merge, or alter history.** Local commits are reversible; the
others are not, and nothing about a phase gate requires them.

### Step 6 — Begin the next phase

Do not stop to ask permission — proceeding is the point of this skill. Open `PLAN.md`,
read the next phase's tasks and exit gate, and start the first task. Tell the user in a
few lines: what passed, what the reviewer found, what you deferred, and what you are now
working on. They can redirect if they disagree; they should not have to approve.

## When to stop anyway

Autonomy here is about not needing approval for routine progress, not about pushing
through genuine uncertainty. Stop and ask when:

- The gate failed three times on the same issue
- The exit gate is ambiguous enough that two readings lead to different work
- Passing would require changing the exit gate itself — moving the goalposts is the user's
  call, never yours
- The next phase needs a decision the plan records as open (for example the Phase 3
  write-back path), or a target repo has not been chosen
- You are behind schedule enough that the scope-cut ladder should be invoked

Surface these in a sentence or two and keep working on whatever does not depend on the
answer.
