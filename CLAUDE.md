# 改协作台时的规矩

- 一次只做一步，单独提交。提交前跑 `python -m unittest discover -s tests -t .`，全绿才提交。
- `collab/gates.py`、`collab/redact.py` 和 `tests/test_quality.py` 不许改：门槛逻辑和打门槛漏洞的测试是这个项目最值钱的部分。
- 验证预算：改完跑一次测试就够。不建备份、快照、额外的检查脚本；git 就是备份。
- 不改 `events.jsonl` 的格式：已有的日志必须照常能读。新增一种事件先登记进 `collab/events.py`。
- 不动 `web/index.html`（按 start 事件里的角色表排版那一步除外）：七万字的前端没有测试兜底。
- 发现可疑的 bug 记在 `TODO.md`，不在重构提交里顺手修。
- 仓库里不依赖 `~/.claude/skills` 下的任何东西；测试要能在没装 skill 的机器上跑。
