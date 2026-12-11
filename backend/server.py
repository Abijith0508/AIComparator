"""Local server for the inspector. Stdlib only; binds to localhost (no data leaves the machine).

  POST /api/extract?name=<file name>   body = raw file bytes  ->  {"doc": Doc, "overlays": [png data URLs]}
  GET  /api/keys                       the key list per document type (backend/keys.json)
  PUT  /api/keys                       body = the whole key list; validated, then saved
  GET  /                               the built React app (frontend/dist)

Run (from backend/): uv run python server.py [port]
"""
import base64
import json
import os
import sys
import tempfile
import traceback
from dataclasses import asdict
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from layer1 import extract, overlays
from layer2 import keys

DIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend", "dist")
MAX_BYTES = 50 * 2**20


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=DIST, **k)

    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlparse(self.path).path == "/api/keys":
            return self.reply(200, keys.load())
        super().do_GET()

    def do_PUT(self):
        if urlparse(self.path).path != "/api/keys":
            return self.reply(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 2**20:
                return self.reply(400, {"error": "send the key list as JSON (at most 1 MB)"})
            return self.reply(200, keys.save(json.loads(self.rfile.read(n))))
        except (ValueError, UnicodeDecodeError) as e:  # JSONDecodeError is a ValueError
            return self.reply(400, {"error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/api/extract":
            return self.reply(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= MAX_BYTES:
            return self.reply(413 if n else 400, {"error": f"send 1 byte to {MAX_BYTES // 2**20} MB of file data"})
        name = os.path.basename(parse_qs(u.query).get("name", ["upload"])[0]) or "upload"
        data = self.rfile.read(n)
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, name)
                with open(path, "wb") as f:
                    f.write(data)
                doc = extract(path)
                pngs = overlays(path, doc)
            self.reply(200, {
                "doc": asdict(doc),
                "overlays": ["data:image/png;base64," + base64.b64encode(p).decode() for p in pngs],
            })
        except Exception as e:
            traceback.print_exc()
            self.reply(500, {"error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    if not os.path.isdir(DIST):
        print("../frontend/dist not built: API only (run `npm run build` in frontend/, or use `npm run dev`)")
    print(f"Layer 1 test server on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
