"""DeskPilot — a from-scratch, local-first computer-use agent for macOS.

The package is organised around the component boundaries in the README:
an orchestrator drives a planner, a perception service, a grounder, a
safety gate, an executor and a verifier, and every run is recorded as a
hash-chained, replayable trace. Stage 0 defines the interfaces and the
trace schema; the harness lands in Stage 1 and the agent loop in
Stage 3.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
