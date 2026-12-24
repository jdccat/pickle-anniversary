"""기념일 알라미 — 피클 미니앱 백엔드.

내가 부탁한 잔소리: 고른 기념일은 '챙겼어요'나 '이번엔 패스'를 누를 때까지 할 일로 남는다.
뭘 할지는 사람이 한 줄로 직접 적는다. 앱은 대신 정하지 않는다.

- 피클은 요청마다 이 파일을 새로 띄울 수 있다. 상태는 모두 DATA_DIR/anniversary.db 에 둔다.
- 바깥 서버와 통신하지 않는다.
- 알림은 피클의 예약 작업이 보낸다. check.py 가 events.next_at 을 보고 피클을 깨우면
  피클이 POST /api/nag/claim 으로 보낼 말을 받아 간다.
"""

import json
import os
import sqlite3
import uuid
from datetime import date, datetime, time, timedelta, timezone

from flask import Flask, g, jsonify, request, send_from_directory

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(HERE), ".dev-data")
DB_PATH = os.path.join(DATA_DIR, "anniversary.db")
KST = timezone(timedelta(hours=9))
QUIET_BEFORE, QUIET_FROM = 9, 21  # 9시 전과 21시 이후에는 보내지 않는다
KINDS = ("birthday", "anniversary", "memorial")
PICKS = {"message": "연락", "call": "전화", "meal": "밥", "gift": "선물", "visit": "만나기", "other": "내 방식"}

# 음력 달의 첫날: 그해 1월 1일부터 지난 날수. +는 30일까지 있는 달. 윤달은 넣지 않았다(평달로 센다).
LUNAR = {
    2025: "28+ 58 87+ 117 146 175+ 234+ 264 293+ 323+ 353+ 383",
    2026: "47+ 77 106+ 136 165 194+ 224 253+ 283 312+ 342+ 372+",
    2027: "37 66+ 96 125+ 155 184 213+ 243 272 301+ 331+ 361+",
    2028: "26 55+ 85+ 115 144+ 203 232+ 262 291 320+ 350+ 380",
    2029: "43+ 73+ 103 132+ 162+ 192 221 250+ 280 309 338+ 368+",
    2030: "33 62+ 92 121+ 151+ 181 210+ 240 269+ 299 328+ 358",
    2031: "22+ 52 81+ 140+ 170 199+ 229+ 259 288+ 318 347+ 377",
    2032: "41+ 71 100 129+ 159 188+ 218+ 248 277+ 307+ 337 366+",
    2033: "30 59+ 89 118 147+ 177 206+ 236 265+ 295+ 325+ 384+",
    2034: "49 78+ 108 137 166+ 196 225+ 255 284+ 314+ 344+ 374",
    2035: "38+ 68 97+ 127 156 185+ 215 244 273+ 303+ 333 362+",
    2036: "27+ 57+ 87 116+ 146 175 234 263 292+ 322+ 352 381+",
    2037: "45+ 75+ 105 134+ 164 193 222+ 252 281 310+ 340 369+",
    2038: "34+ 64+ 94 123+ 153 182+ 212 241+ 271 300 329+ 359",
    2039: "23+ 53+ 83 112+ 142+ 201+ 231 260+ 290 319+ 349 378",
    2040: "42+ 72 101+ 131+ 161 190+ 220+ 250 279+ 309 338+ 368",
    2041: "31+ 61 90 119+ 149 178+ 208+ 238 267+ 297+ 327 356+",
    2042: "21 50+ 109 138+ 168 197+ 227 256+ 286+ 316 345+ 375+",
    2043: "40 69+ 99 128 157+ 187 216 245+ 275+ 305 334+ 364+",
    2044: "29+ 59 88+ 118 147 176+ 206 264+ 294 323+ 353+ 383+",
    2045: "47+ 77 106+ 136 165 194+ 224 253 282+ 312 341+ 371+",
    2046: "36+ 66 95+ 125+ 155 184 213+ 243 272 301+ 331 360+",
    2047: "25+ 55 84+ 114+ 144 203 232+ 262 291 320+ 350 379+",
    2048: "44 73+ 103+ 133 162+ 192+ 222 251+ 281 310+ 340 369",
    2049: "32+ 62 91+ 121 150+ 180+ 210 239+ 269+ 299 328+ 358",
}

app = Flask(__name__, root_path=HERE)


class Bad(Exception):
    pass


def now():
    fake = os.environ.get("ANNIV_FAKE_NOW")  # 시험용
    return datetime.fromisoformat(fake).replace(tzinfo=KST) if fake else datetime.now(KST)


# ── 날짜 ────────────────────────────────────────────────

def solar_date(e, year):
    """기념일 e 의 year 년(음력이면 음력 year 년) 날짜를 양력으로."""
    m, d = e["month"], e["day"]
    if e["calendar"] == "lunar":
        if year not in LUNAR:
            return None
        first = LUNAR[year].split()[m - 1]
        last = 30 if first.endswith("+") else 29
        return date(year, 1, 1) + timedelta(days=int(first.rstrip("+")) + min(d, last) - 1)
    try:
        return date(year, m, d)
    except ValueError:
        return date(year, 2, 28)  # 2월 29일은 평년에 28일로


def upcoming(e, start):
    """start 이후 날짜를 가까운 것부터 두 개. (양력 날짜, 기준 연도)"""
    out = []
    for y in range(start.year - 1, start.year + 3):
        d = solar_date(e, y)
        if d and d >= start:
            out.append((d, y))
    return out[:2]


def at(d, hour):
    return datetime.combine(d, time(hour), KST)


# ── 저장소 ──────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, calendar TEXT NOT NULL,
  month INTEGER NOT NULL, day INTEGER NOT NULL, year INTEGER, nag INTEGER NOT NULL,
  since REAL NOT NULL, next_at REAL);
CREATE TABLE IF NOT EXISTS turns (
  event_id TEXT NOT NULL, date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  pick TEXT, words TEXT, options TEXT, snooze REAL, last_sent REAL, sent INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (event_id, date));
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""


def db():
    if "db" not in g:
        os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
        g.db = sqlite3.connect(DB_PATH, timeout=5, isolation_level=None)
        g.db.row_factory = sqlite3.Row
        g.db.executescript(SCHEMA)
        os.chmod(DB_PATH, 0o600)
        if request.method == "POST":
            g.db.execute("BEGIN IMMEDIATE")
    return g.db


@app.teardown_appcontext
def close_db(error):
    con = g.pop("db", None)
    if con is not None:
        if con.in_transaction:
            con.rollback()
        con.close()


def turn_of(e, d):
    row = db().execute("SELECT * FROM turns WHERE event_id=? AND date=?", (e["id"], d.isoformat())).fetchone()
    return dict(row) if row else {"event_id": e["id"], "date": d.isoformat(), "status": "open", "pick": None,
                                  "words": None, "options": None, "snooze": None, "last_sent": None, "sent": 0}


def save_turn(t):
    db().execute("INSERT OR REPLACE INTO turns (event_id,date,status,pick,words,options,snooze,last_sent,sent) "
                 "VALUES (:event_id,:date,:status,:pick,:words,:options,:snooze,:last_sent,:sent)", t)


def paused():
    return db().execute("SELECT 1 FROM settings WHERE k='paused' AND v='1'").fetchone() is not None


def current(e, today):
    """지금 다루는 회차. 집요하게 챙기는 날은 하루 지나도 끝맺지 않았으면 남는다."""
    yesterday = today - timedelta(days=1)
    dates = upcoming(e, yesterday)
    if dates and dates[0][0] == yesterday:
        if not (e["nag"] and turn_of(e, yesterday)["status"] == "open" and e["since"] < at(today, 0).timestamp()):
            dates = upcoming(e, today)
    return dates[0] if dates else (None, None)


# ── 알림 시각 ───────────────────────────────────────────

def slots(e, d, turn):
    """이 회차에 말을 걸 시각."""
    if not e["nag"]:
        plan = [(-1, 10)]
    elif e["kind"] == "memorial":
        plan = [(-1, 10), (0, 10)] if turn["pick"] else [(-3, 10), (-1, 10), (0, 10)]
    elif turn["pick"]:
        plan = [(-1, 10), (0, 10), (0, 14), (0, 19), (1, 10)]
    else:
        plan = [(-7, 10), (-5, 10), (-3, 10), (-2, 10), (-1, 10), (0, 10), (0, 14), (0, 19), (1, 10)]
    times = [at(d + timedelta(days=n), h).timestamp() for n, h in plan]
    if turn["snooze"]:
        times = sorted({turn["snooze"], *(t for t in times if t > turn["snooze"])})
    return times


def next_slot(e, moment):
    """다음에 말을 걸 (시각, 날짜). 밀린 알림은 하나로 합친다."""
    for d, _ in upcoming(e, moment.date() - timedelta(days=1)):
        turn = turn_of(e, d)
        late_ok = 1 if e["nag"] and e["kind"] != "memorial" else 0
        if turn["status"] != "open" or moment.date() > d + timedelta(days=late_ok):
            continue
        after = max(e["since"], turn["last_sent"] or 0)
        for t in slots(e, d, turn):
            if t > after:
                return t, d
    return None, None


def reschedule():
    moment, off = now(), paused()
    for e in db().execute("SELECT * FROM events").fetchall():
        t = None if off else next_slot(e, moment)[0]
        if t != e["next_at"]:
            db().execute("UPDATE events SET next_at=? WHERE id=?", (t, e["id"]))


# ── 말 ─────────────────────────────────────────────────

def label(e):
    return e["name"] + {"birthday": " 생일", "memorial": " 기일", "anniversary": ""}[e["kind"]]


def ieyo(word):
    c = ord(word[-1])
    if 0xAC00 <= c <= 0xD7A3 and (c - 0xAC00) % 28 == 0:
        return word + "예요"
    return word + "이에요"


def when(days):
    return {-1: "어제", 0: "오늘", 1: "내일", 2: "모레"}.get(days, f"{days}일 뒤")


def nag_text(e, days, turn, hour):
    name, w = label(e), when(days)
    mine = f"“{turn['words']}”" if turn["pick"] else None
    if e["kind"] == "memorial":  # 기일에는 농담하지 않는다
        if not e["nag"]:
            return f"{w} {ieyo(name)}."
        if mine:
            return f"{w} {ieyo(name)}. 적어 두신 것: {mine}"
        return f"{w} {ieyo(name)}. 어떻게 보낼지 정해 두시면 그때 알려 드릴게요."
    if not e["nag"]:
        return f"{w} {ieyo(name)}. 저 딱 한 번만 말하는 거예요."
    if days < 0:
        return f"{name}, 어제였어요. ‘늦었지만’ 네 글자만 붙이면 아직 돼요. 넘길 거면 ‘패스’요. 저도 이 얘기는 여기까지만 할게요."
    if mine:
        if days > 0:
            return f"{w} {ieyo(name)}. {mine}, 이거 진짜 하는 거죠?"
        if hour >= 19:
            return f"오늘은 마지막으로 물어볼게요. {name}, {mine} 했어요? 했으면 ‘챙겼어’ 한마디만요."
        if hour >= 14:
            return f"또 저예요. {name}, {mine} 했어요? 진짜 했어요?"
        return f"오늘이에요, 오늘! {name}, {mine} 하러 가요."
    if days == 0:
        if hour >= 19:
            return f"오늘은 마지막으로 물어볼게요. {name}, 지금 한 줄만 보내도 챙긴 거예요."
        if hour >= 14:
            return f"또 저예요. {name}, 아직이죠? 바쁘면 ‘저녁에’라고 해 주세요. 그때 또 올게요."
        return f"오늘이에요, 오늘! {name}인데 우리 아직 아무것도 안 정했어요. 전화 한 통 어때요?"
    if days == 1:
        return f"내일 {ieyo(name)}. 하고 싶은 말 딱 한 줄만요. 그건 제가 못 지어내요."
    if days == 2:
        return f"모레 {ieyo(name)}. 전화, 밥, 선물 중에 뭐 할래요? 아, 저는 진짜 잘 모르겠어여."
    if days <= 4:
        return f"{name} D-{days}. 제가 정해요? 정말로요? 한낱 AI인 제 맘대로요?"
    if days <= 6:
        return f"저 또 왔어요. {name} D-{days}인데 아직 아무것도 안 정했어요."
    return f"{name} D-{days}. 벌써 말하냐고요? 네, 저 원래 이래요. 뭐 할지만 정해 주면 조용해질게요."


# ── 요청 ───────────────────────────────────────────────

@app.before_request
def guard():
    if not request.path.startswith("/api/"):
        return None
    # 공유받은 사람에게는 주인의 기념일을 보이지 않는다
    if request.headers.get("X-User-Role") not in (None, "", "owner"):
        return jsonify(ok=False, error="이 미니앱은 주인만 볼 수 있어요."), 403
    if request.method == "POST" and not request.is_json:
        return jsonify(ok=False, error="JSON으로 보내 주세요."), 415
    return None


@app.errorhandler(Bad)
def on_bad(err):
    return jsonify(ok=False, error=str(err)), 400


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise Bad("보낸 내용을 읽지 못했어요.")
    return data


def text(data, key, limit, what):
    v = data.get(key)
    v = " ".join(v.split()) if isinstance(v, str) else ""
    if not v or len(v) > limit:
        raise Bad(f"{what} {limit}자 안으로 적어 주세요.")
    return v


def event_of(data):
    e = db().execute("SELECT * FROM events WHERE id=?", (str(data.get("id")),)).fetchone()
    if e is None:
        raise Bad("그 기념일을 찾지 못했어요.")
    return e


def open_turn(data):
    e = event_of(data)
    d, _ = current(e, now().date())
    if d is None:
        raise Bad("다가오는 날짜를 계산하지 못했어요.")
    return e, turn_of(e, d)


def view(e, today):
    d, base = current(e, today)
    if d is None:
        return None
    t = turn_of(e, d)
    nth = base - e["year"] if e["year"] and base > e["year"] else None
    return {"id": e["id"], "name": e["name"], "label": label(e), "kind": e["kind"], "calendar": e["calendar"],
            "month": e["month"], "day": e["day"], "year": e["year"], "nag": bool(e["nag"]), "nth": nth,
            "date": d.isoformat(), "days": (d - today).days, "status": t["status"], "pick": t["pick"],
            "pick_label": PICKS.get(t["pick"]), "words": t["words"], "options": json.loads(t["options"] or "[]"),
            "snooze": t["snooze"], "next_at": e["next_at"]}


def state(**extra):
    if request.method == "POST":
        reschedule()
    today = now().date()
    views = [view(e, today) for e in db().execute("SELECT * FROM events").fetchall()]
    out = {"ok": True, "today": today.isoformat(), "paused": paused(),
           "events": sorted((v for v in views if v), key=lambda v: (v["date"], v["label"])), **extra}
    if db().in_transaction:
        db().commit()
    return jsonify(out)


@app.get("/")
def screen():
    return send_from_directory(HERE, "index.html")


@app.get("/api/load")
def load():
    return state()


def event_fields(b):
    name = text(b, "name", 30, "이름은")
    kind, cal = b.get("kind", "birthday"), b.get("calendar", "solar")
    m, d, y = b.get("month"), b.get("day"), b.get("year")
    if kind not in KINDS or cal not in ("solar", "lunar"):
        raise Bad("종류와 양력·음력을 확인해 주세요.")
    if type(m) is not int or type(d) is not int:
        raise Bad("날짜를 확인해 주세요.")
    try:
        date(2000, m, 1 if cal == "lunar" else d)
        if cal == "lunar" and not 1 <= d <= 30:
            raise ValueError
    except (ValueError, OverflowError):
        raise Bad("없는 날짜예요. 다시 확인해 주세요.")
    if y is not None and (type(y) is not int or not 1900 <= y <= now().year):
        raise Bad("연도를 확인해 주세요.")
    return name, kind, cal, m, d, y


@app.post("/api/events")
def add_event():
    b = body()
    f = event_fields(b)
    same = db().execute("SELECT id FROM events WHERE name=? AND kind=? AND calendar=? AND month=? AND day=?",
                        f[:5]).fetchone()
    if same:
        return state(id=same["id"], already=True)
    eid = uuid.uuid4().hex[:8]
    db().execute("INSERT INTO events (id,name,kind,calendar,month,day,year,nag,since) VALUES (?,?,?,?,?,?,?,?,?)",
                 (eid, *f, int(b.get("nag") is True), now().timestamp()))
    return state(id=eid)


@app.post("/api/events/update")
def update_event():
    b = body()
    e = event_of(b)
    f = event_fields(b)
    nag = int(b.get("nag") is True)
    if (*f, nag) != tuple(e[k] for k in ("name", "kind", "calendar", "month", "day", "year", "nag")):
        if f[2:5] != (e["calendar"], e["month"], e["day"]):  # 날짜가 바뀌면 옛 날짜의 계획은 버린다
            db().execute("DELETE FROM turns WHERE event_id=?", (e["id"],))
        db().execute("UPDATE events SET name=?,kind=?,calendar=?,month=?,day=?,year=?,nag=?,since=? WHERE id=?",
                     (*f, nag, now().timestamp(), e["id"]))
    return state(id=e["id"])


@app.post("/api/events/delete")
def delete_event():
    e = event_of(body())
    db().execute("DELETE FROM turns WHERE event_id=?", (e["id"],))
    db().execute("DELETE FROM events WHERE id=?", (e["id"],))
    return state()


@app.post("/api/mode")
def set_mode():
    b = body()
    e = event_of(b)
    if type(b.get("nag")) is not bool:
        raise Bad("알림 방식을 확인해 주세요.")
    db().execute("UPDATE events SET nag=?, since=? WHERE id=?", (int(b["nag"]), now().timestamp(), e["id"]))
    return state()


@app.post("/api/plan")
def plan():
    b = body()
    e, t = open_turn(b)
    if b.get("pick") not in PICKS:
        raise Bad("무엇으로 챙길지 골라 주세요.")
    t.update(pick=b["pick"], words=text(b, "words", 200, "내 말로"), status="open", snooze=None)
    save_turn(t)
    db().execute("UPDATE events SET since=? WHERE id=?", (now().timestamp(), e["id"]))
    return state()


@app.post("/api/close")
def close_turn():
    b = body()
    _, t = open_turn(b)
    if b.get("status") not in ("done", "skipped", "open"):
        raise Bad("상태를 확인해 주세요.")
    t.update(status=b["status"], snooze=None)
    save_turn(t)
    return state()


@app.post("/api/snooze")
def snooze():
    b = body()
    _, t = open_turn(b)
    n = now()
    if b.get("until") == "evening" and n.hour < 19:
        until = at(n.date(), 19)
    elif b.get("until") in ("evening", "tomorrow"):
        until = at(n.date() + timedelta(days=1), 10)
    else:
        raise Bad("언제 다시 말할지 골라 주세요.")
    t["snooze"] = until.timestamp()
    save_turn(t)
    return state()


@app.post("/api/pause")
def pause():
    on = body().get("paused")
    if type(on) is not bool:
        raise Bad("알림 상태를 확인해 주세요.")
    db().execute("INSERT OR REPLACE INTO settings VALUES ('paused', ?)", ("1" if on else "0",))
    if not on:  # 멈춘 동안 밀린 알림은 보내지 않는다
        db().execute("UPDATE events SET since=?", (now().timestamp(),))
    return state()


@app.post("/api/prep")
def prep():
    """피클이 찾아 둔 후보. 고르는 것은 사람이 한다."""
    b = body()
    _, t = open_turn(b)
    items = b.get("options")
    if not isinstance(items, list) or not 1 <= len(items) <= 3 or not all(isinstance(i, dict) for i in items):
        raise Bad("후보는 1~3개만 넣을 수 있어요.")
    clean = []
    for i in items:
        if i.get("pick") not in PICKS:
            raise Bad("후보의 종류를 확인해 주세요.")
        clean.append({"pick": i["pick"], "title": text(i, "title", 60, "후보 이름은")})
    t["options"] = json.dumps(clean, ensure_ascii=False)
    save_turn(t)
    return state()


@app.post("/api/nag/claim")
def claim():
    """지금 보낼 말을 꺼내고 보낸 것으로 적는다. 꺼내기 직전에 상태를 다시 계산한다."""
    body()
    n, out = now(), []
    if not paused() and QUIET_BEFORE <= n.hour < QUIET_FROM:
        for e in db().execute("SELECT * FROM events").fetchall():
            t, d = next_slot(e, n)
            if t is None or t > n.timestamp():
                continue
            turn = turn_of(e, d)
            days = (d - n.date()).days
            out.append({"id": e["id"], "text": nag_text(e, days, turn, n.hour), "days": days,
                        "needs_choice": bool(e["nag"] and not turn["pick"]),
                        "options": json.loads(turn["options"] or "[]")})
            turn.update(last_sent=n.timestamp(), sent=turn["sent"] + 1, snooze=None)
            save_turn(turn)
    reschedule()
    db().commit()
    return jsonify(ok=True, nags=out)


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5077)))
