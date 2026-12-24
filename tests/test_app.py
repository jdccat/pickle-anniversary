"""실제 피클처럼 요청마다 app.py 를 새로 읽는다. 상태는 DATA_DIR 에만 남는다."""
import importlib.util
import os
import pathlib
import sqlite3
import subprocess
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1] / "mini-app"


def fresh():
    spec = importlib.util.spec_from_file_location("app_fresh", ROOT / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def pk(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    class P:
        db = tmp_path / "data" / "anniversary.db"

        def at(self, when):
            monkeypatch.setenv("ANNIV_FAKE_NOW", when)

        def get(self, headers=None):
            r = fresh().app.test_client().get("/api/load", headers=headers or {})
            return r.status_code, r.get_json()

        def post(self, path, data=None, headers=None):
            r = fresh().app.test_client().post("/api/" + path, json=data or {}, headers=headers or {})
            return r.status_code, r.get_json()

        def add(self, name="민지", month=6, day=20, **kw):
            code, j = self.post("events", {"name": name, "month": month, "day": day, **kw})
            assert code == 200, j
            return j["id"]

        def nags(self):
            return [n["text"] for n in self.post("nag/claim")[1]["nags"]]

        def one(self):
            return self.get()[1]["events"][0]

        def run(self, start, days):
            """30분마다 예약 작업이 도는 것처럼 돌려 (시각, 말) 을 모은다."""
            from datetime import datetime, timedelta
            t, out = datetime.fromisoformat(start), []
            for _ in range(days * 48):
                self.at(t.isoformat())
                out += [(t.strftime("%m-%d %H:%M"), x) for x in self.nags()]
                t += timedelta(minutes=30)
            return out

    p = P()
    p.at("2026-06-01T09:00:00")
    return p


@pytest.mark.parametrize("y,m,d,want", [
    (2026, 1, 1, "2026-02-17"), (2027, 1, 1, "2027-02-07"), (2028, 1, 1, "2028-01-27"),
    (2026, 8, 15, "2026-09-25"), (2027, 8, 15, "2027-09-15"), (2025, 8, 15, "2025-10-06")])
def test_lunar_matches_known_holidays(y, m, d, want):
    assert fresh().solar_date({"calendar": "lunar", "month": m, "day": d}, y).isoformat() == want


def test_lunar_december_lands_in_next_solar_year(pk):
    pk.at("2027-01-05T09:00:00")
    pk.add("엄마", 12, 10, calendar="lunar")
    assert pk.one()["date"].startswith("2027-01")


def test_leap_day_uses_feb_28(pk):
    pk.at("2027-02-01T09:00:00")
    pk.add(month=2, day=29)
    assert pk.one()["date"] == "2027-02-28"


def test_light_mode_speaks_once(pk):
    pk.add()
    assert pk.run("2026-06-10T00:00:00", 14) == [("06-19 10:00", "내일 민지 생일이에요. 저 딱 한 번만 말하는 거예요.")]


def test_nag_mode_full_schedule_is_bounded(pk):
    pk.add(nag=True)
    got = [t for t, _ in pk.run("2026-06-10T00:00:00", 16)]
    assert got == ["06-13 10:00", "06-15 10:00", "06-17 10:00", "06-18 10:00", "06-19 10:00",
                   "06-20 10:00", "06-20 14:00", "06-20 19:00", "06-21 10:00"]


def test_plan_quiets_until_the_day_before(pk):
    i = pk.add(nag=True)
    pk.at("2026-06-13T11:00:00")
    assert pk.post("plan", {"id": i, "pick": "meal", "words": "냉면 먹자"})[0] == 200
    got = pk.run("2026-06-13T11:30:00", 7)
    assert [t for t, _ in got] == ["06-19 10:00", "06-20 10:00"]
    assert "냉면 먹자" in got[0][1]


@pytest.mark.parametrize("status", ["done", "skipped"])
def test_close_stops_this_year_but_not_next(pk, status):
    i = pk.add(nag=True)
    pk.at("2026-06-20T10:10:00")
    pk.post("close", {"id": i, "status": status})
    assert pk.run("2026-06-20T10:30:00", 5) == []
    pk.at("2027-06-13T10:00:00")
    assert len(pk.nags()) == 1


def test_snooze_evening(pk):
    i = pk.add(nag=True)
    pk.at("2026-06-20T10:00:00")
    pk.nags()
    pk.post("snooze", {"id": i, "until": "evening"})
    assert [t for t, _ in pk.run("2026-06-20T10:30:00", 1)] == ["06-20 19:00", "06-21 10:00"]


def test_missed_alerts_collapse_and_respect_quiet_hours(pk):
    pk.add(nag=True)
    pk.at("2026-06-19T23:00:00")
    assert pk.nags() == []
    pk.at("2026-06-20T09:00:00")
    assert len(pk.nags()) == 1
    assert pk.nags() == []


def test_light_alert_missed_past_the_day_is_dropped(pk):
    pk.add()
    pk.at("2026-06-21T10:00:00")
    assert pk.nags() == []


def test_pause_and_resume_does_not_burst(pk):
    pk.add(nag=True)
    pk.post("pause", {"paused": True})
    assert pk.run("2026-06-12T00:00:00", 5) == []
    pk.at("2026-06-17T12:00:00")
    pk.post("pause", {"paused": False})
    assert pk.nags() == []
    pk.at("2026-06-18T10:00:00")
    assert len(pk.nags()) == 1


def test_belated_turn_can_still_be_closed(pk):
    i = pk.add(nag=True)
    pk.at("2026-06-21T12:00:00")
    assert pk.one()["days"] == -1
    pk.post("close", {"id": i, "status": "done"})
    assert pk.one()["date"] == "2027-06-20"


def test_memorial_is_calm(pk):
    pk.add("할아버지", kind="memorial", nag=True)
    got = pk.run("2026-06-10T00:00:00", 14)
    assert [t for t, _ in got] == ["06-17 10:00", "06-19 10:00", "06-20 10:00"]
    assert not any("AI" in x or "또 저예요" in x for _, x in got)


def test_words_are_required(pk):
    i = pk.add(nag=True)
    assert pk.post("plan", {"id": i, "pick": "gift", "words": "  "})[0] == 400
    assert pk.one()["pick"] is None


def test_prep_offers_but_does_not_choose(pk):
    i = pk.add(nag=True)
    opt = {"pick": "meal", "title": "평양냉면"}
    assert pk.post("prep", {"id": i, "options": [opt]})[0] == 200
    assert pk.one()["options"] == [opt] and pk.one()["pick"] is None
    assert pk.post("prep", {"id": i, "options": [opt] * 4})[0] == 400


def test_adding_twice_keeps_one(pk):
    assert pk.add() == pk.add()
    assert len(pk.get()[1]["events"]) == 1


@pytest.mark.parametrize("bad", [{"month": 2, "day": 30}, {"month": 13, "day": 1}, {"month": True, "day": 1},
                                 {"month": 1, "day": 31, "calendar": "lunar"}, {"month": 1, "day": 1, "year": 3000}])
def test_bad_dates(pk, bad):
    assert pk.post("events", {"name": "a", **bad})[0] == 400


def test_shared_member_sees_nothing(pk):
    pk.add()
    assert pk.get({"X-User-Role": "member"})[0] == 403
    assert pk.get({"X-User-Role": "owner"})[0] == 200


def test_delete(pk):
    i = pk.add()
    assert pk.post("events/delete", {"id": i})[1]["events"] == []


def test_check_script(pk):
    def check():
        return subprocess.run([sys.executable, ROOT / "check.py", pk.db]).returncode
    assert check() == 1  # DB 없음
    pk.add()
    assert check() == 1 or pk.one()["next_at"] <= time.time()
    con = sqlite3.connect(pk.db)
    con.execute("UPDATE events SET next_at=1")
    con.commit()
    con.close()
    awake = 9 <= time.gmtime(time.time() + 9 * 3600).tm_hour < 21
    assert check() == (0 if awake else 1)
    assert oct(os.stat(pk.db).st_mode)[-3:] == "600"


def test_update_keeps_plan_unless_date_moves(pk):
    i = pk.add(nag=True)
    pk.post("plan", {"id": i, "pick": "call", "words": "전화"})
    base = {"id": i, "kind": "birthday", "calendar": "solar", "month": 6, "nag": True}
    assert pk.post("events/update", {**base, "name": "민지야", "day": 20})[0] == 200
    assert (pk.one()["name"], pk.one()["words"]) == ("민지야", "전화")
    pk.post("events/update", {**base, "name": "민지야", "day": 21})
    assert (pk.one()["date"], pk.one()["words"]) == ("2026-06-21", None)
    assert pk.post("events/update", {**base, "name": "", "day": 21})[0] == 400
