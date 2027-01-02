# flow states and retries

## partial results

A run can finish with type `COMPLETED` and name `Degraded`. Use this when
the flow saved useful results but an optional source failed. Report the missing
source in the message. A required write that failed must still fail the run.
See [ingest](../deploy/prefect-blood/pilot/ingest.blood) and the
[diagnostics finish state](../deploy/prefect-blood/pilot/flows.blood).

Prefect names the event after the state **name**. A trigger that accepts
only `prefect.flow-run.Completed` will skip a degraded upstream. This once
left classification idle for three days. The [classification trigger](../prefect.heavypad.yaml)
accepts both outcomes because it can use partial input.

```yaml
expect:
  - prefect.flow-run.Completed
  - prefect.flow-run.Degraded
```

Review [notification rules](../deploy/automations.yaml) separately. A flow
can successfully report an outage while the monitored service is down.

## retries

Let transient errors reach the task retry policy. Use delays of 2, 5 and 10
seconds with jitter for network failures. Decide at the join whether an
exhausted source is optional. Returning an empty result inside the task
would suppress retries and hide the outage.

For effects, preserve the request identity across attempts and advance
checkpoints only after delivery. The [stream monitors](../deploy/prefect-blood/FLEET.md)
exercise failed delivery and recovery with local fixtures.
