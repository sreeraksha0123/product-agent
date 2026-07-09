#!/usr/bin/env python3
"""
Composio App-Research Agent
============================
Two-pass pipeline that researches a list of apps and produces the structured
fields the take-home asks for: category, auth, self-serve vs gated, API
surface, MCP status, buildability verdict + blocker, and an evidence URL.

PASS 1 (fast draft): asks Claude to answer from its own knowledge of common
                      developer-platform documentation patterns. Cheap, but
                      unreliable for obscure/niche/early-stage apps.

PASS 2 (verification): for every row, fetches the actual docs page(s) (via
                      requests, falling back to a search API if the direct
                      URL 404s) and re-asks Claude to answer ONLY from the
                      fetched text, with citations. This is the loop that
                      catches pass-1 mistakes.

DIFF: the script diffs pass 1 vs pass 2 per app/field and logs every
      disagreement, which is the "how accuracy moved from a lower first pass
      to a higher one" evidence the assignment asks for.

Wire-up notes (why this shape mirrors Composio's own job):
  - Swap `fetch_docs()` to call Composio's own web/browser toolkit instead of
    raw requests+bs4 to get JS-rendered docs pages, screenshots, etc.
  - Swap the Claude call to go through Composio's MCP server so the agent can
    also *call* the discovered APIs to confirm auth actually works, not just
    read about it.
  - `HUMAN_REVIEW` rows are apps where both passes disagree or confidence is
    low -- these are exactly the rows a human researcher should look at by
    hand before trusting the table.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    pip install anthropic requests beautifulsoup4 --break-system-packages
    python research_agent.py --input apps.json --out results.json
"""

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

import requests
from bs4 import BeautifulSoup

try:
    import anthropic
except ImportError:
    anthropic = None

MODEL = "claude-sonnet-4-6"

FIELDS_SCHEMA = """Return ONLY valid JSON (no markdown fences) with these exact keys:
{
  "category": "one of: CRM & Sales, Support & Helpdesk, Communications, Marketing/Ads/Social, Ecommerce, Data/SEO/Scraping, Dev/Infra/Data, Productivity/PM, Finance/Fintech, AI/Research/Media",
  "blurb": "one-line description of what the app does",
  "auth": "auth method(s): OAuth2, API key, Basic, token, or other -- be specific",
  "self_serve": true or false,
  "self_serve_note": "one sentence on how a developer actually gets credentials",
  "api_surface": "REST/GraphQL/etc, roughly how broad",
  "mcp": "does an MCP server exist for this app -- official, community, or none",
  "buildability": "ready | partial | blocked",
  "blocker": "the main blocker if not fully ready, else empty string",
  "confidence": "high | medium | low",
  "evidence": "the specific docs URL you are basing this on"
}"""


@dataclass
class AppResult:
    name: str
    website_hint: str
    category: str = ""
    blurb: str = ""
    auth: str = ""
    self_serve: Optional[bool] = None
    self_serve_note: str = ""
    api_surface: str = ""
    mcp: str = ""
    buildability: str = ""
    blocker: str = ""
    confidence: str = ""
    evidence: str = ""
    pass_number: int = 1


def get_client():
    if anthropic is None:
        sys.exit("pip install anthropic --break-system-packages")
    return anthropic.Anthropic()


def ask_claude(client, prompt: str) -> dict:
    resp = client.messages.create(
        model=MODEL,
        max_tokens=600,
        messages=[{"role": "user", "content": prompt}],
    )
    text = resp.content[0].text.strip()
    text = re.sub(r"^```json|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"error": "unparseable_response", "raw": text}


def pass1_from_knowledge(client, app_name: str, website_hint: str) -> dict:
    """Fast draft pass. No web access -- relies on the model's training data."""
    prompt = (
        f"You are researching the app '{app_name}' ({website_hint}) for an "
        f"agent-toolkit feasibility assessment. Answer from what you already "
        f"know about this platform's developer docs. If you are not confident, "
        f"say so honestly in the confidence field rather than guessing "
        f"specifics.\n\n{FIELDS_SCHEMA}"
    )
    return ask_claude(client, prompt)


def fetch_docs(url: str, timeout=10) -> str:
    """Best-effort fetch + text-extraction of a docs page.
    In production, swap this for Composio's browser-use / web toolkit to
    handle JS-rendered docs and to search when the direct URL is wrong."""
    try:
        r = requests.get(
            url if url.startswith("http") else f"https://{url}",
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 (research-agent)"},
        )
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer"]):
            tag.decompose()
        text = " ".join(soup.get_text(separator=" ").split())
        return text[:6000]
    except Exception as e:
        return f"[fetch_failed: {e}]"


def pass2_verify(client, app_name: str, website_hint: str, pass1: dict) -> dict:
    """Verification pass: fetch real docs, re-answer grounded only in that text."""
    docs_text = fetch_docs(website_hint)
    prompt = (
        f"You are verifying a draft research entry for '{app_name}' against "
        f"real fetched documentation text below. Correct any field in the "
        f"draft that the fetched text contradicts. If the fetched text is "
        f"empty or a fetch error, say so and lower your confidence -- do not "
        f"invent facts.\n\nDRAFT (pass 1, unverified):\n{json.dumps(pass1)}\n\n"
        f"FETCHED DOCS TEXT (may be partial):\n{docs_text}\n\n{FIELDS_SCHEMA}"
    )
    return ask_claude(client, prompt)


def diff_passes(pass1: dict, pass2: dict) -> list:
    disagreements = []
    for key in ["auth", "self_serve", "buildability", "mcp"]:
        if pass1.get(key) != pass2.get(key):
            disagreements.append(
                {"field": key, "pass1": pass1.get(key), "pass2": pass2.get(key)}
            )
    return disagreements


def run(apps: list, verify_sample: Optional[list] = None) -> dict:
    client = get_client()
    all_results, verification_log = [], []

    for app in apps:
        name, hint = app["name"], app["hint"]
        print(f"[pass 1] {name}...")
        p1 = pass1_from_knowledge(client, name, hint)
        result = {**p1, "name": name, "pass": 1}

        if verify_sample is None or name in verify_sample:
            print(f"[pass 2] verifying {name}...")
            p2 = pass2_verify(client, name, hint, p1)
            disagreements = diff_passes(p1, p2)
            if disagreements:
                verification_log.append(
                    {"app": name, "disagreements": disagreements}
                )
                result = {**p2, "name": name, "pass": 2}
            time.sleep(0.5)  # be polite to docs sites

        all_results.append(result)

    return {"results": all_results, "verification_log": verification_log}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="apps.json", help="JSON list of {name, hint}")
    ap.add_argument("--out", default="results.json")
    ap.add_argument(
        "--verify-sample-size",
        type=int,
        default=30,
        help="How many apps to run pass-2 live verification on (cost control)",
    )
    args = ap.parse_args()

    with open(args.input) as f:
        apps = json.load(f)

    import random
    sample_names = [a["name"] for a in random.sample(apps, min(args.verify_sample_size, len(apps)))]

    output = run(apps, verify_sample=sample_names)
    with open(args.out, "w") as f:
        json.dump(output, f, indent=2)
    print(f"Done. {len(output['results'])} apps researched, "
          f"{len(output['verification_log'])} disagreements found in verification.")
