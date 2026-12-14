"""实验数据只包含合成标签与整数。请从仓库根目录用 -m 运行。"""
import argparse
from collections import defaultdict, deque

from app.application.harness.loop_detector import LoopDetector, _fingerprint


class MiniWindow:
    """仅用于整数库存案例，保留可观察的明文值，便于单步调试。"""

    def __init__(self, size):
        self.rows = defaultdict(lambda: deque(maxlen=size))

    def add(self, session, sku, stock):
        rows = self.rows[session]
        rows.append((sku, stock))
        count = 0
        for key, value in reversed(rows):
            if key == sku:
                if value != stock:
                    break
                count += 1
        return count


def replay(samples, size=6):
    model = MiniWindow(size)
    real = LoopDetector(window=size, repeat_threshold=3)
    flags = []
    for sample in samples:
        session, sku, stock = sample.split(":")
        if sku == "reset":
            model.rows.pop(session, None)
            real.reset(session)
            print(session, "reset")
            continue
        count = model.add(session, sku, int(stock))
        hint = real.observe(session, "lookup", {"sku": sku}, {"stock": int(stock)}, "success")
        print(sample, "history =", list(model.rows[session]), "count =", count, "hint =", bool(hint))
        if bool(hint) != (count >= 3):
            raise AssertionError("示例与真实检测器行为不同，请核对实现")
        flags.append(bool(hint))
    return flags


def examples():
    assert _fingerprint('{"a":1,"b":2}') == _fingerprint('{"b":2, "a":1}')
    assert _fingerprint([1, 2]) != _fingerprint([2, 1])
    print("JSON order and list order OK")
    alternating = "x:A:5 x:B:8 x:A:5 x:B:8 x:A:5".split()
    assert replay(alternating) == [False] * 4 + [True]
    assert not any(replay(alternating, 4))
    assert not any(replay("x:A:5 x:A:5 x:A:4 x:A:5".split()))
    assert replay("x:A:5 y:A:5 x:A:5 y:A:5 x:reset:0 x:A:5 y:A:5".split()) == [False] * 5 + [True]
    print("PASS 4 replays · mini vs Globex")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("samples", nargs="*", help="会话:商品:库存 或 会话:reset:0")
    parser.add_argument("--window", type=int, default=6)
    args = parser.parse_args()
    if args.samples:
        replay(args.samples, args.window)
    else:
        examples()
