"""DeskPilot — a from-scratch, local-first computer-use agent for macOS.

The package is organised around the component boundaries in the README:
an orchestrator drives a planner, a perception service, a grounder, a
safety gate, an executor and a verifier, and every run is recorded as a
hash-chained, replayable trace. The interfaces and trace schema are
Stage 0, the eval harness Stage 1, perception and the executor
Stage 2, and the agent loop — planner/grounder split, constraint
ledger, no-progress detection, finish gate — Stage 3.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
