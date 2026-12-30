# AI Prompt 与问题解决记录

## 开发需求摘要

以下是本项目的开发任务整理，保留实现和验收约束。

> 从零实现一个最小可用 Agent，不使用现有 Agent 框架编排主循环。由 LLM 根据工具 schema 自主决定直接答复、调用工具或根据结果继续。实现计算、搜索、天气和待办。隔离同一用户不同窗口的历史和待办，支持重启续聊、纯对话追问与工具追问。限制步数，压缩历史，提供异常处理、trace、测试、中文 README、运行时讲解及问题记录。

## 实际发给模型的 Prompt

完整固定指令保存在 [context.PROMPT](../sxg_agent/context.py)。末尾动态追加工具 schema。可以直接打印当前版本的完整系统提示，避免文档副本与注册表不一致。

```sh
uv run python -c "from sxg_agent.context import PROMPT; from sxg_agent.protocol import encode; from sxg_agent.tools import builtins; print(PROMPT + encode(builtins().schemas()))"
```

每次只允许一个动作，调用和最终回复分别使用下面两种格式。

```json
{"action":"call","name":"todo","arguments":{"action":"add","text":"带伞"},"summary":"用户要求记录雨天提醒"}
```

```json
{"action":"final","answer":"已记录带伞。","summary":"添加成功"}
```

可选 summary 用一句面向用户的依据解释动作。调试时结合具体调用与返回值判断是否合理。系统提示要求把 memory 和 observation 视为数据。若接入外部检索，还需在执行层限制权限，不能依赖提示词阻止所有恶意指令。

## 人工验收 Prompt

建议使用空的测试库，开启 `--trace`。模拟天气数据固定，可检查条件分支。

| 窗口 | 输入 | 应观察到的行为 |
| --- | --- | --- |
| A/1 | 查北京天气，只有下雨才添加待办带伞。 | weather → todo.add → final，明确天气为模拟 |
| A/2 | 我完成了数据迁移，查周报模板，写一份周报，记待办核对数据。 | search 和 todo.add，两窗口任务不同 |
| A/2 | 用一句话改写刚才的周报。 | 利用上一轮答案，保留数据迁移事实 |
| A/1 | 刚才的温度乘二是多少？ | 调用 calculator，结果 36 |
| A/1 | 查上海天气，只有下雨才记一条待办买雨鞋。 | 上海模拟天气为晴，应跳过添加 |
| A/1 | 列出当前窗口的待办。 | 只有带伞 |
| A/2 | 把第一条待办标为完成。 | 仅核对数据被完成 |
| B/1 | 这里有什么待办？ | 空列表 |

## 问题与处置

| 问题 | 处理方式 | 如何验证 |
| --- | --- | --- |
| 模型可能输出无效文本、未知工具或错误参数 | 区分协议错误与工具错误，两者都回到有上限的循环 | test_corrections_share_budget |
| 只存最终回答会丢失追问所需数值 | 近期问答同时保留工具证据 | test_weather_conditional_todo_and_calculation |
| 工具先添加再完成，旧记录可能被可变对象引用改写 | 执行后冻结 JSON 快照 | test_immutable_observations |
| 同用户不同窗口、不同用户同名窗口可能串数据 | SQLite 联合主键，工具仅获得当前窗口快照 | test_window_user_and_restart_isolation |
| 两个终端先后提交旧快照 | 提交时检查版本，拒绝过期写入 | test_concurrent_commit |
| 模型在待办添加后超时或陷入循环 | 仅在 final 时一并提交 | test_model_error_rolls_back、test_limit_rolls_back |
| 历史增长导致提示过长 | 最近问答、旧摘录和总字符预算分层限制，待办独立保存 | test_context_budget、test_memory_recall_expiration_and_durable_todo |
| 开发环境没有模型密钥，无法直接验证真实模型选工具的质量 | 离线回放验证运行时，本机 HTTP 服务验证网络协议，另设可选真实模型测试 | test_cli_round_trip、test_live_tool_and_followup |

测试入口和环境变量见 [README](../README.md)。预设回放和模拟 HTTP 服务只能验证代码路径。真实模型的工具选择、条件判断和回答质量需要另做验收。
