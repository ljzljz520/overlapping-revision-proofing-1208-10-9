"""已签稿快照：定位随当时版本整体保存，重开后按作者和原始字位原样复现。"""

import json

from .events import event_from_dict
from .engine import Engine

SNAPSHOT_VERSION = 1


def save_snapshot(engine, path, signed_by=None, note=""):
    """把当前版本连同完整事件日志落盘。重开 = 从日志确定性回放。"""
    from .events import event_to_dict

    doc = {
        "version": SNAPSHOT_VERSION,
        "base_text": engine.base_text,
        "signed_by": signed_by,
        "note": note,
        "final_text": engine.render()[0],
        "events": [event_to_dict(ev) for ev in engine.event_log()],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    return path


def load_snapshot(path):
    """重开快照：回放日志，并校验回放结果与签稿时终稿逐字一致。"""
    with open(path, "r", encoding="utf-8") as f:
        doc = json.load(f)
    if doc["version"] != SNAPSHOT_VERSION:
        raise ValueError(f"unsupported snapshot version: {doc['version']!r}")
    events = [event_from_dict(d) for d in doc["events"]]
    engine = Engine.replay(doc["base_text"], events)
    final_text, _ = engine.render()
    if final_text != doc["final_text"]:
        raise RuntimeError("snapshot replay mismatch: final text differs from signed copy")
    return {
        "engine": engine,
        "signed_by": doc.get("signed_by"),
        "note": doc.get("note", ""),
        "signed_final_text": doc["final_text"],
    }
