"""把并页比对结果渲染成可直接点开的单文件差异页（纯标准库、离线可用）。

差异页把每一对页左右并排，逐字着色；第一处真正生效的字带
``id="first-effective-char"``，打开页面即定位（URL 带 ``#first-effective-char``
或页面脚本自动滚动到该处）。
"""

from __future__ import annotations

import html
import json
from typing import Any

from .archive import EditionComparison, Sample
from .diffing import DiffResult

_CSS = """
:root { --old:#8a6d3b; --old-bg:#fcf8e3; --new:#3c763d; --new-bg:#dff0d8;
        --del:#a94442; --del-bg:#f2dede; --ins:#31708f; --ins-bg:#d9edf7;
        --first:#c0392b; }
* { box-sizing: border-box; }
body { font-family: "Noto Serif CJK SC","Songti SC","SimSun",serif; margin:0;
       background:#f4f5f7; color:#222; }
header { background:#1f2d3d; color:#fff; padding:18px 28px; }
header h1 { margin:0 0 6px; font-size:20px; }
header .meta { font-size:13px; opacity:.85; font-family:ui-monospace,monospace; }
.banner { margin:16px 28px; padding:12px 16px; border-radius:8px;
          background:#fff8e1; border:1px solid #ffe082; font-size:15px; }
.banner a { color:var(--first); font-weight:700; text-decoration:none; }
.pages { padding:0 28px 40px; display:flex; flex-direction:column; gap:18px; }
.page-row { background:#fff; border:1px solid #dde1e7; border-radius:10px;
            overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,.06); }
.page-head { padding:8px 16px; background:#eef1f5; font-size:13px;
             font-family:ui-monospace,monospace; color:#555;
             display:flex; justify-content:space-between; }
.columns { display:grid; grid-template-columns:1fr 1fr; }
.column { padding:16px 18px; min-height:96px; line-height:2.1; font-size:20px;
          word-break:break-all; white-space:pre-wrap; }
.column.old { border-right:1px solid #e3e6ea; background:var(--old-bg); }
.column.new { background:var(--new-bg); }
.column .col-tag { display:block; font-size:12px; font-family:ui-monospace,monospace;
                   color:#777; margin-bottom:8px; }
.ch { border-radius:3px; padding:0 1px; }
.ch.eq { color:#222; }
.ch.replace-old, .ch.delete { background:var(--del-bg); color:var(--del);
                               text-decoration:line-through; }
.ch.replace-new, .ch.insert { background:var(--ins-bg); color:var(--ins);
                               font-weight:700; }
.ch.first-effective { outline:3px solid var(--first); outline-offset:1px;
                      background:#ffd54f !important; color:#b71c1c !important;
                      animation:pulse 1.2s ease-in-out 3; }
@keyframes pulse { 0%,100%{ box-shadow:0 0 0 0 rgba(192,57,43,.5);}
                   50%{ box-shadow:0 0 0 8px rgba(192,57,43,0);} }
.legend { margin:0 28px 10px; font-size:13px; color:#555; }
.legend span { display:inline-block; margin-right:14px; }
.swatch { display:inline-block; width:12px; height:12px; border-radius:3px;
          vertical-align:-1px; margin-right:4px; }
"""

_JS = """
window.addEventListener('load', function () {
  var el = document.getElementById('first-effective-char');
  if (el) { el.scrollIntoView({behavior:'smooth', block:'center'}); }
});
"""


def _char_spans(
    page_text: str,
    node_ids: tuple[int, ...] | None,
    diff: DiffResult,
    side: str,
    anchor_node: int | None,
) -> str:
    """按 diff 段把一页文本渲染成带着色与字位 data 属性的 span 序列。"""
    # 该页 diff 的段坐标就是页内坐标（PageComparison 直接对页文本做 diff）
    out: list[str] = []
    for tag, i1, i2, j1, j2 in diff.segments:
        if side == "old":
            lo, hi = i1, i2
            ids = node_ids
        else:
            lo, hi = j1, j2
            ids = node_ids
        for pos in range(lo, hi):
            ch = page_text[pos]
            nid = ids[pos] if ids is not None and pos < len(ids) else -1
            if tag == "equal":
                cls = "ch eq"
            elif tag == "replace":
                cls = "ch replace-old" if side == "old" else "ch replace-new"
            elif tag == "delete":
                cls = "ch delete" if side == "old" else "ch eq"
            else:  # insert
                cls = "ch eq" if side == "old" else "ch insert"
            anchored = anchor_node is not None and nid == anchor_node
            if anchored:
                cls += " first-effective"
            attr_id = ' id="first-effective-char"' if anchored else ""
            out.append(
                f'<span class="{cls}" data-node="{nid}" data-pos="{pos}"{attr_id}>'
                f"{html.escape(ch)}</span>"
            )
    return "".join(out)


def _first_summary(comp: EditionComparison) -> dict[str, Any]:
    h = comp.first_effective
    if h is None:
        return {"char": None, "position": None, "node": None, "page": None}
    if h.effective_side == "new" and h.new is not None:
        ch = h.new.text[0]
        pos = h.new.start
        node = h.new.node_ids[0]
        page = comp.new.page_of_position(pos)
    else:
        ch = h.old.text[0] if h.old else None
        pos = h.old.start if h.old else h.effective_pos
        node = h.old.node_ids[0] if h.old else h.effective_node
        page = comp.old.page_of_position(pos)
    return {"char": ch, "position": pos, "node": node, "page": page}


def render_diff_html(comp: EditionComparison, *, title: str | None = None) -> str:
    """生成两份留样的并页差异单页 HTML。"""
    old, new = comp.old, comp.new
    first = _first_summary(comp)
    anchor_node = comp.first_effective.effective_node if comp.first_effective else None
    anchor_side = comp.first_effective.effective_side if comp.first_effective else None

    page_rows: list[str] = []
    for pc in comp.pages:
        old_html = _char_spans(
            pc.old_page.text if pc.old_page else "",
            pc.old_page.node_ids if pc.old_page else None,
            pc.diff,
            "old",
            anchor_node if anchor_side == "old" else None,
        )
        new_html = _char_spans(
            pc.new_page.text if pc.new_page else "",
            pc.new_page.node_ids if pc.new_page else None,
            pc.diff,
            "new",
            anchor_node if anchor_side == "new" else None,
        )
        old_col = (
            '<div class="column old"><span class="col-tag">旧签 · '
            f"{html.escape(old.issue_no)} · 第 {pc.index + 1} 页</span>"
            f"{old_html}</div>"
        )
        new_col = (
            '<div class="column new"><span class="col-tag">新签 · '
            f"{html.escape(new.issue_no)} · 第 {pc.index + 1} 页</span>"
            f"{new_html}</div>"
        )
        old_len = len(pc.old_page.text) if pc.old_page else 0
        new_len = len(pc.new_page.text) if pc.new_page else 0
        page_rows.append(
            f'<section class="page-row"><div class="page-head">'
            f"<span>PAGE {pc.index + 1} / {max(len(old.pages), len(new.pages))}</span>"
            f"<span>旧 {old_len} 字 → 新 {new_len} 字</span></div>"
            f'<div class="columns">{old_col}{new_col}</div></section>'
        )

    if first["char"] is not None:
        banner = (
            '<div class="banner">第一处真正生效的字：'
            f'<a href="#first-effective-char">「{html.escape(first["char"])}」</a>'
            f'（新稿显示位置第 {first["position"]} 字 · 稳定字位节点 '
            f'#{first["node"]} · 第 {first["page"] + 1} 页）。'
            "本页打开即自动定位到该字。</div>"
        )
    else:
        banner = '<div class="banner">两版全文逐字一致，没有生效差异。</div>'

    legend = (
        '<div class="legend">'
        '<span><i class="swatch" style="background:#f2dede"></i>旧字（被更正）</span>'
        '<span><i class="swatch" style="background:#d9edf7"></i>新字（更正写法）</span>'
        '<span><i class="swatch" style="background:#ffd54f"></i>第一处生效字</span>'
        "</div>"
    )

    doc_title = title or f"并页比对 {old.issue_no} → {new.issue_no}"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(doc_title)}</title>
<style>{_CSS}</style>
</head>
<body>
<header>
  <h1>{html.escape(doc_title)}</h1>
  <div class="meta">旧签发 {html.escape(old.issue_no)}（{html.escape(old.signed_by or '—')}
    {html.escape(old.title)}） · 确认序号 {old.table_seq} · 哈希 {old.content_hash[:12]}<br>
    新签发 {html.escape(new.issue_no)}（{html.escape(new.signed_by or '—')}
    {html.escape(new.title)}） · 确认序号 {new.table_seq} · 哈希 {new.content_hash[:12]}
    {(' · 截止点 ' + html.escape(new.cutoff)) if new.cutoff else ''}</div>
</header>
{banner}
{legend}
<main class="pages">
{''.join(page_rows)}
</main>
<script>{_JS}</script>
</body>
</html>
"""


def render_issue_html(sample: Sample, *, title: str | None = None) -> str:
    """单个签发号调出的完整刊本页（页序卡片）。"""
    cards: list[str] = []
    for p in sample.pages:
        spans = "".join(
            f'<span class="ch eq" data-node="{nid}" data-pos="{p.start + k}">'
            f"{html.escape(ch)}</span>"
            for k, (ch, nid) in enumerate(zip(p.text, p.node_ids))
        )
        cards.append(
            f'<section class="page-row"><div class="page-head">'
            f"<span>第 {p.index + 1} 页</span>"
            f"<span>全局字位 {p.start}–{p.end}</span></div>"
            f'<div class="column new" style="border-right:none">{spans}</div></section>'
        )
    doc_title = title or f"留样 {sample.issue_no}"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(doc_title)}</title>
<style>{_CSS}</style>
</head>
<body>
<header>
  <h1>{html.escape(doc_title)}</h1>
  <div class="meta">签发号 {html.escape(sample.issue_no)} · 签发人 {html.escape(sample.signed_by or '—')}
    · {html.escape(sample.title)}<br>
    全文 {len(sample.text)} 字 · {sample.page_count} 页 · 哈希 {sample.content_hash[:12]}
    {(' · 截止点 ' + html.escape(sample.cutoff)) if sample.cutoff else ''}</div>
</header>
<main class="pages">{''.join(cards)}</main>
<script>{_JS}</script>
</body>
</html>
"""


def diff_json(comp: EditionComparison) -> str:
    return json.dumps(comp.to_dict(), ensure_ascii=False, indent=2)
