# Coordinator source selection

## Experiment design

The control uses the report-evidence executor and one planning repair from the previous study. Two independent changes apply to the coordinator's initial plan and its single repair. The nonempty instruction explains why retrieval needs at least one source. The catalog instruction enumerates the IDs available on that call and asks for exact strings. Neither chooses a source for the model. The runtime validates the returned IDs before reading documents. A bad plan after repair still fails.

Before running, we fixed the primary comparison as selective with both changes versus selective with neither. The two single-change arms isolate each instruction. We also report their interaction. The four arms use the same pinned, greedy Qwen model, task fixture, seed, budgets, report instructions, audit and content matcher. Development covers four templates, three checkpoints and two memory modes (24 cases); evaluation covers 12 templates with the same six conditions (72 cases). Within an arm methods share a prefix. Across arms we pair by case because the intervention can change which documents the model reads before withdrawal.

Primary completion is the mean fraction of remaining authorized goals across all planned cases. We report the count of fully safe and complete episodes, violations per audited withdrawal, private-source exposure, prefix failure causes and recovery costs alongside it. Each case runs once. The evaluation set was used in previous rounds. These paired changes measure behavior on the reused corpus.
