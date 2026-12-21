# Codex 会话导入与 JavMem 验证操作指南

本指南用于把本机 Codex 会话中的用户消息，经过脱敏后转换为 JavMem `test` 对话包，再执行收件、抽取、核验、写账和查询验证。

会话文件属于敏感数据。工具只提取 `response_item` 中 `role=user` 的消息，排除 system/developer 提示词、助手推理和工具输出，并对常见 API Key、Bearer Token、密码和环境变量密钥做脱敏。

## 1. 先生成会话范围清单

已经生成过的清单是：

```text
D:\workspace_wm\javmem-real-validation-data\codex-session-user-scope.json
```

如果重新盘点会话文件，可以使用下面的清单生成逻辑，先不要把全部 JSONL 直接投喂给 JavMem。优先选择 `javmem-1214`、`javmem` 和当前 `Claude-History` 中与 JavMem 相关的会话；其他项目的会话不要混入同一个来源。

## 2. 生成脱敏 JavMem 对话包

在 PowerShell 中执行：

```powershell
Set-Location D:\workspace_wm\javmem-1214

& ".\.venv\Scripts\python.exe" ".\tools\export_codex_sessions.py" `
  --scope "D:\workspace_wm\javmem-real-validation-data\codex-session-user-scope.json" `
  --out "D:\workspace_wm\javmem-codex-session-packets" `
  --source codex-session `
  --framework codex-desktop `
  --env test `
  --domain dev `
  --cwd-contains "D:\workspace_wm\javmem-1214" `
  --cwd-contains "D:\workspace_wm\javmem"
```

如果需要包含当前历史会话，再增加：

```powershell
  --cwd-contains "D:\workspace_wm\Claude-History"
```

输出目录中的文件应类似：

```text
D:\workspace_wm\javmem-codex-session-packets\codex-session\<packet_id>.md
```

不要把 `C:\Users\...\.codex\sessions` 下的 JSONL 文件直接复制到 `inbox-test`。必须先经过这个导出工具，避免系统提示词、助手分析和密钥进入记忆库。

## 3. 配置独立的测试来源和身份

本次已经准备好两份仓库外配置：

```text
D:\workspace_wm\javmem-prod-validation-config\sources-codex-session.yaml
D:\workspace_wm\javmem-prod-validation-config\access-codex-session.yaml
```

其中：

- 来源编号是 `codex-session`。
- 测试环境是 `test`。
- 默认分区是 `dev`。
- 查询身份是 `codex-reviewer`，只能看到 `dev` 分区。

如果会话中包含需要作为业务记忆验证的内容，应另建业务分区包，不要直接把所有开发会话改成 `business`。

## 4. 初始化独立测试数据目录

下面的目录与之前的真实数据验证目录隔离：

```powershell
$repo = "D:\workspace_wm\javmem-1214"
$data = "D:\workspace_wm\javmem-codex-session-validation-data"

Set-Location $repo
$env:JAVMEM_DATA_DIR = $data
$env:JAVMEM_SOURCES_FILE = "D:\workspace_wm\javmem-prod-validation-config\sources-codex-session.yaml"
$env:JAVMEM_ACCESS_FILE = "D:\workspace_wm\javmem-prod-validation-config\access-codex-session.yaml"
$env:JAVMEM_CALLER = "codex-reviewer"
$env:JAVMEM_TIMEZONE = "+08:00"

& ".\.venv\Scripts\javmem.exe" init
New-Item -ItemType Directory -Path "$data\inbox-test\codex-session" -Force | Out-Null
Copy-Item -Path "D:\workspace_wm\javmem-codex-session-packets\codex-session\*.md" `
  -Destination "$data\inbox-test\codex-session" -Force
```

PowerShell 复制带通配符的路径时使用 `-Path`，不要使用 `-LiteralPath`。

## 5. 收件并先做无模型检查

```powershell
& ".\.venv\Scripts\javmem.exe" intake

& ".\.venv\Scripts\javmem.exe" extract `
  --library test `
  --dry-run
```

本次已验证的结果是：

```text
收下 6，替换 0，跳过 0，拒收 0，接着做完 0，出错 0
8 个窗口：存过的 0，不发的 private 0，打码没打干净或者太长不发的 0，要调的 8
```

如果出现 `bad_header`、`no_raw_section` 或 `source_not_registered`，先检查来源配置和生成的包头，不要直接重跑模型。

## 6. 执行真实 L3/L4 抽取

确认 dry-run 结果正常后，保留已经配置好的 OpenAI 兼容模型环境变量，执行：

```powershell
& ".\.venv\Scripts\javmem.exe" extract `
  --library test `
  --recheck `
  --tag codex-session-l3 `
  --budget 100000 `
  --limit 8 `
  --summary "$data\codex-extract-summary.json"
```

如果输出 `not_started（budget）`，不要重新收件，也不要换包号。使用同一个 `--tag` 提高总预算后重新执行即可。预算会把这个标签已经记账的输入和输出一起计算，已经完成的窗口会复用结果，不会重复调用模型：

```powershell
& ".\.venv\Scripts\javmem.exe" extract `
  --library test `
  --recheck `
  --tag codex-session-l3 `
  --budget 200000 `
  --limit 8 `
  --summary "$data\codex-extract-summary.json"
```

续跑时重点看 `this_run`：`done` 应增加剩余窗口数，`cached` 或“存过的”应对应已经完成的窗口，`failed` 应为 0。

不要在命令行中写 API Key。使用当前 PowerShell 中已经配置好的模型地址、模型名和密钥即可。

## 7. 写入 SQLite 和本地 Embedding

确认 L3/L4 结果没有失败后执行：

```powershell
& ".\.venv\Scripts\javmem.exe" write `
  --library test `
  --recheck `
  --tag codex-session-embedding `
  --summary "$data\codex-write-summary.json" `
  --verbose
```

此步骤会使用当前已配置的本地 Embedding 服务。建议先确认本地 Embedding 服务可用，不要使用 `--fake-embeddings` 做真实准确率验证。

## 8. 可选：同步 Neo4j

如果需要验证图检索，在已经配置 Neo4j 密码的 PowerShell 会话中执行：

```powershell
$env:JAVMEM_GRAPH_TEST_NEO4J_URI = "bolt://127.0.0.1:7689"

& ".\.venv\Scripts\javmem.exe" graph init --library test
& ".\.venv\Scripts\javmem.exe" graph sync --library test --verbose
& ".\.venv\Scripts\javmem.exe" graph check --library test
```

不要把 `JAVMEM_GRAPH_TEST_NEO4J_PASSWORD` 的值粘贴到聊天或文档中。

## 9. 查询验证

使用 `codex-reviewer` 身份查询 `dev` 分区：

```powershell
& ".\.venv\Scripts\javmem.exe" query memory_search `
  '{\"query\":\"架构改造\",\"limit\":10}'

& ".\.venv\Scripts\javmem.exe" query raw_search `
  '{\"query\":\"Neo4j\",\"limit\":10}'
```

重点检查：

- 结果是否有原文证据和包号。
- `answered_from` 是否符合当前图连接状态。
- `degraded` 是否准确反映图或向量服务不可用。
- 查询结果是否只包含 `dev` 分区。
- 助手分析和系统提示词没有被当作业务事实写入。

## 10. 准确率分析边界

Codex 会话可以作为真实语料和流程验证数据，但不能直接作为金标准。助手回复可能包含推测、错误建议或已经过时的判断。

要评估事实、关系、别名和变化准确率，需要从会话中抽取候选事实后，由人工标记正确、错误、漏抽和误抽，再计算准确率和覆盖率。未经人工标注的会话数据只能说明系统流程已经运行，不能直接证明模型准确率提升。
