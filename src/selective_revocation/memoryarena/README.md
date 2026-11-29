# MemoryArena 旅行数据与工具适配

旅行材料有两个入口。手里有旅行数据行和授权标注时，用 `travel_rows.py` 生成报告任务包。要从官方数据库实际查询某个城市时，用 `read_tools.py`。Stockton 开发试验把查询结果接到团队的撤权流程里。[数据转换说明](TRAVEL.md) · [官方工具接入说明](TOOLS.md)

| 文件 | 谁提供 | 从这里看什么 |
|---|---|---|
| [travel_rows.py](travel_rows.py) | 本组 | 按标注从旅行数据行挑选查询字段，配上公开事实、私人资料和独立清单，生成团队报告任务。 |
| [fixtures/](fixtures/) | 本组 | 一份仿照官方字段格式编写的合成旅行样例，以及对应的授权标注。 |
| [read_tools.py](read_tools.py) | 本组写适配层，查询由官方工具执行 | 加载上游的餐馆、住宿查询工具。调用前后核对授权，把城市、数据库哈希和返回内容登记为来源记录。 |
| [pilot.py](pilot.py) | 本组 | 取 Stockton 餐馆查询结果第一行的名称，放入开发任务的私人资料。公开预算和清单由团队提供。 |
| [tests/](tests/) | 本组 | 检查转换后的任务字段、答案隔离、授权读取和开发任务的输出。 |

**上游代码与数据放在哪里。** 餐馆和住宿查询的 Python 类及各自的 CSV 来自独立的 MemoryArena Git checkout，运行官方工具的命令通过 `--memoryarena-root` 指定它的位置。本组锁定提交 `6cd9de14b71915e39ac742a20dc33785e14b6aab`。[上游固定版本](https://github.com/ZexueHe/MemoryArena/tree/6cd9de14b71915e39ac742a20dc33785e14b6aab/env/env_systems/travel_planner_env)

## 从项目根目录运行

1. 用仓库内的合成样例生成一个报告任务包。该步骤在依赖就绪后可以离线运行。

   ~~~sh
   uv run --frozen python -m selective_revocation.memoryarena --input src/selective_revocation/memoryarena/fixtures/memoryarena_travel_fixture.json --annotations src/selective_revocation/memoryarena/fixtures/memoryarena_annotations.json --output results/memoryarena/taskpack.json
   ~~~

2. 已按[工具说明](TOOLS.md)准备好固定版本的上游 checkout 时，运行一次官方查询。将 `../MemoryArena` 替换为该 checkout 的实际路径。

   ~~~sh
   uv run --with pandas==3.1.1 python -m selective_revocation.memoryarena.read_tools --memoryarena-root ../MemoryArena --tool RestaurantSearch --city Stockton
   ~~~

3. 用同一份上游数据，把餐馆观察写成开发任务包，之后可用团队的 `revocation` 命令运行五种策略。

   ~~~sh
   uv run --with pandas==3.1.1 python -m selective_revocation.memoryarena.pilot --memoryarena-root ../MemoryArena --output results/memoryarena-tool/taskpack.json
   ~~~

## 在论文实验中怎么用

上面的开发任务使用团队报告环境和团队评分器。公开公告预算实验另有一条独立路径，用文档 Agent 生成预算，用传输收据核对模型实际收到的内容。AgentLeak 对照离线读取这些预算轨迹。预算和 AgentLeak 两条路径均可在没有上游旅行 checkout 的情况下运行。[预算实验入口](../../../studies/source_basis/run.py) · [AgentLeak 复评入口](../../../studies/source_basis/agentleak_compare.py)
