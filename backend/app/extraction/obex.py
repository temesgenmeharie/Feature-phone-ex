"""Forensic OBEX (Object Exchange) protocol client and vCard / vMessage parser.

Used for extracting contacts, call logs, and SMS messages via OBEX PBAP/MAP
on feature phones that support OBEX over USB serial or RFCOMM.
"""

from datetime import datetime, timezone
import logging
import re
import struct
from typing import Any

from app.extraction.parsers import parse_at_timestamp

logger = logging.getLogger(__name__)

# OBEX OpCodes
OBEX_CONNECT = 0x80
OBEX_DISCONNECT = 0x81
OBEX_PUT = 0x02
OBEX_PUT_FINAL = 0x82
OBEX_GET = 0x03
OBEX_GET_FINAL = 0x83
OBEX_SETPATH = 0x85

# OBEX Response Codes
OBEX_SUCCESS = 0xA0
OBEX_CONTINUE = 0x90
OBEX_NOT_FOUND = 0xC4
OBEX_UNAUTHORIZED = 0xC1

# OBEX Header IDs
OBEX_HDR_NAME = 0x01          # null-terminated unicode string (UTF-16BE)
OBEX_HDR_TYPE = 0x42          # null-terminated ascii string
OBEX_HDR_LENGTH = 0xC3        # 4-byte unsigned int
OBEX_HDR_BODY = 0x48          # byte sequence
OBEX_HDR_BODY_END = 0x49      # byte sequence (end of body)
OBEX_HDR_TARGET = 0x46        # byte sequence
OBEX_HDR_CONN_ID = 0xCB       # 4-byte unsigned int

# PBAP Target UUID: 796135f0-f0c5-11d8-0966-0800200c9a66
PBAP_TARGET_UUID = bytes.fromhex("796135f0f0c511d809660800200c9a66")


def build_obex_connect_packet(target: bytes | None = None) -> bytes:
    """Build OBEX CONNECT request packet."""
    obex_version = 0x10  # v1.0
    flags = 0x00
    max_pkt_len = 0x2000  # 8192 bytes
    payload = bytearray([obex_version, flags, (max_pkt_len >> 8) & 0xFF, max_pkt_len & 0xFF])

    if target:
        hdr_len = len(target) + 3
        payload.append(OBEX_HDR_TARGET)
        payload.extend([(hdr_len >> 8) & 0xFF, hdr_len & 0xFF])
        payload.extend(target)

    total_len = len(payload) + 3
    packet = bytearray([OBEX_CONNECT, (total_len >> 8) & 0xFF, total_len & 0xFF])
    packet.extend(payload)
    return bytes(packet)


def build_obex_disconnect_packet(connection_id: int | None = None) -> bytes:
    """Build OBEX DISCONNECT request packet."""
    payload = bytearray()
    if connection_id is not None:
        payload.append(OBEX_HDR_CONN_ID)
        payload.extend(struct.pack(">I", connection_id))

    total_len = len(payload) + 3
    packet = bytearray([OBEX_DISCONNECT, (total_len >> 8) & 0xFF, total_len & 0xFF])
    packet.extend(payload)
    return bytes(packet)


def build_obex_get_packet(
    name: str,
    mime_type: str | None = None,
    connection_id: int | None = None,
    final: bool = True,
) -> bytes:
    """Build OBEX GET request packet with Name and optional Type/ConnID headers."""
    payload = bytearray()
    if connection_id is not None:
        payload.append(OBEX_HDR_CONN_ID)
        payload.extend(struct.pack(">I", connection_id))

    # Name header (UTF-16BE null terminated)
    name_utf16 = name.encode("utf-16-be") + b"\x00\x00"
    name_hdr_len = len(name_utf16) + 3
    payload.append(OBEX_HDR_NAME)
    payload.extend([(name_hdr_len >> 8) & 0xFF, name_hdr_len & 0xFF])
    payload.extend(name_utf16)

    # Type header
    if mime_type:
        type_ascii = mime_type.encode("ascii") + b"\x00"
        type_hdr_len = len(type_ascii) + 3
        payload.append(OBEX_HDR_TYPE)
        payload.extend([(type_hdr_len >> 8) & 0xFF, type_hdr_len & 0xFF])
        payload.extend(type_ascii)

    total_len = len(payload) + 3
    opcode = OBEX_GET_FINAL if final else OBEX_GET
    packet = bytearray([opcode, (total_len >> 8) & 0xFF, total_len & 0xFF])
    packet.extend(payload)
    return bytes(packet)


def parse_obex_headers(payload: bytes) -> dict[int, list[bytes]]:
    """Parse OBEX response headers into a map of header_id -> list of raw values."""
    headers: dict[int, list[bytes]] = {}
    i = 0
    while i < len(payload):
        hdr_id = payload[i]
        encoding = (hdr_id >> 6) & 0x03
        if encoding == 0:  # null-terminated unicode string with 2-byte length
            if i + 3 > len(payload):
                break
            hdr_len = (payload[i + 1] << 8) | payload[i + 2]
            val = payload[i + 3 : i + hdr_len]
            headers.setdefault(hdr_id, []).append(val)
            i += max(3, hdr_len)
        elif encoding == 1:  # byte sequence with 2-byte length
            if i + 3 > len(payload):
                break
            hdr_len = (payload[i + 1] << 8) | payload[i + 2]
            val = payload[i + 3 : i + hdr_len]
            headers.setdefault(hdr_id, []).append(val)
            i += max(3, hdr_len)
        elif encoding == 2:  # 1-byte quantity
            val = payload[i + 1 : i + 2]
            headers.setdefault(hdr_id, []).append(val)
            i += 2
        elif encoding == 3:  # 4-byte quantity
            val = payload[i + 1 : i + 5]
            headers.setdefault(hdr_id, []).append(val)
            i += 5
        else:
            break
    return headers


def parse_vcards(vcard_text: str, storage: str = "OBEX") -> list[dict[str, Any]]:
    """Forensically parse raw vCard payload (vCard 2.1 or 3.0) into structured contacts."""
    cards = re.findall(r"BEGIN:VCARD.*?END:VCARD", vcard_text, re.DOTALL | re.IGNORECASE)
    records: list[dict[str, Any]] = []

    for idx, card in enumerate(cards, start=1):
        name = None
        number = ""
        num_type = "UNKNOWN"

        fn_match = re.search(r"^FN[;:]([^\r\n]+)", card, re.MULTILINE | re.IGNORECASE)
        if fn_match:
            name = fn_match.group(1).strip()
        else:
            n_match = re.search(r"^N[;:]([^\r\n]+)", card, re.MULTILINE | re.IGNORECASE)
            if n_match:
                parts = [p.strip() for p in n_match.group(1).split(";") if p.strip()]
                name = " ".join(parts) if parts else None

        tel_match = re.search(r"^TEL[^:]*:([^\r\n]+)", card, re.MULTILINE | re.IGNORECASE)
        if tel_match:
            number = tel_match.group(1).strip()

        records.append(
            {
                "record_index": idx,
                "phone_number": number,
                "number_type": num_type,
                "name": name,
                "timestamp_raw": None,
                "timestamp_iso": None,
                "storage_location": storage,
                "raw_entry": card.strip(),
            }
        )
    return records


def parse_vcard_call_logs(vcard_text: str, storage: str = "OBEX") -> list[dict[str, Any]]:
    """Parse vCard 2.1/3.0 call history records (PBAP ich.vcf, och.vcf, mch.vcf)."""
    cards = re.findall(r"BEGIN:VCARD.*?END:VCARD", vcard_text, re.DOTALL | re.IGNORECASE)
    records: list[dict[str, Any]] = []

    for idx, card in enumerate(cards, start=1):
        number = ""
        call_type = "MISSED"
        timestamp_raw = None
        timestamp_iso = None
        duration = None

        tel_match = re.search(r"^TEL[^:]*:([^\r\n]+)", card, re.MULTILINE | re.IGNORECASE)
        if tel_match:
            number = tel_match.group(1).strip()

        # IRMC / PBAP call timestamp: X-IRMC-CALL-DATETIME;DIALED:20261110T083012
        call_dt = re.search(
            r"^X-IRMC-CALL-DATETIME(?:;([A-Z]+))?:([^\r\n]+)", card, re.MULTILINE | re.IGNORECASE
        )
        if call_dt:
            tag = (call_dt.group(1) or "").upper()
            if "DIAL" in tag or "OUT" in tag:
                call_type = "DIALED"
            elif "RECEIV" in tag or "IN" in tag:
                call_type = "RECEIVED"
            elif "MISSED" in tag:
                call_type = "MISSED"

            dt_str = call_dt.group(2).strip()
            timestamp_raw = dt_str
            # Format: 20261110T083012 or 20261110T083012Z
            try:
                dt_clean = dt_str.rstrip("Z")
                if len(dt_clean) >= 15:
                    timestamp_iso = datetime.strptime(dt_clean[:15], "%Y%m%dT%H%M%S").replace(
                        tzinfo=timezone.utc
                    )
            except Exception:
                pass

        records.append(
            {
                "call_index": idx,
                "call_type": call_type,
                "phone_number": number,
                "timestamp_raw": timestamp_raw,
                "timestamp_iso": timestamp_iso,
                "duration_seconds": duration,
                "storage_location": storage,
                "raw_entry": card.strip(),
            }
        )
    return records


def parse_vmessages(vmsg_text: str, storage: str = "OBEX") -> list[dict[str, Any]]:
    """Parse vMessage / bMessage format (MAP SMS messages)."""
    msgs = re.findall(r"BEGIN:VMSG.*?END:VMSG", vmsg_text, re.DOTALL | re.IGNORECASE)
    records: list[dict[str, Any]] = []

    for idx, msg in enumerate(msgs, start=1):
        sender = None
        ts_raw = None
        ts_iso = None
        content = ""
        status = "REC READ"

        # Sender/Recipient
        tel_match = re.search(r"^TEL:([^\r\n]+)", msg, re.MULTILINE | re.IGNORECASE)
        if tel_match:
            sender = tel_match.group(1).strip()

        # Date
        date_match = re.search(r"^Date:([^\r\n]+)", msg, re.MULTILINE | re.IGNORECASE)
        if date_match:
            ts_raw = date_match.group(1).strip()
            ts_iso = parse_at_timestamp(ts_raw)

        # Body
        body_match = re.search(r"BEGIN:VBODY.*?BEGIN:VENV.*?BODY:(.*?)(?=END:VBODY|END:VENV)", msg, re.DOTALL | re.IGNORECASE)
        if body_match:
            content = body_match.group(1).strip()
        else:
            # Fallback direct BODY
            direct_body = re.search(r"BODY:(.*?)(?=END:VBODY|$)", msg, re.DOTALL | re.IGNORECASE)
            if direct_body:
                content = direct_body.group(1).strip()

        records.append(
            {
                "message_index": idx,
                "status": status,
                "sender_or_recipient": sender,
                "timestamp_raw": ts_raw,
                "timestamp_iso": ts_iso,
                "content": content,
                "storage_location": storage,
                "pdu_hex": None,
                "raw_entry": msg.strip(),
            }
        )
    return records
