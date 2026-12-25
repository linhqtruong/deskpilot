"""The Stage 4 campaign task suite (frozen, proven, hashed).

- :mod:`evals.tasks.suite` — the 40 task definitions.
- :mod:`evals.tasks.world` — the reactive fake desktop + workspace.
- :mod:`evals.tasks.checkers` — the serialisable checker specs.
- :mod:`evals.tasks.oracle` — the checker oracle proof (verify the
  verifiers, per task, before any campaign run trusts them).
- :mod:`evals.tasks.manifest` — the frozen, hashed suite manifest.

See ``evals/tasks/README.md`` for the suite design and the campaign
protocol Stage 4b runs under.
"""

from __future__ import annotations

from evals.tasks.suite import FAMILIES, SUITE, SUITE_VERSION, CampaignTask

__all__ = ["FAMILIES", "SUITE", "SUITE_VERSION", "CampaignTask"]
