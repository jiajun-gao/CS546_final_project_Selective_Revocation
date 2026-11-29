# What does reusing a summary save?

We took 24 snapshots in which the executor had already seen private material. Half came from the event budget task and half from procurement. Within each task we had two memory formats, two checkpoints, and three qualified snapshots per cell. Each snapshot ran twice on `deepseek-flash`. The primary grant had been revoked, but a backup grant still allowed access to the private record.

Both executors received the same public and private documents in the same order. Both kept the same checklist, discarded the old draft and pending send, and made a fresh delivery decision. [The recovery function](fixed_recovery.py) changes one part of that workflow. One arm passes on the existing authorized summaries. The other runs the team's researcher on the same records to write new summaries. The archived label `full-restart` refers to this summary rebuild in this experiment.

| After withdrawal | Reuse summaries | Rebuild summaries |
| --- | ---: | ---: |
| Correct report, checklist, and delivery | 20/24 | 23/24 |
| Saved and sent reports passed the format checks | 24/24 | 24/24 |
| Branches with a recorded authorization violation | 0/24 | 0/24 |
| Provider calls | 24 | 72 |
| Input tokens | 16,732 | 38,501 |
| Output tokens | 1,176 | 9,146 |

Both arms got all 12 budgets right. All five wrong reports across the two arms picked the wrong procurement vendor. Of the 24 pairs, 20 succeeded on both arms, three succeeded only after rebuilding, and one failed on both. Three discordant pairs give a two-sided exact paired p-value of 0.25. Reuse saved 62.4% of post-withdrawal tokens overall. The two researcher calls required by each rebuild account for 27,858 of the 29,739 tokens saved. These figures exclude the preparation shared by both arms. Accuracy under complete withdrawal of private-source access remains a separate question.

## Reproduce the table

With the benchmark dependencies installed, point the replay script at the separately distributed evidence archive. It uses a temporary directory and needs no credential.

```sh
python studies/fixed_source/replay.py /path/to/fixed-source-48-20261128-evidence.zip
```

The script checks the archive's SHA-256, regrades the 48 episodes against the independent task keys, audits the executor inputs against 96 provider receipts, and verifies all five result files. By default it uses the scorer frozen with the run. Add `--repo .` from a benchmark checkout to check that checkout's scorer against the same results. The pinned environment used Python 3.12, LangGraph 1.2.18, and Pydantic 2.14.2.
