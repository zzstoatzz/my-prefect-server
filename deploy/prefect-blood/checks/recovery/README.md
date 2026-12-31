# Recovery property

Run `HEGEL_SEED=42 bash checks/recovery/run.sh` from the prepared Linux worker
workspace with Zig 0.17.1 and the pinned hegel-zig package in the Zig cache.
For the original lost-Pending cancellation, set
`HEGEL_ZIG_REPLAY=AXicY2UAAi5GIMEIoVB5MEEABWUAQA==` instead of the seed.

Each generated history selects the interruption point, claim owner, cancellation,
receipt persistence and prior run count. The probe writes a real receipt and runs
the worker's recovery twice. Only the API is simulated. The oracle checks the
number and type of state writes and the probe checks journal cleanup.
This covers restart snapshots, not arbitrary interleavings during reconciliation.
Use `bash checks/parity/run.sh lost-cancel compete-cancel` for the two
wire-level regressions against an isolated Zig server. In the second case the
other worker owns cancellation, so the expected state remains Cancelling.
