# Path cost (T327)

`lgcov path-cost BASE HEAD [--taxonomy taxonomy.yaml]` compares paired HEAD and
BASE runs of the same case and prints one row per taxonomy slice. A slice is a
KPI `failure_mode`. The command is read-only. It does not change `lgcov ci` or
`lgcov propose` defaults, and it is not part of the gate exit code.

A step is a recorded unit, including a tool unit, so one extra tool call is +1.

Convergence of a run is the shortest step count among **passing** runs of the
same case and the same side, divided by this run's step count. The table shows
the slice mean. Pass rate is a separate column. Head and base each have their
own convergence. A shorter run that failed the check is never the best path
and never sets the shortest passing step count.

A recording stores no check verdict. `lgcov path-cost` does not invent a
pass. With `--taxonomy`, it judges `judge: code` KPIs from the recording
(offline, no model call). Any other judge, a skipped check, or no
`--taxonomy` leaves pass unknown: those runs are excluded and counted as
incomplete. Pass rate and convergence then print n/a for that slice.

Latency uses per-node durations saved at record time from the live record
clock. A cassette-served replay is never timed: served nodes log about 0 ms
and are ignored even if `Call.seconds` is present. **Existing recordings have
no durations, so latency prints n/a with the source label, rather than
estimating.** Tokens and `$` print n/a when the recording has no count or no
price. A missing spend is not `$0`. Wall time p50/p95 uses T156 nearest rank.

The extra-step nodes reuse existing root / propagated labels. Extra visits of
an unchanged node name the node; if there is no drift label, the table says so.

Infra errors and incomplete runs are excluded and counted. A case present on
only one side is excluded and counted next to that count.

`PairedMaxSteps` extends T072 `MaxSteps` and implements the Judge protocol. It
is informational only.

Steps-vs-ms correlation is reported per slice. It is association only, not a
cause.
