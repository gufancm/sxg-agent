# sxg-agent

用 Python 写一个能连续对话、调用工具、切换窗口的最小 Agent。主循环在 [Agent.chat](sxg_agent/runtime.py)，唯一的直接运行依赖是 `jsonschema`。模型决定下一步，Python 负责验证、执行和持久化。

[逐步读懂 Runtime](docs/runtime.md) · [AI Prompt 与问题记录](docs/prompts-and-issues.md) · [测试用例](tests/)

## 先跑一次

在仓库根目录使用 Python 3.11+。有 uv 时执行以下命令，第一次需要下载依赖。

```sh
uv sync --locked
uv run python -m sxg_agent --demo --trace
uv run python -m unittest discover -s tests -v
```

也可以在已激活的虚拟环境里用 pip。

```sh
python -m pip install "jsonschema>=4.23,<5"
python -m sxg_agent --demo --trace
python -m unittest discover -s tests -v
```

`--demo` 使用临时 SQLite 库和预设的模型响应，只演示固定对话。解析、参数检查、工具调用和状态保存都会实际执行。可以看到 A/1 先查北京模拟天气再记录“带伞”，A/2 查周报模板并记录“补测试”。最后两个窗口分别读取自己的待办。

## 接入模型

常规模式向兼容 Chat Completions 的服务发送 `messages`。选择能按指令输出 JSON 的聊天模型。下面使用 PowerShell，替换模型名，密钥从终端输入。

```powershell
$env:SXG_MODEL = "你的模型名"
$env:SXG_API_KEY = [Net.NetworkCredential]::new("", (Read-Host "API Key" -AsSecureString)).Password
# 使用其他服务时设置，包含版本前缀，末尾无需加 /chat/completions
# $env:SXG_BASE_URL = "http://127.0.0.1:8000/v1"
uv run python -m sxg_agent --user A --window 1 --trace
```

默认基址为 `https://api.openai.com/v1`。自建服务无需认证时可省去密钥，切换服务前清除原有的 `SXG_API_KEY`。服务会收到该窗口被召回的内容，请只使用可信的地址。程序直接读取环境变量，不自动加载 .env。

试着依次输入以下内容，也可以开两个终端，分别指定 `--window 1` 和 `--window 2`。

```text
查北京天气，如果下雨就记一条待办“带伞”。
/switch 2
搜索“周报”模板。我这周做完了登录功能，请写一份周报并记待办“补测试”。
把刚才的周报压缩成一句话。
/switch 1
刚才的气温加 5 是多少？列出当前待办。
/sessions
/quit
```

退出后再打开同一个数据库，用同一组标识继续。单次请求示例为 `uv run python -m sxg_agent --user A --window 2 -m "列出我的待办"`。默认路径 `.sxg/sessions.sqlite3` 相对于当前目录，可以通过 `--db` 传绝对路径。首次成功回复后，窗口才会出现在 `/sessions` 中。

## 系统设计

```mermaid
flowchart TD
    A[接收用户输入] --> B[按用户和窗口加载 SQLite 快照]
    B --> C[组装上下文和工具 Schema]
    C --> D[模型生成一条 JSON 决策]
    D --> E{解析动作}
    E -->|call| F[查注册表并校验参数]
    F --> G[执行工具或生成错误结果]
    G --> H[把结果放回本轮上下文]
    E -->|格式有误| H
    H --> I{还有步数吗}
    I -->|有| C
    I -->|无| J[丢弃未提交状态并报错]
    E -->|final| K[压缩历史并按版本提交]
    K --> L[回复用户]
```

| 模块 | 作用 |
| --- | --- |
| [runtime.py](sxg_agent/runtime.py) | 循环、重试预算、工具执行记录、提交时机 |
| [protocol.py](sxg_agent/protocol.py) | HTTP 适配器和严格的 JSON 决策解析 |
| [tools.py](sxg_agent/tools.py) | 注册名称、描述、参数 schema 和 Python 函数。相同 schema 同时用于提示与校验 |
| [memory.py](sxg_agent/memory.py) | 以 `(user, window)` 为联合主键，版本检查防止并发覆盖 |
| [context.py](sxg_agent/context.py) | 系统提示、按需召回、字符预算、历史压缩 |

工具清单如下。

| 工具 | 参数示例 | 行为 |
| --- | --- | --- |
| calculator | `{"expression":"(18+5)*2"}` | 仅遍历允许的算术 AST 节点，支持括号及加减乘除取余 |
| search | `{"query":"周报"}` | 模拟资料库子串匹配，含周报、雨天和验收资料 |
| weather | `{"city":"北京"}` | 固定模拟天气，支持北京、上海、杭州 |
| todo | `{"action":"add","text":"带伞"}`、`{"action":"list"}`、`{"action":"complete","id":1}` | 本窗口内增、查、完成，未完成同名项去重，最多 20 条含已完成 |

## Memory 在何时召回，放在哪里

每次用户输入先从数据库读取本窗口的快照。**每一步模型调用前**，程序用这份快照和本轮新增的工具结果重建 messages。按以下顺序发送。

1. `system` 放固定指令、JSON 协议和工具 schema。用户数据不进入系统提示。
2. 较早的问答以 `user` 角色下的 `memory` 数组放在历史前。最多 8 条，每条截取问题、工具事实和答案。可能丢失细节。
3. 最近最多 4 轮按时间排列，保留问题、可容纳的工具记录和最终答案。纯对话追问依赖前文，工具追问还能引用当时的参数和数值。
4. 最后放当前用户原话、本轮所有调用和 observation，必要时追加协议纠错提示。决策摘要仅供可选 trace 使用。

每轮结束时，将超出 4 轮的历史压缩成摘录，删除超过 8 条的最旧摘录。待办独立持久化，历史过期后依然可通过 `todo.list` 取回。用户本次消息限 2,000 字，模型调用默认最多 6 步（含最终回复和纠错），可用 `--max-steps` 调整。总预算按所有 message 的 content 合计 16,000 字符估算。优先保留系统提示和当前任务，再从近到远选历史，最后放摘录。字符数与模型 token 数并不等价。

## 测试与可观测性

- [运行时测试](tests/test_runtime.py) 检查实际传给模型的消息、跨用户和窗口隔离、重启、压缩、错误修复、冲突和回滚。
- [工具测试](tests/test_tools.py) 检查 schema、重复注册、异常、模拟数据和算式边界。
- [HTTP 测试](tests/test_http.py) 启动本机模拟服务，通过 CLI 子进程验证请求、工具结果回传、持久化，并覆盖 401 和超时。默认不访问外部模型。
- 真实模型验收需先配置服务，再在 PowerShell 设置 `$env:SXG_LIVE="1"` 并运行测试命令。它会实际调用模型计算 37×19，再追问加 8，检查两次答案与工具事件，可能产生费用。用完可执行 `Remove-Item Env:SXG_LIVE`。
- `--trace` 将 JSON 行写到 stderr，记录运行编号、步数、工具名、耗时、成功标记和可选决策摘要。摘要可能包含会话信息，分享日志前请检查。看到 `committed` 才表示本轮 SQLite 保存成功。

这是本地学习项目。窗口标识由调用方提供，没有登录鉴权。SQLite 保存明文会话，项目已忽略默认库和日志。接入多人服务时应由服务端验证身份后分配窗口权限。模型仍可能选错工具或生成错误答案，可用 trace 和工具结果核查。
