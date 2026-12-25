"""The in-loop verifier: judging steps against state.

The verifier is independent of the components that acted: the model
that performed a step never grades it (README design principle 6).
Its verdicts are advisory to the loop — the *binding* judgement of a
run comes from the eval harness's state-based checkers
(:mod:`evals.checkers`), which is what makes completion
evidence-gated rather than self-asserted. The orchestrator's finish
gate is a verifier too, and the wiring that matters — a deterministic
verifier at the gate — is what keeps a model's claim of success from
ever being sufficient (Stage 3 scope, item 5).

Two implementations:

- :class:`StateVerifier` is deterministic. It judges criteria written
  in a small checkable grammar against the captured accessibility
  snapshot and the state view:

  - ``element exists: <title>`` / ``element absent: <title>``
  - ``value of <title> is <exact text>``
  - ``value of <title> contains <text>``
  - ``window title contains <text>``
  - ``frontmost app is <app name>``

  A criterion in any other form *fails*, with the reason stated: a
  verdict that cannot be grounded in the state is a failed verdict,
  not a passed one. So is an empty criterion list.
- :class:`ModelVerifier` asks a model through the provider seam and
  parses a strict JSON verdict. It judges from the state's *evidence
  view* (:meth:`~deskpilot.perception.elements.AXSnapshot.evidence`):
  the element titles and values its criteria name, not the one-line
  summary — a verifier that cannot see the evidence its criteria
  refer to fails steps that in fact succeeded (Stage 3 live-model
  smoke, December 2026). A reply that is not a parseable verdict is a
  failed verdict, for the same reason.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.perception.elements import AXSnapshot, normalise_text
from deskpilot.providers.base import ChatMessage, parse_json_object
from deskpilot.types import StateView, Verdict

if TYPE_CHECKING:
    from collections.abc import Sequence

    from deskpilot.perception.ax import AXBackend
    from deskpilot.providers.base import ModelProvider


@runtime_checkable
class Verifier(Protocol):
    """Judges whether stated criteria hold in a captured state."""

    def verify(self, criteria: Sequence[str], state: StateView) -> Verdict:
        """Check each of ``criteria`` against the machine ``state``.

        A verdict must cite its evidence. A verdict that cannot be
        grounded in the state is a failed verdict, not a passed one.
        """
        ...


class StateVerifier:
    """A deterministic verifier over the accessibility snapshot."""

    def __init__(self, backend: AXBackend | None = None) -> None:
        """Bind the verifier to the backend whose snapshot it judges.

        Without a backend, only state-view criteria (window title,
        frontmost app) can be checked; element criteria then fail as
        uncheckable rather than passing on faith.
        """
        self._backend = backend

    def verify(self, criteria: Sequence[str], state: StateView) -> Verdict:
        """Check every criterion against the captured state.

        Passes only when at least one criterion was supplied and every
        one of them holds. The evidence names each criterion and what
        the state showed for it.
        """
        if not criteria:
            return Verdict(
                passed=False,
                reason="no success criteria were supplied; an unverifiable claim is not a pass",
            )
        snapshot = self._backend.last_snapshot() if self._backend is not None else None
        evidence: list[str] = []
        failures: list[str] = []
        for criterion in criteria:
            ok, line = self._check_one(criterion, state, snapshot)
            evidence.append(line)
            if not ok:
                failures.append(line)
        if failures:
            return Verdict(
                passed=False,
                evidence=tuple(evidence),
                reason=f"{len(failures)} of {len(criteria)} criteria unmet: {failures[0]}",
            )
        return Verdict(
            passed=True,
            evidence=tuple(evidence),
            reason=f"all {len(criteria)} criteria verified against the captured state",
        )

    def _check_one(
        self, criterion: str, state: StateView, snapshot: AXSnapshot | None
    ) -> tuple[bool, str]:
        """Check one criterion; return (passed, evidence line)."""
        text = criterion.strip()
        lowered = text.lower()
        if lowered.startswith("element exists:"):
            title = text.split(":", 1)[1].strip()
            return self._element_check(snapshot, title, want_present=True)
        if lowered.startswith("element absent:"):
            title = text.split(":", 1)[1].strip()
            return self._element_check(snapshot, title, want_present=False)
        if lowered.startswith("value of "):
            return self._value_check(text[len("value of ") :], snapshot)
        if lowered.startswith("window title contains "):
            expected = text[len("window title contains ") :].strip()
            title = state.window_title or ""
            if expected.lower() in title.lower():
                return True, f"window title {title!r} contains {expected!r}"
            return False, f"window title {title!r} does not contain {expected!r}"
        if lowered.startswith("frontmost app is "):
            expected = text[len("frontmost app is ") :].strip()
            app = state.frontmost_app or ""
            if normalise_text(app) == normalise_text(expected):
                return True, f"frontmost app is {app!r}"
            return False, f"frontmost app is {app!r}, not {expected!r}"
        return False, f"criterion {criterion!r} is not in a checkable form"

    @staticmethod
    def _element_check(
        snapshot: AXSnapshot | None, title: str, *, want_present: bool
    ) -> tuple[bool, str]:
        """Check an element-exists / element-absent criterion."""
        if snapshot is None:
            return False, f"element criterion for {title!r} cannot be checked: no snapshot"
        found = any(
            normalise_text(element.title) == normalise_text(title) for element in snapshot.elements
        )
        if want_present:
            if found:
                return True, f"element {title!r} is present"
            return False, f"element {title!r} is not present"
        if found:
            return False, f"element {title!r} is present but must be absent"
        return True, f"element {title!r} is absent"

    @staticmethod
    def _value_check(rest: str, snapshot: AXSnapshot | None) -> tuple[bool, str]:
        """Check a ``value of <title> is/contains <text>`` criterion."""
        title = expected = ""
        contains = False
        for separator, is_contains in ((" contains ", True), (" is ", False)):
            if separator in rest:
                title, expected = rest.split(separator, 1)
                contains = is_contains
                break
        if not title:
            return False, f"criterion 'value of {rest}' is not in a checkable form"
        title = title.strip()
        expected = expected.strip()
        if snapshot is None:
            return False, f"value criterion for {title!r} cannot be checked: no snapshot"
        element = next(
            (
                candidate
                for candidate in snapshot.elements
                if normalise_text(candidate.title) == normalise_text(title)
            ),
            None,
        )
        if element is None:
            return False, f"no element titled {title!r} to read a value from"
        value = element.value or ""
        if contains:
            if expected.lower() in value.lower():
                return True, f"value of {title!r} contains {expected!r}"
            return False, f"value of {title!r} is {value!r}, lacking {expected!r}"
        if value.strip() == expected:
            return True, f"value of {title!r} is {expected!r}"
        return False, f"value of {title!r} is {value!r}, not {expected!r}"


_SYSTEM_PROMPT = """\
You are an independent verifier for a desktop automation agent. You did
not perform the work; you judge it. Given success criteria and evidence
from the machine state after the work — element titles and values from
the accessibility tree — decide whether the criteria hold.
Reply with exactly one JSON object:
{"passed": true or false, "evidence": ["<what the state shows>", ...],
 "reason": "<one sentence>"}
Judge only from the state evidence. If the evidence does not show a
criterion holding, it does not hold."""


class ModelVerifier:
    """A verifier that asks a model, through the provider seam.

    Advisory by design (see the module docstring): its verdicts inform
    the loop's step decisions, and the finish gate belongs to a
    deterministic verifier in any wiring that wants completion to mean
    something.
    """

    def __init__(self, provider: ModelProvider, *, max_tokens: int | None = None) -> None:
        """Bind the verifier to the provider its verdicts come from."""
        self._provider = provider
        self._max_tokens = max_tokens

    def verify(self, criteria: Sequence[str], state: StateView) -> Verdict:
        """Ask the model to judge ``criteria`` against ``state``.

        A reply that is not a parseable JSON verdict — or a provider
        failure — is a failed verdict with the reason stated, never a
        pass and never an exception escaping into the loop.
        """
        if not criteria:
            return Verdict(
                passed=False,
                reason="no success criteria were supplied; an unverifiable claim is not a pass",
            )
        listed = "\n".join(f"- {criterion}" for criterion in criteria)
        evidence_text = state.evidence.strip() or state.summary or "(no evidence)"
        user = (
            f"Success criteria:\n{listed}\n\n"
            f"Machine state: {state.summary or '(no summary)'}\n"
            f"Element evidence:\n{evidence_text}\n\n"
            f"Frontmost app: {state.frontmost_app or '(unknown)'}; "
            f"window: {state.window_title or '(unknown)'}; "
            f"elements: {state.element_count}.\n\nJudge the criteria now."
        )
        try:
            completion = self._provider.complete(
                [
                    ChatMessage(role="system", content=_SYSTEM_PROMPT),
                    ChatMessage(role="user", content=user),
                ],
                max_tokens=self._max_tokens,
            )
            data = parse_json_object(completion.text)
        except (RuntimeError, ValueError) as exc:
            return Verdict(passed=False, reason=f"verifier produced no usable verdict: {exc}")
        passed = data.get("passed")
        if not isinstance(passed, bool):
            return Verdict(
                passed=False,
                reason=f"verifier reply field 'passed' is not a boolean: {passed!r}",
            )
        evidence_raw = data.get("evidence")
        evidence: tuple[str, ...] = ()
        if isinstance(evidence_raw, list):
            evidence = tuple(item for item in evidence_raw if isinstance(item, str))
        reason = data.get("reason")
        return Verdict(
            passed=passed,
            evidence=evidence,
            reason=reason if isinstance(reason, str) else "",
        )


__all__ = [
    "ModelVerifier",
    "StateVerifier",
    "Verifier",
]
