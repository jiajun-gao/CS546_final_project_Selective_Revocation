# Workflow and environment integration

Integrated on 2026-11-13 and prepared for publication to `main` on 2026-11-14.
The project includes Jiajun's workflow (`fac0b0e`), DYC's stateful environment
(`7edfe7b`), and Jack's subsequent pilot and prompt/scoring updates (`3bac99d`).
These revisions form a single ancestry chain, so integration was a fast-forward
without conflict resolution. The old `test-environment` branch at `f9b392f` does
not contain this integration. Use the integrated `main` branch for setup.

## API key and first live run

If `.env` does not exist, copy `.env.example` to `.env`. Open `.env` locally and set:

```dotenv
OPENAI_API_KEY=your_actual_key
REVOCATION_MODEL=openai:YOUR_EXACT_MODEL_ID
```

Use a model ID available to your provider account. `.env` is ignored by Git;
`.env.example` contains only blank configuration fields. The Python application
reads environment variables; it does not automatically load `.env`. Explicitly
load it through uv. From the repository root:

```sh
uv run --frozen --extra openai --env-file .env revocation demo \
  --backend langchain --template dev-1 --checkpoint enqueue \
  --memory rolling --method selective --output results/live-first-demo
```

This calls the configured model and may incur provider charges. Save/send effects
remain simulated in the report environment. Inspect `episode.json`,
`world_at_cut.json`, and `final_world.json` in the output directory.
Use a new output directory for each run.

Next, compare all five methods on one paired development case:

```sh
uv run --frozen --extra openai --env-file .env revocation run \
  --backend langchain --split dev --limit 1 --repetitions 1 \
  --output results/live-first-paired
```

`--limit 1` selects one case, producing five method episodes with a shared prefix.
Remove the limit for the full 120-episode development matrix after inspecting the
small pilot. For Anthropic, set `ANTHROPIC_API_KEY`, use an `anthropic:` model ID,
and replace `--extra openai` with `--extra anthropic`.

## Offline validation

```sh
uv run --frozen --extra dev python -m pytest -q tests integrations
uv run --frozen --extra dev ruff check src tests
uv run --frozen --extra dev ruff format --check src tests
uv run --frozen revocation run --split dev --repetitions 1 \
  --output results/integrated-dev
```

These scripted runs test integration mechanics, not real-model performance.
The stateful report environment is connected end to end. Jack's MemoryArena pilot
can build a report task from a pinned official tool observation; it is not the
official multi-session MemoryArena benchmark. See the [tool pilot instructions](../src/selective_revocation/memoryarena/TOOLS.md) for
the required upstream checkout and pilot commands. The bundled travel fixture
is synthetic and does not require that checkout.
