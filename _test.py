# -*- coding: utf-8 -*-
"""围棋对战 —— 测试

大部分是引擎和解析的单元测试（不花钱、可以测得狠），
最后只有两项真的调 AI（验证模型到底能不能给出一个能被解析的坐标）。
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
PORT = 8093
ROOT = "http://127.0.0.1:%d" % PORT

PASS = [0]
FAIL = []


def ok(name, cond, extra=""):
    if cond:
        PASS[0] += 1
        print("  [通过] " + name)
    else:
        FAIL.append(name)
        print("  [失败] " + name + ("  " + str(extra) if extra else ""))


# ==========================================================================
def engine_tests(gb):
    print("\n[1] 引擎：提子")
    g = gb.Go(9, 10, 400)
    gb.CFG["ai_hints"] = False
    g.place(2, 2, 2)                 # 白一颗
    for p in ((1, 2), (2, 1), (3, 2)):
        g.place(p[0], p[1], 1)
    pts, libs = g.group(2, 2)
    ok("白单子被围成只剩 1 口气", len(pts) == 1 and len(libs) == 1, libs)
    ok("这口气就是 2,3", libs == {(2, 3)}, libs)
    good, why, taken = g.place(2, 3, 1)
    ok("黑下在最后一口气上", good, why)
    ok("提掉了那个白子", taken == [(2, 2)], taken)
    ok("黑方吃子数变成 1", g.caps[1] == 1, g.caps)
    ok("棋盘上那个点空了", g.g[2][2] == 0)

    print("\n[2] 引擎：整块提")
    g = gb.Go(9, 10, 400)
    g.place(3, 3, 2); g.place(3, 4, 2); g.place(3, 5, 2)   # 白三连
    for p in ((2, 3), (2, 4), (2, 5), (4, 3), (4, 4), (4, 5), (3, 2)):
        g.place(p[0], p[1], 1)
    pts, libs = g.group(3, 4)
    ok("白三连被围成一整块", len(pts) == 3, len(pts))
    ok("只剩 (3,6) 一口气", libs == {(3, 6)}, libs)
    good, why, taken = g.place(3, 6, 1)
    ok("黑下在最后一口气上", good, why)
    ok("一次提掉 3 子", len(taken) == 3, taken)
    ok("吃子数累加到 3", g.caps[1] == 3, g.caps[1])

    print("\n[3] 引擎：不许自杀")
    g = gb.Go(9, 10, 400)
    g.place(2, 1, 1); g.place(1, 2, 1)
    good, why, _t = g.place(1, 1, 2)
    ok("角上自杀被拒", not good, why)
    ok("拒绝的理由说清楚了", "自杀" in why, why)
    ok("棋盘没有被改动（1,1 还是空的）", g.g[1][1] == 0)
    ok("试算也会被拒（dry 一致）", g.place(1, 1, 2, dry=True)[0] is False)

    print("\n[3b] 引擎：边和角上的棋也能提（这条是回归测试）")
    g = gb.Go(9, 10, 400)
    g.place(1, 1, 2)
    g.place(2, 1, 1)
    pts, libs = g.group(1, 1)
    ok("角上的单子只剩 1 口气「(1,2)」", libs == {(1, 2)}, libs)
    ok("角上的子不会被算成「棋盘外还有气」", len(libs) == 1, libs)
    good, why, taken = g.place(1, 2, 1)
    ok("角上能提子", good and taken == [(1, 1)], (good, why, taken))
    g = gb.Go(9, 10, 400)
    g.place(5, 1, 2)
    for p in ((4, 1), (6, 1), (5, 2)):
        g.place(p[0], p[1], 1)
    ok("边上的单子也能提", g.caps[1] == 1, g.caps)
    g = gb.Go(9, 10, 400)
    g.place(9, 9, 2)
    g.place(8, 9, 1); g.place(9, 8, 1)
    ok("右下角也提得掉", g.caps[1] == 1, g.caps)

    print("\n[4] 引擎：打劫")
    g = gb.Go(9, 10, 400)
    for p in ((3, 2), (2, 3), (4, 3)):
        g.place(p[0], p[1], 1)
    for p in ((3, 3), (2, 4), (4, 4), (3, 5)):
        g.place(p[0], p[1], 2)
    good, why, taken = g.place(3, 4, 1)
    ok("黑提掉劫争那颗白子", good and taken == [(3, 3)], (good, why, taken))
    ok("引擎记下了禁着点", g.ko == (3, 3), g.ko)
    good2, why2, _t = g.place(3, 3, 2)
    ok("白不能马上提回来", not good2, why2)
    ok("拒绝理由提到打劫", "打劫" in why2, why2)
    g.place(6, 6, 2)
    ok("别处走一手之后禁着点解除了", g.ko is None, g.ko)

    print("\n[5] 引擎：提示（可选功能）")
    g = gb.Go(9, 10, 400)
    g.place(4, 4, 2)
    for p in ((3, 4), (4, 3), (5, 4)):
        g.place(p[0], p[1], 1)
    h = gb.hints(g, 1)
    ok("提示里指出了能吃的位置", "4,5" in h, h)
    ok("提示里说了「能整块吃掉」", "吃" in h, h)

    print("\n[6] 引擎：记录格式")
    g = gb.Go(9, 10, 400)
    rec = gb.move_record(g)
    ok("空棋盘有说明", "第一手" in rec, rec)
    g.place(2, 2, 2)
    g.place(1, 2, 1); g.place(2, 1, 1); g.place(3, 2, 1)
    g.place(2, 3, 1)          # 提子
    rec = gb.move_record(g)
    ok("记录里有手数", "1.白2,2" in rec, rec)
    ok("记录里有黑棋的着法", "2.黑1,2" in rec, rec)
    ok("记录里标出了提子", "提2,2" in rec, rec)
    ok("记录是多行紧凑格式", rec.count("\n") <= 2, rec.count("\n"))

    print("\n[7] 引擎：兜底落子")
    g = gb.Go(9, 10, 400)
    g.place(4, 4, 2)
    for p in ((3, 4), (4, 3), (5, 4)):
        g.place(p[0], p[1], 1)
    mv = g.fallback(1)
    ok("兜底优先选择能提子的点", mv == (4, 5), mv)

    print("\n[8] 引擎：胜负判定")
    g = gb.Go(9, 10, 400)
    ok("刚开始没结束", g.over() is None)
    g.caps[1] = 10
    ok("黑吃满 10 子，黑赢", g.over() == 1, g.over())
    g = gb.Go(9, 10, 4)
    for i in range(4):
        g.place(1 + i, 1, 1)
    ok("手数到上限就收官", g.over() is not None, g.over())
    g = gb.Go(9, 10, 400)
    g.do_pass(1); g.do_pass(2)
    ok("连续两次 pass 也算收官", g.over() is not None, g.over())

    print("\n[9] 引擎：100×100 能跑")
    t0 = time.time()
    g = gb.Go(100, 30, 400)
    ok("能建 100×100 的盘", g.n == 100)
    for i in range(60):
        g.place(30 + (i % 5), 40 + (i // 5), 1 if i % 2 == 0 else 2)
    mv = g.fallback(1)
    dt = time.time() - t0
    ok("100×100 上兜底能算出点", mv is not None, mv)
    ok("100×100 这一步耗时可以接受（%.2fs）" % dt, dt < 8, dt)
    ok("100×100 的 grid 字符串长度对", len(g.grid_string()) == 10000)
    ok("dump 能序列化", isinstance(json.dumps(g.dump()), str))

    print("\n[10] 解析回复（模型回什么都得读懂）")
    cases = [
        ("4,3 | 这里能断开你", (4, 3), False),
        ("4，3", (4, 3), False),
        ("我觉得应该下在 5,6 比较好", (5, 6), False),
        ("7,8 | 吃你一手", (7, 8), False),
        ("D4 | 好棋", (4, 4), False),
        ("A1 | 占角", (1, 1), False),
        ("H3 | 拆边", (8, 3), False),
        ("列3行5 | 补断", (3, 5), False),
        ("第2列第7行 | 挡", (2, 7), False),
        ("3行5列 | 反着说也懂", (5, 3), False),
        ("(6,2) | 带括号", (6, 2), False),
    ]
    for text, want, _ in cases:
        pos, reason, is_pass = gb.parse_move(text, 9)
        ok("读懂 %r" % text[:18], (pos == want and not is_pass),
           "得到 %s" % (pos,))
    pos, _r, is_pass = gb.parse_move("pass", 9)
    ok("读懂 pass", pos is None and is_pass)
    pos, _r, is_pass = gb.parse_move("我认输了", 9)
    ok("认得「认输了」", pos is None and is_pass)
    pos, _r, _p = gb.parse_move("我不知道该下哪儿", 9)
    ok("胡言乱语时返回空（不瞎猜）", pos is None)
    pos, reason, _p = gb.parse_move("4,3 | 这里能断开你，因为你的棋形太薄了", 9)
    ok("理由被抠出来了且截断", reason.startswith("这里能断开你") and len(reason) <= 40,
       reason)

    print("\n[11] 非法走法会被引擎识别出来")
    g = gb.Go(9, 10, 400)
    g.place(4, 4, 1)
    good, why, _t = g.place(4, 4, 2, dry=True)
    ok("下在已有子上被拒", not good and "已经有子" in why, why)
    good, why, _t = g.place(0, 3, 2, dry=True)
    ok("下到棋盘外被拒", not good and "不在棋盘上" in why, why)
    good, why, _t = g.place(50, 50, 2, dry=True)
    ok("超出 9×9 也被拒", not good, why)


def static_checks():
    print("\n[0] 静态检查")
    with open(os.path.join(BASE, "index.html"), "r", encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(BASE, "static", "app.js"), "r", encoding="utf-8") as f:
        js = f.read()
    ids = re.findall(r'id="([^"]+)"', html)
    ok("HTML 里没有重复 id", len(ids) == len(set(ids)),
       [x for x in set(ids) if ids.count(x) > 1])
    used = set(re.findall(r'\$\("([^"]+)"\)', js))
    ok("JS 用到的元素在页面上都存在", not sorted(used - set(ids)), sorted(used - set(ids)))
    ok("JS 里没有硬编码密钥", "sk-" not in js)
    for m in re.findall(r'(?:src|href)="(/static/[^"]+)"', html):
        p = os.path.join(BASE, m.lstrip("/").replace("/", os.sep))
        ok("页面引用的 %s 存在" % m, os.path.isfile(p))


def get(path, timeout=20):
    try:
        with urllib.request.urlopen(ROOT + path, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, str(e).encode()


def post(path, payload, timeout=180):
    req = urllib.request.Request(ROOT + path, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), None
    text = resp.read().decode("utf-8", "replace")
    meta = None
    if "__META__" in text:
        head, tail = text.split("__META__", 1)
        text = head
        try:
            meta = json.loads(tail)
        except Exception:
            pass
    return resp.status, text, meta


def main():
    print("=" * 68)
    print("  围棋对战 · 测试")
    print("=" * 68)
    static_checks()

    import gobattle as gb
    gb.load_config()
    engine_tests(gb)

    print("\n[12] 真的让它下一手（会花钱，只有这几项）")
    proc = subprocess.Popen([sys.executable, "-u", "gobattle.py"], cwd=BASE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    up = False
    for _ in range(30):
        time.sleep(0.3)
        if get("/api/config", timeout=3)[0] == 200:
            up = True
            break
    ok("服务起来了", up)
    if not up:
        proc.kill()
        return 1
    try:
        st, d = get("/api/config")
        cfg = json.loads(d)
        ok("配置接口正常", st == 200 and cfg.get("ok"))
        body = d.decode("utf-8", "replace")
        keys = [p.get("key") for p in gb.CFG.get("players", []) if p.get("key")]
        leaked = [k[:9] + "…" for k in keys if k in body]
        ok("密钥没漏给前端", not leaked, leaked)
        ok("默认不给模型看棋盘（按你的要求）", cfg.get("ai_sees_board") is False,
           cfg.get("ai_sees_board"))

        st, d, _m = post("/api/new", {"n": 9, "target": 10})
        state = (json.loads(d) or {}).get("state")     # 这个接口直接回 JSON，不是流
        ok("能开一局 9×9", st == 200 and state and state["n"] == 9, st)
        ok("开局棋盘是空的", state and state["grid"].count("1") == 0 and
           state["grid"].count("2") == 0)
        ok("第一手轮到黑棋", state and state["to_move"] == 1)

        for i in range(2):
            st, text, meta = post("/api/move", {})
            ok("第 %d 手请求成功" % (i + 1), st == 200 and meta is not None, st)
            if not meta:
                break
            mv = meta.get("move")
            side = "黑" if meta["side"] == "black" else "白"
            if mv:
                ok("%s棋给出了坐标 %d,%d" % (side, mv["x"], mv["y"]),
                   1 <= mv["x"] <= 9 and 1 <= mv["y"] <= 9, mv)
                print("      %s：%s,%s ｜ %s" % (side, mv["x"], mv["y"],
                                                (mv.get("reason") or "")[:26]))
            else:
                print("      %s：这手 pass 或失败（%s）" % (side, meta.get("error")))
            ok("%s棋的话被流式吐出来了" % side, len(text.strip()) > 0)
            ok("没有偷偷思考", meta.get("thought", -1) == 0, meta.get("thought"))
            ok("棋盘上棋子数对得上", meta["state"]["grid"].count("1") +
               meta["state"]["grid"].count("2") == i + 1,
               meta["state"]["grid"].count("1") + meta["state"]["grid"].count("2"))

        st, d, _m = post("/api/comment", {"index": 0})
        ok("解说能点评第一手（%d 字）" % len(d.strip()), st == 200 and len(d.strip()) > 4, st)
        print("      解说：%s" % d.strip()[:60])

        st, _d = get("/api/state")
        ok("整轮跑完服务没崩", st == 200, st)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except Exception:
            proc.kill()

    print()
    print("=" * 68)
    print("  通过 %d 项，失败 %d 项" % (PASS[0], len(FAIL)))
    for f in FAIL:
        print("    - " + f)
    print("=" * 68)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
