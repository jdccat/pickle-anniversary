"""예약 작업의 확인 스크립트. 보낼 알림이 있으면 0, 없으면 1로 끝난다.

쓰는 법: python3 check.py <앱 데이터 폴더>/anniversary.db
"""
import sqlite3
import sys
import time
from pathlib import Path

try:
    hour = time.gmtime(time.time() + 9 * 3600).tm_hour
    con = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    due = con.execute("SELECT COUNT(*) FROM events WHERE next_at <= ?", (time.time(),)).fetchone()[0]
except (IndexError, sqlite3.Error) as e:
    print(f"확인하지 못함: {e}", file=sys.stderr)
    sys.exit(1)
sys.exit(0 if due and 9 <= hour < 21 else 1)
