# Claude-GPT 协作台（claude-gpt-collab）

让 **Claude Code** 与 **OpenAI Codex CLI（GPT）** 在同一个可视化桌面面板上实现**双向协作**的编排工具：任意一方均可作为主导者发起协作、委派独立 git worktree 编写代码、发起结构化审查，并支持人类随时插话、暂停、切换模型或对分歧做选择题拍板。

---

## 这是什么 / 解决什么问题

同时使用 Claude Code 和 Codex CLI 开发同一个仓库时，常见做法是开两个终端来回复制粘贴上下文，容易出现文件互相覆盖、审查意见散乱、过程不可追溯以及无意义的“为了协作而协作”。

本项目提供一套以 **CLI 为统一协议入口、桌面/Web 面板为实时观测与介入界面** 的协作机制：

- **双向主导**：Claude Code（技能 `claude-gpt-collab`）和 Codex CLI（技能 `gpt-claude-collab`）均为主等公民，任意一方都可作为 `initiator` 启动会话并调用另一方。
- **显式模式门控（`decide`）**：在推进每个阶段前，主导者必须显式决策 `solo`（单干）/ `consult`（讨论）/ `delegate`（委派写代码）/ `review`（代码审查）并写明理由，避免无效往返。
- **Git Worktree 隔离委派**：独立子任务在隔离的 git worktree 与分支（`gpt/<短名>` 或 `claude/<短名>`）中执行；失败时保留现场不自动提交；完成后必须经审查、实际验证（`verify`）及用户确认才允许合并。
- **结构化审查分诊**：支持最多两轮交叉审查，审查清单逐条标记为「要修 / 已修 / 驳回 / 等用户决定」，并可追溯变更。
- **人类在环控制**：实时在面板中查看双方对话、Token 用量与验证结果摘要；支持随时暂停/继续、底部插话、热切换双方模型与推理强度，并在双方分歧时通过选择题直接拍板。
- **隐私脱敏与事件留痕**：内置 `collab/redact.py` 对输出中的私钥、Token 等敏感片段做脱敏，过程事件以 JSONL 持久化（支持重命名、归档与导出 Markdown）。

---

## 目录结构

| 目录 / 文件 | 说明 |
|---|---|
| `collab/` | 核心引擎：CLI（`cli.py`）、Claude/Codex 进程适配（`claude.py`, `codex.py`）、worktree 委派与验证（`execution.py`, `changes.py`, `gates.py`）、事件存储与导出（`events.py`, `store.py`, `export.py`）、脱敏（`redact.py`）、本地 Web 服务与 pywebview 桌面窗口（`server.py`, `app.py`） |
| `web/` | 实时三栏协作面板前端（会话列表、双方对话/审查清单/选择题主区、模型与用量详情栏） |
| `integrations/` | Claude Code 与 Codex CLI 两侧的技能定义（`SKILL.md`） |
| `docs/` | 双向调用接口规范与技能配置说明 |
| `tests/` | 单元与协议测试（覆盖双向调用、变更检测、脱敏、审查质量门等） |

---

## 快速开始

### 前置条件

- Python 3.11+（桌面独立窗口需安装 `pywebview`；纯浏览器模式无须 GUI 依赖）
- 本机已安装并登录 **Claude Code**（`claude`）与 **Codex CLI**（`codex`）
- 目标项目为 Git 仓库（用于 worktree 隔离委派）

### 启动面板

```bash
# 独立桌面窗口（Windows）
启动协作台.cmd

# 或在浏览器中打开
启动协作台.cmd browser
# 或直接运行模块
python -m collab panel
```

### 常用协作命令示例（以 Claude 主导为例）

```bash
python -m collab --actor claude start --initiator claude --user-request "<用户原话>" --cwd <目标项目路径> --title "<标题>" --task "<任务>" --panel
python -m collab --actor claude --session "<会话ID>" decide --mode consult --reason "核对接口边界"
python -m collab --actor claude --session "<会话ID>" say "<讨论内容>"
python -m collab --actor claude --session "<会话ID>" delegate --spec <任务说明.md> --name <分支短名>
python -m collab --actor claude --session "<会话ID>" review --branch gpt/<分支短名>
```

（将技能目录 `integrations/claude-gpt-collab` 与 `integrations/gpt-claude-collab` 按 `docs/双向调用与技能迁移说明.md` 配置到对应 CLI 的 skills 目录即可由 Agent 自动调用。）

### 运行测试

```bash
python -m unittest discover -s tests -v
```

---

## 客观说明与当前限制

- **依赖外部 CLI 订阅**：本工具不内置模型推理，需要本机已配置可正常执行的 `claude` 与 `codex` 命令行工具。
- **平台适配**：核心 Python 调度与浏览器面板逻辑通用；`启动协作台.cmd`、任务栏闪烁提醒及 `scripts/make_shortcut.py` 针对 Windows 做了专门适配。
- **显式授权原则**：协作台默认仅在用户明确要求双模型协作时触发，不会在普通单 Agent 任务中自动拉起另一方。
