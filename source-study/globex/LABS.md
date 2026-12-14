# 实验室

在项目根目录打开 PowerShell。每次实验先预测触发点，运行后对照输出。脚本位于 `source-study/globex/labs/replay.py`，只用合成数据，不读取业务数据库、不发起模型调用。

## 实验一　判断是否真的重复

```powershell
.venv/Scripts/python.exe -m source-study.globex.labs.replay
```

先看指纹断言，再看四次回放。每行显示合成输入、简化实现的历史和计数，以及真实检测器是否提示。两种实现出现分歧会抛出异常。

| 输入情境 | 预期观察 |
| --- | --- |
| A B A B A，窗口 6 | 第五次调用提示 |
| 同一序列，窗口 4 | 旧 A 被挤出，无提示 |
| 同一商品返回 5、5、4、5 | 最后一次从 1 开始 |
| 两个会话各查两次，清理 x 再各查一次 | 只有 y 提示 |

## 实验二　自己设计一组反例

输入格式为 会话:商品:整数库存，清理用 x:reset:0。复制下面这行，把窗口改成 3，把 B 改成 A，分别预测结果。回看[第 05 课](lessons/05.md)。

```powershell
.venv/Scripts/python.exe -m source-study.globex.labs.replay --window 4 x:A:5 x:B:8 x:A:5 x:A:5
```

## 实验三　从零复现

在临时副本里重新写 `MiniWindow.add`。先实现单商品计数，再补不同商品穿插、库存变动和分会话清理。完成后用实验一的四组样例对照。简化版只支持成功状态和整数库存，直接保存合成值。真实版本还比较状态和结构化内容。

```powershell
.venv/Scripts/python.exe -m pytest -q tests/test_harness_guards.py::TestLoopDetector
```

最后写下一个简化版无法覆盖的边界，以及为什么不能从这组实验推断真实模型会减少多少次调用。
