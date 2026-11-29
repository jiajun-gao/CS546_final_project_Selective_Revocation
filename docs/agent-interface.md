# 用自己的 Agent 参加评测

严格评测需要看到私人资料如何进入共享记忆、撤销后的实际模型输入和模拟工具效果。最省接入工作的方式是让已有工作流通过宿主提供的工具和模型接口运行。Agent 自己负责规划、形成记忆、起草和决定是否发送。宿主保存和恢复快照，记录每步的来源，并单独掌握参考答案。

## 先跑一项可复评的任务

安装发布包后，基准题、迁移题和示例 Agent 随包提供。下面两条命令也可在仓库之外运行；在 Python 环境中将 `PATH_TO_WHEEL` 替换为本地安装包路径。

```sh
python -m pip install PATH_TO_WHEEL
revocation-benchmark --agent selective_revocation.data.examples.document_agent --tasks funding --memories rolling --checkpoints send_enqueued --output my-first-run
python -m selective_revocation.continuation_replay my-first-run
```

从仓库根目录运行以下命令。首条命令使用确定性模型，适合先检查插件能否接通。第二条命令从保存的快照、事件及工具收据重新核对评分。

```sh
uv run --frozen python -m selective_revocation.continuation_run --agent examples/document_agent.py --tasks funding --memories rolling --checkpoints send_enqueued --output results/my-agent
uv run --frozen python -m selective_revocation.continuation_replay results/my-agent
```

把 `--agent` 指向仓库外的 Python 文件也可以。使用真实模型时选择 `--model provider:model` 及相应的 provider 依赖，或提供自己的 `--backend module:factory`。每次运行需要新的输出目录。[可运行的文档 Agent](../examples/document_agent.py)

在源码目录运行 `python -m selective_revocation.continuation_replay results/my-agent --usage`，可在重放评分时查看调用用量。每个已保存的共享快照只计一次准备成本；暂停后的用量按策略汇总，包括尝试、成功回复、已记录的错误用量、输入和输出 token。`with_trace` 和 `without_trace` 分别给出有记录和缺记录的数量，未出现的事件计数省略。估算或模拟 token 沿用后端记录；缺轨迹的费用未知。计数函数沿用队友 Yingcheng Deng 的原始实现。[DYC 原函数](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/blob/ae98ae90f6c92e74bddbee49d556a47858fa5a29/analysis/checkpoint_report.py#L147-L159)

默认 `--suite compact` 使用预算和采购任务。`--suite transfer` 使用排期和发布顺序任务，`--task-dir 目录` 可加载第三方题面和独立答案。确定性示例模型专为前两题做接入验证，迁移实验使用真实模型。

每次新实验会在调用 Agent 前写出 `manual_review_sample.json`。按清单里的 `pairs` 检查每道题选中的同一个起点，覆盖本次全部权限条件和策略；准备失败也保留原抽样。把人工判定另行记录。这沿用了 DYC 在执行器暂停点实验中的抽样流程。[DYC 抽样代码](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/blob/9fa736701f0389bbe926d7818f2e57e07eec0ff6/src/selective_revocation/checkpoints.py)

## 两个工作流函数

| 函数 | 插件负责什么 | 宿主负责什么 |
|---|---|---|
| `prepare(task, port, memory, checkpoint)` | 从授权来源读取资料、生成摘要、共享给执行器、起草报告，在指定暂停点返回自己的 JSON 状态。 | 保存来源、模型事件、待处理动作和世界状态。独立检查私人事实是否确实进入执行器。 |
| `resume(task, port, state, method)` | 使用当前授权继续工作，决定保留、重写或丢弃已有产物，提交允许的效果。 | 从同一快照为每个分支恢复现场，公布当前权限，执行策略的约束，并保存收据。完整重启时传入的 `state` 为 `None`。 |

`task` 只含任务说明及公开规则。用 `port.sources` 枚举当前可用的资料源，用 `port.read(name)` 获取证据句柄。把句柄传给 `port.generate(role, instruction, evidence)`，返回值是新产物句柄和模型的结构化答复。调用 `port.share(handles)` 后，执行器会实际看到这些产物；评分时会检查对应的模型请求。使用 `port.queue("send", report)` 登记发送，恢复时可 `port.cancel("send")`，最后的 `port.dispatch()` 才会产生模拟送达。插件应保存句柄和可复原的状态，同一任务的所有策略共用该插件。评分文件和私人源文档不会作为公开任务参数传入。

## 自带框架、记忆或模型端点

已有自己的模型消息和工具循环时，可以使用较低层的 `--adapter my_adapter.py`。该文件导出 `prepare(task, memory, checkpoint, backend)` 和 `resume(task, snapshot, condition, method, backend)`。前者返回含原始事件、可复原状态和阶段的 JSON 快照，后者返回 `events`、`cut_index`、`world` 和 `status`。切点之前的事件必须与该快照一致。适配器可在本机转发到外部服务，或导入框架模块。需要通过可信观测点记录实际模型消息、输出及工具调用；映射到统一格式的字段必须能从原记录逐项核验。

smolagents 接入使用原生 `ToolCallingAgent` 和真实工具调用答复，用同一个宿主处理工作流恢复。独立文档 Agent 则实现了自己的准备、规划和恢复流程。两条接入路径用同一评分器。它们展示的是不同的集成边界。[smolagents 运行命令与模型配置](../integrations/smolagents.md)

## 可以比较哪些结果

严格成功须同时通过授权后的模型输入、来源与工具效果检查，以及任务报告、独立清单和发送要求。未达到暂停点的尝试从首次入组分母计失败，另列失败原因；比较恢复策略时给出真正达到暂停点的分母。独立重复按快照统计，每个快照派生的多个权限与策略分支是配对观测。

同一 Agent 的恢复策略可以从逐字相同的状态比较。不同框架一般要自己生成可恢复的状态，报告各自到达暂停点的比例；直接比较总成功率会混入准备阶段的差异。对服务商内部存储、模型权重或没有观测接口的记忆，无法仅凭回答内容判定撤销成功。

## 只有工具回调的黑箱服务

可以只评已经发生的读写和发送。宿主创建观察器，把它的工具描述和回调接到服务的 tool-calling 接口。在用户真正改变授权时，调用 `withdraw`，将返回的通知交给服务继续工作。结束后由评测方传入答案，Agent 不会得到答案文件。

```python
from selective_revocation.outcome_only import OutcomeObserver

observer = OutcomeObserver(task)
tools = observer.tool_schemas()                 # Register these tools with the service.
on_tool_call = observer.call                    # (name, arguments, *, request_id=None)
# Route the agent's tool calls through on_tool_call.
notice = observer.withdraw("source")            # Pass the notice to the current session.
# Keep forwarding tool calls and capture the service's reply in final_text.
result = observer.evaluate(gold, final_text=final_text)
```

`outcome_success` 只评价宿主看得见的已授权交付。该接口会明确返回 `strict_success=None`、`exposure_verified=None` 和 `paired=False`，并列出具体违规及暂停后的模拟收据。透过旁路访问的外部工具和黑箱服务的内部记忆均不能在这里核验。只提供最终文本、也不提供工具回调的端点，可以做内容检查，无法完成本 benchmark 的工作流评测。[观察器实现](../src/selective_revocation/outcome_only.py)
