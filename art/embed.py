"""그림을 webp로 줄여 index.html 의 IMG 줄에 넣는다. 사용: python3 art/embed.py <png 폴더> (cwebp 필요)"""
import base64, json, pathlib, re, subprocess, sys, tempfile
src = pathlib.Path(sys.argv[1]); page = pathlib.Path(__file__).parent.parent / "mini-app/index.html"
BIG = "hello wake sleep ring ready done doubt calm".split()
SMALL = dict(message="message", call="phone", meal="meal", visit="visit", gift="gift", other="star", birthday="cake", anniversary="heart", memorial="candle")
def pack(name, size, q):
    with tempfile.NamedTemporaryFile(suffix=".webp") as t:
        subprocess.run(["cwebp", "-quiet", "-q", str(q), "-alpha_q", "80", "-m", "6", "-resize", str(size), str(size), str(src / f"{name}.png"), "-o", t.name], check=True)
        return "data:image/webp;base64," + base64.b64encode(pathlib.Path(t.name).read_bytes()).decode()
img = {n: pack(n, 560, 78) for n in BIG} | {k: pack(v, 200, 78) for k, v in SMALL.items()}
s = page.read_text(); s, n = re.subn(r"const IMG = \{.*?\};", lambda _: "const IMG = " + json.dumps(img) + ";", s, count=1); assert n == 1
page.write_text(s); print(len(s.encode()) // 1024, "KB")
