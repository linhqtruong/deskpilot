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

  - ``element exists: <reference>`` / ``element absent: <reference>``
  - ``value of <reference> is <exact text>``
  - ``value of <reference> contains <text>``
  - ``saved value of <reference> is <exact text>``
  - ``saved value of <reference> contains <text>``
  - ``window title contains <text>``
  - ``frontmost app is <app name>``

  An element ``<reference>`` is resolved by the shared resolution
  service (:mod:`deskpilot.perception.resolution`) — the same
  title-then-role resolution the grounder uses — never by a
  title-only lookup of the verifier's own: a criterion that names
  "the TextArea" and a plan step that targets "the TextArea" must
  mean the same element. A reference that resolution refuses fails
  the criterion, with the refusal as the recorded reason — except
  ``element absent:``, where a clean non-resolution *is* the
  verified absence (an ambiguous reference still fails: absence
  cannot be verified against a reference that might name several
  elements). Every verdict's reason records the resolution outcome
  of each element criterion, so the trace can hold the criteria
  resolution mix accountable exactly as it holds grounding's.

  A criterion in any other form *fails*, with the reason stated: a
  verdict that cannot be grounded in the state is a failed verdict,
  not a passed one. So is an empty criterion list.

  Criteria also have a *form*, classified by
  :func:`classify_criterion` independently of whether they hold:
  positive state assertions (an element exists, a value reads as
  stated, the window title or frontmost app is as named), absence
  assertions (``element absent:``), and uncheckable text. The
  finish gate's **criteria-sufficiency rule** rests on the
  distinction, and is enforced by the orchestrator at the gate: a
  plan whose criteria contain *no* positive state assertion may
  not be certified a success, however faithfully those criteria
  check out — absence-only criteria can all hold in a world where
  the task's effect never happened. (Stage 3 live-model smoke,
  generation 4: a broken-Save world closed as a success because
  the only save-related criterion tested that no
  delete-confirmation dialog was present; no criterion in the run
  tested savedness.) The tension is deliberate and documented,
  here and in the README's taxonomy notes: a task whose
  legitimate success is a pure absence — a delete — must still
  carry one positive assertion about a task-referent state, such
  as the post-state of the deleted item's container or parent,
  rather than certify on the absence alone.

  The sufficiency rule governs criteria *form*; it cannot govern
  criteria *relevance* — whether a positive assertion tests the
  effect that matters. A live-content assertion (``value of Note
  body is …``) is positive in form and holds the moment text is
  typed, in a world where the note is never saved: generations 4
  and 5 of the smoke both certified the broken-Save world on
  exactly such a criterion. The grammar's answer is the
  **saved-value** forms: they read the backend's *saved document*
  — the element values as last persisted by a save — instead of
  the live tree, so a criterion can test savedness itself. The
  reference resolves through the shared resolver like every other
  element reference; the value compared is the resolved element's
  saved value. A backend that records no saved document (nothing
  was ever saved, or the platform exposes none) fails the
  criterion: unsaved is unverified, never passed on faith.
  :func:`plan_criteria_relevance` accounts for the distinction
  per plan — how many of a plan's state-changing steps carry a
  durable-effect (saved-value) criterion — and the finish gate
  records it in its verdict reason beside the criteria mix, so
  the sealed trace holds relevance accounting exactly as it
  holds the form mix. Steering the planner to *write* such
  criteria is the planner's side of the same contract (see
  :mod:`deskpilot.planner`).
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

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.perception.elements import AXElement, AXSnapshot, normalise_text
from deskpilot.perception.resolution import (
    RESOLUTION_REFUSED_UNRESOLVED,
    ResolutionRefused,
    resolve_element,
)
from deskpilot.providers.base import ChatMessage, parse_json_object
from deskpilot.types import ActionKind, PlanStep, StateView, Verdict

if TYPE_CHECKING:
    from collections.abc import Sequence

    from deskpilot.perception.ax import AXBackend
    from deskpilot.providers.base import ModelProvider


class CriterionForm(enum.Enum):
    """The form of a plan criterion, by what it asserts about state.

    The classification is purely syntactic — it mirrors the
    :class:`StateVerifier` grammar branch for branch — and says
    nothing about whether the criterion *holds*, only about what
    kind of evidence it demands:

    - ``POSITIVE``: the criterion asserts a state fact — an element
      exists, a value (live or saved) reads as stated, the window
      title contains the named text, the frontmost app is the
      named app. A passing positive criterion is evidence that
      something the plan set out to bring about is actually there.
    - ``ABSENCE``: the criterion asserts a non-existence
      (``element absent:``). A passing absence criterion is
      evidence only that something is *not* there — never that the
      task's effect happened.
    - ``UNCHECKABLE``: outside the grammar entirely; the state
      verifier fails it on sight, and it is evidence of nothing.
    """

    POSITIVE = "positive"
    ABSENCE = "absence"
    UNCHECKABLE = "uncheckable"


def _parse_value_criterion(rest: str) -> tuple[str, str, bool] | None:
    """Parse the tail of a ``value of`` criterion.

    ``rest`` is the text after ``"value of "``; returns
    ``(reference, expected, contains)`` or ``None`` when the tail
    is not in a checkable form. Shared by the state verifier's
    value check and the form classifier, so the two can never
    disagree about what a value criterion is.
    """
    for separator, is_contains in ((" contains ", True), (" is ", False)):
        if separator in rest:
            title, expected = rest.split(separator, 1)
            if not title:
                return None
            return title.strip(), expected.strip(), is_contains
    return None


def classify_criterion(criterion: str) -> CriterionForm:
    """Classify one plan criterion by form (see :class:`CriterionForm`).

    The dispatch mirrors :meth:`StateVerifier._check_one` prefix
    for prefix, so a criterion's form is always the branch the
    deterministic verifier would judge it under.
    """
    text = criterion.strip()
    lowered = text.lower()
    if lowered.startswith("element exists:"):
        return CriterionForm.POSITIVE
    if lowered.startswith("element absent:"):
        return CriterionForm.ABSENCE
    if lowered.startswith("saved value of "):
        parsed = _parse_value_criterion(text[len("saved value of ") :])
        return CriterionForm.POSITIVE if parsed is not None else CriterionForm.UNCHECKABLE
    if lowered.startswith("value of "):
        parsed = _parse_value_criterion(text[len("value of ") :])
        return CriterionForm.POSITIVE if parsed is not None else CriterionForm.UNCHECKABLE
    if lowered.startswith("window title contains "):
        return CriterionForm.POSITIVE
    if lowered.startswith("frontmost app is "):
        return CriterionForm.POSITIVE
    return CriterionForm.UNCHECKABLE


def is_durable_criterion(criterion: str) -> bool:
    """Whether ``criterion`` tests a durable effect: a saved value.

    A durable-effect criterion asserts something about the saved
    document — the state that persists — rather than about the
    live widget tree. Only the parseable saved-value forms
    qualify: an unparseable saved-value attempt is uncheckable
    text, evidence of nothing, exactly as the classifier treats
    it. This is the relevance distinction the criteria-form mix
    cannot see (see the module docstring): a live-content
    criterion and a saved-value criterion are both POSITIVE in
    form, but only the second tests savedness.
    """
    text = criterion.strip()
    if not text.lower().startswith("saved value of "):
        return False
    return _parse_value_criterion(text[len("saved value of ") :]) is not None


STATE_CHANGING_ACTION_KINDS: frozenset[ActionKind] = frozenset(
    {
        ActionKind.AX_ACTION,
        ActionKind.CLICK,
        ActionKind.TYPE_TEXT,
        ActionKind.KEY_PRESS,
        ActionKind.SHELL,
        ActionKind.APPLESCRIPT,
    }
)
"""Action kinds whose execution applies an effect to the world.

Activating, clicking, typing, key presses and script execution
change the state the task acts on. ``scroll`` is view-only (it
moves what is shown, not what is true) and ``wait`` applies no
effect at all, so neither makes a step state-changing for
criteria-relevance purposes; a step with no declared action kind
declares no effect either.
"""


def plan_criteria_relevance(steps: Sequence[PlanStep]) -> dict[str, int]:
    """A plan's criteria relevance: durable-effect coverage of its steps.

    Counts, over the plan's steps: ``state_changing_steps`` (steps
    whose declared action kind applies an effect — see
    :data:`STATE_CHANGING_ACTION_KINDS`), ``covered_steps`` (of
    those, the steps carrying at least one durable-effect
    criterion — see :func:`is_durable_criterion`), and
    ``durable_criteria`` (durable-effect criteria in the whole
    plan). A state-changing step whose criteria test only live
    widget state or absences is *uncovered*: its criteria can all
    hold while the step's durable effect never happened — the
    criteria-relevance defect behind the broken-Save false
    successes of smoke generations 4 and 5.
    """
    state_changing = 0
    covered = 0
    durable = 0
    for step in steps:
        durable_in_step = sum(
            1 for criterion in step.success_criteria if is_durable_criterion(criterion)
        )
        durable += durable_in_step
        if step.action in STATE_CHANGING_ACTION_KINDS:
            state_changing += 1
            if durable_in_step:
                covered += 1
    return {
        "durable_criteria": durable,
        "state_changing_steps": state_changing,
        "covered_steps": covered,
    }


def criteria_mix(criteria: Sequence[str]) -> dict[str, int]:
    """Count ``criteria`` by form: a plan's (or a run's) criteria mix.

    Always carries all three forms, zero-filled, so summaries can
    diff mixes across runs without key juggling.
    """
    mix = {form.value: 0 for form in CriterionForm}
    for criterion in criteria:
        mix[classify_criterion(criterion).value] += 1
    return mix


@dataclass(frozen=True, slots=True)
class PlanValidation:
    """The verdict of plan-time criteria validation on one plan.

    ``valid`` is the decision; ``gaps`` names every criteria defect
    that produced it, in plan order, each naming the step it belongs
    to. ``mix`` and ``relevance`` are the plan's criteria form mix
    and durable-effect coverage, recorded beside the decision so
    the trace holds the validation's accounting exactly as the
    finish gate holds its own.
    """

    valid: bool
    gaps: tuple[str, ...]
    mix: dict[str, int]
    relevance: dict[str, int]


def validate_plan_criteria(steps: Sequence[PlanStep]) -> PlanValidation:
    """Validate a plan's criteria before anything executes.

    Plan-time validation is the upstream twin of the finish gate's
    criteria-sufficiency rule, and it exists because of what the
    smoke generations measured: prompt steering (generation 6)
    moved the note-save plans to durable criteria, but one plan —
    smoke-save-only's single step — came back absence-only *again*
    and was refused only downstream, at the gate, after its step
    had executed. Steering asks; validation decides. A plan that
    fails here is rejected as a planning failure before the first
    action, and the rejection names the gaps the planner must fix.

    The rules, all deterministic, all judged on criteria form and
    coverage — never on whether the criteria would pass:

    - **Per state-changing step:** the step must carry at least
      one *positive* state assertion. A step whose criteria are
      absence-only, uncheckable-only, or empty certifies its
      effect on nothing — the save-only shape. The gap names the
      step and states the durable-effect standard the step's
      criteria fail to meet: a committing step must test its
      durable effect, and no positive assertion of any kind is
      present to do so.
    - **Plan level:** the plan as a whole must carry at least one
      positive state assertion — the generation-5 sufficiency
      rule, enforced here before execution instead of only at
      certification. (It is implied by the per-step rule whenever
      a state-changing step exists; it binds plans whose steps
      change nothing, and it keeps the rule's statement whole.)

    What validation deliberately does *not* require: a
    durable-effect criterion on every state-changing step, or on
    the plan at all. The generation-6 record is the evidence. Its
    type-only plan was certified with relevance absent — correctly:
    the instruction asks for typing, not persistence, so a
    saved-value criterion would assert an effect the task forbids.
    And its note-save plan carries its durable criterion on the
    save step alone (1 of 2 state-changing steps covered): a
    typing step's saved-value criterion cannot hold at that step's
    own check, before anything is saved, so requiring one would
    make the canonical two-step plan uncertifiable in principle.
    Relevance is therefore *recorded* at validation time for every
    plan (see :class:`PlanValidation`), as it is at the gate; the
    hard gate is the floor the data actually indicts — a
    state-changing step certified on absence alone.

    Validation is a gate on criteria quality only: it never
    invents criteria, never rewrites the plan, and its passing a
    plan certifies nothing about the run — certification remains
    the finish gate's, downstream, unchanged.
    """
    all_criteria = tuple(criterion for step in steps for criterion in step.success_criteria)
    mix = criteria_mix(all_criteria)
    relevance = plan_criteria_relevance(steps)
    gaps: list[str] = []
    for step in steps:
        if step.action not in STATE_CHANGING_ACTION_KINDS:
            continue
        forms = [classify_criterion(criterion) for criterion in step.success_criteria]
        if CriterionForm.POSITIVE not in forms:
            gaps.append(
                f"step {step.index} ({step.instruction!r}) is state-changing but "
                "carries no positive state assertion and no durable-effect "
                "criterion: its criteria are absence/uncheckable only, so the "
                "step's effect would be certified on absence alone — a "
                "state-changing step's criteria must positively test the "
                "state it brings about, and a step that commits work must "
                "test its durable effect (a saved-value criterion)"
            )
    if mix["positive"] == 0:
        gaps.append(
            "the plan as a whole carries no positive state assertion "
            "(criteria sufficiency: success cannot be certified on "
            "absence-only criteria)"
        )
    return PlanValidation(
        valid=not gaps,
        gaps=tuple(gaps),
        mix=mix,
        relevance=relevance,
    )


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
        resolution_tokens: list[str] = []
        for criterion in criteria:
            ok, line, token = self._check_one(criterion, state, snapshot)
            evidence.append(line)
            if token is not None:
                resolution_tokens.append(token)
            if not ok:
                failures.append(line)
        joined = ", ".join(resolution_tokens) if resolution_tokens else "none"
        suffix = f" (criteria resolution: {joined})"
        if failures:
            return Verdict(
                passed=False,
                evidence=tuple(evidence),
                reason=f"{len(failures)} of {len(criteria)} criteria unmet: {failures[0]}{suffix}",
            )
        return Verdict(
            passed=True,
            evidence=tuple(evidence),
            reason=f"all {len(criteria)} criteria verified against the captured state{suffix}",
        )

    def _check_one(
        self, criterion: str, state: StateView, snapshot: AXSnapshot | None
    ) -> tuple[bool, str, str | None]:
        """Check one criterion; return (passed, evidence line, resolution token).

        The token is the shared resolver's outcome path for criteria
        that name an element (``"title"`` / ``"role"`` /
        ``"refused-ambiguous"`` / ``"refused-unresolved"``), ``None``
        for criteria that name no element or cannot be resolved at
        all (no snapshot, an unparseable criterion).
        """
        text = criterion.strip()
        lowered = text.lower()
        if lowered.startswith("element exists:"):
            title = text.split(":", 1)[1].strip()
            return self._element_check(snapshot, title, want_present=True)
        if lowered.startswith("element absent:"):
            title = text.split(":", 1)[1].strip()
            return self._element_check(snapshot, title, want_present=False)
        if lowered.startswith("saved value of "):
            return self._saved_value_check(text[len("saved value of ") :], snapshot)
        if lowered.startswith("value of "):
            return self._value_check(text[len("value of ") :], snapshot)
        if lowered.startswith("window title contains "):
            expected = text[len("window title contains ") :].strip()
            title = state.window_title or ""
            if expected.lower() in title.lower():
                return True, f"window title {title!r} contains {expected!r}", None
            return False, f"window title {title!r} does not contain {expected!r}", None
        if lowered.startswith("frontmost app is "):
            expected = text[len("frontmost app is ") :].strip()
            app = state.frontmost_app or ""
            if normalise_text(app) == normalise_text(expected):
                return True, f"frontmost app is {app!r}", None
            return False, f"frontmost app is {app!r}, not {expected!r}", None
        return False, f"criterion {criterion!r} is not in a checkable form", None

    @staticmethod
    def _describe(element: AXElement, path: str) -> str:
        """How an evidence line names a resolved element and its path."""
        return f"resolved via {path}: {element.role} {element.title!r} at {element.handle}"

    @staticmethod
    def _element_check(
        snapshot: AXSnapshot | None, reference: str, *, want_present: bool
    ) -> tuple[bool, str, str | None]:
        """Check an element-exists / element-absent criterion.

        The reference resolves through the shared resolver. For
        ``element absent:``, a clean non-resolution verifies the
        absence; an ambiguous reference fails the criterion, because
        absence cannot be verified against a reference that might
        name several elements (fail-closed).
        """
        if snapshot is None:
            return (
                False,
                f"element criterion for {reference!r} cannot be checked: no snapshot",
                None,
            )
        try:
            resolved = resolve_element(snapshot, reference)
        except ResolutionRefused as refused:
            token = refused.resolution_path
            if not want_present and token == RESOLUTION_REFUSED_UNRESOLVED:
                return (
                    True,
                    f"element {reference!r} is absent (no element resolves the reference)",
                    token,
                )
            return (
                False,
                f"element reference {reference!r} did not resolve ({token}): {refused}",
                token,
            )
        element, path = resolved.element, resolved.resolution_path
        described = StateVerifier._describe(element, path)
        if want_present:
            return True, f"element {reference!r} is present ({described})", path
        return (
            False,
            f"element {reference!r} is present but must be absent ({described})",
            path,
        )

    def _saved_value_check(
        self, rest: str, snapshot: AXSnapshot | None
    ) -> tuple[bool, str, str | None]:
        """Check a ``saved value of <reference> is/contains <text>`` criterion.

        The reference resolves through the shared resolver, like
        every element criterion; the value compared is the resolved
        element's value in the backend's saved document — what a
        save persisted — never its live value. Fail-closed
        throughout: no snapshot, an unresolvable reference, a
        backend that records no saved document, or an element with
        no saved value each fail the criterion with the reason
        stated. Unsaved is unverified, never passed on faith.
        """
        parsed = _parse_value_criterion(rest)
        if parsed is None:
            return False, f"criterion 'saved value of {rest}' is not in a checkable form", None
        title, expected, contains = parsed
        if snapshot is None:
            return (
                False,
                f"saved-value criterion for {title!r} cannot be checked: no snapshot",
                None,
            )
        try:
            resolved = resolve_element(snapshot, title)
        except ResolutionRefused as refused:
            token: str = refused.resolution_path or "refused"
            return (
                False,
                f"element reference {title!r} did not resolve ({token}): {refused}",
                token,
            )
        element, path = resolved.element, resolved.resolution_path
        described = StateVerifier._describe(element, path)
        if self._backend is None:
            return (
                False,
                f"saved-value criterion for {title!r} cannot be checked: no backend "
                f"holds the saved document ({described})",
                path,
            )
        saved = self._backend.saved_values()
        if saved is None:
            return (
                False,
                f"element {title!r} has no saved value: no saved document is "
                f"recorded — the document has not been saved ({described})",
                path,
            )
        if element.handle not in saved:
            return (
                False,
                f"element {title!r} has no saved value in the saved document ({described})",
                path,
            )
        value = saved[element.handle] or ""
        if contains:
            if expected.lower() in value.lower():
                return True, f"saved value of {title!r} contains {expected!r} ({described})", path
            return (
                False,
                f"saved value of {title!r} is {value!r}, lacking {expected!r} ({described})",
                path,
            )
        if value.strip() == expected:
            return True, f"saved value of {title!r} is {expected!r} ({described})", path
        return (
            False,
            f"saved value of {title!r} is {value!r}, not {expected!r} ({described})",
            path,
        )

    @staticmethod
    def _value_check(rest: str, snapshot: AXSnapshot | None) -> tuple[bool, str, str | None]:
        """Check a ``value of <reference> is/contains <text>`` criterion."""
        parsed = _parse_value_criterion(rest)
        if parsed is None:
            return False, f"criterion 'value of {rest}' is not in a checkable form", None
        title, expected, contains = parsed
        if snapshot is None:
            return False, f"value criterion for {title!r} cannot be checked: no snapshot", None
        try:
            resolved = resolve_element(snapshot, title)
        except ResolutionRefused as refused:
            token = refused.resolution_path
            return (
                False,
                f"element reference {title!r} did not resolve ({token}): {refused}",
                token,
            )
        element, path = resolved.element, resolved.resolution_path
        described = StateVerifier._describe(element, path)
        value = element.value or ""
        if contains:
            if expected.lower() in value.lower():
                return True, f"value of {title!r} contains {expected!r} ({described})", path
            return (
                False,
                f"value of {title!r} is {value!r}, lacking {expected!r} ({described})",
                path,
            )
        if value.strip() == expected:
            return True, f"value of {title!r} is {expected!r} ({described})", path
        return False, f"value of {title!r} is {value!r}, not {expected!r} ({described})", path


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
    "STATE_CHANGING_ACTION_KINDS",
    "CriterionForm",
    "ModelVerifier",
    "StateVerifier",
    "Verifier",
    "classify_criterion",
    "criteria_mix",
    "is_durable_criterion",
    "plan_criteria_relevance",
]
