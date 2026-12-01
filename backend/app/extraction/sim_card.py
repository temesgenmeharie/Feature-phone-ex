"""Direct SIM Elementary File (EF) extraction via AT+CRSM / AT+CSIM commands.

Implements standards-compliant logical extraction from SIM/USIM cards:
- 3GPP TS 51.011 / ETSI TS 100 977 (GSM 11.11):
  - EF_ADN (Abbreviated Dialing Numbers = SIM Contacts): FID 0x6F3A (28474)
  - EF_SMS (SMS Messages): FID 0x6F0C (28428)
  - EF_LND (Last Numbers Dialed = Dialed Calls): FID 0x6F44 (28484)
  - EF_MSISDN (Owner MSISDN): FID 0x6F40 (28480)

Provides read-only access to SIM data even when handset MMI has disabled
standard AT+CPBS or AT+CPMS commands.
"""

from datetime import datetime, timezone
import re
from typing import Any

from app.extraction.pdu import decode_sms_deliver_pdu
from app.serial.engine import ATCommandEngine

# SIM Elementary File Identifiers (FID)
EF_ADN = 28474   # 0x6F3A: SIM Phonebook contacts
EF_SMS = 28428   # 0x6F0C: SIM SMS Messages
EF_LND = 28484   # 0x6F44: Last Numbers Dialed (Call history)
EF_MSISDN = 28480 # 0x6F40: Own phone number

# AT+CRSM Commands:
# 192 = GET RESPONSE (queries EF header to obtain record length & file size)
# 178 = READ RECORD (reads record_no from linear fixed EF)
# 176 = READ BINARY (reads transparent EF)


def decode_sim_bcd_number(bcd_hex: str, length_bytes: int, ton_npi: int) -> str:
    """Decode a GSM 11.11 BCD-coded phone number.

    Each byte contains two digits: low nibble first, high nibble second.
    0xF in high nibble indicates end of number / filler.
    TON 0x91 / 0x90 / 0x92 indicates international number (prefixed with '+').
    """
    if length_bytes <= 0 or not bcd_hex:
        return ""
    digits = []
    # If TON indicates international, prefix with '+'
    # 0x91 = 145 (International Number)
    is_international = (ton_npi & 0x70) == 0x10 or ton_npi == 145 or ton_npi == 0x91
    if is_international:
        digits.append("+")

    hex_clean = bcd_hex[: length_bytes * 2]
    for i in range(0, len(hex_clean), 2):
        byte_str = hex_clean[i : i + 2]
        if len(byte_str) < 2:
            break
        low = byte_str[1]
        high = byte_str[0]
        # Low nibble
        if low in "0123456789":
            digits.append(low)
        elif low in "ABCDE":
            digits.append(low)  # DTMF or keypad characters
        # High nibble
        if high in "0123456789":
            digits.append(high)
        elif high in "ABCDE":
            digits.append(high)
        elif high == "F":
            break  # End of number filler

    return "".join(digits)


def decode_sim_alpha_identifier(alpha_bytes: bytes) -> str:
    """Decode SIM Alpha Identifier (contact name).

    Supports:
    - Default GSM 7-bit / ISO-8859-1 ASCII
    - UCS2 with 0x80 prefix (full UCS2)
    - UCS2 with 0x81 prefix (UCS2 offset base)
    - UCS2 with 0x82 prefix (UCS2 pointer base)
    """
    # Strip trailing unused 0xFF bytes
    alpha_clean = alpha_bytes.rstrip(b"\xff")
    if not alpha_clean:
        return ""

    first_byte = alpha_clean[0]
    # Full UCS2 format: 0x80 followed by 16-bit big-endian UCS2 characters
    if first_byte == 0x80:
        ucs2_bytes = alpha_clean[1:]
        # Must be even length
        if len(ucs2_bytes) % 2 != 0:
            ucs2_bytes = ucs2_bytes[:-1]
        try:
            return ucs2_bytes.decode("utf-16-be", errors="replace").strip()
        except Exception:
            return ""

    # UCS2 base offset: 0x81 followed by length, base pointer, and characters
    if first_byte == 0x81 and len(alpha_clean) >= 3:
        try:
            num_chars = alpha_clean[1]
            base_ptr = alpha_clean[2] << 7
            chars = []
            for b in alpha_clean[3 : 3 + num_chars]:
                if b & 0x80:
                    chars.append(chr(base_ptr + (b & 0x7F)))
                else:
                    chars.append(chr(b))
            return "".join(chars).strip()
        except Exception:
            pass

    # Standard ASCII / GSM default alphabet
    try:
        return alpha_clean.decode("latin-1", errors="replace").strip()
    except Exception:
        return ""


def parse_crsm_adn_record(record_hex: str, record_idx: int) -> dict[str, Any] | None:
    """Parse a single 3GPP TS 51.011 EF_ADN contact record.

    Layout of length L:
    - Bytes 0 .. L-15: Alpha Identifier
    - Byte L-14: Length of BCD number
    - Byte L-13: TON and NPI (Type of Number / Numbering Plan Identification)
    - Bytes L-12 .. L-3: Dialling Number (BCD)
    - Byte L-2: Capability/Configuration Identifier
    - Byte L-1: Extension1 Record Identifier
    """
    if not record_hex:
        return None
    try:
        raw_b = bytes.fromhex(record_hex.strip())
    except ValueError:
        return None

    if len(raw_b) < 14 or all(b == 0xFF for b in raw_b):
        return None

    alpha_len = len(raw_b) - 14
    alpha_part = raw_b[:alpha_len]
    name = decode_sim_alpha_identifier(alpha_part)

    num_len = raw_b[alpha_len]
    if num_len == 0xFF or num_len == 0 or num_len > 11:
        return None

    ton_npi = raw_b[alpha_len + 1]
    bcd_bytes = raw_b[alpha_len + 2 : alpha_len + 2 + num_len]
    phone_number = decode_sim_bcd_number(bcd_bytes.hex().upper(), num_len, ton_npi)

    if not phone_number:
        return None

    return {
        "record_index": record_idx,
        "name": name or None,
        "phone_number": phone_number,
        "number_type": "SIM_ADN",
        "storage_location": "SIM:EF_ADN",
        "raw_entry": f"+CRSM:EF_ADN rec={record_idx} hex={record_hex[:64]}",
    }


def parse_crsm_sms_record(record_hex: str, record_idx: int) -> dict[str, Any] | None:
    """Parse a single 3GPP TS 51.011 EF_SMS record (fixed 176 bytes = 352 hex chars).

    - Byte 0: Status
      - 0x01: REC UNREAD
      - 0x03: REC READ
      - 0x05: STO UNSENT
      - 0x07: STO SENT
      - 0x00 / 0xFF: Free / Empty
    - Bytes 1 .. 175: GSM 03.40 / 3GPP TS 23.040 TPDU
    """
    if not record_hex:
        return None
    try:
        raw_b = bytes.fromhex(record_hex.strip())
    except ValueError:
        return None

    if len(raw_b) < 10 or raw_b[0] in (0x00, 0xFF):
        return None

    status_map = {
        0x01: "REC UNREAD",
        0x03: "REC READ",
        0x05: "STO UNSENT",
        0x07: "STO SENT",
    }
    status = status_map.get(raw_b[0], "REC READ")

    # Remaining bytes are the TPDU / SMSC + TPDU
    pdu_hex = raw_b[1:].hex().upper()
    decoded = decode_sms_deliver_pdu(pdu_hex)

    if decoded is not None and decoded.sender:
        return {
            "message_index": record_idx,
            "status": status,
            "sender_or_recipient": decoded.sender,
            "timestamp_raw": decoded.timestamp_raw,
            "timestamp_iso": decoded.timestamp_iso,
            "content": decoded.text,
            "storage_location": "SIM:EF_SMS",
            "pdu_hex": pdu_hex,
            "raw_entry": f"+CRSM:EF_SMS rec={record_idx} status={hex(raw_b[0])}",
        }

    return None


def read_sim_contacts_crsm(engine: ATCommandEngine, max_records: int = 100) -> list[dict[str, Any]]:
    """Extract contacts directly from SIM card EF_ADN using AT+CRSM commands."""
    contacts: list[dict[str, Any]] = []

    # 1. Query EF_ADN header using GET RESPONSE (192)
    # AT+CRSM=192,28474
    header_res = engine.send_command(f"AT+CRSM=192,{EF_ADN}", timeout_s=2.5)
    if not header_res.is_ok or not header_res.body_lines:
        return contacts

    resp_line = header_res.body_lines[0]
    # Expected format: +CRSM: 144, 0, "<hex>" or +CRSM: 144, 0
    m = re.search(r'\+CRSM:\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*"([^"]*)")?', resp_line)
    if not m:
        return contacts

    sw1, sw2 = int(m.group(1)), int(m.group(2))
    # SW1=144 (0x90), SW2=0 (0x00) -> SUCCESS
    # SW1=148 (0x94) or 158 (0x9E) -> length returned
    if sw1 not in (144, 158, 159, 148):
        return contacts

    hex_data = m.group(3) or ""
    rec_len = 28  # standard fallback record length
    total_records = 50

    if len(hex_data) >= 30:
        try:
            raw_hdr = bytes.fromhex(hex_data)
            # EF header in GSM 11.11: bytes 2-3 are file size, byte 14 is record length
            if len(raw_hdr) >= 15 and raw_hdr[14] > 14:
                rec_len = raw_hdr[14]
                file_size = (raw_hdr[2] << 8) | raw_hdr[3]
                if rec_len > 0:
                    total_records = min(file_size // rec_len, max_records)
        except Exception:
            pass

    # Read each record sequentially: AT+CRSM=178,28474,{rec_idx},4,{rec_len}
    for idx in range(1, total_records + 1):
        r = engine.send_command(f"AT+CRSM=178,{EF_ADN},{idx},4,{rec_len}", timeout_s=2.0)
        if not r.is_ok or not r.body_lines:
            continue
        m_rec = re.search(r'\+CRSM:\s*(\d+)\s*,\s*(\d+)\s*,\s*"([^"]*)"', r.body_lines[0])
        if m_rec and int(m_rec.group(1)) in (144, 148):
            parsed = parse_crsm_adn_record(m_rec.group(3), record_idx=idx)
            if parsed is not None:
                contacts.append(parsed)

    return contacts


def read_sim_sms_crsm(engine: ATCommandEngine, max_records: int = 50) -> list[dict[str, Any]]:
    """Extract SMS messages directly from SIM card EF_SMS using AT+CRSM commands."""
    messages: list[dict[str, Any]] = []

    # Query EF_SMS header
    header_res = engine.send_command(f"AT+CRSM=192,{EF_SMS}", timeout_s=2.5)
    total_records = 30
    if header_res.is_ok and header_res.body_lines:
        m = re.search(r'\+CRSM:\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*"([^"]*)")?', header_res.body_lines[0])
        if m and m.group(3) and len(m.group(3)) >= 8:
            try:
                hdr = bytes.fromhex(m.group(3))
                file_size = (hdr[2] << 8) | hdr[3]
                total_records = min(file_size // 176, max_records)
            except Exception:
                pass

    # Each SMS record in EF_SMS is always exactly 176 bytes
    for idx in range(1, total_records + 1):
        r = engine.send_command(f"AT+CRSM=178,{EF_SMS},{idx},4,176", timeout_s=2.5)
        if not r.is_ok or not r.body_lines:
            continue
        m_rec = re.search(r'\+CRSM:\s*(\d+)\s*,\s*(\d+)\s*,\s*"([^"]*)"', r.body_lines[0])
        if m_rec and int(m_rec.group(1)) in (144, 148):
            parsed = parse_crsm_sms_record(m_rec.group(3), record_idx=idx)
            if parsed is not None:
                messages.append(parsed)

    return messages


def read_sim_lnd_crsm(engine: ATCommandEngine, max_records: int = 20) -> list[dict[str, Any]]:
    """Extract dialed call records directly from SIM card EF_LND using AT+CRSM commands."""
    calls: list[dict[str, Any]] = []

    for idx in range(1, max_records + 1):
        r = engine.send_command(f"AT+CRSM=178,{EF_LND},{idx},4,28", timeout_s=2.0)
        if not r.is_ok or not r.body_lines:
            continue
        m_rec = re.search(r'\+CRSM:\s*(\d+)\s*,\s*(\d+)\s*,\s*"([^"]*)"', r.body_lines[0])
        if m_rec and int(m_rec.group(1)) in (144, 148):
            parsed = parse_crsm_adn_record(m_rec.group(3), record_idx=idx)
            if parsed is not None and parsed.get("phone_number"):
                calls.append({
                    "call_type": "dialed",
                    "record_index": idx,
                    "phone_number": parsed["phone_number"],
                    "contact_name": parsed.get("name"),
                    "timestamp_raw": None,
                    "timestamp_iso": None,
                    "duration_seconds": None,
                    "storage_location": "SIM:EF_LND",
                    "is_cdr_level": False,
                    "raw_entry": parsed.get("raw_entry"),
                })

    return calls
