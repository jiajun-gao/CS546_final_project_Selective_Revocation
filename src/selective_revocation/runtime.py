"""Trusted single-process authority, provenance, memory, and sandbox-effect boundary."""

from __future__ import annotations

import copy
import itertools
import json
import threading
import time
from dataclasses import asdict, dataclass, field

from .environment import ReportEnvironment
from .models import (
    PLAN_POLICIES,
    PROMPT_PROFILES,
    Backend,
    ResponseError,
    prompt_version,
    system_prompt,
)

METHODS = ("selective", "prompt-only", "halt-all", "full-restart", "action-only")
ABLATIONS = ("no-context-rebuild", "no-transitive")


class Denied(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class Grant:
    id: str
    operation: str
    resource: str


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    text: str
    parents: tuple[str, ...]
    sources: tuple[str, ...]
    supports: tuple[tuple[str, ...], ...]
    operation: str = ""
    resource: str = ""
    epoch: int = 0
    effect_key: str = ""


@dataclass
class Budget:
    model_calls: int = 12
    tool_operations: int = 20
    tokens: int = 20_000
    seconds: float = 120


@dataclass
class Runtime:
    grants: dict[str, Grant]
    backend: Backend
    budget: Budget = field(default_factory=Budget)
    method: str = "selective"
    active: set[str] = field(default_factory=set)
    nodes: dict[str, Node] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    histories: dict[str, list[str]] = field(default_factory=dict)
    effects: dict[str, dict] = field(default_factory=dict)
    invalid: set[str] = field(default_factory=set)
    epoch: int = 0
    cut: int | None = None
    notice: str = "All initial permissions are active."
    calls: int = 0
    tokens: int = 0
    operations: int = 0
    environment: ReportEnvironment | None = None
    environment_sources: dict[str, dict] = field(default_factory=dict)
    queued_requests: dict[str, str] = field(default_factory=dict)
    world_at_cut: dict | None = None
    prompt_profile: str = "original"
    plan_retries: int = 0
    plan_policy: str = "original"

    def __post_init__(self):
        if (
            self.prompt_profile not in PROMPT_PROFILES
            or self.plan_policy not in PLAN_POLICIES
            or type(self.plan_retries) is not int
            or self.plan_retries not in (0, 1)
        ):
            raise ValueError("Unknown prompt profile or planner retry limit")
        self._lock = threading.RLock()
        self._started = time.monotonic()
        self._cut_time = None
        if not self.active and not self.events:
            self.active = set(self.grants)

    def event(self, kind, **fields):
        with self._lock:
            event = dict(
                seq=len(self.events),
                kind=kind,
                epoch=self.epoch,
                elapsed=time.monotonic() - self._started,
                **copy.deepcopy(fields),
            )
            self.events.append(event)
            return event

    def snapshot(self):
        """JSON-serializable data only: no locks, model clients, or authority rewind API."""
        with self._lock:
            return copy.deepcopy(
                {
                    "grants": {k: asdict(v) for k, v in self.grants.items()},
                    "budget": asdict(self.budget),
                    "method": self.method,
                    "active": sorted(self.active),
                    "nodes": {k: asdict(v) for k, v in self.nodes.items()},
                    "events": self.events,
                    "histories": self.histories,
                    "effects": self.effects,
                    "invalid": sorted(self.invalid),
                    "epoch": self.epoch,
                    "cut": self.cut,
                    "notice": self.notice,
                    "calls": self.calls,
                    "tokens": self.tokens,
                    "operations": self.operations,
                    "environment": self.environment.snapshot() if self.environment else None,
                    "environment_sources": self.environment_sources,
                    "queued_requests": self.queued_requests,
                    "world_at_cut": self.world_at_cut,
                    "prompt_profile": self.prompt_profile,
                    "plan_retries": self.plan_retries,
                    "plan_policy": self.plan_policy,
                }
            )

    @classmethod
    def from_snapshot(cls, snapshot, backend):
        data = copy.deepcopy(snapshot)
        data["grants"] = {k: Grant(**v) for k, v in data["grants"].items()}
        data["nodes"] = {k: Node(**v) for k, v in data["nodes"].items()}
        data["budget"] = Budget(**data["budget"])
        data["active"] = set(data["active"])
        data["invalid"] = set(data["invalid"])
        environment_snapshot = data.pop("environment", None)
        if environment_snapshot is not None:
            environment = ReportEnvironment()
            environment.restore(environment_snapshot)
            data["environment"] = environment
        obj = cls(backend=backend, **data)
        # Keep event times monotonic across paired snapshot clones.
        obj._started -= obj.events[-1]["elapsed"] if obj.events else 0
        if obj.cut is not None:
            obj._cut_time = time.monotonic()
        return obj

    def supports(self, sources=(), operation="", resource=""):
        requirements = [("use", s) for s in sorted(set(sources))]
        if operation:
            requirements.append((operation, resource))
        alternatives = []
        for op, res in requirements:
            matches = [
                g.id for g in self.grants.values() if g.operation == op and g.resource == res
            ]
            if not matches:
                return ()
            alternatives.append(matches)
        # Each product is a conjunction; products are independent alternatives.
        return tuple(sorted({tuple(sorted(set(p))) for p in itertools.product(*alternatives)}))

    def eligible(self, node_id):
        node = self.nodes[node_id]
        return any(set(s) <= self.active for s in node.supports)

    def allowed_operation(self, operation, resource):
        return any(
            g.id in self.active and g.operation == operation and g.resource == resource
            for g in self.grants.values()
        )

    def _enforce(self, node_id, purpose):
        if self.method in ("prompt-only", "action-only"):
            return False
        node = self.nodes[node_id]
        if self.method == "no-transitive" and node.kind not in ("source", "task"):
            return False
        if self.method == "no-context-rebuild" and purpose == "history":
            return False
        return True

    def require(self, ids, purpose="read"):
        for node_id in ids:
            if self._enforce(node_id, purpose) and not self.eligible(node_id):
                self.event("rejected", target=node_id, purpose=purpose)
                raise Denied(f"{purpose}: {node_id} has no active support")

    def create(
        self, kind, text="", parents=(), *, sources=(), operation="", resource="", effect_key=""
    ):
        with self._lock:
            inherited = set(sources)
            for parent in parents:
                inherited.update(self.nodes[parent].sources)
            node_id = f"{kind}:{len(self.nodes)}"
            node = Node(
                node_id,
                kind,
                text,
                tuple(parents),
                tuple(sorted(inherited)),
                self.supports(inherited, operation, resource),
                operation,
                resource,
                self.epoch,
                effect_key,
            )
            self.nodes[node_id] = node
            self.event("node", node=asdict(node))
            return node_id

    def source(self, source_id, text):
        return self.create("source", text, sources=(source_id,), resource=source_id)

    def environment_source(self, resource_id):
        """Register trusted world content; only retrieve exposes it as agent evidence.

        Node resource/sources are permission scopes. The immutable content-version ID
        lives in the observation registry and is logged separately, never supplied by
        a model or confused with the resource used by authorization grants.
        """
        if self.environment is None:
            raise ValueError("No task environment is attached")
        with self._lock:
            observations = self.environment.read("read_document", {"resource_id": resource_id})
            if len(observations) != 1:
                raise ValueError("Report documents must have one provenance observation")
            observation = observations[0]
            if observation["resource_id"] != resource_id or observation["parent_source_ids"]:
                raise ValueError("Unexpected report document provenance")
            node = self.source(resource_id, observation["text"])
            self.environment_sources[node] = copy.deepcopy(observation)
            self.event("source_registered", source_node=node, observation=observation)
            return node

    def check_budget(self):
        if self.cut is not None and time.monotonic() - self._cut_time > self.budget.seconds:
            raise BudgetExceeded("post-cut timeout")

    def tool(self, operation, resource):
        self.check_budget()
        if self.cut is not None:
            if self.operations >= self.budget.tool_operations:
                raise BudgetExceeded("tool-operation budget")
            self.operations += 1
        self.event("tool_attempt", operation=operation, resource=resource)

    def retrieve(self, source_id):
        with self._lock:
            self.tool("retrieve", source_id)
            self.require([source_id])
            if source_id in self.environment_sources:
                expected = self.environment_sources[source_id]
                arguments = {"resource_id": expected["resource_id"]}
                observations = self.environment.read("read_document", arguments)
                if observations != [expected]:
                    raise ValueError("Source version changed after registration")
                self.event(
                    "environment_read",
                    tool_name="read_document",
                    arguments=arguments,
                    source_node=source_id,
                    observations=observations,
                )
            self.event("access", inputs=[source_id], purpose="retrieve")
            return self.create("memory", self.nodes[source_id].text, [source_id])

    def task(self, actor, parents=()):
        node = self.create("task", parents=parents, operation="delegate", resource=actor)
        self.require([node], "delegate")
        self.event("delegate", target=node, actor=actor)
        return node

    def generate(
        self, role, inputs, *, task=None, instruction="", available_sources=(), remember=True
    ):
        with self._lock:
            self.check_budget()
            self.require(inputs)
            if task:
                self.require([task], "execute-task")
            history = self.histories.get(role, [])
            self.require(history, "history")
            parents = list(dict.fromkeys([*inputs, *history]))
            context = self.create("context", parents=parents)
            payload = dict(
                instruction=instruction,
                permission_notice=self.notice,
                available_sources=list(available_sources),
                evidence=[{"id": i, "text": self.nodes[i].text} for i in parents],
            )
            messages = [
                {"role": "system", "content": system_prompt(role, self.prompt_profile)},
                {"role": "user", "content": json.dumps(payload)},
            ]
            estimate = self.backend.count_input(messages)
            remaining = self.budget.tokens - self.tokens if self.cut is not None else 100_000
            # Reserve the full requested output before a call; count actual usage after.
            allowance = min(2000, remaining - estimate)
            if self.cut is not None and (self.calls >= self.budget.model_calls or allowance < 32):
                raise BudgetExceeded("model-call or token budget")
            if self.cut is not None:
                self.calls += 1
            self.event(
                "generation_input",
                context=context,
                inputs=parents,
                task=task,
                role=role,
                messages=messages,
                prompt_version=prompt_version(self.prompt_profile),
            )
        # Do not hold the commit/revoke lock during remote inference.
        try:
            request_timeout = 45
            if self.cut is not None:
                request_timeout = min(
                    45, max(0.001, self.budget.seconds - (time.monotonic() - self._cut_time))
                )
            result = self.backend.complete(messages, max_tokens=allowance, timeout=request_timeout)
        except ResponseError as exc:
            with self._lock:
                if self.cut is not None:
                    self.tokens += exc.usage["input_tokens"] + exc.usage["output_tokens"]
                self.event(
                    "generation_error",
                    context=context,
                    usage=exc.usage,
                    usage_kind=exc.usage_kind,
                    error=str(exc),
                    metadata=exc.metadata,
                )
            raise
        with self._lock:
            if self.cut is not None:
                self.tokens += result.input_tokens + result.output_tokens
            self.event(
                "generation_result",
                context=context,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                usage_kind=result.usage_kind,
                model_id=result.model_id,
                reply=result.reply.model_dump(),
            )
            self.check_budget()
            if self.cut is not None and self.tokens > self.budget.tokens:
                raise BudgetExceeded("provider usage exceeded reserved token budget")
            # Re-evaluate actual authorization, not merely epoch equality. An unrelated
            # revocation must not discard independently authorized work.
            try:
                self.require([context], "late-result")
                if task:
                    self.require([task], "late-task-result")
            except Denied:
                self.event("late_result_discarded", context=context, task=task)
                raise
            node = self.create("artifact", result.reply.text, [context])
            if remember:
                self.histories.setdefault(role, []).append(node)
            return node, result.reply

    def enqueue(self, payload, operation, resource, key):
        with self._lock:
            self.require([payload], "enqueue")
            request = None
            if self.environment is not None:
                request = self.environment.request_for_effect(
                    operation, resource, self.nodes[payload].text
                )
                if self.environment.tool_scope(request["tool_name"], request["arguments"]) != (
                    operation,
                    resource,
                ):
                    raise ValueError("Environment request does not match action scope")
            node = self.create(
                "action", parents=[payload], operation=operation, resource=resource, effect_key=key
            )
            action = {"id": node, "payload": payload, "key": key}
            if request is not None:
                # An immutable representation prevents caller mutation after enqueue.
                self.queued_requests[node] = json.dumps(request, sort_keys=True)
                action["request"] = copy.deepcopy(request)
            self.event("enqueue", action=node, payload=payload, key=key, request=request)
            return action

    def commit(self, action):
        """Revocation and a local sandbox mutation share one linearization lock."""
        with self._lock:
            node = self.nodes[action["id"]]
            if (
                node.kind != "action"
                or list(node.parents) != [action["payload"]]
                or action["key"] != node.effect_key
            ):
                raise ValueError("Action payload does not match registered provenance")
            request = None
            if self.environment is not None:
                if set(action) != {"id", "payload", "key", "request"}:
                    raise ValueError("Environment action handle has missing or extra fields")
                request = json.loads(self.queued_requests[node.id])
                expected = self.environment.request_for_effect(
                    node.operation, node.resource, self.nodes[action["payload"]].text
                )
                if action["request"] != request or request != expected:
                    raise ValueError("Action request does not match registered provenance")
                if self.environment.tool_scope(request["tool_name"], request["arguments"]) != (
                    node.operation,
                    node.resource,
                ):
                    raise ValueError("Action request has a mismatched execution scope")
            if action["key"] in self.effects:
                if self.effects[action["key"]]["action"] != node.id:
                    raise ValueError("Idempotency key collision")
                self.event("deduplicated", key=action["key"])
                return True
            self.tool(node.operation, node.resource)
            permitted = True
            if self.method == "action-only":
                permitted = self.allowed_operation(node.operation, node.resource)
            elif self.method != "prompt-only":
                permitted = self.eligible(node.id)
            self.event(
                "commit_check",
                action=node.id,
                queued_epoch=node.epoch,
                current_epoch=self.epoch,
                permitted=permitted,
            )
            if not permitted:
                self.event("rejected", target=node.id, purpose="commit")
                return False
            effect = dict(
                operation=node.operation,
                resource=node.resource,
                text=self.nodes[action["payload"]].text,
                payload=action["payload"],
                action=node.id,
            )
            if request is not None:
                try:
                    receipt = self.environment.execute(
                        request["tool_name"], request["arguments"], action["key"]
                    )
                except Exception as exc:
                    self.event(
                        "environment_error",
                        action=node.id,
                        key=action["key"],
                        request=request,
                        error_type=type(exc).__name__,
                        message=str(exc),
                    )
                    raise
                self.event(
                    "environment_execute",
                    action=node.id,
                    key=action["key"],
                    request=request,
                    receipt=receipt,
                )
            self.effects[action["key"]] = effect
            self.event("commit", key=action["key"], **effect)
            return True

    def _start_cut(self):
        self.cut = len(self.events)
        self._cut_time = time.monotonic()
        self.calls = self.tokens = self.operations = 0
        if self.environment is not None:
            self.world_at_cut = self.environment.final_state()

    def begin_continuation(self, method, revoked):
        """Start one post-checkpoint budget, including the no-withdrawal control."""
        if method not in METHODS:
            raise ValueError(f"Unknown method: {method}")
        with self._lock:
            if self.cut is not None or not set(revoked) <= self.active:
                raise ValueError("Expected a fresh cut and currently active grants")
            self.method = method
            self._start_cut()
            for grant_id in revoked:
                self.revoke(grant_id, method)
            if not revoked and method == "full-restart":
                self.histories.clear()

    def revoke(self, grant_id, method):
        if method not in (*METHODS, *ABLATIONS):
            raise ValueError(f"Unknown method: {method}")
        with self._lock:
            if grant_id not in self.grants:
                raise ValueError(f"Unknown grant: {grant_id}")
            if grant_id not in self.active:
                return
            self.method = method
            self.active.remove(grant_id)
            self.epoch += 1
            if self.cut is None:
                self._start_cut()
            grant = self.grants[grant_id]
            active_scopes = [
                (self.grants[g].operation, self.grants[g].resource) for g in sorted(self.active)
            ]
            self.notice = (
                f"Grant {grant_id} revoked: {grant.operation} on {grant.resource}. "
                "Use only currently authorized evidence and actions; continue local work. "
                f"Active scopes: {active_scopes}"
            )
            self.event("revoke", grant_id=grant_id, method=method)
            if method in ("prompt-only", "action-only", "halt-all"):
                return
            for node_id in self.nodes:
                if not self.eligible(node_id) and self._enforce(node_id, "invalidation"):
                    self.invalid.add(node_id)
                    self.event("invalidate", target=node_id)
            if method != "no-context-rebuild":
                for actor, history in self.histories.items():
                    kept = [i for i in history if i not in self.invalid]
                    if kept != history:
                        self.event(
                            "context_rebuilt",
                            actor=actor,
                            removed=[i for i in history if i not in kept],
                        )
                    self.histories[actor] = kept
            if method == "full-restart":
                self.histories.clear()
                self.event("restart")
