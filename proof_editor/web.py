"""留样档案的最小浏览器界面（标准库 http.server，无第三方依赖）。

编辑在首页输入签发号即可调出该次签出去的完整刊本；选择两份签发号即可打开
并页差异页，差异页自动定位第一处真正生效的字。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .archive import SampleArchive
from .diffpage import render_diff_html, render_issue_html, diff_json

_HOME_CSS = """
body{font-family:-apple-system,"Noto Sans CJK SC","Segoe UI",sans-serif;
 background:#f4f5f7;margin:0;color:#222}
header{background:#1f2d3d;color:#fff;padding:22px 32px}
main{max-width:960px;margin:24px auto;padding:0 20px}
.card{background:#fff;border:1px solid #dde1e7;border-radius:10px;
 padding:20px 24px;margin-bottom:18px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
input[type=text]{padding:10px 12px;font-size:15px;border:1px solid #c8ced8;
 border-radius:6px;width:260px}
button{padding:10px 18px;font-size:15px;border:0;border-radius:6px;
 background:#2563eb;color:#fff;cursor:pointer;margin-left:8px}
a{color:#2563eb;text-decoration:none} a:hover{text-decoration:underline}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #eef1f5}
code{background:#eef1f5;padding:1px 6px;border-radius:4px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.muted{color:#777;font-size:13px}
"""


def render_home(archive: SampleArchive) -> str:
    rows = []
    for i, s in enumerate(archive.samples):
        prev_link = ""
        if i > 0:
            prev = archive.samples[i - 1].issue_no
            prev_link = (
                f' · <a href="/diff?a={prev}&amp;b={s.issue_no}">与上一期并页比对</a>'
            )
        rows.append(
            "<tr>"
            f'<td><code>{_esc(s.issue_no)}</code></td>'
            f"<td>{_esc(s.signed_by)}</td>"
            f"<td>{_esc(s.title)}</td>"
            f"<td>{len(s.text)} 字 / {s.page_count} 页</td>"
            f'<td><a href="/issue?no={_esc(s.issue_no)}">调出刊本</a>{prev_link}</td>'
            "</tr>"
        )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>留样档案 · 签发回溯</title><style>{_HOME_CSS}</style></head>
<body>
<header><h1 style="margin:0 0 6px;font-size:22px">留样档案</h1>
<div class="muted" style="color:#c7d0dd">按签发时刻随时回溯 · 共 {len(archive.samples)} 份留样</div></header>
<main>
  <section class="card">
    <h2 style="margin-top:0;font-size:17px">按签发号调刊本</h2>
    <form class="row" action="/issue" method="get">
      <input type="text" name="no" placeholder="输入签发号，如 QF-2026-001" required>
      <button type="submit">调出留样</button>
    </form>
  </section>
  <section class="card">
    <h2 style="margin-top:0;font-size:17px">两版并页比对</h2>
    <form class="row" action="/diff" method="get">
      <input type="text" name="a" placeholder="旧签发号" required>
      <span>→</span>
      <input type="text" name="b" placeholder="新签发号" required>
      <button type="submit">打开差异页</button>
    </form>
    <p class="muted">差异页会自动定位到第一处真正生效的字。</p>
  </section>
  <section class="card">
    <h2 style="margin-top:0;font-size:17px">全部留样</h2>
    <table><thead><tr><th>签发号</th><th>签发人</th><th>题名</th><th>规模</th><th>操作</th></tr></thead>
    <tbody>{''.join(rows) or '<tr><td colspan=5 class=muted>档案为空</td></tr>'}</tbody></table>
  </section>
</main></body></html>
"""


def _esc(s: str) -> str:
    return (
        str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def make_handler(archive: SampleArchive):
    class ArchiveHandler(BaseHTTPRequestHandler):
        server_version = "ProofArchive/1.0"

        def log_message(self, fmt, *args):  # 安静
            return

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _html(self, status: int, text: str) -> None:
            self._send(status, text.encode("utf-8"), "text/html; charset=utf-8")

        def _json(self, status: int, obj) -> None:
            self._send(
                status,
                json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            q = parse_qs(parsed.query)

            try:
                if path in ("/", "/index.html"):
                    self._html(200, render_home(archive))
                    return

                if path == "/issue" or path.startswith("/issue/"):
                    no = q.get("no", [None])[0]
                    if no is None and path.startswith("/issue/"):
                        no = path[len("/issue/"):].strip("/")
                    if not no:
                        self._html(400, "<h1>缺少签发号</h1><p><a href='/'>返回</a></p>")
                        return
                    sample = archive.get(no)
                    self._html(200, render_issue_html(sample))
                    return

                if path == "/diff":
                    a = q.get("a", [None])[0]
                    b = q.get("b", [None])[0]
                    if not a or not b:
                        self._html(400, "<h1>需要 a 与 b 两个签发号</h1><p><a href='/'>返回</a></p>")
                        return
                    comp = archive.compare(a, b)
                    self._html(200, render_diff_html(comp))
                    return

                if path == "/api/issue":
                    no = q.get("no", [None])[0]
                    self._json(200, archive.get(no).to_dict())
                    return

                if path == "/api/diff":
                    a = q.get("a", [None])[0]
                    b = q.get("b", [None])[0]
                    self._json(200, archive.compare(a, b).to_dict())
                    return

                if path == "/api/health":
                    self._json(200, {"ok": True, "samples": len(archive.samples)})
                    return

                self._html(404, "<h1>404</h1><p><a href='/'>返回档案首页</a></p>")

            except KeyError as exc:
                self._json(404, {"error": f"unknown issuance number: {exc.args[0]}"})
            except Exception as exc:  # 边界内统一报错，不拖垮服务
                self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

    return ArchiveHandler


def start_server(archive: SampleArchive, host: str = "127.0.0.1", port: int = 0):
    """启动后台线程 HTTP 服务，返回 (httpd, thread)。"""
    httpd = ThreadingHTTPServer((host, port), make_handler(archive))
    thread = threading.Thread(target=httpd.serve_forever, name="proof-archive-http", daemon=True)
    thread.start()
    return httpd, thread
