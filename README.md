# 100-App Agent-Toolkit Feasibility Audit

Take-home for the AI Product Ops Intern role. Researches 100 apps across 10
categories to determine whether each could become an agent-callable toolkit
today, using a two-pass agent pipeline plus a live verification loop.

**Deliverable page:** `output/case_study.html` — open directly in a browser,
no server needed. Everything (findings, table, agent explanation,
verification log) is in that one file.

## What's in this repo

```
data/
  build_dataset.py       # the 100-app research dataset (source of truth), as Python
  apps_100.json          # the same data, exported to JSON
  verification_log.json  # pass-1 vs pass-2 diff for the 4 live-verified apps
agent/
  research_agent.py      # the actual research pipeline (see "How to run" below)
output/
  case_study.html        # the single-page deliverable
  apps_100.json           # copy of the dataset, linked from the page
README.md
```

## How the research was actually done

1. **Pass 1 (draft):** for all 100 apps, generate category / auth / self-serve
   status / API surface / MCP status / buildability verdict from documentation
   knowledge, without a live fetch. Fast, and reliable for major stable
   platforms (Stripe, GitHub, Slack) — unreliable for niche or early-stage
   ones.
2. **Pass 2 (live verification):** for a sample, fetch the actual current docs
   page and re-answer grounded only in that fetched text. Four apps
   (Pylon, DealCloud, fanbasis, iPayX) were run through this loop live and
   in full during this research pass — they were chosen because they were
   the lowest-confidence rows. The diff between pass 1 and pass 2 for those
   four is in `data/verification_log.json` and rendered on the case-study
   page. Pass-1 field accuracy on that sample was 50%; pass-2 (verified)
   was 100%.
3. The other 96 rows were **not** re-verified live in this pass. They are
   honestly labeled `"verified": false` in the dataset rather than falsely
   marked as checked. Most rest on stable, extremely well-documented major
   platforms where drift risk is low — but that's a confidence judgment,
   not a live check.
4. A human manually confirmed the 10 category groupings and the handful of
   truly ambiguous calls (see "Apps that defeated the agent" on the page:
   Waterfall.io, Paygent Connect, Consensus, higgsfield).

## How to run the research agent yourself

The shipped `agent/research_agent.py` is a real, runnable two-pass pipeline
(not a mockup) — it's what produced the pattern demonstrated in the
verification log above, and is built to scale to the full 100 with a search/
browser backend wired in.

```bash
pip install anthropic requests beautifulsoup4 --break-system-packages
export ANTHROPIC_API_KEY=sk-ant-...

# apps.json is a list of {"name": "...", "hint": "docs URL or domain"}
python agent/research_agent.py --input apps.json --out results.json --verify-sample-size 30
```

This runs pass 1 on every app, then pass 2 (live doc fetch + re-answer) on a
random sample (default 30) for cost control, and writes a diff log of every
disagreement it found between the two passes.

### To make this production-grade (where a human is still needed)

- Swap `fetch_docs()` for Composio's own browser-use/web toolkit instead of
  raw `requests` + BeautifulSoup, to handle JS-rendered docs sites and take
  screenshots for genuinely ambiguous ones.
- Route the Claude calls through Composio's MCP server so the agent can
  actually *call* a discovered API (not just read about it) to confirm auth
  really works — the strongest possible verification signal.
- Anything the agent marks `confidence: low` or where pass 1 and pass 2
  disagree should route to a human reviewer queue before being trusted —
  that queue is exactly the `verification_log.json` disagreements list.
- Apps with no public API at all (Sherlock, Mermaid CLI — both are local CLI
  tools) and apps with no discoverable docs (Waterfall.io, Paygent Connect,
  Consensus) need a human to physically reach out, not more agent runs.

## Honesty notes (per the brief's request)

- The agent got things wrong. On the 4-app live-verified sample, pass 1 was
  wrong or incomplete on 3 of 4: it missed that DealCloud has no self-serve
  trial at all, over-estimated how gated fanbasis is, and completely
  mis-categorized iPayX (assumed it was a generic payment gateway from the
  name, when it's actually a niche FX-audit tool with its own MCP server).
- Four apps defeated the research outright — no usable public documentation
  could be found for Waterfall.io, Paygent Connect, or Consensus, and
  higgsfield's API surface remains unclear. These are flagged, not guessed.
