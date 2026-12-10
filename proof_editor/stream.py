"""传输层：长度前缀分帧 + 乱序包大小/中途暂停免疫。

只要底层事件到达的先后顺序不变，调用方可以按任意字节大小切块投喂，
也可以随时暂停应用（事件继续缓存）再恢复，引擎状态始终与完整日志一致。
"""

import json
from collections import deque

from .events import event_from_dict, event_to_dict
from .engine import Engine


def frame_event(ev):
    """单条事件编码为一帧：8 位十六进制长度 + UTF-8 JSON 负载。"""
    payload = json.dumps(event_to_dict(ev), ensure_ascii=False).encode("utf-8")
    return f"{len(payload):08x}".encode("ascii") + payload


def split_frames(buf):
    """从 bytearray 中取出所有完整帧的负载，就地保留残余半帧。"""
    frames = []
    while len(buf) >= 8:
        length = int(bytes(buf[:8]), 16)
        if len(buf) < 8 + length:
            break
        frames.append(bytes(buf[8:8 + length]))
        del buf[:8 + length]
    return frames


class IngestStream:
    def __init__(self, base_text="", engine=None):
        self.engine = engine or Engine(base_text)
        self._buf = bytearray()
        self._queued = deque()   # 暂停期间完整解析、等待应用的事件
        self.paused = False
        self.applied = 0

    def feed_bytes(self, data):
        """投喂任意大小的字节块，返回本次真正应用进引擎的事件数。"""
        self._buf.extend(data)
        applied_now = 0
        for payload in split_frames(self._buf):
            ev = event_from_dict(json.loads(payload.decode("utf-8")))
            if self.paused:
                self._queued.append(ev)
            else:
                self.engine.apply(ev)
                self.applied += 1
                applied_now += 1
        return applied_now

    def pause(self):
        self.paused = True

    def resume(self):
        """恢复时把暂停期间缓存的事件严格按到达顺序应用，返回应用条数。"""
        self.paused = False
        n = 0
        while self._queued:
            self.engine.apply(self._queued.popleft())
            self.applied += 1
            n += 1
        return n

    def pending_count(self):
        return len(self._queued)
