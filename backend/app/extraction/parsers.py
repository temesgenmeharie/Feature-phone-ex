"""Parsers for AT command responses (CPBR, CMGL text/PDU, storage ranges, timestamps, UDH reassembly)."""

from datetime import datetime, timezone, timedelta
import re
from typing import Any

from app.extraction.pdu import decode_sms_deliver_pdu


def decode_ucs2_hex(text: str | None) -> str:
    """Decodes UCS-2 / UTF-16BE hex strings common in feature phones (e.g. '0041006C0069' -> 'Ali')."""
    if not text:
        return ""
    clean = text.strip().replace('"', '')
    if len(clean) >= 4 and len(clean) % 4 == 0 and re.fullmatch(r"[0-9a-fA-F]+", clean):
        try:
            return bytes.fromhex(clean).decode("utf-16-be")
        except Exception:
            pass
    return clean


_CPBR_RE = re.compile(
    r'^\+CPBR:\s*(\d+)\s*,\s*"?((?:[^",]|"")*)"?\s*,\s*(\d+)(?:\s*,\s*"((?:[^"]|"")*)")?(?:\s*,\s*"((?:[^"]|"")*)")?',
    re.IGNORECASE,
)
_CPBR_RANGE_RE = re.compile(r"\+CPBR:\s*\(\s*(\d+)\s*-\s*(\d+)\s*\)")
_CPBS_STATUS_RE = re.compile(r'\+CPBS:\s*"([^"]+)"\s*,\s*(\d+)\s*,\s*(\d+)', re.IGNORECASE)
_CMGL_TEXT_HEADER = re.compile(
    r'^\+CMGL:\s*(\d+)\s*,\s*"?([^",]*)"?\s*,\s*"([^"]*)"(.*)$',
    re.IGNORECASE,
)
_CMGL_PDU_RE = re.compile(r"^\+CMGL:\s*(\d+)\s*,\s*(\d+)", re.IGNORECASE)
_CMGR_TEXT_HEADER = re.compile(
    r'^\+CMGR:\s*"?([^",]*)"?\s*,\s*"([^"]*)"(.*)$',
    re.IGNORECASE,
)
_CMGR_PDU_RE = re.compile(r'^\+CMGR:\s*(\d+)', re.IGNORECASE)


def parse_cpbr_range(lines: list[str], default_end: int = 50) -> tuple[int, int]:
    """Extract (min_idx, max_idx) from AT+CPBR=? or fallback status response."""
    for ln in lines:
        m = _CPBR_RANGE_RE.search(ln)
        if m:
            return int(m.group(1)), int(m.group(2))
        m2 = _CPBS_STATUS_RE.search(ln)
        if m2:
            max_idx = int(m2.group(3))
            if max_idx > 0:
                return 1, max_idx
    return 1, default_end


def parse_cpbr_lines(lines: list[str], storage: str) -> list[dict[str, Any]]:
    """Parse +CPBR lines into structured contact/call-log dictionaries with UCS-2 decoding."""
    records: list[dict[str, Any]] = []
    for ln in lines:
        m = _CPBR_RE.match(ln.strip())
        if not m:
            continue
        idx = int(m.group(1))
        number = m.group(2).replace('""', '"').strip()
        num_type = m.group(3).strip()
        if num_type == "145" and number and not number.startswith("+"):
            number = "+" + number
        raw_name = m.group(4) if len(m.groups()) >= 4 and m.group(4) is not None else ""
        name = decode_ucs2_hex(raw_name.replace('""', '"')).strip() or None
        ts_raw = m.group(5).replace('""', '"').strip() if (len(m.groups()) >= 5 and m.group(5)) else None
        ts_iso = parse_at_timestamp(ts_raw) if ts_raw else None
        records.append(
            {
                "record_index": idx,
                "phone_number": number,
                "number_type": num_type,
                "name": name,
                "timestamp_raw": ts_raw,
                "timestamp_iso": ts_iso,
                "storage_location": storage,
                "raw_entry": ln.strip(),
            }
        )
    return records


def parse_at_timestamp(ts_raw: str | None) -> datetime | None:
    """Parse GSM AT timestamp like '26/11/10,08:30:12+12' into UTC-aware datetime if valid."""
    if not ts_raw:
        return None
    m = re.match(r"^(\d{2})/(\d{2})/(\d{2}),(\d{2}):(\d{2}):(\d{2})([+-]\d{2})?$", ts_raw.strip())
    if not m:
        return None
    yy, mm, dd, hh, mi, ss, tz_q = m.groups()
    year = 2000 + int(yy) if int(yy) < 70 else 1900 + int(yy)
    tz = timezone.utc
    if tz_q:
        offset_minutes = int(tz_q) * 15
        tz = timezone(timedelta(minutes=offset_minutes))
    try:
        return datetime(year, int(mm), int(dd), int(hh), int(mi), int(ss), tzinfo=tz)
    except ValueError:
        return None


def annotate_concatenated_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reassemble multi-part concatenated SMS messages based on UDH sequence numbers."""
    if not messages:
        return []

    groups: dict[tuple, list[dict[str, Any]]] = {}
    standalone: list[dict[str, Any]] = []

    for msg in messages:
        concat = msg.get("concat_info")
        if concat and isinstance(concat, dict):
            key = (msg.get("sender_or_recipient"), concat.get("reference"), concat.get("total"))
            groups.setdefault(key, []).append(msg)
        else:
            standalone.append(msg)

    assembled: list[dict[str, Any]] = []
    for key, parts in groups.items():
        if len(parts) == 1:
            assembled.append(parts[0])
            continue

        parts_sorted = sorted(parts, key=lambda p: (p.get("concat_info") or {}).get("sequence", 0))
        full_content = "".join(p.get("content", "") for p in parts_sorted)
        primary = dict(parts_sorted[0])
        primary["content"] = full_content
        primary["part_count"] = len(parts_sorted)
        primary["is_concatenated"] = True
        assembled.append(primary)

    assembled.extend(standalone)
    assembled.sort(key=lambda m: m.get("message_index", 0))
    return assembled


def parse_cmgl_text_lines(lines: list[str], storage: str) -> list[dict[str, Any]]:
    """Parse AT+CMGL text-mode header + body lines (supports quoted and unquoted status formats)."""
    messages: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    terminal_index = len(lines) - 1
    while terminal_index >= 0 and not lines[terminal_index].strip():
        terminal_index -= 1

    for line_index, line in enumerate(lines):
        ln = line.strip()
        m = _CMGL_TEXT_HEADER.match(ln)
        if m:
            if current:
                current["content"] = "\n".join(current.pop("_body_lines", [])).strip()
                messages.append(current)
            idx, status, address, metadata = m.groups()
            status_clean = status.strip().strip('"')
            date_match = re.search(r'"(\d{2}/\d{2}/\d{2},\d{2}:\d{2}:\d{2}[+-]\d{2})"', metadata)
            ts_raw = date_match.group(1) if date_match else None
            current = {
                "message_index": int(idx),
                "status": status_clean,
                "sender_or_recipient": address.strip() or None,
                "timestamp_raw": ts_raw,
                "timestamp_iso": parse_at_timestamp(ts_raw),
                "content": "",
                "_body_lines": [],
                "storage_location": storage,
                "pdu_hex": None,
                "raw_entry": ln,
            }
            continue

        is_terminal = ln.upper() in ("OK", "ERROR") and line_index >= terminal_index
        if current and not is_terminal:
            current["_body_lines"].append(line)
            current["raw_entry"] += "\n" + line
        elif is_terminal and current:
            current["content"] = "\n".join(current.pop("_body_lines", [])).strip()
            messages.append(current)
            current = None

    if current:
        current["content"] = "\n".join(current.pop("_body_lines", [])).strip()
        messages.append(current)

    return messages


def parse_cmgl_pdu_lines(lines: list[str], storage: str) -> list[dict[str, Any]]:
    """Parse AT+CMGL PDU-mode header + hex payload, decoding SMS-DELIVER and SMS-SUBMIT."""
    messages: list[dict[str, Any]] = []
    status_map = {"0": "REC UNREAD", "1": "REC READ", "2": "STO UNSENT", "3": "STO SENT"}
    current: dict[str, Any] | None = None

    for ln in lines:
        m = _CMGL_PDU_RE.match(ln.strip())
        if m:
            if current is not None:
                messages.append(current)
            current = {
                "message_index": int(m.group(1)),
                "status": status_map.get(m.group(2), m.group(2)),
                "sender_or_recipient": None,
                "timestamp_raw": None,
                "timestamp_iso": None,
                "content": "[PDU payload preserved — decode offline]",
                "storage_location": storage,
                "pdu_hex": "",
                "raw_entry": ln,
            }
        elif current is not None:
            pdu_hex = ln.strip()
            if not pdu_hex or pdu_hex.upper() in ("OK", "ERROR"):
                continue
            current["pdu_hex"] = pdu_hex
            current["raw_entry"] += "\n" + ln
            decoded = decode_sms_deliver_pdu(pdu_hex)
            if decoded is not None:
                current["sender_or_recipient"] = decoded.sender
                current["timestamp_raw"] = decoded.timestamp_raw
                current["timestamp_iso"] = decoded.timestamp_iso
                current["content"] = decoded.text
                if decoded.concat_info:
                    current["concat_info"] = decoded.concat_info
                if decoded.is_submit:
                    current["is_submit"] = True

    if current is not None:
        messages.append(current)

    return annotate_concatenated_messages(messages)


def parse_cmgr_text_lines(lines: list[str], storage: str, index: int) -> dict[str, Any] | None:
    """Parse single AT+CMGR text-mode response into a structured message dictionary."""
    header_found = False
    status: str = ""
    sender_or_recipient: str | None = None
    ts_raw: str | None = None
    content_lines: list[str] = []
    raw_lines: list[str] = []

    for ln in lines:
        raw_lines.append(ln)
        m = _CMGR_TEXT_HEADER.search(ln)
        if m:
            header_found = True
            status = m.group(1).strip().strip('"')
            sender_or_recipient = m.group(2).strip() or None
            metadata = m.group(3) if len(m.groups()) >= 3 else ""
            date_match = re.search(r'"(\d{2}/\d{2}/\d{2},\d{2}:\d{2}:\d{2}[+-]\d{2})"', metadata)
            ts_raw = date_match.group(1) if date_match else None
        elif header_found and not ln.strip().startswith("+CMGR") and not ln.strip() in ("OK", "ERROR"):
            content_lines.append(ln)

    if not header_found:
        return None

    content = "\n".join(content_lines).strip()
    return {
        "message_index": index,
        "status": status,
        "sender_or_recipient": sender_or_recipient,
        "timestamp_raw": ts_raw,
        "timestamp_iso": parse_at_timestamp(ts_raw),
        "content": content,
        "storage_location": storage,
        "pdu_hex": None,
        "raw_entry": "\n".join(raw_lines).strip(),
    }


def parse_cmgr_pdu_lines(lines: list[str], storage: str, index: int) -> dict[str, Any] | None:
    """Parse single AT+CMGR PDU-mode response into a structured message dictionary."""
    status_map = {"0": "REC UNREAD", "1": "REC READ", "2": "STO UNSENT", "3": "STO SENT"}
    header_found = False
    stat_code: str = ""
    pdu_hex: str = ""
    raw_lines: list[str] = []

    for ln in lines:
        raw_lines.append(ln)
        m = _CMGR_PDU_RE.search(ln)
        if m:
            header_found = True
            stat_code = m.group(1).strip()
        elif header_found and ln.strip() and not ln.strip() in ("OK", "ERROR"):
            pdu_hex = ln.strip()
            break

    if not header_found or not pdu_hex:
        return None

    decoded = decode_sms_deliver_pdu(pdu_hex)
    sender = decoded.sender if decoded else None
    ts_raw = decoded.timestamp_raw if decoded else None
    ts_iso = decoded.timestamp_iso if decoded else None
    content = decoded.text if decoded else "[PDU payload preserved — decode offline]"

    msg = {
        "message_index": index,
        "status": status_map.get(stat_code, stat_code),
        "sender_or_recipient": sender,
        "timestamp_raw": ts_raw,
        "timestamp_iso": ts_iso,
        "content": content,
        "storage_location": storage,
        "pdu_hex": pdu_hex,
        "raw_entry": "\n".join(raw_lines).strip(),
    }
    if decoded and decoded.concat_info:
        msg["concat_info"] = decoded.concat_info
    if decoded and decoded.is_submit:
        msg["is_submit"] = True
    return msg
