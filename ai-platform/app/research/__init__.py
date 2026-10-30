"""Sentinel-X 0day / unknown-vulnerability research package.

Design goals
------------
* **Evidence first**: every candidate must carry the concrete request/response or
  source/sink path that produced it.  No "LLM says it looks vulnerable".
* **Deterministic core**: rules, mutation grammars and differential oracles work
  with no LLM and no internet.  LLM enrichment is optional and never authoritative.
* **Safe by construction**: live campaigns require an explicit allowlist and
  authorization flag, cap request budgets, never follow cross-host redirects and
  never use destructive HTTP methods unless the caller opts in.
* **Composable**: surface -> taint / patch-diff -> probe -> oracle -> confirm ->
  chain.  Each stage is independently testable.

Modules
-------
``surface``      attack-surface inventory (HTML / JS / OpenAPI / request list)
``taint``        source-to-sink static analysis (JS/TS + Python)
``patchdiff``    security-relevant patch-diff mining (CVE-less 1day/nday)
``fuzz``         deterministic mutation grammar + probe planning
``oracle``       differential anomaly detection and hypothesis classification
``campaign``     budgeted, allowlisted live research loop
``chain``        multi-step exploit-chain reasoning over confirmed findings
``intent``       natural-language / CTF intent understanding (re-exported here)
"""

from .surface import build_surface, classify_param  # noqa: F401
from .taint import analyze_js, analyze_python, analyze_source  # noqa: F401
from .patchdiff import analyze_diff, analyze_trees  # noqa: F401
from .fuzz import build_mutations, plan_probes  # noqa: F401
from .oracle import compare_responses, classify_anomaly  # noqa: F401
from .campaign import ResearchCampaign, plan_campaign, run_campaign  # noqa: F401
from .chain import build_research_chain  # noqa: F401

__all__ = [
    "build_surface",
    "classify_param",
    "analyze_js",
    "analyze_python",
    "analyze_source",
    "analyze_diff",
    "analyze_trees",
    "build_mutations",
    "plan_probes",
    "compare_responses",
    "classify_anomaly",
    "ResearchCampaign",
    "plan_campaign",
    "run_campaign",
    "build_research_chain",
]
