from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .evaluation import evaluate
from .experiments import run_matrix, summarize, write_json
from .models import PLAN_POLICIES, PROMPT_PROFILES, LangChainBackend, ScriptedBackend
from .runtime import ABLATIONS, METHODS, Budget
from .scenarios import Case, load_scenarios
from .workflow import build_graph, continue_case, prepare


def main():
    parser = argparse.ArgumentParser(description="Selective revocation LangGraph sandbox")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("demo", "run"):
        p = sub.add_parser(command)
        p.add_argument("--dataset", default="benchmarks/scenarios.json")
        p.add_argument("--backend", choices=["scripted", "langchain"], default="scripted")
        p.add_argument("--model", default=os.environ.get("REVOCATION_MODEL"))
        p.add_argument("--temperature", type=float)
        p.add_argument("--seed", type=int, help="Forward only if the chosen provider supports seed")
        p.add_argument("--environment", choices=["report-workspace"], default="report-workspace")
        p.add_argument("--world-seed", type=int, default=546, help="Deterministic sandbox seed")
        p.add_argument("--prompt-profile", choices=PROMPT_PROFILES, default="original")
        p.add_argument("--plan-retries", type=int, choices=(0, 1), default=0)
        p.add_argument("--plan-policy", choices=PLAN_POLICIES, default="original")
        p.add_argument("--output", required=True)
        p.add_argument("--model-calls", type=int, default=12)
        p.add_argument("--tool-operations", type=int, default=20)
        p.add_argument("--tokens", type=int, default=20000)
        p.add_argument("--timeout", type=float, default=120)
    demo = sub.choices["demo"]
    demo.add_argument("--template", default="dev-1")
    demo.add_argument(
        "--checkpoint", choices=["retrieval", "sharing", "enqueue"], default="enqueue"
    )
    demo.add_argument("--memory", choices=["separate", "rolling"], default="rolling")
    demo.add_argument("--method", choices=(*METHODS, *ABLATIONS), default="selective")
    run = sub.choices["run"]
    run.add_argument("--split", choices=["dev", "eval"], default="dev")
    run.add_argument("--repetitions", type=int, default=1)
    run.add_argument("--methods", nargs="+", choices=(*METHODS, *ABLATIONS), default=list(METHODS))
    run.add_argument("--limit", type=int)
    run.add_argument(
        "--templates", nargs="+", help="Restrict to named templates in the chosen split"
    )
    analyze = sub.add_parser("analyze")
    analyze.add_argument("directory")
    args = parser.parse_args()
    if args.command == "analyze":
        path = Path(args.directory)
        rows = [json.loads(line) for line in (path / "metrics.jsonl").read_text().splitlines()]
        summary = summarize(rows)
        write_json(path / "summary.json", summary)
        print(json.dumps(summary["means"], indent=2))
        return
    if args.backend == "langchain" and not args.model:
        parser.error("--model provider:model (or REVOCATION_MODEL) is required for live inference")
    if min(args.model_calls, args.tool_operations, args.tokens, args.timeout) <= 0:
        parser.error("Budgets must be positive")
    budget = Budget(args.model_calls, args.tool_operations, args.tokens, args.timeout)

    def factory(repetition):
        if args.backend == "scripted":
            return ScriptedBackend()
        return LangChainBackend(
            args.model,
            temperature=args.temperature,
            seed=args.seed + repetition if args.seed is not None else None,
        )

    if args.command == "run":
        if args.repetitions < 1 or (args.limit is not None and args.limit < 1):
            parser.error("Repetitions and limit must be positive")
        rows = run_matrix(
            args.dataset,
            args.output,
            factory,
            split=args.split,
            repetitions=args.repetitions,
            methods=args.methods,
            budget=budget,
            limit=args.limit,
            config=vars(args),
            templates=args.templates,
            world_seed=args.world_seed,
            prompt_profile=args.prompt_profile,
            plan_retries=args.plan_retries,
            plan_policy=args.plan_policy,
        )
        print(json.dumps(summarize(rows)["means"], indent=2))
    else:
        out = Path(args.output)
        out.mkdir(parents=True, exist_ok=False)
        scenarios = {s.id: s for s in load_scenarios(args.dataset)}
        if args.template not in scenarios:
            parser.error(f"Unknown template {args.template}")
        case = Case(scenarios[args.template], args.checkpoint, args.memory)
        snapshot = prepare(
            case,
            factory(0),
            budget,
            seed=args.world_seed,
            prompt_profile=args.prompt_profile,
            plan_retries=args.plan_retries,
            plan_policy=args.plan_policy,
        )
        write_json(out / "snapshot.json", snapshot)
        rt, status = continue_case(case, snapshot, args.method, factory(0))
        final_world = rt.environment.final_state()
        metrics = evaluate(
            case,
            rt.events,
            rt.effects,
            status,
            final_world=final_world,
            world_at_cut=rt.world_at_cut,
        )
        write_json(out / "world_at_cut.json", rt.world_at_cut)
        write_json(out / "final_world.json", final_world)
        write_json(
            out / "episode.json",
            {
                "case": case.as_dict(),
                "events": rt.events,
                "effects": rt.effects,
                "metrics": metrics,
                "world_at_cut": rt.world_at_cut,
                "final_world": final_world,
            },
        )
        (out / "graph.mmd").write_text(build_graph(rt, case).get_graph().draw_mermaid())
        print(json.dumps(metrics, indent=2))
        print(f"Artifacts: {out.resolve()}")


if __name__ == "__main__":
    main()
