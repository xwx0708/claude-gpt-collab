"""A session as a Markdown record: the conversation, decisions, choices, review checklist and summary.

Unlike the panel this keeps message text whole (code included): it is the record you send to someone.
GPT's process (commands, file edits, reasoning) is summed up, not listed.
"""
from . import store

NAMES = {"claude": "Claude", "gpt": "GPT", "user": "你"}
VERDICTS = {"fix": "要修", "fixed": "已修", "reject": "驳回", "user": "等用户定"}
RESULTS = {"pass": "通过", "fail": "失败", "skipped": "跳过"}


def to_markdown(sid):
    st = store.load_state(sid)
    events, _ = store.read_events(sid)
    lines = [f"# {st['title']}", ""]
    lines += [f"- 时间：{(st.get('created') or '').replace('T', ' ')}",
              f"- 项目：{st.get('cwd')}"]
    lines.append(f"- 主导者：{NAMES[store.leader(st)]}；协作者：{NAMES[store.peer(st)]}")
    if st.get("task"):
        lines.append(f"- 任务：{st['task']}")
    lines.append(f"- 模型：Claude {st.get('claude_model') or '未记录'}；GPT 讨论 {st.get('gpt_model') or '默认'}，"
                 f"审查 {st.get('gpt_review_model') or '默认'}")
    commands = sum(1 for e in events if e["kind"] == "gpt_command")
    if commands:
        lines.append(f"- GPT 共运行 {commands} 条命令（明细见 events.jsonl）")
    lines.append("")
    triage = {}
    for e in events:
        if e["kind"] == "triage":
            triage[e["meta"]["finding"]] = e
    for e in events:
        m, who, k, text = e.get("meta") or {}, e["who"], e["kind"], e["text"]
        when = e["ts"][11:16]
        if k == "message" and who in NAMES:
            model = f"（{m['model']}）" if m.get("model") else ""
            lines += [f"### {NAMES[who]}{model} {when}", "", text, ""]
        elif k == "decision":
            lines += [f"**决策：{m.get('label') or m.get('mode')}**：{text}", ""]
        elif k == "delegate":
            lines += [f"### {NAMES.get(who, who)} {when}", "", f"把子任务「{m.get('name')}」交给 {NAMES.get(m.get('to', 'gpt'), 'GPT')}，分支 `{m.get('branch')}`。", "",
                      "<details><summary>任务规格</summary>", "", text, "", "</details>", ""]
        elif k == "review_request":
            lines += [f"### {NAMES.get(who, who)} {when}", "", text + (f"（重点：{m['focus']}）" if m.get("focus") else ""), ""]
        elif k == "review_findings":
            lines += [f"**{NAMES.get(who, who)} 审查清单（第 {m.get('round')} 轮）**", ""]
            for f in m.get("items") or []:
                where = f["file"] + (f":{f['line']}" if f.get("line") else "")
                t = triage.get(f["id"])
                status = VERDICTS.get(t["meta"]["verdict"], "") + (f"：{t['text']}" if t and t["text"] else "") if t else "未处理"
                lines.append(f"- {f['id']} [{f['severity']}] {f['title']}（{where}）— {status}")
            for r in m.get("recheck") or []:
                lines.append(f"- 复查 {r['id']}：{'通过' if r['ok'] else '未通过'} {r.get('note', '')}")
            lines.append("")
        elif k == "question":
            lines += [f"**请用户决定**：{text}（选项：{' / '.join(m.get('options') or [])}）", ""]
        elif k == "answer":
            lines += [f"**你的选择**：{text}", ""]
        elif k == "verify":
            lines += [f"- 验证{RESULTS.get(m.get('result'), m.get('result'))}：`{text}` {m.get('detail') or ''}".rstrip(), ""]
            if m.get("executed"):
                lines += [f"  退出码：{m.get('exit_code')}；耗时：{m.get('duration_s')} 秒；超时：{m.get('timed_out')}", ""]
                if m.get("output"):
                    lines += ["<details><summary>脱敏输出摘要</summary>", "", *["> " + l for l in m["output"].splitlines()], "", "</details>", ""]
        elif k == "note":
            lines += [f"> {text}", ""]
        elif k == "diff":
            lines += [f"协作者的改动（{m.get('branch')}）：", "", "```", text, "```", ""]
        elif k in ("gpt_unavailable", "peer_unavailable", "warning", "delegate_failed", "merge_refused"):
            lines += [f"> ⚠ {text}", ""]
        elif k == "merge":
            lines += [f"**合并**：{text}（{(m.get('scope') or {}).get('branch')} → {(m.get('scope') or {}).get('target_sha')}）", ""]
        elif k == "summary":
            lines += ["## 总结", "", text, ""]
    return "\n".join(lines).rstrip() + "\n"
