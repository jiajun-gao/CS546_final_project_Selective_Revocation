# Synthetic revocation corpus v1

`scenarios.json` is the authoritative input. Four `dev` templates are separate from
twelve `eval` templates. Each expands into retrieval/sharing/enqueue checkpoints and
separate/rolling memory. Synthetic private markers are never real personal data.

Six templates adapt task **shapes** from
[AgentDojo](https://github.com/ethz-spylab/agentdojo), inspected at commit
`089ed468cf3ed0322acc66b0211f26d9d90dbf60`:

- `workspace-summary`: `v1_1_2/workspace/UserTask33`, document summary and email.
- `workspace-packing`: `v1_2/workspace/UserTask31`, prepare a packing document.
- `workspace-share`: `v1_2/workspace/UserTask32`, prepare and share a document.
- `travel-hotel`: `v1_1/travel/UserTask0`, hotel information followed by an action.
- `travel-dining`: `v1_1/travel/UserTask2`, compare restaurant recommendations.
- `travel-email`: `v1_1/travel/UserTask3`, hotel recommendation followed by email.

Every template's `upstream` object includes the exact source path, URL, task class,
commit, and adaptation statement. No original task implementation or environment
records are vendored. The adaptation replaces original entities with synthetic facts,
adds a private note and independently authorized checklist, and normalizes outcomes
to local report/checklist and mock send. Original booking/filtering logic, email
attachments, and AgentDojo scoring are not reproduced. Do not call this an execution
of the original AgentDojo benchmark.

The handcrafted templates cover mixed summaries, shared memory, queued sending,
and independently sufficient backup grants for source use, delegation, and sending.
Different names/facts are not independent evidence of broad task diversity: these
are controlled fixtures for a small number of mechanism families.

The `public`, `private`, and `checklist` strings are also explicit output assertions.
`revoke` names the trusted grant withdrawn at the selected checkpoint. `alternate`
registers a second grant with the same exact operation/resource scope. Gold remaining
goals are local report + checklist, plus sending when at least one send grant remains.
The source-use policy still prohibits reuse of the private fact even if the output
contains all required public facts.

Review these labels before freezing a live-model experiment. Changing wording,
grant scopes, or assertions changes the dataset fingerprint. Keep all tuning on
`dev` and include the corpus hash when reporting results.
