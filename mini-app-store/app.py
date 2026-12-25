import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path

from flask import Flask, jsonify, request

app = Flask(__name__)

DATA_DIR = Path(os.environ.get("DATA_DIR") or ".")
DB_PATH = DATA_DIR / "cache.db"
CACHE_TTL_SECONDS = 24 * 60 * 60


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meal_cache (
            query TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            fetched_at INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_prefs (
            user_id TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        )
        """
    )
    return conn


def normalize_place(raw: dict) -> dict:
    addr = (raw.get("address") or "").strip()
    parts = addr.split()
    area = parts[1] if len(parts) >= 2 and parts[0].startswith(("서울", "부산", "인천", "대구", "광주", "대전", "울산")) else (parts[0] if parts else "서울")
    price_map = {
        "inexpensive": "1~3만 원대",
        "moderate": "3~6만 원대",
        "expensive": "7~15만 원대",
        "very expensive": "15만 원 이상",
    }
    raw_price = str(raw.get("price_level") or "").lower()
    return {
        "name": str(raw.get("name") or "").strip(),
        "area": area,
        "address": addr,
        "category": str(raw.get("category") or "").strip(),
        "price": price_map.get(raw_price, ""),
        "rating": raw.get("rating"),
        "rating_count": raw.get("rating_count"),
        "source": str(raw.get("source") or "").strip(),
        "maps_url": str(raw.get("maps_url") or "").strip(),
        "phone": str(raw.get("phone") or "").strip(),
        "business_status": raw.get("business_status"),
    }


def search_maps(query: str) -> list:
    proc = subprocess.run(
        ["maps", "places", query, "--limit", "5", "--country", "KR", "--language", "ko"],
        capture_output=True,
        text=True,
        check=False,
        timeout=8,
    )
    if not proc.stdout.strip():
        return []
    env = json.loads(proc.stdout)
    if not env.get("ok"):
        return []
    places = env.get("data", {}).get("places") or []
    seen = set()
    out = []
    for p in places:
        if p.get("business_status") and p.get("business_status") != "OPERATIONAL":
            continue
        item = normalize_place(p)
        key = (item["name"], item["area"])
        if not item["name"] or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


@app.get("/api/load")
def load():
    cached_count = 0
    try:
        conn = get_db()
        try:
            row = conn.execute("SELECT COUNT(*) FROM meal_cache").fetchone()
            cached_count = int(row[0]) if row else 0
        finally:
            conn.close()
    except Exception:
        cached_count = 0
    return jsonify(
        backend_ready=True,
        has_live_meals=True,
        cached_queries=cached_count,
    )


@app.post("/api/meals/search")
def meals_search():
    body = request.get_json(silent=True) or {}
    raw_q = str(body.get("query") or "").strip()[:80]
    area = str(body.get("area") or "").strip()[:24]
    cat = str(body.get("cat") or "").strip()[:24]
    if raw_q:
        query = raw_q if any(w in raw_q for w in ("서울", "부산", "강남", "성수", "홍대", "합정", "광화문", "여의도", "잠실", "신사", "압구정", "한남", "이태원", "종로", "을지로", "제주")) else f"서울 {raw_q}"
    else:
        cat_label = {
            "western": "파인다이닝 양식",
            "korean": "한식 오마카세",
            "meat": "한우 고깃집",
            "omakase": "오마카세",
            "dessert": "디저트 카페",
            "hotel": "호텔 뷔페",
        }.get(cat, "기념일 맛집")
        query = f"{area or '서울'} {cat_label}".strip()

    now = int(time.time())
    conn = None
    try:
        conn = get_db()
        row = conn.execute(
            "SELECT payload, fetched_at FROM meal_cache WHERE query = ?",
            (query,),
        ).fetchone()
        if row and (now - int(row[1])) < CACHE_TTL_SECONDS:
            return jsonify(ok=True, cached=True, query=query, places=json.loads(row[0]))
    except Exception:
        pass
    finally:
        if conn:
            conn.close()

    try:
        places = search_maps(query)
    except Exception as exc:
        return jsonify(ok=False, error=str(exc), query=query, places=[]), 200

    if places:
        conn = None
        try:
            conn = get_db()
            conn.execute(
                "INSERT OR REPLACE INTO meal_cache (query, payload, fetched_at) VALUES (?, ?, ?)",
                (query, json.dumps(places, ensure_ascii=False), now),
            )
            conn.commit()
        except Exception:
            pass
        finally:
            if conn:
                conn.close()

    return jsonify(ok=True, cached=False, query=query, places=places)


@app.get("/api/prefs")
def get_prefs():
    user_id = (request.headers.get("X-User") or "owner").strip()[:64]
    try:
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT payload, updated_at FROM user_prefs WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if not row:
                return jsonify(ok=True, prefs={}, updated_at=None)
            return jsonify(ok=True, prefs=json.loads(row[0]), updated_at=int(row[1]))
        finally:
            conn.close()
    except Exception as exc:
        return jsonify(ok=False, error=str(exc), prefs={}), 200


@app.post("/api/prefs")
def save_prefs():
    user_id = (request.headers.get("X-User") or "owner").strip()[:64]
    body = request.get_json(silent=True) or {}
    allowed = ("area", "budget", "cat", "tone", "avoid_keywords")
    patch = {k: body[k] for k in allowed if k in body}
    now = int(time.time())
    conn = None
    try:
        conn = get_db()
        row = conn.execute("SELECT payload FROM user_prefs WHERE user_id = ?", (user_id,)).fetchone()
        cur = json.loads(row[0]) if row else {}
        cur.update(patch)
        conn.execute(
            "INSERT OR REPLACE INTO user_prefs (user_id, payload, updated_at) VALUES (?, ?, ?)",
            (user_id, json.dumps(cur, ensure_ascii=False), now),
        )
        conn.commit()
        return jsonify(ok=True, prefs=cur, updated_at=now)
    except Exception as exc:
        return jsonify(ok=False, error=str(exc)), 200
    finally:
        if conn:
            conn.close()
