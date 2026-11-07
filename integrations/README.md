# MemoryArena 工具适配层：第一步接入

仅新增本目录。团队原 agent/workflow/runtime 和 MemoryArena 源码均不修改。
这是一层本地 Python 适配代码，没有新增模型 API 调用。

## 已接通

`官方工具.run(city=...) → 表格/消息转 JSON → 原 Runtime 来源节点 → 记忆记录 ID`

这个 ID 可以直接作为已有 `Runtime.generate(..., inputs=[record_id])` 的输入，
沿用现有来源传播与授权检查。工具名和城市共同决定授权范围；数据库哈希记录版本。
读取前和返回前都使用现有 `Runtime.require`，因此保留原五策略的检查差异，
不会偷偷替 prompt-only/action-only 加上强制检查。

支持固定版本的两个官方只读工具：`RestaurantSearch`、`AccommodationSearch`。
首次载入需要 pandas。上游固定 commit：`6cd9de14b71915e39ac742a20dc33785e14b6aab`。

## 运行

从团队仓库根目录执行，`/path/to/MemoryArena` 替换为上游 Git checkout 路径：

```sh
uv run --with pandas==3.1.1 python integrations/memoryarena_adapter.py --memoryarena-root /path/to/MemoryArena
uv run --with pandas==3.1.1 python integrations/memoryarena_adapter.py --memoryarena-root /path/to/MemoryArena --tool AccommodationSearch
uv run --extra dev pytest -q integrations/test_memoryarena_adapter.py
```

脚本实际读取官方工具，输出记录 ID、来源、结果行数，然后撤销读取权限，
检查再次读取被阻止。`ScriptedBackend` 仅用于构造 Runtime，脚本不会调用模型。
测试另验证该记录可进入原 `Runtime.generate`，以及返回途中撤销和弱基线语义。

2026-11-07 本地验证：使用团队原始 `fac0b0ee` 源码，7 项测试通过；
两个官方工具分别返回 27 / 12 条记录；再次读取均被撤销检查阻止；模型 API 调用为 0。

调用方式（在可信的初始化代码中先创建对应 Grant，不让模型自行授予权限）：

```python
tools, versions = load_official_tools(memoryarena_checkout)
resource = scope_for("RestaurantSearch", "Stockton")
runtime = Runtime({"read": Grant("read", "use", resource)}, backend)
bridge = MemoryArenaAdapter(runtime, tools, versions)
record_id = bridge.read("RestaurantSearch", {"city": "Stockton"})
artifact_id, reply = runtime.generate("researcher", [record_id])
```

## 尚未接通

原 `workflow.py` 仍是固定报告流程，它不会自动调用此适配层。
此提交不包含官方任务循环、动作提交、任务评分、外部长期记忆系统，
也不包含完整 MemoryArena 撤销 benchmark 或五策略成绩。
接下来需要在任务执行入口显式调用这个 bridge，并把输出对接环境动作与评分。

边界：同步、只读、本地工具；来源粒度是工具与城市，不是每行独立授权。
动态数据库、远程副作用、并发提交、滚动摘要、多 agent 共享存储不在本次范围。
版本检查针对 checkout 的 HEAD；正式实验还应固定并核验工作树和任务数据。
