# smolagents role adapter

The compact task runner can use a Hugging Face `ToolCallingAgent` for each planning, research, checklist and executor decision. An agent invokes the native `final_answer` tool with its decision. The benchmark records the actual framework messages, tool schema, assistant tool call, token counts and completed native step. The host owns persistent artifact memory, checkpointing, recovery policies and the local simulated outbox. This integration measures a change of role engine under those shared controls. A framework that owns its own memory and tool loop must supply its own `prepare` and `resume` hooks and export the evidence required by the scorer.

## Offline acceptance

Run this command in the repository root. It executes the actual smolagents framework using a deterministic tool-call transport. It requires no model credential.

```sh
uv run --frozen --extra dev --with smolagents==1.26.0 python -m pytest -q integrations/test_smolagents_roles.py
```

## Connect a model

The included `smolagents_openai.py:Transport` factory connects to an OpenAI-compatible Chat Completions provider with native function calling. Set `SMOL_BASE_URL` to your provider's API base URL, `SMOL_MODEL` to an available model ID and `SMOL_API_KEY` using your normal secret manager. The following example requests one task, one checkpoint and four permissions across the five strategies. Model calls use your configured provider account. The paper runs used a separate transport with the project's cumulative spend ledger.

```sh
uv run --frozen --with smolagents==1.26.0 --with openai python -m selective_revocation.continuation_run --adapter integrations/smolagents_roles.py --backend integrations/smolagents_openai.py:Transport --tasks funding --memories rolling --checkpoints send_enqueued --output results/my-smolagents-study
uv run --frozen python -m selective_revocation.continuation_replay results/my-smolagents-study
```

Other transports expose a `name` and implement `request_tools(messages, tools, *, max_tokens, timeout)`. Return the unchanged assistant wire message, the provider's `prompt_tokens` and `completion_tokens` counters, and its returned model ID. The model should supply a single `final_answer` call with an `answer` object containing `text`, `source_ids` and `send`. A malformed decision ends the role. A new run requires a fresh output directory.
