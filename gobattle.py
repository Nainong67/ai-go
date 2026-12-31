# -*- coding: utf-8 -*-
"""
围棋对战 —— 两个模型下棋，你来围观

启动：python gobattle.py
默认：http://127.0.0.1:8093

怎么设计的（按你的要求）：
  * 不给模型看棋盘。只把「双方的全部落子记录」用文字发过去，它回一个坐标。
  * 棋盘只渲染给你看 —— 浏览器里那张图，模型永远看不到。
  * 规则全部由我写的引擎管：提子、禁着点（自杀）、打劫。模型算不清这些，不能让它算。
  * 它报的坐标引擎会验一遍。不合法就告诉它哪儿不对，让它重想一次；
    再不行就由引擎按棋力兜底替它走一手，免得一局卡死。

几个关键数字在 config.json 里：
  board_size      棋盘边长（默认 9，你想要的 100 也行）
  capture_target  吃多少子算赢
  ai_hints        要不要额外告诉它「对方哪块只剩一口气」（默认关，跟你要的玩法一致）
"""
import json
import os
import random
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

HOST = "127.0.0.1"
PORT = 8093
NET_TIMEOUT = 180

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

CFG = {}
GAME = None
_cur = threading.local()


# ==========================================================================
def load_config():
    global CFG
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        CFG = json.load(f)
    CFG.setdefault("api_base", "https://api.deepseek.com")
    CFG.setdefault("model", "deepseek-chat")
    CFG.setdefault("thinking_off", True)
    CFG.setdefault("proxy", "")
    CFG.setdefault("board_size", 9)
    CFG.setdefault("capture_target", 10)
    CFG.setdefault("max_moves", 400)
    CFG.setdefault("ai_hints", False)
    CFG.setdefault("ai_sees_board", False)
    CFG.setdefault("temperature", 1.0)
    CFG.setdefault("max_tokens", 160)
    CFG.setdefault("players", [])
    CFG.setdefault("black", {"name": "黑棋", "player": 0})
    CFG.setdefault("white", {"name": "白棋", "player": 1})
    CFG.setdefault("commentator", {"name": "解说", "player": 2})
    return CFG


def mask(k):
    k = str(k or "")
    return (k[:7] + "…" + k[-4:]) if len(k) > 12 else "未填"


def key_at(i):
    try:
        i = int(i)
    except (TypeError, ValueError):
        return None
    ps = CFG.get("players") or []
    if i < 0 or i >= len(ps):
        return None
    return ps[i].get("key") or None


# ==========================================================================
#  围棋引擎
# ==========================================================================
class Go:
    def __init__(self, n, target, max_moves):
        self.n = n
        self.target = target
        self.max_moves = max_moves
        # 棋盘外面围一圈「墙」，墙的值必须是 -1 而不是 0。
        # 为什么：0 在这个引擎里代表「空点」，也就是气。如果墙也是 0，
        # 洪水填充就会把棋盘外面当成气，结果是边上和角上的棋块永远提不掉、
        # 边上还能自杀。这个坑是测试在角上自杀那一项戳出来的。
        self.g = [[-1] * (n + 2) for _ in range(n + 2)]
        for x in range(1, n + 1):
            for y in range(1, n + 1):
                self.g[x][y] = 0
        self.caps = {1: 0, 2: 0}      # caps[c] = c 吃掉对方的子数
        self.ko = None
        self.history = []             # [{c,x,y,taken:[(x,y)]}]
        self.passes = 0

    def nb(self, x, y):
        yield x - 1, y
        yield x + 1, y
        yield x, y - 1
        yield x, y + 1

    def inside(self, x, y):
        return 1 <= x <= self.n and 1 <= y <= self.n

    def group(self, x, y):
        """返回 (这一整块棋的点, 它的气)"""
        c = self.g[x][y]
        if c == 0:
            return set(), set()
        stack = [(x, y)]
        pts = {(x, y)}
        libs = set()
        while stack:
            cx, cy = stack.pop()
            for nx, ny in self.nb(cx, cy):
                v = self.g[nx][ny]
                if v == 0:
                    libs.add((nx, ny))
                elif v == c and (nx, ny) not in pts:
                    pts.add((nx, ny))
                    stack.append((nx, ny))
        return pts, libs

    def all_groups(self):
        seen = set()
        for x in range(1, self.n + 1):
            for y in range(1, self.n + 1):
                if self.g[x][y] == 0 or (x, y) in seen:
                    continue
                pts, libs = self.group(x, y)
                seen |= pts
                yield pts, libs, self.g[x][y]

    def place(self, x, y, color, dry=False):
        """下一手。dry=True 时只试算，棋盘完全还原。

        返回 (是否合法, 说明, 提掉的点)
        """
        if not self.inside(x, y):
            return False, "这个点不在棋盘上（列和行都只能在 1 到 %d 之间）" % self.n, []
        if self.g[x][y] != 0:
            return False, "这个点上已经有子了", []
        if self.ko == (x, y):
            return False, "这里是打劫的位置，这一手不能马上提回来", []

        opp = 3 - color
        self.g[x][y] = color
        taken = []
        for nx, ny in self.nb(x, y):
            if self.g[nx][ny] == opp:
                pts, libs = self.group(nx, ny)
                if not libs:
                    for ax, ay in pts:
                        self.g[ax][ay] = 0
                    taken.extend(pts)

        _, mylibs = self.group(x, y)
        if not mylibs:
            for ax, ay in taken:
                self.g[ax][ay] = opp
            self.g[x][y] = 0
            return False, "这一手下去自己这块就没气了（自杀），不合法", []

        if dry:
            for ax, ay in taken:
                self.g[ax][ay] = opp
            self.g[x][y] = 0
            return True, "", taken

        self.caps[color] += len(taken)
        mypts, _ = self.group(x, y)
        self.ko = taken[0] if (len(taken) == 1 and len(mypts) == 1) else None
        self.history.append({"c": color, "x": x, "y": y, "taken": taken})
        self.passes = 0
        return True, "", taken

    def do_pass(self, color):
        self.ko = None
        self.history.append({"c": color, "x": 0, "y": 0, "taken": []})
        self.passes += 1

    def legal(self, x, y, color):
        ok, _why, _t = self.place(x, y, color, dry=True)
        return ok

    def fallback(self, color):
        """模型给不出合法点时的兜底：先吃、再救、再贴着下、最后随便"""
        opp = 3 - color
        kill, save = [], []
        for pts, libs, c in self.all_groups():
            if len(libs) != 1:
                continue
            pt = next(iter(libs))
            (kill if c == opp else save).append(pt)
        near = []
        for x in range(1, self.n + 1):
            for y in range(1, self.n + 1):
                if self.g[x][y] == 0 and any(
                        self.g[a][b] != 0 for a, b in self.nb(x, y)):
                    near.append((x, y))
        for bucket in (kill, save, near):
            random.shuffle(bucket)
            for x, y in bucket:
                if self.legal(x, y, color):
                    return (x, y)
        tries = [(random.randint(1, self.n), random.randint(1, self.n))
                 for _ in range(300)]
        for x, y in tries:
            if self.legal(x, y, color):
                return (x, y)
        return None

    def over(self):
        """返回赢家 1/2，0 表示和棋收场，None 表示还没完"""
        if self.caps[1] >= self.target:
            return 1
        if self.caps[2] >= self.target:
            return 2
        done = len(self.history) >= self.max_moves or self.passes >= 2
        if not done:
            return None
        if self.caps[1] > self.caps[2]:
            return 1
        if self.caps[2] > self.caps[1]:
            return 2
        return 0

    def grid_string(self):
        return "".join(str(self.g[x][y])
                       for x in range(1, self.n + 1)
                       for y in range(1, self.n + 1))

    def dump(self):
        win = self.over()
        return {
            "n": self.n,
            "target": self.target,
            "to_move": (self.history[-1]["c"] % 2) + 1 if self.history else 1,
            "move_no": len(self.history),
            "caps_black": self.caps[1],
            "caps_white": self.caps[2],
            "grid": self.grid_string(),
            "moves": [{"c": m["c"], "x": m["x"], "y": m["y"],
                       "taken": len(m["taken"]), "reason": m.get("reason", "")}
                      for m in self.history],
            "over": win is not None,
            "winner": win,
        }


# ==========================================================================
#  给模型的文字
# ==========================================================================
REC_LIMIT = 600


def move_record(g, per_line=4):
    """把双方的落子记录压成文字。这就是模型能看到的全部信息。"""
    hist = g.history
    head = ""
    if len(hist) > REC_LIMIT:
        head = "（太长了，只给最近 %d 手）\n" % REC_LIMIT
        hist = hist[-REC_LIMIT:]
    parts = []
    for i, m in enumerate(hist, len(g.history) - len(hist) + 1):
        c = "黑" if m["c"] == 1 else "白"
        if m["x"] == 0:
            s = "%d.%spass" % (i, c)
        else:
            s = "%d.%s%d,%d" % (i, c, m["x"], m["y"])
        if m["taken"]:
            s += "提" + " ".join("%d,%d" % (p[0], p[1]) for p in m["taken"])
        parts.append(s)
    if not parts:
        return "（棋盘是空的，这是第一手）"
    lines = ["  ".join(parts[i:i + per_line])
             for i in range(0, len(parts), per_line)]
    return head + "\n".join(lines)


def hints(g, color):
    opp = 3 - color
    kill, save = [], []
    for pts, libs, c in g.all_groups():
        if len(libs) != 1:
            continue
        pt = next(iter(libs))
        (kill if c == opp else save).append("%d,%d" % pt)
    out = []
    if kill:
        out.append("对方这些棋块只剩最后一口气，你下上去就能整块吃掉：" +
                   " ".join(kill[:20]))
    if save:
        out.append("你自己这些棋块只剩一口气了，下在这些点可以救：" +
                   " ".join(save[:20]))
    return "；".join(out)


def window_text(g, color, size=21):
    """可选的局部棋盘（config 里 ai_sees_board 打开才会用）"""
    n = g.n
    if g.history and g.history[-1]["x"]:
        cx, cy = g.history[-1]["x"], g.history[-1]["y"]
    else:
        pts = [(m["x"], m["y"]) for m in g.history if m["x"]]
        if pts:
            cx = int(sum(p[0] for p in pts) / len(pts))
            cy = int(sum(p[1] for p in pts) / len(pts))
        else:
            cx = cy = (n + 1) // 2
    half = max(1, size // 2)
    x0, x1 = max(1, cx - half), min(n, cx + half)
    y0, y1 = max(1, cy - half), min(n, cy + half)
    last = (g.history[-1]["x"], g.history[-1]["y"]) if g.history else None
    out = ["     " + "".join("%4d" % y for y in range(y0, y1 + 1))]
    for x in range(x0, x1 + 1):
        row = "%4d " % x
        for y in range(y0, y1 + 1):
            v = g.g[x][y]
            if (x, y) == last:
                ch = "*"
            elif v == 0:
                ch = "."
            elif v == color:
                ch = "X"
            else:
                ch = "O"
            row += "   " + ch
        out.append(row)
    return "\n".join(out)


def build_move_prompt(g, color, cfg, prev=None):
    n = g.n
    opp = 3 - color
    me = "黑棋" if color == 1 else "白棋"
    other = "白棋" if color == 1 else "黑棋"
    p = []
    p.append("你在下一盘围棋。你是%s，对方是%s。" % (me, other))
    p.append("棋盘 %d×%d。坐标写成「列,行」，列和行都从 1 数到 %d，左上角是 1,1。"
             % (n, n, n))
    p.append("目标：吃掉对方 %d 子就算赢。现在你吃了 %d 子，对方吃了你 %d 子。"
             % (g.target, g.caps[color], g.caps[opp]))
    p.append("这是第 %d 手，轮到你走。" % (len(g.history) + 1))
    p.append("")
    p.append("【全部落子记录】前面是手数，「提」表示这一手提掉了对方的子，"
             "那些点现在是空的")
    p.append(move_record(g))
    if cfg.get("ai_hints"):
        h = hints(g, color)
        if h:
            p.append("")
            p.append("【提醒】" + h)
    if cfg.get("ai_sees_board"):
        p.append("")
        p.append("【局部棋盘】. 空点，X 你，O 对方，* 上一手（注意：只给了一小块）")
        p.append(window_text(g, color))
    p.append("")
    if prev:
        p.append("【你上一次回的是】%s" % prev[0])
        p.append("【问题】%s" % prev[1])
        p.append("请换一个合法的点。")
        p.append("")
    p.append("请决定你这一手。只回一行，别的什么都不要写：")
    p.append("列,行 | 一句话理由（不超过 15 个字）")
    p.append("例如：4,3 | 这里能断开你")
    p.append("注意不能下在已经有子的点上。实在无处可下就写 pass。")
    return "\n".join(p)


LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"   # 围棋习惯，跳过 I


def parse_move(text, n):
    """从回复里抠出坐标。返回 ((x,y) 或 None, 理由, 是否是 pass)"""
    t = str(text or "").strip()
    head, reason = (t.split("|", 1) + [""])[:2] if "|" in t else (t, "")
    reason = reason.strip().strip("（）()").strip()[:40]

    # 认输 / pass
    if re.search(r"pass|认输|投降|投了|不下了|弃权|放弃", t, re.I) and \
            not re.search(r"\d\s*[,，、:：]\s*\d", head):
        return None, reason, True

    # 「列3行5」「第3列第5行」「3行5列」这类中文写法，字在前在后都要认
    for pat, swap in (
        (r"列\s*第?\s*(\d{1,4})\s*行\s*第?\s*(\d{1,4})", False),
        (r"第?\s*(\d{1,4})\s*列\s*第?\s*(\d{1,4})\s*行", False),
        (r"行\s*第?\s*(\d{1,4})\s*列\s*第?\s*(\d{1,4})", True),
        (r"第?\s*(\d{1,4})\s*行\s*第?\s*(\d{1,4})\s*列", True),
    ):
        m = re.search(pat, head) or re.search(pat, t)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            return ((b, a) if swap else (a, b)), reason, False

    # 最常见的「4,3」
    m = re.search(r"(\d{1,4})\s*[,，、:：]\s*(\d{1,4})", head) or \
        re.search(r"(\d{1,4})\s*[,，、:：]\s*(\d{1,4})", t)
    if m:
        return (int(m.group(1)), int(m.group(2))), reason, False

    # 围棋习惯的字母坐标，「D4」＝第 4 列第 4 行
    m = re.search(r"\b([A-Za-z])\s*(\d{1,4})\b", head) or \
        re.search(r"\b([A-Za-z])\s*(\d{1,4})\b", t)
    if m:
        col = LETTERS.find(m.group(1).upper())
        if col >= 0:
            return (col + 1, int(m.group(2))), reason, False
    return None, reason, False


COMMENT_SYSTEM = (
    "你是围棋解说，看两个 AI 下棋。你的活儿是用一句话点评刚下的这一手，"
    "让围观的人看懂发生了什么、哪里好笑。\n"
    "要求：\n"
    "1. 只回一句话，不超过 40 个字\n"
    "2. 口语，像直播解说，可以有情绪，可以吐槽\n"
    "3. 提子、送吃、自己填自己的眼、下在莫名其妙的地方 —— 这些都要点出来\n"
    "4. 不要写「解说：」这种前缀，不要分段，不要用列表"
)


def build_comment_prompt(g, mv):
    color = mv["c"]
    me = "黑棋" if color == 1 else "白棋"
    opp = 3 - color
    p = []
    p.append("棋盘 %d×%d，吃 %d 子获胜。" % (g.n, g.n, g.target))
    p.append("刚才 %s 下在 %d,%d。" % (me, mv["x"], mv["y"]))
    if mv.get("reason"):
        p.append("它自己给的理由是：「%s」" % mv["reason"])
    if mv["taken"]:
        p.append("这一手提掉了对方 %d 个子：%s"
                 % (len(mv["taken"]),
                    " ".join("%d,%d" % t for t in mv["taken"][:12])))
    else:
        p.append("这一手没提到子。")
    p.append("现在 %s 吃了 %d 子，%s 吃了 %d 子。"
             % (me, g.caps[color], "对方" if color else opp, g.caps[opp]))
    p.append("")
    p.append("请用一句话解说这一手。")
    return "\n".join(p)


# ==========================================================================
def deepseek_stream(key, messages, temperature, max_tokens):
    base = str(CFG.get("api_base") or "https://api.deepseek.com").rstrip("/")
    url = base + "/chat/completions"
    payload = {
        "model": CFG.get("model") or "deepseek-chat",
        "messages": messages,
        "stream": True,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
        "stream_options": {"include_usage": True},
    }
    if CFG.get("thinking_off"):
        payload["thinking"] = {"type": "disabled"}

    def _open(pl):
        handlers = [urllib.request.ProxyHandler(
            {"http": CFG["proxy"], "https": CFG["proxy"]}
            if str(CFG.get("proxy") or "").strip() else {})]
        handlers.append(urllib.request.HTTPSHandler(context=_ctx))
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(
            url, data=json.dumps(pl).encode("utf-8"),
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json",
                     "Accept": "text/event-stream"},
            method="POST")
        return opener.open(req, timeout=NET_TIMEOUT)

    try:
        resp = _open(payload)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")
        except Exception:
            pass
        if "thinking" in detail and payload.pop("thinking", None) is not None:
            print("  [提醒] 这个模型不认 thinking 参数，已退回")
            resp = _open(payload)
        else:
            raise urllib.error.HTTPError(e.url, e.code, detail or e.reason,
                                         e.headers, None)

    with resp:
        buf = b""
        for raw in resp:
            buf += raw
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line or not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    return
                try:
                    obj = json.loads(data.decode("utf-8", "replace"))
                except Exception:
                    continue
                if obj.get("usage"):
                    yield ("usage", obj["usage"])
                for ch in (obj.get("choices") or []):
                    d = ch.get("delta") or {}
                    if d.get("content"):
                        yield ("text", d["content"])
                    if d.get("reasoning_content"):
                        yield ("reason", d["reasoning_content"])


# ==========================================================================
class Resp:
    def __init__(self, body=b"", status=200,
                 ctype="application/json; charset=utf-8", headers=None):
        self.body = body
        self.status = status
        self.ctype = ctype
        self.headers = dict(headers or {})


def jok(data=None, **kw):
    p = {"ok": True}
    if data:
        p.update(data)
    p.update(kw)
    return Resp(json.dumps(p, ensure_ascii=False).encode("utf-8"))


def jerr(msg, status=400):
    return Resp(json.dumps({"ok": False, "error": msg}, ensure_ascii=False)
                .encode("utf-8"), status=status)


ROUTES = {}


def route(method, path):
    def deco(fn):
        ROUTES[(method, path)] = fn
        return fn
    return deco


@route("GET", "/api/config")
def api_config(q, body):
    b = CFG.get("black") or {}
    w = CFG.get("white") or {}
    com = CFG.get("commentator")
    com_out = None
    if com:
        com_out = {"name": com.get("name", "解说"),
                   "hint": mask(key_at(com.get("player")))}
    return jok({
        "model": CFG.get("model"),
        "board_size": CFG.get("board_size"),
        "capture_target": CFG.get("capture_target"),
        "max_moves": CFG.get("max_moves"),
        "ai_hints": bool(CFG.get("ai_hints")),
        "ai_sees_board": bool(CFG.get("ai_sees_board")),
        "black": {"name": b.get("name", "黑棋"),
                  "hint": mask(key_at(b.get("player")))},
        "white": {"name": w.get("name", "白棋"),
                  "hint": mask(key_at(w.get("player")))},
        "commentator": com_out,
    })


@route("POST", "/api/new")
def api_new(q, body):
    global GAME
    b = body if isinstance(body, dict) else {}
    n = int(b.get("n") or CFG.get("board_size") or 9)
    target = int(b.get("target") or CFG.get("capture_target") or 10)
    n = max(2, min(100, n))
    target = max(1, min(n * n, target))
    GAME = Go(n, target, int(CFG.get("max_moves") or 400))
    print("  新开一局：%d×%d，吃 %d 子获胜" % (n, n, target))
    return jok({"state": GAME.dump()}, **{"n": n, "target": target})


@route("GET", "/api/state")
def api_state(q, body):
    if GAME is None:
        return jok({"state": None})
    return jok({"state": GAME.dump()})


def write(h, s):
    try:
        h.wfile.write(s.encode("utf-8") if isinstance(s, str) else s)
        h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError):
        h.close_connection = True


def open_stream(h):
    h.send_response(200)
    h.send_header("Content-Type", "text/plain; charset=utf-8")
    h.send_header("Cache-Control", "no-cache")
    h.send_header("X-Accel-Buffering", "no")
    h.send_header("Connection", "close")
    h.end_headers()
    h.close_connection = True


@route("POST", "/api/move")
def api_move(q, body):
    """让轮到的一方走一手。全程流式：先把它的话吐出来，最后附一个 __META__"""
    h = _cur.h
    g = GAME
    if g is None:
        h._send(jerr("还没开局"))
        return None
    color = g.dump()["to_move"]
    side = (CFG.get("black") if color == 1 else CFG.get("white")) or {}
    key = key_at(side.get("player"))
    if not key:
        h._send(jerr("%s 这一方没有配密钥" % side.get("name", "?")))
        return None
    # 已经结束就别再走了
    if g.over() is not None:
        h._send(jerr("这局已经结束了"))
        return None

    open_stream(h)
    sid = "black" if color == 1 else "white"
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    thought = 0
    err = ""
    move = None
    reason = ""
    tries = []
    prev = None

    for attempt in (1, 2):
        if attempt == 2:
            write(h, "\n\n—— 这一手不行，让它重想 ——\n")
        prompt = build_move_prompt(g, color, CFG, prev)
        msgs = [{"role": "user", "content": prompt}]
        reply = ""
        try:
            for kind, val in deepseek_stream(key, msgs,
                                             CFG.get("temperature") or 1.0,
                                             CFG.get("max_tokens") or 160):
                if kind == "text":
                    reply += val
                    write(h, val)
                elif kind == "usage":
                    for k in usage:
                        if val.get(k):
                            usage[k] = val[k]
                elif kind == "reason":
                    thought += len(val)
        except urllib.error.HTTPError as e:
            err = e.reason if isinstance(e.reason, str) else str(e.reason)
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, e)
        if err:
            break

        pos, reason, is_pass = parse_move(reply, g.n)
        tries.append(reply.strip()[:60])
        if is_pass:
            move = {"pass": True}
            break
        if pos is None:
            prev = (reply.strip()[:60], "没看懂你回的坐标，请按「列,行」的格式回")
            continue
        x, y = pos
        ok, why, taken = g.place(x, y, color, dry=True)
        if not ok:
            prev = ("%d,%d" % (x, y), why)
            continue
        move = {"x": x, "y": y, "taken": taken}
        break

    if move is None and not err:
        best = g.fallback(color)
        if best is None:
            move = {"pass": True}
            reason = "没地方下了"
        else:
            move = {"x": best[0], "y": best[1], "taken": []}
            reason = "兜底"
        write(h, "\n[它两次都没给出合法的点，引擎按棋力替它走了一手]")

    if err:
        write(h, "\n\n[调用失败] " + err)

    applied = None
    if move and not err:
        if move.get("pass"):
            g.do_pass(color)
            applied = {"c": color, "x": 0, "y": 0, "taken": 0, "reason": reason}
        else:
            ok, why, taken = g.place(move["x"], move["y"], color)
            if ok:
                g.history[-1]["reason"] = reason
                applied = {"c": color, "x": move["x"], "y": move["y"],
                           "taken": len(taken), "reason": reason}
                if taken:
                    write(h, "\n[吃掉 %d 子]" % len(taken))
            else:
                err = "引擎拒绝了这个点：" + why
                write(h, "\n\n[内部错误] " + err)

    meta = {"usage": usage, "error": err, "thought": thought,
            "side": sid, "move": applied, "tries": tries,
            "state": g.dump()}
    write(h, "\n__META__" + json.dumps(meta, ensure_ascii=False))
    return None


@route("POST", "/api/comment")
def api_comment(q, body):
    """解说员点评刚才那一手"""
    h = _cur.h
    g = GAME
    b = body if isinstance(body, dict) else {}
    idx = b.get("index")
    if g is None or not isinstance(idx, int) or not (0 <= idx < len(g.history)):
        h._send(jerr("没有这一手"))
        return None
    com = CFG.get("commentator")
    key = key_at((com or {}).get("player")) if com else None
    if not key:
        h._send(jerr("没配解说"))
        return None
    mv = g.history[idx]
    msgs = [{"role": "system", "content": COMMENT_SYSTEM},
            {"role": "user", "content": build_comment_prompt(g, mv)}]

    open_stream(h)
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    err = ""
    try:
        for kind, val in deepseek_stream(key, msgs, 0.9, 120):
            if kind == "text":
                write(h, val)
            elif kind == "usage":
                for k in usage:
                    if val.get(k):
                        usage[k] = val[k]
    except urllib.error.HTTPError as e:
        err = e.reason if isinstance(e.reason, str) else str(e.reason)
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, e)
    if err:
        write(h, "\n[解说失败] " + err)
    write(h, "\n__META__" + json.dumps(
        {"usage": usage, "error": err}, ensure_ascii=False))
    return None


# ==========================================================================
class Handler(BaseHTTPRequestHandler):
    server_version = "GoBattle/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def log_error(self, fmt, *args):
        pass

    def log_request(self, code="-", size="-"):
        if self.path.startswith("/static/"):
            return
        print("[{}] {} {}  {}".format(time.strftime("%H:%M:%S"), self.command,
                                      self.path[:60], code))

    def _send(self, resp):
        self.send_response(resp.status)
        self.send_header("Content-Type", resp.ctype)
        self.send_header("Content-Length", str(len(resp.body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache")
        for k, v in resp.headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and resp.body:
            try:
                self.wfile.write(resp.body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _static(self, rel):
        target = os.path.abspath(os.path.join(STATIC_DIR, rel))
        if not target.startswith(os.path.abspath(STATIC_DIR) + os.sep):
            return jerr("非法路径", 403)
        if not os.path.isfile(target):
            return jerr("文件不存在", 404)
        ext = os.path.splitext(target)[1].lower()
        ctype = {".css": "text/css; charset=utf-8",
                 ".js": "application/javascript; charset=utf-8"}.get(
            ext, "application/octet-stream")
        with open(target, "rb") as f:
            return Resp(f.read(), ctype=ctype)

    def _dispatch(self, method):
        _cur.h = self
        try:
            import urllib.parse
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            length = 0
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError:
                length = 0
            body = {}
            if length > 0:
                if length > 4 * 1024 * 1024:
                    self.close_connection = True
                    return
                raw = self.rfile.read(length)
                if raw.strip():
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except Exception:
                        body = {}

            if method == "GET":
                if path.startswith("/static/"):
                    self._send(self._static(path[len("/static/"):]))
                    return
                if path in ("/", "/index.html"):
                    with open(os.path.join(BASE_DIR, "index.html"), "rb") as f:
                        self._send(Resp(f.read(), ctype="text/html; charset=utf-8"))
                    return

            fn = ROUTES.get((method, path))
            if not fn:
                self._send(jerr("接口不存在：" + path, 404))
                return
            out = fn(query, body)
            if out is not None:
                self._send(out)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            import traceback
            traceback.print_exc()
            try:
                self._send(jerr("服务器内部错误", 500))
            except Exception:
                pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_HEAD(self):
        self._dispatch("GET")


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def handle_error(self, request, client_address):
        import sys
        et = sys.exc_info()[0]
        if et and issubclass(et, (ConnectionError, OSError)):
            return
        super().handle_error(request, client_address)


def main():
    load_config()
    print("=" * 62)
    print("  围棋对战")
    print("=" * 62)
    try:
        httpd = Server((HOST, PORT), Handler)
    except OSError as e:
        print("  启动失败：端口 {} 绑不上（{}）".format(PORT, e))
        print("  多半已经开着一个了，先关掉再启动。")
        try:
            input("按回车退出...")
        except EOFError:
            pass
        return
    b = CFG.get("black") or {}
    w = CFG.get("white") or {}
    c = CFG.get("commentator") or {}
    n = CFG.get("board_size")
    print("  棋盘：{}×{}，吃 {} 子获胜".format(n, n, CFG.get("capture_target")))
    print("  黑棋：{}（{}）".format(b.get("name"), mask(key_at(b.get("player")))))
    print("  白棋：{}（{}）".format(w.get("name"), mask(key_at(w.get("player")))))
    print("  解说：{}".format("{}（{}）".format(c.get("name"),
                                            mask(key_at(c.get("player"))))
                           if c else "没开"))
    print("  模型看到的是：{}".format(
        "落子记录 + 局部棋盘" if CFG.get("ai_sees_board") else "只有落子记录（看不到棋盘）"))
    if CFG.get("ai_hints"):
        print("  （已开启「告诉它哪儿只剩一口气」）")
    print("-" * 62)
    print("  打开：http://{}:{}".format(HOST, PORT))
    print("  密钥只在本地用，网页拿不到")
    print("=" * 62)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
