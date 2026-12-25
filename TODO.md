# 待处理事项

- 原有 Codex 子进程读取路径在部分测试结束时出现 `ResourceWarning: unclosed file`。本次双向调用改动未顺手重构该资源释放路径；另行确认并处理 `collab/codex.py` 的管道关闭。
