# javmem 架构与开发规范

从 [src/javmem](../src/javmem/) 开始。先根据代码负责的工作选择架构层，再选择业务包。新增一个业务功能通常只需改动用例和相应的领域规则。

| 层 | 主要职责 | 项目内允许依赖 |
| --- | --- | --- |
| `interfaces` | CLI 命令注册、参数解析、MCP stdio、退出码 | 应用及其下层、评测入口 |
| `evaluation` | 回放、打分、校准、演练和内存测试图 | 应用及其下层、演练调用的 CLI |
| `application` | 收件、模型调度、写账事务、查询编排、治理与运维 | 基础设施、领域、公共 |
| `infrastructure` | SQLite、文件锁、模型和 Neo4j 适配、附件子进程 | 领域、公共 |
| `domain` | 记忆包、可见范围、实体与关系规则、证据归一、人工裁决 | 公共 |
| `shared` | 路径、时间、配置和用量记录 | 本层 |

## 与通用 Python 项目模板的对应关系

桌面参考模板使用 `app/controllers`、`app/services`、`app/models`、`config` 和 `resources`。JavMem 的业务包含收件、抽取、账本、权限查询、撤回、图投影和评测，直接套用一个 `app` 包会把不同生命周期的代码重新混在一起。因此按实际职责做如下对应：

| 参考模板角色 | JavMem 实际位置 | 说明 |
| --- | --- | --- |
| `controllers` | `interfaces` | CLI、MCP、参数解析、退出码和输出格式。 |
| `services` | `application` | 用例编排和事务协调，按 `intake`、`extraction`、`query`、`governance` 等业务归类。 |
| `models` | `domain` | 记忆包、证据、时间、可见范围、实体关系和领域规则。 |
| `database`、外部适配 | `infrastructure` | SQLite、文件锁、模型客户端、Neo4j、附件转换和进程适配。 |
| `config`、`utils` | `shared/runtime` | 配置、路径、时间和用量等跨业务公共能力。 |
| `tests`、演示和回归工具 | `tests`、`evaluation` | `evaluation` 中的命令属于可安装的本地评测能力，生产用例不能反向依赖它。 |
| `resources` | 资源与所属包同置 | 提示词、迁移、Neo4j 触发器和演练样本跟随使用它们的包发布。 |

根包只保留已发布的兼容入口 `cli.py`、`config.py`、`packet.py`、`sources.py`、`regress` 和 `schedule`。它们只能转发到分层包，不能新增业务类、业务函数或数据库操作。目录边界由 `tools/check_architecture.py` 检查，层间依赖由 `pyproject.toml` 的 Import Linter 契约检查。

同层可协作。层间规则在 [pyproject.toml](../pyproject.toml) 中声明。评测与接口并列，因为删除和投毒演练需要调用真实命令。生产用例不得依赖这两处。安装包仍包含评测命令和样本。

## 本地版业务入口

源码沿用“架构层 / 业务包 / 用例或协作者”。桌面端后续可以和命令行复用应用层。生产数据与测试数据仍按 `Settings.library()` 选择各自的收件目录、归档和 SQLite 账本。

| 业务 | 接口层 | 应用层与领域规则 |
| --- | --- | --- |
| 记忆采集 | [intake/commands.py](../src/javmem/interfaces/intake/commands.py) | `application/intake` 处理标准包、旧格式及邮件。格式约束在 `domain/intake/packet`，附件解析在 `infrastructure/intake` |
| 记忆加工 | [extraction](../src/javmem/interfaces/extraction) 按 windows、extract、verify、write 分文件 | `application/extraction` 编排处理批次。实体与关系词表在 `domain/extraction/schema.py`，模型适配在 `infrastructure/models` |
| 记忆存储 | [写账命令](../src/javmem/interfaces/extraction/write.py) | [LedgerWriter](../src/javmem/application/extraction/write.py) 负责事务，协作者在 [writing](../src/javmem/application/extraction/writing)。数据库连接、迁移、索引、结果库和写锁在 `infrastructure/storage` |
| 记忆检索 | [query/commands.py](../src/javmem/interfaces/query/commands.py) 和 [query/mcp.py](../src/javmem/interfaces/query/mcp.py) | [query/tools.py](../src/javmem/application/query/tools.py) 注册并分发五个工具。可见范围由 `domain/governance/access.py` 定义，普通事实和关系还必须有当前身份可见的未撤回原文证据，冻结例外见下文 |
| 记忆治理 | [governance](../src/javmem/interfaces/governance) 按审核、实体、撤回、导出和图同步分文件 | `application/governance` 执行审核与修订，`domain/governance` 提供判断规则。全库导出仅在管理命令中注册 |
| 本地运维 | [operations/commands.py](../src/javmem/interfaces/operations/commands.py) 和 `schedule_cli.py` | `application/operations` 负责巡检、周期任务、备份与恢复。预算共用 `shared/runtime/usage.py` 中的用量账路径 |
| 可选扩展与评测 | `interfaces/graph`、`interfaces/comparison` 和 `interfaces/evaluation` | `application/graph` 处理图投影和检索，`application/comparison` 处理对照。样例、回放、评分和演练在 `evaluation` |

### 新增代码放在哪里

- 新增管理命令时，在对应业务接口模块放参数注册函数和处理函数，在 [命令入口](../src/javmem/interfaces/commands/cli.py) 组装。退出码及标准输出规则由 `interfaces/commands/console.py` 统一维护。
- 改动具体查询时直接进入 `application/query` 下与工具同名的模块。综合检索 `memory_search` 在 `search.py`。账本查询的身份检查、读事务和证据收集在 `execution.py`，重名解析在 `targets.py`，日期精度和时间区间在 `periods.py`。原文检索独立打开只读连接。
- [抽取报告](../src/javmem/interfaces/extraction/report.py) 汇总各阶段结果，生成调度读取的 JSON 和命令退出码。修改时要区分未启用的阶段和被前序失败中断的阶段。模型致命错误、账本错误各有专门的退出码。
- [关系时间线](../src/javmem/domain/extraction/timeline.py) 只处理分段、冻结、纠正和冲突。应用层的[分段编号](../src/javmem/application/extraction/writing/segment_ids.py) 读取已有记录，优先保留冻结编号。两者共用发言顺序，实际写入仍在同一个窗口事务内。
- 新增写账规则时，先明确是否需要窗口事务。关系证据由 `RelationEvidence` 根据当前连接上的原话构造 `PreparedRelation`，分开保留核验通过和被纠正剔除的证据。`writing/contracts.py` 固化窗口写账输入，`writing/rules.py` 集中登记算法规则和别名表指纹。引用归属写入复用调用方事务。批次补向量先访问模型，再用短事务复查事实内容。统计模块只读取账本。
- 修改工具时同时检查命令行、MCP 描述、权限、日志和跨页行为。若调整写账协作者，需要验证重发、撤回、回滚、重复处理和模型失败后续跑。

### 控制拆分粒度

先在原模块内按业务步骤整理函数。新增模块前，说明它负责哪条独立规则、输入和输出是什么，以及怎样验证。如果拆开后两个模块需要互相导入、共享大量可变状态，或只是把参数原样转交给另一个函数，优先保持在一起。文件行数用于发现维护难点，不能单独决定拆分。

- [时间证据](../src/javmem/domain/extraction/time_evidence.py) 负责识别日期、相对时间和精度，供数字核验与时间核验共用。[核验入口](../src/javmem/application/extraction/verify.py) 负责证据优先级、窗口内补充证据和错误归类。核验发言正文时能参考发言时刻，推断事件发生时间时仍需检查原句依据。
- [关系重算](../src/javmem/application/extraction/writing/relations.py) 在同一组内完成编号迁移、证据替换和冲突维护。每次重算使用独立的临时状态，写入沿用调用方的连接和事务。重算失败必须连同旧证据和包状态一起回滚。
- 事实与关系共用[证据维护](../src/javmem/application/extraction/writing/evidence.py)中的撤回和发件人脱敏规则。审核决定、重试和包完成状态仍由写账入口协调，避免各子步骤独立提交。

### 本地查询与写入的依赖边界

`serve`、`query`、`raw-search` 启动时仅注册查询命令。启动查询进程无需加载模型抽取、写账或评测组件。启用图检索后，综合检索仍可调用配置的向量服务。查询进程的模块划分不提供操作系统级权限隔离。

依赖检查禁止查询包引入收件、抽取和管理用例，也禁止写账协作者反向依赖 `LedgerWriter`。读写共用的词表、证据归一规则和引用角色编码放在领域层。预检查开关放在 `shared/runtime/precheck.py`，查询只读取开关，无需初始化抽取模型。

### 关键约束

- **查询权限**由部署身份决定。请求中的分区只会缩小结果范围。先过滤，再排序和分页。stdio 协议与只读查询包都受不开端口的测试约束。
- **查询可信度**由 `application/query/view.py` 的统一条件守住。普通事实和关系没有当前身份可见的未撤回原文证据时，不进入账本、主图回查、实体卡片或时间线结果。仅当主人已担保并冻结记录、且原包改版后已无对应原句时，才能按 D340 保留；仍须检查记录是否撤回、逐版收紧的权限和进图前检查结果。
- **写账并发**由 `infrastructure/storage/write_lock.py` 管理。每个窗口由 `LedgerWriter` 控制事务。实体解析、证据、关系重算和隔离共用调用方的连接，子操作不能自行提交。
- **证据来源**从原文与包版本确定。对齐别名时只查可见范围内的候选，外部邮件的显示名不能证明发件人身份。
- **转人工**按当前窗口传递。事实和关系经过不同的核验流程，已转人工的说法不得重复隔离。分类和到期策略由查询、写账和人工处理共同使用。
- **撤回与彻底删除**有不同的作用范围。撤回先移除可见性并重算派生记录。彻底删除按包号或指定历史版本清理文件、索引和缓存，保留防止错误重收所需的记录。
- **资源路径**随所属模块移动。修改 SQL、提示词或演练资源时需同时检查包数据声明和安装后的读取路径。不要修改已发布迁移的内容。

### 状态转换与可执行不变量

抽取状态和记忆状态统一定义在 [`domain/extraction/states.py`](../src/javmem/domain/extraction/states.py)。状态值仍以字符串保存，
业务代码通过枚举和转换检查访问它们。写账的每个窗口在同一个 SQLite 事务中完成写入和检查，检查失败会触发事务回滚。

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    running --> done
    running --> failed
    running --> queued
    done --> queued: 重抽或撤回后重建
    failed --> queued: 修复失败原因后重试

    state "记忆状态" as memory {
        active --> paused
        paused --> active
        active --> ended
        paused --> ended
        ended --> active: 新证据恢复
    }
```

账本检查位于 [`infrastructure/storage/ledger/invariants.py`](../src/javmem/infrastructure/storage/ledger/invariants.py)，目前覆盖以下规则。

- 每个包号最多一个 `current` 版本。
- 事实说法和关系说法必须有对应的事实或关系。
- 事实证据、关系证据必须关联到仍登记的来源包版本。原文句子被撤回或历史版本被清理后，证据快照仍可保留。
- `pending` 事实或关系必须有 `pending_reason`。
- `paused` 关系及关系说法必须有 `pause_condition`。

新增跨表写入时，先把不变量放进该检查器，再决定是否需要迁移数据库约束。这样可以把领域规则、数据库约束和事务回滚的职责分开。

### 稳定入口

`javmem`、`python -m javmem`、`python -m javmem.cli` 进入同一命令实现。保留 `javmem.schedule.quiet`、`javmem.regress.evidence`、`javmem.regress.replies`，已有计划任务和回归脚本可以继续运行。`javmem.packet`、`javmem.sources`、`javmem.config` 保留已公开的常用接入对象。其他旧的内部导入路径按下表迁移。新代码直接使用分层后的模块。

## 开发与检查

遵循 PEP 8、PEP 257 和 PEP 484。模块、函数、局部变量用 `snake_case`，类型用 `PascalCase`，常量用大写下划线。跨模块导入使用明确的公开名称。公共函数声明参数与返回类型，并写明副作用、错误和约束。注释解释业务依据，避免只写决策编号。异常在最能处理它的边界捕获和翻译。日志不得输出密钥、原文和未经处理的模型响应。

- 业务阈值放在作出判断的模块，命名包含用途和单位，例如 `MAX_WEEKLY_SAMPLES` 和 `_MAX_TIMEOUT_SECONDS`。参数校验、错误提示和循环边界使用同一来源。HTTP 状态使用标准库 `HTTPStatus`。
- 仅在含义和变更原因一致时共享常量。相邻字符对的生成在 `domain/language/grams.py`，各业务分别负责文本清洗和评分。字符长度、证据句数和重试次数即使数值相同，也要单独命名。
- 状态判断、数据库写入与用户输出分开。多字段结果用能体现含义的类型。例如证据评分使用覆盖率和名称命中数，评分顺序不会改变原文引用的顺序。
- Ruff 默认检查命名（`N`）和比较表达式中的魔法值（`PLR2004`）。新异常使用 `Error` 后缀。已有的公开异常名称在 [Ruff 配置](../pyproject.toml) 中逐名保留，避免影响现有调用方和日志。

CI 使用 Python 3.12，Ruff 格式化目标为 120 列。用同一虚拟环境安装锁文件并运行下列命令。

```sh
python -m pip install --require-hashes --no-deps -r requirements/dev.txt -r requirements/quality.txt
python -m pip install --no-deps --no-build-isolation -e .
python -m ruff format --check src tools
python -m ruff check src tools
python -m ruff check tests --select I
python -m mypy --strict tools/check_quality.py tools/check_architecture.py
python tools/check_architecture.py
lint-imports --no-cache
python tools/check_quality.py
python -m pytest
```

格式、导入排序、模块说明、分层和项目内私有导入执行全量检查。mypy 按 Linux 平台统一分析，实际行为由 Windows 与 Ubuntu 的测试覆盖。历史类型错误、缺少公开文档字符串、圈复杂度超过 10 的函数，按文件和规则记录在 [质量基线](../tools/quality-baseline.json)。没有记录的文件或规则允许数为零。修复后执行 `python tools/check_quality.py --shrink` 收紧基线。工具会拒绝增加限额。同文件同规则下的新旧问题数量可能相互抵消，评审时应核对具体诊断。每次提交保持改动与测试对应。

## 上游 0.13.1 的本地适配

从本地分层版 `b6dc62e` 接入[上游提交 ad6d16a](https://github.com/xuxiaoxiang0721-tech/javmem/commit/ad6d16a6cf04b7a13cdf44a46ad83470bfaeeb45)。保留六层目录和单个 `javmem` 发行包。上游分成两包的命令和评测能力按职责归入现有模块，子进程使用当前安装路径，避免从另一份检出加载代码。可选模型和 Graphiti 的依赖仍按需安装。

| 场景 | 本地实现与业务边界 |
| --- | --- |
| 抽取、写账 | 日期证据和关系分段在 `domain/extraction`。窗口写账失败会回滚该窗口，其他包继续；命令报告失败、返回 1 并输出 `this_run.windows_write_failed`。再次执行 `write` 可重试，无需重抽。账本或磁盘异常则停止整批。 |
| 共享与撤回 | `application/governance/share.py` 处理点名共享，原条撤回时共享副本隐藏；`outward.py` 处理明确确认后向外放出的独立副本，需单独撤回。`retract.py` 处理指向往轮包的撤回单。 |
| 查询与运维 | `query-service` 进入 `application/query/service.py`，只在本机提供常驻查询。重建和切换由 `application/operations/rebuild.py`、`release.py` 负责，计划任务启动 `javmem.interfaces.operations.quiet`，旧入口继续兼容。 |

**数据升级。** 从版本 29 的账本升级时，依次应用 [0030 共享记录](../src/javmem/infrastructure/storage/ledger/migrations/0030_shares.sql) 和 [0031 放出与确认记录](../src/javmem/infrastructure/storage/ledger/migrations/0031_outward.sql)。两个迁移均为新增表及相关索引。合并代码本身不升级已有数据目录。切换真实库前先备份，在副本验证升级和恢复；回退代码时使用与旧版本匹配的备份。

### 验收范围与待改进项

Windows、Python 3.12 下按 pytest 用例编号汇总分批运行与修复后的复测，以最后一次结果为准。收集到 8,643 项：8,539 项通过，77 项跳过，27 项为已有预期失败，无意外失败。另有 Graphiti 模块因未安装可选依赖在收集阶段跳过，不计入上述总数。未覆盖的环境包括真实 Neo4j、私有 ops 脚本等。本次未使用真实业务数据或付费模型。

从新构建的 wheel 在仓库外验证了命令帮助和 `regress-mini` 的 8 步演示：撤回后原句不可查，彻底删除后对应文件数为 0。演示用录制结果，不能据此判断模型准确率变化。六层检查、四条导入契约、Ruff、检查工具的严格类型检查和源码质量基线检查均通过。

| 源码诊断（按同一规则统计） | 原本地版 | 适配后 |
| --- | ---: | ---: |
| mypy 类型诊断 | 460 | 376 |
| 公开文档字符串缺失 | 785 | 602 |
| 圈复杂度超过 10 的函数（C901） | 166 | 239 |
| 合计 | 1,411 | 1,217 |

[质量基线](../tools/quality-baseline.json)随上游函数迁移到分层路径，复杂度阈值仍为 10。上游两包有 247 个超限函数；适配后比上游少 8 个，但比原本地版多 73 个。后续优先拆解 `relation_timeline`（复杂度 203）和 `_refresh_family`（74），用已有时间线、冻结和撤回测试约束行为。质量检查通过表示未超过迁移后的逐文件基线，仍需持续消减这些诊断。

## 原模块迁移表

以下均省略 `javmem.` 前缀。子模块按表中最具体的路径导入。抽离的写账类分别位于 `application.extraction.writing` 下的 `entities`、`evidence`、`families` 和 `quarantine`。原文层的包级导出改从 `domain.intake.sentences`、`infrastructure.storage.raw_index` 和 `application.query.raw_search` 直接导入。

| 原模块 | 当前模块 |
| --- | --- |
| `access` | [`domain.governance.access`](../src/javmem/domain/governance/access.py) |
| `attachments` | [`infrastructure.intake.attachments`](../src/javmem/infrastructure/intake/attachments.py) |
| `audit` | [`application.governance.audit`](../src/javmem/application/governance/audit.py) |
| `backup` | [`application.operations.backup`](../src/javmem/application/operations/backup.py) |
| `calib` | [`evaluation.calib`](../src/javmem/evaluation/calib/__init__.py) |
| `calib.cli` | [`interfaces.evaluation.calib_cli`](../src/javmem/interfaces/evaluation/calib_cli.py) |
| `calib.gold_check` | [`evaluation.calib.gold_check`](../src/javmem/evaluation/calib/gold_check.py) |
| `calib.prelabel` | [`evaluation.calib.prelabel`](../src/javmem/evaluation/calib/prelabel.py) |
| `calib.quiz` | [`evaluation.calib.quiz`](../src/javmem/evaluation/calib/quiz.py) |
| `calib.review` | [`evaluation.calib.review`](../src/javmem/evaluation/calib/review.py) |
| `calib.selfcheck` | [`evaluation.calib.selfcheck`](../src/javmem/evaluation/calib/selfcheck.py) |
| `cli` | [`interfaces.commands.cli`](../src/javmem/interfaces/commands/cli.py) |
| `config` | [`shared.runtime.config`](../src/javmem/shared/runtime/config.py) |
| `convert12` | [`application.intake.convert12`](../src/javmem/application/intake/convert12.py) |
| `cycle` | [`application.operations.cycle`](../src/javmem/application/operations/cycle.py) |
| `decisions` | [`application.governance.decisions`](../src/javmem/application/governance/decisions.py) |
| `demo` | [`evaluation.examples.demo`](../src/javmem/evaluation/examples/demo.py) |
| `drill` | [`evaluation.drill`](../src/javmem/evaluation/drill/__init__.py) |
| `drill.cli` | [`interfaces.operations.drill_cli`](../src/javmem/interfaces/operations/drill_cli.py) |
| `drill.common` | [`evaluation.drill.common`](../src/javmem/evaluation/drill/common.py) |
| `drill.delete` | [`evaluation.drill.delete`](../src/javmem/evaluation/drill/delete.py) |
| `drill.poison` | [`evaluation.drill.poison`](../src/javmem/evaluation/drill/poison.py) |
| `embedding` | [`infrastructure.models.embedding`](../src/javmem/infrastructure/models/embedding.py) |
| `entities` | [`application.governance.entities`](../src/javmem/application/governance/entities.py) |
| `export` | [`application.query.export`](../src/javmem/application/query/export.py) |
| `graph` | [`application.graph`](../src/javmem/application/graph/__init__.py) |
| `graph.cli` | [`interfaces.graph.graph_cli`](../src/javmem/interfaces/graph/graph_cli.py) |
| `graph.config` | [`infrastructure.graph.config`](../src/javmem/infrastructure/graph/config.py) |
| `graph.dirty` | [`infrastructure.graph.dirty`](../src/javmem/infrastructure/graph/dirty.py) |
| `graph.gate` | [`infrastructure.graph.gate`](../src/javmem/infrastructure/graph/gate.py) |
| `graph.hook` | [`application.graph.hook`](../src/javmem/application/graph/hook.py) |
| `graph.memory` | [`evaluation.testing.memory_graph`](../src/javmem/evaluation/testing/memory_graph.py) |
| `graph.neo` | [`infrastructure.graph.neo`](../src/javmem/infrastructure/graph/neo.py) |
| `graph.project` | [`application.graph.project`](../src/javmem/application/graph/project.py) |
| `graph.search` | [`application.graph.search`](../src/javmem/application/graph/search.py) |
| `graph.sync` | [`application.graph.sync`](../src/javmem/application/graph/sync.py) |
| `graph.up` | [`application.operations.graph_up`](../src/javmem/application/operations/graph_up.py) |
| `intake` | [`application.intake.intake`](../src/javmem/application/intake/intake.py) |
| `ledger` | [`infrastructure.storage.ledger`](../src/javmem/infrastructure/storage/ledger/__init__.py) |
| `llm` | [`infrastructure.models.llm`](../src/javmem/infrastructure/models/llm.py) |
| `mailimport` | [`application.intake.mailimport`](../src/javmem/application/intake/mailimport.py) |
| `merging` | [`application.governance.merging`](../src/javmem/application/governance/merging.py) |
| `newbot` | [`application.operations.newbot`](../src/javmem/application/operations/newbot.py) |
| `packet` | [`domain.intake.packet`](../src/javmem/domain/intake/packet/__init__.py) |
| `packet.body` | [`domain.intake.packet.body`](../src/javmem/domain/intake/packet/body.py) |
| `packet.errors` | [`domain.intake.packet.errors`](../src/javmem/domain/intake/packet/errors.py) |
| `packet.header` | [`domain.intake.packet.header`](../src/javmem/domain/intake/packet/header.py) |
| `packet.model` | [`domain.intake.packet.model`](../src/javmem/domain/intake/packet/model.py) |
| `packet.render` | [`domain.intake.packet.render`](../src/javmem/domain/intake/packet/render.py) |
| `packet.validate` | [`domain.intake.packet.validate`](../src/javmem/domain/intake/packet/validate.py) |
| `patrol` | [`application.operations.patrol`](../src/javmem/application/operations/patrol.py) |
| `pipeline` | [`application.extraction`](../src/javmem/application/extraction/__init__.py) |
| `pipeline.answers` | [`domain.governance.answers`](../src/javmem/domain/governance/answers.py) |
| `pipeline.batch` | [`application.extraction.batch`](../src/javmem/application/extraction/batch.py) |
| `pipeline.correct` | [`domain.governance.correct`](../src/javmem/domain/governance/correct.py) |
| `pipeline.extract` | [`application.extraction.extract`](../src/javmem/application/extraction/extract.py) |
| `pipeline.merge` | [`domain.extraction.merge`](../src/javmem/domain/extraction/merge.py) |
| `pipeline.normalize` | [`domain.extraction.normalize`](../src/javmem/domain/extraction/normalize.py) |
| `pipeline.prea` | [`application.extraction.prea`](../src/javmem/application/extraction/prea.py) |
| `pipeline.preb` | [`application.extraction.preb`](../src/javmem/application/extraction/preb.py) |
| `pipeline.preb_keys` | [`domain.extraction.preb_keys`](../src/javmem/domain/extraction/preb_keys.py) |
| `pipeline.preb_pick` | [`application.extraction.preb_pick`](../src/javmem/application/extraction/preb_pick.py) |
| `pipeline.precheck` | [`application.extraction.precheck`](../src/javmem/application/extraction/precheck.py) |
| `pipeline.prer` | [`application.extraction.prer`](../src/javmem/application/extraction/prer.py) |
| `pipeline.recheck` | [`application.extraction.recheck`](../src/javmem/application/extraction/recheck.py) |
| `pipeline.relcheck` | [`application.extraction.relcheck`](../src/javmem/application/extraction/relcheck.py) |
| `pipeline.reljudge` | [`application.extraction.reljudge`](../src/javmem/application/extraction/reljudge.py) |
| `pipeline.render` | [`application.extraction.render`](../src/javmem/application/extraction/render.py) |
| `pipeline.store` | [`infrastructure.storage.store`](../src/javmem/infrastructure/storage/store.py) |
| `pipeline.vectors` | [`infrastructure.storage.vectors`](../src/javmem/infrastructure/storage/vectors.py) |
| `pipeline.verify` | [`application.extraction.verify`](../src/javmem/application/extraction/verify.py) |
| `pipeline.window` | [`domain.extraction.window`](../src/javmem/domain/extraction/window.py) |
| `pipeline.write` | [`application.extraction.write`](../src/javmem/application/extraction/write.py) |
| `probes` | [`application.operations.probes`](../src/javmem/application/operations/probes.py) |
| `query` | [`application.query`](../src/javmem/application/query/__init__.py) |
| `query.common` | [`application.query.common`](../src/javmem/application/query/common.py) |
| `query.graphhook` | [`application.query.graphhook`](../src/javmem/application/query/graphhook.py) |
| `query.mcp` | [`interfaces.query.mcp`](../src/javmem/interfaces/query/mcp.py) |
| `query.pending` | [`application.query.pending`](../src/javmem/application/query/pending.py) |
| `query.qalog` | [`application.query.qalog`](../src/javmem/application/query/qalog.py) |
| `query.tools` | [`application.query.tools`](../src/javmem/application/query/tools.py) |
| `query.view` | [`application.query.view`](../src/javmem/application/query/view.py) |
| `raw.index` | [`infrastructure.storage.raw_index`](../src/javmem/infrastructure/storage/raw_index.py) |
| `raw.search` | [`application.query.raw_search`](../src/javmem/application/query/raw_search.py) |
| `raw.sentences` | [`domain.intake.sentences`](../src/javmem/domain/intake/sentences.py) |
| `redaction` | [`domain.governance.redaction`](../src/javmem/domain/governance/redaction.py) |
| `regress` | [`evaluation.regress`](../src/javmem/evaluation/regress/__init__.py) |
| `regress.evidence` | [`evaluation.regress.evidence`](../src/javmem/evaluation/regress/evidence.py) |
| `regress.graph` | [`evaluation.regress.graph`](../src/javmem/evaluation/regress/graph.py) |
| `regress.replies` | [`evaluation.regress.replies`](../src/javmem/evaluation/regress/replies.py) |
| `regress.run` | [`evaluation.regress.run`](../src/javmem/evaluation/regress/run.py) |
| `regress.suite` | [`evaluation.regress.suite`](../src/javmem/evaluation/regress/suite.py) |
| `review` | [`application.governance.review`](../src/javmem/application/governance/review.py) |
| `samecheck` | [`application.extraction.samecheck`](../src/javmem/application/extraction/samecheck.py) |
| `schedule` | [`application.operations.schedule`](../src/javmem/application/operations/schedule/__init__.py) |
| `schedule.cli` | [`interfaces.operations.schedule_cli`](../src/javmem/interfaces/operations/schedule_cli.py) |
| `schedule.cron` | [`application.operations.schedule.cron`](../src/javmem/application/operations/schedule/cron.py) |
| `schedule.plan` | [`application.operations.schedule.plan`](../src/javmem/application/operations/schedule/plan.py) |
| `schedule.proc` | [`infrastructure.operations.proc`](../src/javmem/infrastructure/operations/proc.py) |
| `schedule.quiet` | [`interfaces.operations.quiet`](../src/javmem/interfaces/operations/quiet.py) |
| `schedule.runlog` | [`application.operations.schedule.runlog`](../src/javmem/application/operations/schedule/runlog.py) |
| `schedule.status` | [`application.operations.schedule.status`](../src/javmem/application/operations/schedule/status.py) |
| `schedule.windows` | [`application.operations.schedule.windows`](../src/javmem/application/operations/schedule/windows.py) |
| `scoring` | [`evaluation.scoring`](../src/javmem/evaluation/scoring/__init__.py) |
| `scoring.align` | [`evaluation.scoring.align`](../src/javmem/evaluation/scoring/align.py) |
| `scoring.common` | [`domain.comparison.common`](../src/javmem/domain/comparison/common.py) |
| `scoring.dates` | [`domain.comparison.dates`](../src/javmem/domain/comparison/dates.py) |
| `scoring.gold` | [`evaluation.scoring.gold`](../src/javmem/evaluation/scoring/gold.py) |
| `scoring.ledger` | [`evaluation.scoring.ledger`](../src/javmem/evaluation/scoring/ledger.py) |
| `scoring.match` | [`evaluation.scoring.match`](../src/javmem/evaluation/scoring/match.py) |
| `scoring.report` | [`evaluation.scoring.report`](../src/javmem/evaluation/scoring/report.py) |
| `scoring.results` | [`evaluation.scoring.results`](../src/javmem/evaluation/scoring/results.py) |
| `scoring.run` | [`evaluation.scoring.run`](../src/javmem/evaluation/scoring/run.py) |
| `side` | [`application.comparison`](../src/javmem/application/comparison/__init__.py) |
| `side.checkup` | [`application.comparison.checkup`](../src/javmem/application/comparison/checkup.py) |
| `side.cli` | [`interfaces.comparison.side_cli`](../src/javmem/interfaces/comparison/side_cli.py) |
| `side.compare` | [`application.comparison.compare`](../src/javmem/application/comparison/compare.py) |
| `side.config` | [`application.comparison.config`](../src/javmem/application/comparison/config.py) |
| `side.episodes` | [`application.comparison.episodes`](../src/javmem/application/comparison/episodes.py) |
| `side.export` | [`application.comparison.export`](../src/javmem/application/comparison/export.py) |
| `side.graph` | [`application.comparison.graph`](../src/javmem/application/comparison/graph.py) |
| `side.hook` | [`application.comparison.hook`](../src/javmem/application/comparison/hook.py) |
| `side.mainline` | [`evaluation.comparison.mainline`](../src/javmem/evaluation/comparison/mainline.py) |
| `side.netguard` | [`application.comparison.netguard`](../src/javmem/application/comparison/netguard.py) |
| `side.run` | [`application.comparison.run`](../src/javmem/application/comparison/run.py) |
| `side.store` | [`application.comparison.store`](../src/javmem/application/comparison/store.py) |
| `side.sweep` | [`application.comparison.sweep`](../src/javmem/application/comparison/sweep.py) |
| `side.witness` | [`application.comparison.witness`](../src/javmem/application/comparison/witness.py) |
| `soft` | [`application.extraction.soft`](../src/javmem/application/extraction/soft/__init__.py) |
| `soft.cases` | [`domain.extraction.soft.cases`](../src/javmem/domain/extraction/soft/cases.py) |
| `soft.claude` | [`infrastructure.models.claude`](../src/javmem/infrastructure/models/claude.py) |
| `soft.cli` | [`interfaces.extraction.soft_cli`](../src/javmem/interfaces/extraction/soft_cli.py) |
| `soft.find` | [`application.extraction.soft.find`](../src/javmem/application/extraction/soft/find.py) |
| `soft.judge` | [`application.extraction.soft.judge`](../src/javmem/application/extraction/soft/judge.py) |
| `soft.rules` | [`domain.extraction.soft.rules`](../src/javmem/domain/extraction/soft/rules.py) |
| `soft.score` | [`evaluation.extraction.score`](../src/javmem/evaluation/extraction/score.py) |
| `soft.words` | [`domain.extraction.soft.words`](../src/javmem/domain/extraction/soft/words.py) |
| `sources` | [`domain.intake.sources`](../src/javmem/domain/intake/sources.py) |
| `textconv` | [`infrastructure.intake.textconv`](../src/javmem/infrastructure/intake/textconv.py) |
| `timeutil` | [`shared.runtime.timeutil`](../src/javmem/shared/runtime/timeutil.py) |
| `usage` | [`shared.runtime.usage`](../src/javmem/shared/runtime/usage.py) |
| `versions` | [`application.operations.versions`](../src/javmem/application/operations/versions.py) |
| `withdraw` | [`application.governance.withdraw`](../src/javmem/application/governance/withdraw.py) |
| `yamlio` | [`shared.runtime.yamlio`](../src/javmem/shared/runtime/yamlio.py) |
| `zh` | [`domain.language`](../src/javmem/domain/language/__init__.py) |
| `zh.clock` | [`domain.language.clock`](../src/javmem/domain/language/clock.py) |
| `zh.lexicon` | [`domain.language.lexicon`](../src/javmem/domain/language/lexicon.py) |
| `zh.numbers` | [`domain.language.numbers`](../src/javmem/domain/language/numbers.py) |
| `zh.search` | [`domain.language.search`](../src/javmem/domain/language/search.py) |
| `zh.segment` | [`domain.language.segment`](../src/javmem/domain/language/segment.py) |
