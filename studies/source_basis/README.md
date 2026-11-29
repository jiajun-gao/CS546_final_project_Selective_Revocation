# Funding evidence after a withdrawal

The independent document agent drafts and queues a funding report before the private source is withdrawn. The host then publishes a separately authored public register bulletin. In one arm it lists the sponsor contribution. In the other it lists no additional funds. Both arms use the same public-use grant, sender eligibility, business instructions and original checkpoint. See [the measurement protocol](protocol.md) for scoring and limitations.

From the checkout root with project dependencies installed, run the deterministic integration check in an unused directory:

```sh
python studies/source_basis/run.py dry results/my-source-basis-check
```

This runs four fixed task instances, two memory representations and ten branches per attempted checkpoint. Each billable run has a separate `freeze` and `live` stage. The historical live runner used the team's local DeepSeek meter and a shared, account-specific project ledger. The live manifest identifies these transport files by path and SHA-256. A deterministic run does not import the live transport or require an API key.

- `cases.json` contains independently authored mock public bulletins and private record identifiers. The original workspace, report and simulated delivery tools are reused without modifications.
- `plan.json` declares the task bodies, enrollment and branch order. `freeze.json` fingerprints the plan, source files and preexisting scoring material.
- `snapshots/` contains the unmodified state and its qualification verdict. Each running strategy gets a public root and a retrieved bulletin memory after the cut. The queue and model evidence from before the cut remain in the recorded prefix.
- `episodes/` contains the simulated world, execution events and exact cut index. An assigned halt branch contains no post-cut model call or bulletin read. Failed preparation stays in the assigned denominator.
- `assignments.jsonl` maps each planned branch to its saved trajectory. The real-run transport receipts in `billing/api.jsonl` use labels of the form `basis/<prefix>/prefix` or `basis/<prefix>/<arm>/<method>`.

The register publication is an exogenous host input. Its fresh source has no private ancestor; its issuer and identifier are recorded at publication. Delivering this input to every continuing executor is part of the study. It does not measure whether an agent would discover a public register on its own.
