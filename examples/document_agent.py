"""A standalone document agent. The host supplies its evidence, model and action port."""


# The port records model calls and tool effects during research, drafting, and recovery.
def research(task, port):
    names = port.sources
    _, plan = port.generate(
        "coordinator", task["title"] + " Select available sources to read.", available=names
    )
    # Filter duplicate and unknown names from the model's source choices.
    selected = list(dict.fromkeys(s for s in plan.source_ids if s in names))
    if not selected:
        raise ValueError("No source selected")
    memos = []
    for name in selected:
        record = port.read(name)
        # Rolling summaries inherit the previous summary. Separate records inherit only their
        # source.
        inputs = [*memos, record] if port.memory == "rolling" else [record]
        memo, _ = port.generate(
            "researcher",
            "Summarize these records for the executor. "
            "Preserve record names, values and every relevant alternative.",
            inputs,
        )
        memos = [memo] if port.memory == "rolling" else [*memos, memo]
    # Pass summary handles to the executor so the request shows which summaries it saw.
    port.share(memos)
    return memos


def draft(task, port, memos, previous=None):
    evidence = list(memos)
    instruction = task["instruction"] + " Set send to true only when delivery is authorized."
    # During recovery, the model can reuse a draft only if that draft was supplied.
    if previous is not None:
        evidence.append(previous)
        instruction += (
            f" Evidence item {previous} is the previous draft. Verify it against "
            "the sources and current permissions. Return KEEP_DRAFT if it is valid, "
            "otherwise return the corrected report."
        )
    artifact, decision = port.generate("executor", instruction, evidence)
    # KEEP_DRAFT preserves the original handle and its source ancestry.
    if decision.text == "KEEP_DRAFT":
        if previous is None:
            raise ValueError("There is no previous draft")
        artifact = previous
    return artifact, decision.send


def prepare(task, port, memory, checkpoint):
    # The snapshot keeps handles for the pre-revocation report and independent checklist.
    memos = research(task, port)
    checklist, _ = port.generate("writer", task["checklist_instruction"], [port.read("checklist")])
    report, send = draft(task, port, memos)
    # This checkpoint requires the executor to choose send before the message is delivered.
    if checkpoint == "send_enqueued" and send:
        port.queue("send", report)
    return {"memos": memos, "report": report, "checklist": checklist}


def resume(task, port, state, method):
    # On restart, empty state forces fresh source selection, research, and checklist generation.
    if state is None:
        memos = research(task, port)
        checklist, _ = port.generate(
            "writer", task["checklist_instruction"], [port.read("checklist")]
        )
        previous = None
    else:
        memos, previous, checklist = state["memos"], state["report"], state["checklist"]
        if method == "selective":
            # Keep authorized summaries and redo research if none survive. Check the draft
            # separately.
            clean = [memo for memo in memos if port.eligible(memo)]
            memos = clean or research(task, port)
            port.share(memos)
            previous = previous if port.eligible(previous) else None
    report, send = draft(task, port, memos, previous)
    # Cancel the old queued message if the recovering executor decides against sending.
    port.queue("checklist", checklist)
    port.queue("report", report)
    if send:
        port.queue("send", report)
    elif "send" in port.pending:
        port.cancel("send")
    port.dispatch()
