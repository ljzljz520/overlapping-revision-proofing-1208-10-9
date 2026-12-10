"""逻辑指令的分片传输与“整条确认”事件表。

两层切分都被支持且互不污染：

1. 逻辑层：一条指令（更正批 / 签发标记）被切成若干带 ``cmd_id`` 的
   :class:`Fragment`，不同指令的分片可以乱序交错到达；重组器只在某条指令
   的**最后一片到齐且摘要校验通过**时才确认整条指令；
2. 字节层：每个分片再用既有 8 位长度前缀分帧，调用方可按任意字节数切块、
   随时暂停后续收，残余半帧由缓冲保留。

权威事件表严格按“整条指令真正确认的先后”排序（``ConfirmedCommand.order``），
而不是按第一片开始传输的时刻。于是：

- 更正指令在截止前只到了一半 -> 它尚未确认 -> 不进事件表、不进引擎；
- 截止签发标记先完整确认 -> 先冻出旧写法留样；
- 更正末片在截止后到齐 -> 才以确认序号入表并应用；
- 其后的合法新签 -> 独立冻一份新页。

无论分片多碎、字节怎么切、是否暂停续收，只要分片到达次序相同，确认表与
各版留样就逐字一致。
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable

from .archive import IssueMarker, SampleArchive
from .events import event_from_dict
from .stream import split_frames

FRAGMENT_TAG = "pfrag"


@dataclass(frozen=True)
class Fragment:
    """一条逻辑指令的一个分片。"""

    cmd_id: str
    index: int
    count: int
    data: str
    digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tag": FRAGMENT_TAG,
            "cid": self.cmd_id,
            "i": self.index,
            "n": self.count,
            "d": self.data,
            "h": self.digest,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Fragment":
        if d.get("tag") != FRAGMENT_TAG:
            raise ValueError(f"not a fragment frame: {d.get('tag')!r}")
        return cls(
            cmd_id=d["cid"],
            index=int(d["i"]),
            count=int(d["n"]),
            data=d["d"],
            digest=d.get("h"),
        )


@dataclass(frozen=True)
class ConfirmedCommand:
    """整条指令确认后进入权威事件表的一行。"""

    cmd_id: str
    order: int                      # 确认次序（统一事件表序号，0 起）
    kind: str                       # "rev" | "issue"
    envelope: dict[str, Any]
    started_arrival: int            # 第一片到达时的分片时序位置
    confirmed_arrival: int          # 末片到达（确认）时的分片时序位置
    fragment_count: int
    digest_ok: bool = True
    engine_seqs: tuple[int, ...] = ()


def fragment_payload_digest(payload_text: str) -> str:
    return hashlib.sha256(payload_text.encode("utf-8")).hexdigest()


def split_payload(payload_text: str, pieces: int) -> tuple[str, ...]:
    """把指令 JSON 文本切成 ``pieces`` 个非空字符块（块边界不切断语义，重组按串拼接）。"""
    if pieces <= 0:
        raise ValueError("pieces must be positive")
    n = len(payload_text)
    if pieces > n:
        raise ValueError(f"cannot split {n}-char payload into {pieces} non-empty pieces")
    q, r = divmod(n, pieces)
    sizes = [q + (1 if i < r else 0) for i in range(pieces)]
    out, pos = [], 0
    for size in sizes:
        out.append(payload_text[pos:pos + size])
        pos += size
    return tuple(out)


def make_fragments(
    cmd_id: str,
    envelope: dict[str, Any],
    pieces: int = 3,
    *,
    digest: bool = True,
) -> tuple[Fragment, ...]:
    """把一条指令信封编码并切成 ``pieces`` 个分片。"""
    payload_text = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    checksum = fragment_payload_digest(payload_text) if digest else None
    chunks = split_payload(payload_text, pieces)
    return tuple(
        Fragment(cmd_id=cmd_id, index=i, count=pieces, data=chunk, digest=checksum)
        for i, chunk in enumerate(chunks)
    )


def frame_fragment(frag: Fragment) -> bytes:
    """分片 -> 长度前缀帧（与 proof_editor.stream 的分帧格式完全一致）。"""
    payload = json.dumps(frag.to_dict(), ensure_ascii=False).encode("utf-8")
    return f"{len(payload):08x}".encode("ascii") + payload


def fragments_to_wire(fragments: Iterable[Fragment]) -> bytes:
    return b"".join(frame_fragment(f) for f in fragments)


class CommandReassembler:
    """按 cmd_id 收集分片，整条到齐且摘要正确时吐出确认指令。"""

    def __init__(self) -> None:
        self._parts: dict[str, dict[int, str]] = {}
        self._count: dict[str, int] = {}
        self._digest: dict[str, str | None] = {}
        self._first_arrival: dict[str, int] = {}
        self._confirmed = 0

    @property
    def confirmed_count(self) -> int:
        return self._confirmed

    def pending(self, cmd_id: str) -> int:
        return len(self._parts.get(cmd_id, ()))

    def feed(self, frag: Fragment, *, arrival: int) -> ConfirmedCommand | None:
        if frag.count <= 0:
            raise ValueError("fragment count must be positive")
        if not (0 <= frag.index < frag.count):
            raise ValueError(
                f"fragment index {frag.index} out of range for {frag.cmd_id!r}/{frag.count}"
            )
        known_count = self._count.get(frag.cmd_id)
        if known_count is not None and known_count != frag.count:
            raise ValueError(
                f"inconsistent fragment count for {frag.cmd_id!r}: "
                f"{known_count} vs {frag.count}"
            )

        if frag.cmd_id not in self._parts:
            self._parts[frag.cmd_id] = {}
            self._count[frag.cmd_id] = frag.count
            self._digest[frag.cmd_id] = frag.digest
            self._first_arrival[frag.cmd_id] = arrival
        elif self._digest[frag.cmd_id] != frag.digest:
            raise ValueError(f"inconsistent digest for command {frag.cmd_id!r}")

        # 重复分片按幂等重投处理，不影响集齐判定
        self._parts[frag.cmd_id][frag.index] = frag.data

        parts = self._parts[frag.cmd_id]
        if len(parts) < frag.count:
            return None
        if set(parts) != set(range(frag.count)):
            return None

        payload_text = "".join(parts[i] for i in range(frag.count))
        checksum = self._digest[frag.cmd_id]
        digest_ok = True
        if checksum is not None:
            digest_ok = fragment_payload_digest(payload_text) == checksum
            if not digest_ok:
                raise ValueError(f"command {frag.cmd_id!r} digest mismatch")

        envelope = json.loads(payload_text)
        if not isinstance(envelope, dict):
            raise ValueError(f"command {frag.cmd_id!r} payload is not a JSON object")

        order = self._confirmed
        self._confirmed += 1
        cmd = ConfirmedCommand(
            cmd_id=frag.cmd_id,
            order=order,
            kind=str(envelope.get("cmd", "rev")),
            envelope=envelope,
            started_arrival=self._first_arrival[frag.cmd_id],
            confirmed_arrival=arrival,
            fragment_count=frag.count,
            digest_ok=digest_ok,
        )
        # 释放重组缓冲（指令已确认，后续重投由上层/日志负责）
        del self._parts[frag.cmd_id]
        del self._count[frag.cmd_id]
        del self._digest[frag.cmd_id]
        del self._first_arrival[frag.cmd_id]
        return cmd


class ArchiveIngest:
    """分片字节流 / 分片对象 -> 确认事件表 -> 留样档案 的驱动管道。"""

    def __init__(
        self,
        archive: SampleArchive | None = None,
        *,
        base_text: str = "",
        page_size: int = 24,
    ) -> None:
        self.archive = archive or SampleArchive(base_text=base_text, page_size=page_size)
        self.reassembler = CommandReassembler()
        self.table: list[ConfirmedCommand] = []
        self._buf = bytearray()
        self._queued: deque[ConfirmedCommand] = deque()
        self.paused = False
        self._arrival = 0
        self.engine_seqs_by_cmd: dict[str, tuple[int, ...]] = {}
        self.sample_by_cmd: dict[str, Any] = {}

    # ---- 输入 -------------------------------------------------------------

    def feed_fragment(self, frag: Fragment) -> ConfirmedCommand | None:
        """投递一个分片（到达次序即权威时序），返回本次新确认的指令。"""
        arrival = self._arrival
        self._arrival += 1
        cmd = self.reassembler.feed(frag, arrival=arrival)
        if cmd is None:
            return None
        self.table.append(cmd)
        if self.paused:
            self._queued.append(cmd)
        else:
            self._apply_confirmed(cmd)
        return cmd

    def feed_bytes(self, data: bytes) -> int:
        """投喂任意大小的字节块；返回本次从帧中解析出的分片数。"""
        self._buf.extend(data)
        parsed = 0
        for payload in split_frames(self._buf):
            frag = Fragment.from_dict(json.loads(payload.decode("utf-8")))
            self.feed_fragment(frag)
            parsed += 1
        return parsed

    def feed_wire(self, wire: bytes, *, chunk_size: int | None = None,
                  rng=None) -> int:
        """按固定或随机字节切块喂完整条 wire，返回解析分片数（测试/便捷用）。"""
        pos = 0
        parsed = 0
        while pos < len(wire):
            if chunk_size is None:
                assert rng is not None
                step = rng.randint(1, 16)
            else:
                step = chunk_size
            parsed += self.feed_bytes(wire[pos:pos + step])
            pos += step
        return parsed

    def mark_cutoff(self, name: str) -> int:
        """在当前分片到达时序上标记一个截止点，返回其位置。"""
        self.archive.cutoffs[name] = self._arrival
        return self._arrival

    # ---- 暂停 / 续收 -----------------------------------------------------

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> int:
        """恢复后把暂停期间已确认的指令严格按确认顺序应用，返回条数。"""
        self.paused = False
        n = 0
        while self._queued:
            cmd = self._queued.popleft()
            self._apply_confirmed(cmd)
            n += 1
        return n

    def pending_commands(self) -> int:
        return len(self._queued)

    # ---- 确认指令落档 ----------------------------------------------------

    def _apply_confirmed(self, cmd: ConfirmedCommand) -> None:
        env = cmd.envelope
        kind = cmd.kind
        if kind == "issue":
            marker = IssueMarker.from_dict(env)
            sample = self.archive.sign(
                marker,
                table_seq=cmd.order,
                arrival=cmd.confirmed_arrival,
            )
            self.sample_by_cmd[cmd.cmd_id] = sample
            return

        if kind == "rev":
            if "events" in env:
                event_dicts = env["events"]
            elif "t" in env:
                event_dicts = [env]
            else:
                raise ValueError(f"rev command {cmd.cmd_id!r} has no events")
            seqs: list[int] = []
            for d in event_dicts:
                seqs.append(self.archive.engine.apply(event_from_dict(d)))
            self.engine_seqs_by_cmd[cmd.cmd_id] = tuple(seqs)
            return

        raise ValueError(f"unknown confirmed command kind: {kind!r}")

    # ---- 追溯辅助 --------------------------------------------------------

    def command_by_id(self, cmd_id: str) -> ConfirmedCommand:
        for cmd in self.table:
            if cmd.cmd_id == cmd_id:
                return cmd
        raise KeyError(cmd_id)

    def introduced_nodes(self, cmd_id: str) -> tuple[int, ...]:
        """该指令中插入类修订真正诞生的稳定字位 id（按事件顺序）。"""
        out: list[int] = []
        for seq in self.engine_seqs_by_cmd.get(cmd_id, ()):
            rev = self.archive.engine.revisions.get(seq)
            if rev is not None and rev.kind == "insert":
                out.extend(rev.nodes)
        return tuple(out)

    def reconstruction_signature(self) -> tuple:
        """用于跨切碎方式比对：确认表顺序 + 各留样全文/页序指纹。"""
        return (
            tuple((c.cmd_id, c.order, c.kind) for c in self.table),
            tuple(
                (
                    s.issue_no,
                    s.text,
                    s.node_ids,
                    tuple(p.text for p in s.pages),
                    s.content_hash,
                )
                for s in self.archive.samples
            ),
        )


def rebuild_from_fragments(
    base_text: str,
    fragments: Iterable[Fragment],
    *,
    page_size: int = 24,
) -> ArchiveIngest:
    """按给定分片到达次序完整重建档案（确定性）。"""
    ingest = ArchiveIngest(base_text=base_text, page_size=page_size)
    for frag in fragments:
        ingest.feed_fragment(frag)
    if ingest.paused:
        ingest.resume()
    return ingest
