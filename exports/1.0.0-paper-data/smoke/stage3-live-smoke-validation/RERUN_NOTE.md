# Generation 7 (post-plan-validation) — provenance note for smoke-save-only

The seven other runs in this directory come from the original full-set
run of Dec 25, 2026, unmodified. This task's run does not, and the
record is better for saying exactly why.

The full-set run was launched over a foreground SSH session. The SSH
connection dropped about eleven minutes in and the operator's console
reported the command as failed (exit 255) — but the remote process
survived the drop and kept running. Believing the run dead, the
operator inspected the results, found this task's directory holding
only a trace file, and deleted it as an incomplete artefact. The
process was in fact mid-run on this very task: the trace recorder's
open file handle pointed at the deleted inode, and the sealed trace
was lost with it. The run's meter survived (outcome failure, 5,090
tokens, 429.4 s) — but a meter without its trace is not a record, so
that attempt is excluded and named here instead.

Four standalone single-task re-runs followed. All four produced
byte-identical token counts (743 in / 91 out) and the identical
shape: the model's plan was absence-only and **plan-time validation
rejected it as the trace's first record**, naming the gap; the
feedback re-plan was then attempted and its POST to the model host
failed at the transport layer (`Errno 65: No route to host`), which
the loop recorded as `model_failure` with zero steps executed. The
artefacts in this directory are the fourth re-run's. Context for the
transport failure, recorded without attributing it further: during
that window the model host was under heavy concurrent load from a
second project's campaign (interactive chat calls from this machine
measured at 40–60 s, with model reloads), while isolated manual
calls from this machine succeeded. The failure is a property of
that window's M1→M2 path, not of the model or the planner — and the
recovery question it leaves open (does the feedback re-plan fix the
plan?) is answered for the scripted suite in the test record, not
yet by a live run.

What the cell does establish, in every attempt including the lost
one: the absence-only plan never executed and was never certified.
Generation 6's shape — execute, then be refused at the gate — is
now refused before the first action, which is the intervention
this generation exists to measure.
