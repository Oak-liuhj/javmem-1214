"""Export sanitized Codex user messages as JavMem chat packets.

Only response_item messages whose role is ``user`` are exported. System and
developer messages, assistant reasoning, and tool output are intentionally
excluded because they are not user-authored source evidence.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

LOCAL_TZ = timezone(timedelta(hours=8))
MIN_MAX_CHARS = 1000
SECRET_PATTERNS = (
    re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)(\$?env:[A-Z0-9_]*(?:PASSWORD|API_KEY|TOKEN|SECRET)[A-Z0-9_]*\s*=\s*)([\"']?)([^\s\"']+)\2"),
    re.compile(r"(?i)((?:api[_-]?key|password|token|secret)\s*[:=]\s*)([\"']?)([^\s,}\"']+)\2"),
)
SENSITIVE_LABEL = "[已隐去:敏感值]"


@dataclass(frozen=True)
class UserMessage:
    timestamp: datetime
    text: str


def _text_parts(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
        return
    if isinstance(value, list):
        for item in value:
            yield from _text_parts(item)
        return
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            yield str(value["text"])
            return
        if "content" in value:
            yield from _text_parts(value["content"])


def _parse_time(value: object, fallback: datetime) -> datetime:
    if not isinstance(value, str) or not value.strip():
        return fallback
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return fallback
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(LOCAL_TZ)


def _redact(text: str) -> tuple[str, int]:
    count = 0
    result = text
    for pattern in SECRET_PATTERNS:
        result, changed = pattern.subn(
            lambda match: match.group(1) + SENSITIVE_LABEL if match.lastindex else SENSITIVE_LABEL, result
        )
        count += changed
    return result.replace("\x00", "�"), count


def _read_user_messages(path: Path) -> tuple[list[UserMessage], dict[str, Any]]:
    messages: list[UserMessage] = []
    metadata: dict[str, Any] = {}
    fallback = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).astimezone(LOCAL_TZ)
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            payload = record.get("payload", {})
            if record.get("type") == "session_meta" and isinstance(payload, dict):
                metadata = payload
                fallback = _parse_time(payload.get("timestamp"), fallback)
            if record.get("type") != "response_item" or not isinstance(payload, dict):
                continue
            if payload.get("type") != "message" or payload.get("role") != "user":
                continue
            text = "\n".join(part for part in _text_parts(payload.get("content", [])) if part.strip())
            if text.strip():
                messages.append(UserMessage(_parse_time(record.get("timestamp"), fallback), text.strip()))
    return messages, metadata


def _packet_id(when: datetime, source: str, used: set[str]) -> str:
    stem = f"{when:%Y-%m-%d_%H%M}_{source}"
    candidate = stem
    number = 2
    while candidate in used:
        candidate = f"{stem}_{number}"
        number += 1
    used.add(candidate)
    return candidate


def _display_time(when: datetime, day: datetime.date) -> str:
    return when.strftime("%H:%M") if when.date() == day else when.strftime("%Y-%m-%d %H:%M")


def _render_message(message: UserMessage, first_day: datetime.date) -> str:
    lines = message.text.splitlines() or [""]
    first = f"- [{_display_time(message.timestamp, first_day)}] 我：{lines[0]}"
    continuation = [f"  {line}" for line in lines[1:]]
    return "\n".join([first, *continuation])


def _render_packet(
    messages: list[UserMessage],
    *,
    source: str,
    framework: str,
    environment: str,
    domain: str,
    used_ids: set[str],
    created_at: datetime,
) -> tuple[str, str, int]:
    start = messages[0].timestamp
    end = messages[-1].timestamp
    packet_id = _packet_id(end, source, used_ids)
    title_start = start.strftime("%Y-%m-%d %H:%M")
    title_end = end.strftime("%Y-%m-%d %H:%M")
    body = "\n".join(_render_message(message, start.date()) for message in messages)
    header = "\n".join(
        [
            "---",
            "schema: javmem-packet/1",
            f"packet_id: {packet_id}",
            f"created_at: {created_at.isoformat(timespec='seconds')}",
            f"source: {source}",
            f"framework: {framework}",
            "channel: chat",
            f"env: {environment}",
            "kind: backfill",
            f"covers_from: {start.isoformat(timespec='seconds')}",
            f"covers_to: {end.isoformat(timespec='seconds')}",
            f"domain: [{domain}]",
            "privacy: normal",
            "sensitive: []",
            "---",
            "",
            f"## 原话 · {title_start}–{title_end}",
            "",
            body,
            "",
        ]
    )
    return packet_id, header, len(body)


def _select_files(scope: Path, cwd_filters: list[str], explicit: list[str]) -> list[Path]:
    data = json.loads(scope.read_text(encoding="utf-8"))
    rows = data.get("rows", [])
    selected: set[Path] = set()
    for row in rows:
        path = Path(str(row.get("file", "")))
        cwd = str(row.get("cwd", ""))
        if not path.is_file():
            continue
        if cwd_filters and not any(item.lower() in cwd.lower() for item in cwd_filters):
            continue
        selected.add(path)
    selected.update(Path(item) for item in explicit if Path(item).is_file())
    return sorted(selected)


def main() -> int:
    parser = argparse.ArgumentParser(description="把 Codex 用户消息导出为脱敏 JavMem 对话包")
    parser.add_argument("--scope", required=True, type=Path, help="codex-session-user-scope.json")
    parser.add_argument("--out", required=True, type=Path, help="输出目录，不要放在数据目录里")
    parser.add_argument("--source", default="codex-session")
    parser.add_argument("--framework", default="codex-desktop")
    parser.add_argument("--env", default="test", choices=("prod", "test"))
    parser.add_argument("--domain", default="dev")
    parser.add_argument("--cwd-contains", action="append", default=[])
    parser.add_argument("--include-file", action="append", default=[])
    parser.add_argument("--max-chars", type=int, default=18000)
    args = parser.parse_args()
    if args.max_chars < MIN_MAX_CHARS:
        parser.error(f"--max-chars 不能小于 {MIN_MAX_CHARS}")

    files = _select_files(args.scope, args.cwd_contains, args.include_file)
    if not files:
        parser.error("没有找到符合范围的会话文件")
    args.out.mkdir(parents=True, exist_ok=True)
    used_ids: set[str] = set()
    created_at = datetime.now(LOCAL_TZ)
    total_messages = 0
    total_chars = 0
    redacted = 0
    written: list[str] = []

    for path in files:
        messages, _metadata = _read_user_messages(path)
        current: list[UserMessage] = []
        current_chars = 0
        for raw in messages:
            clean, count = _redact(raw.text)
            redacted += count
            message = UserMessage(raw.timestamp, clean)
            rendered_size = len(_render_message(message, message.timestamp.date())) + 1
            if current and current_chars + rendered_size > args.max_chars:
                packet_id, content, chars = _render_packet(
                    current,
                    source=args.source,
                    framework=args.framework,
                    environment=args.env,
                    domain=args.domain,
                    used_ids=used_ids,
                    created_at=created_at,
                )
                target = args.out / args.source / f"{packet_id}.md"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8", newline="\n")
                written.append(str(target))
                total_chars += chars
                current = []
                current_chars = 0
            current.append(message)
            current_chars += rendered_size
            total_messages += 1
        if current:
            packet_id, content, chars = _render_packet(
                current,
                source=args.source,
                framework=args.framework,
                environment=args.env,
                domain=args.domain,
                used_ids=used_ids,
                created_at=created_at,
            )
            target = args.out / args.source / f"{packet_id}.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")
            written.append(str(target))
            total_chars += chars

    print(
        json.dumps(
            {
                "sessions": len(files),
                "packets": len(written),
                "user_messages": total_messages,
                "body_chars": total_chars,
                "redacted_values": redacted,
                "output": str(args.out),
                "files": written,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
