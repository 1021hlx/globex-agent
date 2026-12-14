# 读本格式与命令

以本 Skill 的目录为基准定位 `scripts/tutor.py` 和 `assets/`，从目标仓库根目录运行。用 Python 3.10+ 和已有的 PyYAML、markdown-it-py、Pygments。缺依赖时在隔离环境安装 scripts/requirements.txt，避免改业务依赖。

```text
python <Skill目录>/scripts/tutor.py init source-study/<项目名> --title "项目显示名"
python <Skill目录>/scripts/tutor.py check source-study/<项目名> --root .
python <Skill目录>/scripts/tutor.py serve source-study/<项目名> --port 8765
```

init 只建立新目录，不会分析仓库。由导师阅读真实源码后撰写各篇。check 核对引用、行号、代码内容和步骤目标，失败时查看源码差异，禁止静默替换历史证据。serve 仅读取读本快照。打开 http://127.0.0.1:8765/ ，Ctrl+C 停止。可并行用不同端口打开不同项目。更新课程后刷新。

## 目录约定

- README.md 首行是一级标题，用于项目名。写入版本、范围、入口和未验证条件。
- ROADMAP.md 按知识依赖分组并链接课程。GLOSSARY.md 按列表写术语，首个行内代码用术语原文，精读解释中相同的行内代码获得悬浮说明。
- LABS.md 写出可复制命令、实验预期和边界。labs/ 存独立的实验实现与测试。
- PROGRESS.md 的 reader 注释区由网页更新，导师记录写在注释区外。NOTES.md 和 QUESTIONS.md 可由网站追加，需保留用户文本。个人记录默认忽略提交。
- lessons/ 下用等宽数字命名，例如 01.md。课间链接用 02.md，目录链接用 lessons/02.md。所有课程共享同一套网站资源。
- 用 Markdown 的表格、列表和代码块讲解。站内支持七个索引文档与课程之间的链接，静态图可用文本图。网页不执行 Markdown 内的 HTML、脚本、图片或 Mermaid。

## 单课样例

下面是格式示意。源文件、行数、语言、摘要和问题都要按实际项目替换。步骤每项为名称、说明、示例变量、目标课号，支持 2 至 6 步，字符串加引号。题目选项从 0 开始计数。源码链接文字为仓库相对路径，目标以本课文件为基准。代码围栏必须逐行匹配，包括缩进。保留源码精读、逐行理解和后续至少一个二级标题。

~~~~markdown
---
group: 入口与分支
minutes: 6
steps:
  - ["读取参数", "传入一个整数。", "n = 3", "01"]
  - ["返回结果", "加一后返回。", "result = 4", "01"]
quiz:
  question: "输入 3 得到什么？"
  options: ["3", "4"]
  answer: 1
  why: "返回表达式是 n + 1。"
---
# 函数的返回值

跟踪一个整数的变化。

## 源码精读

[demo.py](../../../demo.py#L1-L2)

```python
def plus_one(n):
    return n + 1
```

## 逐行理解

**第 2 行** 观察返回表达式。

## 设计与练习

预测传入字符串时会发生什么，尝试编写测试。

---

[学习路线](../ROADMAP.md)
~~~~
