# 源码研习室

本目录放学习材料和实验，网站与导师规则都在 [项目 Skill](../.agents/skills/project-source-tutor/SKILL.md)。[第一卷](globex/README.md) 用 Globex 的工具调用路径演示从装配到验证的完整读法。

## 打开网站

Windows 双击 [start.cmd](start.cmd) 启动并打开浏览器。已有服务时直接访问 [本机学习站](http://127.0.0.1:8765/)。关闭启动终端或按 Ctrl+C 停止。以下命令从仓库根目录运行，适合手动校验和切换端口。

```powershell
.venv/Scripts/python.exe .agents/skills/project-source-tutor/scripts/tutor.py check source-study/globex
.venv/Scripts/python.exe .agents/skills/project-source-tutor/scripts/tutor.py serve source-study/globex --port 8765
```

依赖 Python 3.10+、PyYAML、markdown-it-py 和 Pygments。当前项目的 .venv 已有这些包。其他环境可在独立虚拟环境中使用 [依赖清单](../.agents/skills/project-source-tutor/scripts/requirements.txt)。

按 Ctrl+K 搜索函数、课程或笔记。点击源码框的文件名可复制路径和起始行号，在编辑器使用快速打开。点击右侧按钮可复制代码或放大。浏览器不会执行课程中的命令。阅读记录、笔记、疑问保存于读本内三个本地 Markdown 文件。更换电脑请另行备份这些文件。主题偏好保存在浏览器。

## 继续学习或增加一本书

在 Codex 中输入 `$project-source-tutor 继续学习 source-study/globex，先回答上次的疑问。` 若当前会话未列出新 Skill，可直接指定文件路径。阅读记录与导师记录分别维护，避免让浏览器覆盖导师反馈。

学习其他项目时，提供仓库路径、目标和关注模块，让导师按[读本规范](../.agents/skills/project-source-tutor/references/book.md)在独立目录建立读本，指定新目录启动。使用本地 Skill 需要保持完整目录结构。课程正文、步骤、源码快照和自测题都从 Markdown 读取。源码更新后由导师核对差异再同步课程。

## 本地验证

```powershell
.venv/Scripts/python.exe -m pytest -q source-study/tests/test_reader.py
.venv/Scripts/python.exe source-study/tests/browser.py .cache/reader-browser
```

浏览器回归另需 websocket-client 和 Chrome，可在输出目录之后传入浏览器可执行文件路径。测试使用临时读本和独立浏览器配置。
