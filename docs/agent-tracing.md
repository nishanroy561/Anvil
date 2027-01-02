# Agent & Delegation Tracing Attributes

Anvil traces multi-agent workflows using the existing `span.attributes` JSON object defined in [`packages/shared/trace-schema.json`](../packages/shared/trace-schema.json) (see also the [architecture overview](wiki/architecture/overview.md)). Using consistent attribute keys lets traces from different frameworks and languages correlate delegated sub-agent execution, handoffs, and guardrail checks reliably.

> **Current schema note:** Today, `packages/shared/trace-schema.json` accepts `span.type` values `llm`, `retrieval`, `tool`, `embedding`, `chain`, and `custom` (dedicated `agent`, `handoff`, and `guardrail` span types are tracked separately in [#181](https://github.com/nishanroy561/Anvil/issues/181)). Until then, record these attributes on `chain` or `custom` spans — `attributes` already accepts arbitrary JSON objects with no schema change required.

---

## Standard Attribute Keys

| Attribute key | Type | Applies to | Description | Example |
| --- | --- | --- | --- | --- |
| `agent.name` | `string` | Agent / delegation spans | Stable identifier or logical name of the executing agent. | `"researcher"` |
| `agent.role` | `string` | Agent / delegation spans | Role or responsibility of the agent within the workflow. | `"planner"`, `"reviewer"` |
| `agent.delegated_by` | `string` | Delegated sub-agent spans | `agent.name` of the parent agent that delegated this task. | `"supervisor"` |
| `agent.delegation_id` | `string` | Delegated sub-agent / handoff spans | Correlation identifier shared across a single delegation boundary (for example, a UUID). | `"del-7f3a9c2e"` |
| `handoff.from` | `string` | Handoff spans | Name of the agent relinquishing control. | `"triage"` |
| `handoff.to` | `string` | Handoff spans | Name of the agent receiving control. | `"billing"` |
| `guardrail.policy` | `string` | Guardrail / policy-check spans | Identifier or versioned name of the guardrail policy evaluated. | `"pii-output-v1"` |

### Conventions

- **Keep values low-cardinality and non-sensitive:** never place raw API keys, user passwords, or full prompt/document bodies inside attribute keys.
- **Pair with `parent_span_id`:** nesting spans via `anvil.span(...)` preserves the parent-child tree, while `agent.delegated_by` and `agent.delegation_id` preserve logical ownership even across async tasks or separate services.
- **Keep keys exact:** use lowercase dot-separated names exactly as listed above so dashboards, evaluators, and queries stay portable across Python and TypeScript.

---

## Python (`anvil_sdk`) Example

```python
import anvil_sdk as anvil

with anvil.trace("support-ticket", input={"ticket_id": "t-42"}):
    with anvil.span(
        "supervisor",
        type="chain",
        attributes={
            "agent.name": "supervisor",
            "agent.role": "orchestrator",
        },
    ):
        with anvil.span(
            "handoff-to-billing",
            type="custom",
            attributes={
                "handoff.from": "supervisor",
                "handoff.to": "billing",
                "agent.delegation_id": "del-7f3a9c2e",
            },
        ):
            with anvil.span(
                "billing-agent",
                type="chain",
                attributes={
                    "agent.name": "billing",
                    "agent.role": "specialist",
                    "agent.delegated_by": "supervisor",
                    "agent.delegation_id": "del-7f3a9c2e",
                },
            ):
                with anvil.span(
                    "check-pii-policy",
                    type="custom",
                    attributes={"guardrail.policy": "pii-output-v1"},
                ) as guard:
                    guard.output = {"allowed": True}
```

---

## TypeScript (`@anvil/sdk`) Example

```ts
import * as anvil from "@anvil/sdk";

await anvil.trace("support-ticket", { input: { ticketId: "t-42" } }, async () => {
  await anvil.span(
    "supervisor",
    {
      type: "chain",
      attributes: {
        "agent.name": "supervisor",
        "agent.role": "orchestrator",
      },
    },
    async () => {
      await anvil.span(
        "handoff-to-billing",
        {
          type: "custom",
          attributes: {
            "handoff.from": "supervisor",
            "handoff.to": "billing",
            "agent.delegation_id": "del-7f3a9c2e",
          },
        },
        async () => {
          await anvil.span(
            "billing-agent",
            {
              type: "chain",
              attributes: {
                "agent.name": "billing",
                "agent.role": "specialist",
                "agent.delegated_by": "supervisor",
                "agent.delegation_id": "del-7f3a9c2e",
              },
            },
            async () => {
              await anvil.span(
                "check-pii-policy",
                {
                  type: "custom",
                  attributes: { "guardrail.policy": "pii-output-v1" },
                },
                (guard) => {
                  guard.output = { allowed: true };
                },
              );
            },
          );
        },
      );
    },
  );
});
```
