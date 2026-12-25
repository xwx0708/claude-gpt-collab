# Claude-GPT 协作台

让 Claude Code 和 GPT（Codex CLI）双向协作：任意一方可主导并调用另一方，你在同一个面板上实时看着他们对话。**只有用户明确要求时才启用**。

- **只在有用时协作**：用户授权本次协作后，每个阶段由主导者决定"单干 / 讨论 / 委派 / 审查"并写明理由。
- **双方能写代码**：独立子任务在 git worktree 中完成，分支为 `gpt/<名字>` 或 `claude/<名字>`。失败保留现场、不自动提交；成功后通过审查、实际验证和用户确认才允许合并。Claude 被调用时只有文件工具，测试由主导者通过 verify 执行。
- **审查**：主导者可请另一方审查，技能要求最多两轮。清单逐条分诊为要修、已修、驳回或等用户决定。
- **你能插话**：在页面底部发消息、暂停/继续、切换两边的模型。遇到要你拍板的分歧，对话里会出现选择题，点一下就行。
- **过程记录**：GPT 的命令和 diff 不直接显示；实际验证可展开退出码和脱敏输出摘要。事件保存在 `sessions/<会话>/events.jsonl`，部分长输出会截断。

## 打开

双击桌面上的 **Claude-GPT 协作台**，会打开一个独立窗口（pywebview + 系统自带的 WebView2），有自己的任务栏图标，右键是协作台自己的菜单。再次双击只会把已打开的窗口调到前面。想用浏览器打开：

```bash
启动协作台.cmd browser
```

快捷方式丢了，或者换了图标之后，重新生成：

```bash
python scripts/make_shortcut.py
```

图标源文件是 `assets/app.svg`（GPT 设计的「双向对话」，候选稿在 `assets/icon-candidates/`）。改完 SVG 后重新生成 .ico：

```bash
python scripts/build_icon.py assets/app.svg
```

## 开始一次协作

Claude 使用 `claude-gpt-collab`，GPT／Codex 使用显式技能 `$gpt-claude-collab`。两边都必须等用户明确要求，例如“用协作台让另一方一起给 X 项目加 Y 功能”。窗口是面板，命令行是共同入口。

详细接口、限制和技能交接文字见 [双向调用与技能迁移说明](docs/双向调用与技能迁移说明.md)。技能维护版本在 `integrations/`。新 start 必须填写真实用户原话；后续命令使用明确的 actor 和 session，避免串会话。

- 每次使用都会新建一个对话。面板开着，会自动切到这个新对话；面板关着也照常记录，下次打开时所有对话都在，没看过的标"新"。
- GPT 模型：讨论计划、实时对话（以及委派写代码）用 **gpt-6.1-sol**，检查代码用 **gpt-6-astra**。审查单独开一个线程，之前的讨论会作为背景带过去。两个模型都可以在面板的 GPT 卡片里改。

## 页面上能做什么

| 位置 | 作用 |
|---|---|
| 左侧 | 所有协作会话，正在进行的会标出"协作者工作中"。顶部能搜索；右键一个会话可以重命名、导出为 Markdown、归档（归档只是收进底部的"已归档"，不删除） |
| 中间 | 左边是 Claude，右边是 GPT，中间是你和系统消息；还有审查清单和等你决定的选择题 |
| 右侧详情（Ctrl+I 收起） | 两边的模型、GPT 用量（tokens）、当前模式、验证结果 |
| 提醒 | 窗口不在前台时，协作者回复、等你决定、协作结束、协作者不可用会让任务栏图标闪烁，标题前显示未读数。右键菜单里可以关掉 |
| 顶部 Claude 下拉框 | Claude 主导时请求它在应用里换模型；GPT 主导时改变下一次 Claude 调用的模型 |
| GPT 卡片 | 分别设置讨论模型、审查模型和推理强度（列表来自 codex），下一次调用 GPT 时生效 |
| 暂停 / 继续 | 暂停后主导者会在下一个检查点停下等你 |
| 底部输入框 | 插话。主导者会在下一个检查点读到，并转给协作者 |

## 双方命令

以下以 Claude 主导为例。GPT 主导时 actor 和 initiator 改成 gpt，委派分支前缀改成 claude/。`--actor` 和 `--session` 放在子命令前；后续简写命令也应带这两个参数。

```
python -m collab --actor claude start --initiator claude --user-request "<用户要求协作的原话>" --cwd <项目> --title <标题> --task <任务> [--claude-model M] [--gpt-model M] [--gpt-review-model M] [--gpt-effort E] [--panel]
python -m collab --actor claude --session "<会话ID>" say "<消息>"
python -m collab --actor claude --session "<会话ID>" decide --mode solo|consult|delegate|review --reason <理由>
python -m collab --actor claude --session "<会话ID>" say "<消息>"            [--model M] [--effort E]
python -m collab --actor claude --session "<会话ID>" delegate --spec <文件> --name <短名>
python -m collab --actor claude --session "<会话ID>" review --paths <文件...> [--base REF] [--focus F] [--context-file F]
python -m collab --actor claude --session "<会话ID>" review --branch gpt/<短名>
python -m collab --actor claude --session "<会话ID>" note "<进展>"
python -m collab --actor claude --session "<会话ID>" verify "<命令>" [--branch gpt/<短名>] [--timeout 1800] [--detail D]
python -m collab --actor claude --session "<会话ID>" merge gpt/<短名>
python -m collab --actor claude --session "<会话ID>" triage <编号> --verdict fix|reject|user|fixed [--note 理由]
python -m collab --actor claude --session "<会话ID>" ask "<问题>" --option A --option B [--wait | --no-wait]
python -m collab --actor claude --session "<会话ID>" inbox [--wait]
python -m collab --actor claude --session "<会话ID>" claude-model <模型id>
python -m collab --actor claude --session "<会话ID>" status
python -m collab --actor claude --session "<会话ID>" end "<总结>"
```

## 计划确认、验证与合并

计划形成后，先让用户在面板确认；没有明确同意就调整计划，不开始实现：

```
python -m collab --actor claude --session "<会话ID>" ask "计划：<具体步骤和范围>。是否执行？" --option "按计划执行" --option "调整计划" --wait
```

`ask --wait` 持续等待直到回答（包括自由文字回答），不受 `--wait-max` 限制；Ctrl+C 可以中断等待。默认不带 `--wait` 时保留原来的有时限等待；`--no-wait` 只发问题。返回有答案不等于答案是同意，调用者必须读取回答。计划确认由主导 AI 发起；合并确认由 `merge` 自动发起。

`verify` 现在**实际执行**命令：默认在项目目录中运行，Windows 使用非交互 PowerShell，其他平台使用 `/bin/sh`；记录退出码、耗时、超时状态和脱敏输出摘要。退出码 0 才记为通过，超时或启动失败记为失败。`--result` 已移除，历史声明记录不能放行合并。命令需自行返回正确的测试退出码；复合命令不要吞掉前序失败。

委派分支成功提交后，使用：

```
python -m collab --actor claude --session "<会话ID>" review --branch gpt/<短名>
python -m collab --actor claude --session "<会话ID>" verify "<测试命令>" --branch gpt/<短名>
python -m collab --actor claude --session "<会话ID>" merge gpt/<短名>
```

分支审查和验证都在该提交的独立临时 worktree 中进行，处理的是**已提交内容**，不携带主工作区的未提交修改。测试依赖必须在新 worktree 可用；需要的构建或安装步骤应明确放入验证命令。验证期间修改源码或产生未忽略的新文件，会使本次结果不能用来放行合并。

`merge` 强制检查：

- 最新审查必须成功并有合法结构化清单，覆盖该分支全部改动。
- 所有累计审查问题已分诊为 `fixed` 或 `reject`；未分诊、`fix`、`user` 或复查失败均拒绝。用户回答后还需按决定完成修复/分诊。
- 最新一次实际验证通过，且开始于最新审查结束之后，绑定同一目标分支和双方提交。旧验证、随后失败的验证、其他分支验证均无效。
- 目标工作区干净，支持快进合并。若双方已分叉，先在待合并分支整理代码到目标 HEAD 之上，再重新审查和验证。
- 检查通过后自动在面板询问，持续等到用户回答；仅精确选择“确认合并”才继续。回答后重新检查代码和证据，变化则拒绝。

这些门槛适用于 `collab merge`，不会拦截用户在终端手动运行 Git。没有自动绕过开关。

新增事件在写入前递归脱敏，覆盖常见密钥前缀、Bearer/Basic、JWT、口令赋值、URL 密码和私钥块。脱敏是启发式过滤，可能误报或漏掉未知格式；不会回写清洗旧日志，也不会修改项目文件、原始 inbox 或审查材料。

## 结构

```
collab/store.py    会话目录：events.jsonl（事件流）、inbox.jsonl（你的插话）、state.json；跨进程加锁写入
collab/codex.py    调用 codex exec --json / resume，把事件流转成会话事件，识别订阅过期、额度用完等失败
collab/claude.py   调用 claude -p stream-json / resume，限制文件工具并检查最终状态
collab/changes.py  收集待审查的 diff（或非 git 目录下的文件内容）和审查提示词
collab/events.py   全部事件种类和各自的 meta 字段；新增事件先登记在这里
collab/cli.py      上面这些命令
collab/execution.py 实际运行验证命令、超时终止、输出摘要
collab/gates.py    具体提交的审查/验证工作区、快进合并条件
collab/redact.py   写入事件前的疑似密钥过滤
collab/server.py   本地查看器：页面 + SSE 实时推送 + 接收插话。只监听 127.0.0.1
collab/app.py      独立窗口：复用已在运行的查看器，否则在进程内启动一个；单实例
web/index.html     页面（shadcn/ui 风格；参考 Aceternity UI、React Bits 的动效）
scripts/           生成快捷方式、图标；capture_window.ps1 和 cdp_check.mjs 用来检查窗口画面
sessions/          每次协作一个目录（不进 git）
```

依赖：Python 3.12（查看器只用标准库；独立窗口需要 `pip install pywebview`）、Codex CLI、Claude Code CLI、git。分别使用本机 CLI 登录；审查逻辑位于仓库内，不依赖用户目录中的 skill 代码。Claude 适配器已用本机 2.1.302 验证，新旧 CLI 参数可能不同。

## 测试

```bash
python -m unittest discover -s tests -t .
node --test tests/test_frontend.cjs
```
