"""Offline GSM 03.40 / 3GPP TS 23.040 SMS PDU decoder (7-bit default & extended, UCS2, UDH concatenation)."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re


GSM_DEFAULT_ALPHABET = (
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ"
    " !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "ÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)

GSM_EXTENSION_ALPHABET = {
    0x0A: "\f",
    0x14: "^",
    0x28: "{",
    0x29: "}",
    0x2F: "\\",
    0x3C: "[",
    0x3D: "~",
    0x3E: "]",
    0x40: "|",
    0x65: "€",
}


@dataclass(frozen=True)
class DecodedPdu:
    sender: str | None
    timestamp_raw: str | None
    timestamp_iso: datetime | None
    text: str
    concat_info: dict | None = None
    is_submit: bool = False
    raw_pdu: str = ""
    decoded: bool = True
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _swap_nibbles(pair: str) -> str:
    if len(pair) != 2:
        return pair
    return pair[1] + pair[0]


def decode_pdu_address(addr_hex: str, addr_type: int | None = None, digit_length: int | None = None) -> str:
    """Decode standard semi-octet address or alphanumeric 7-bit GSM address."""
    if not addr_hex:
        return ""
    if addr_type is not None and ((addr_type >> 4) & 0x07) == 0x05:
        # Alphanumeric originating address (7-bit packed GSM)
        octets = bytes.fromhex(addr_hex)
        septet_count = digit_length if digit_length is not None else (len(octets) * 8) // 7
        return decode_7bit_gsm(octets, septet_count)

    digits = []
    for i in range(0, len(addr_hex), 2):
        pair = addr_hex[i : i + 2]
        if len(pair) == 2:
            swapped = _swap_nibbles(pair).upper()
            for ch in swapped:
                if ch in ("F", "f"):
                    continue
                mapped = {"A": "*", "B": "#", "C": "a", "D": "b", "E": "c"}.get(ch, ch)
                digits.append(mapped)
    number = "".join(digits)
    if digit_length is not None:
        number = number[:digit_length]
    if addr_type is not None:
        if (addr_type & 0x70) == 0x10 and number and not number.startswith("+"):
            number = "+" + number
    return number


def decode_7bit_gsm(raw: bytes | str, septet_count: int, bit_offset: int = 0) -> str:
    """Unpack and decode 7-bit GSM 03.38 packed septets including escape extension table."""
    data = bytes.fromhex(raw) if isinstance(raw, str) else bytes(raw)
    septets = []
    for index in range(max(0, septet_count)):
        pos = bit_offset + index * 7
        byte_index, shift = divmod(pos, 8)
        if byte_index >= len(data):
            break
        val = data[byte_index] >> shift
        if shift > 1 and byte_index + 1 < len(data):
            val |= data[byte_index + 1] << (8 - shift)
        septets.append(val & 0x7F)

    output = []
    escaped = False
    for code in septets:
        if escaped:
            output.append(GSM_EXTENSION_ALPHABET.get(code, "?"))
            escaped = False
        elif code == 0x1B:
            escaped = True
        elif code < len(GSM_DEFAULT_ALPHABET):
            output.append(GSM_DEFAULT_ALPHABET[code])
        else:
            output.append("?")
    return "".join(output)


def _decode_scts(scts_hex: str) -> tuple[str | None, datetime | None]:
    if len(scts_hex) != 14:
        return None, None
    try:
        fields = [_swap_nibbles(scts_hex[i : i + 2]) for i in range(0, 12, 2)]
        yy = int(fields[0])
        year = 2000 + yy if yy < 70 else 1900 + yy
        mm, dd, hh, mi, ss = (int(v) for v in fields[1:])
        tz_byte = int(scts_hex[12:14], 16)
        low_nibble = tz_byte & 0x0F
        negative = bool(low_nibble & 0x08)
        quarter_hours = (low_nibble & 0x07) * 10 + ((tz_byte >> 4) & 0x0F)
        offset = timedelta(minutes=quarter_hours * 15) * (-1 if negative else 1)
        tz = timezone(offset)
        local_time = datetime(year, mm, dd, hh, mi, ss)
        utc_time = (local_time - offset).replace(tzinfo=timezone.utc)
        sign = "-" if negative else "+"
        raw_str = f"{yy:02d}/{mm:02d}/{dd:02d},{hh:02d}:{mi:02d}:{ss:02d}{sign}{quarter_hours:02d}"
        return raw_str, utc_time
    except Exception:
        return None, None


def parse_user_data_header(user_data: bytes) -> tuple[int, dict]:
    """Parse UDH to detect concatenated SMS headers (8-bit ref IE 0x00, 16-bit ref IE 0x08)."""
    if not user_data:
        return 0, {}
    header_octets = user_data[0] + 1
    if header_octets > len(user_data):
        return 0, {}
    elements: dict = {}
    offset = 1
    while offset < header_octets:
        if offset + 2 > header_octets:
            break
        identifier, length = user_data[offset], user_data[offset + 1]
        offset += 2
        if offset + length > header_octets:
            break
        val = user_data[offset : offset + length]
        offset += length
        if identifier == 0x00 and length == 3:
            elements["concat"] = {"reference": val[0], "total": val[1], "sequence": val[2], "bits": 8}
        elif identifier == 0x08 and length == 4:
            elements["concat"] = {
                "reference": int.from_bytes(val[:2], "big"),
                "total": val[2],
                "sequence": val[3],
                "bits": 16,
            }
    return header_octets, elements


def decode_sms_deliver_pdu(pdu_hex: str) -> DecodedPdu | None:
    """Decode a GSM 03.40 / 3GPP TS 23.040 SMS-DELIVER or SMS-SUBMIT PDU."""
    clean = re.sub(r"\s+", "", str(pdu_hex or "")).upper()
    if not clean or len(clean) % 2 != 0 or not re.fullmatch(r"[0-9A-F]+", clean):
        return None

    warnings: list[str] = []
    try:
        raw = bytes.fromhex(clean)
        cursor = 0

        def take(n: int, label: str) -> bytes:
            nonlocal cursor
            if cursor + n > len(raw):
                raise ValueError(f"Truncated PDU while reading {label}")
            chunk = raw[cursor : cursor + n]
            cursor += n
            return chunk

        smsc_len = take(1, "SMSC len")[0]
        smsc_bytes = take(smsc_len, "SMSC address") if smsc_len > 0 else b""

        first_octet = take(1, "TPDU first octet")[0]
        mti = first_octet & 0x03
        has_udh = bool(first_octet & 0x40)
        is_submit = mti == 1

        if is_submit:
            # Message reference
            take(1, "message reference")

        # Address length and type
        addr_len = take(1, "address len")[0]
        addr_toa = take(1, "address type")[0]
        is_alphanumeric = ((addr_toa >> 4) & 0x07) == 0x05

        if is_alphanumeric:
            addr_octets = (addr_len * 7 + 7) // 8
            addr_bytes = take(addr_octets, "alphanumeric address")
            sender = decode_pdu_address(addr_bytes.hex(), addr_toa, addr_len)
        else:
            addr_octets = (addr_len + 1) // 2
            addr_bytes = take(addr_octets, "numeric address")
            sender = decode_pdu_address(addr_bytes.hex(), addr_toa, addr_len)

        # Protocol Identifier & Data Coding Scheme
        take(1, "PID")
        dcs = take(1, "DCS")[0]

        alphabet = 0  # 0: GSM7, 1: 8-bit binary, 2: UCS2, 3: reserved
        if (dcs & 0xC0) == 0:
            alphabet = (dcs >> 2) & 0x03
        elif (dcs & 0xF0) in (0xC0, 0xD0):
            alphabet = 0
        elif (dcs & 0xF0) == 0xE0:
            alphabet = 2
        elif (dcs & 0xF0) == 0xF0:
            alphabet = 1 if (dcs & 0x04) else 0

        ts_raw: str | None = None
        ts_iso: datetime | None = None
        if not is_submit:
            scts_bytes = take(7, "SCTS timestamp")
            ts_raw, ts_iso = _decode_scts(scts_bytes.hex())
        else:
            vpf = (first_octet >> 3) & 0x03
            if vpf in (0x01, 0x03):
                take(7, "validity period")
            elif vpf == 0x02:
                take(1, "validity period")

        udl = take(1, "UDL")[0]
        user_data = raw[cursor:]

        udh_octets = 0
        header_info: dict = {}
        if has_udh and user_data:
            udh_octets, header_info = parse_user_data_header(user_data)

        text = ""
        if alphabet == 2:
            # UCS-2 / UTF-16BE
            text_bytes = user_data[udh_octets:]
            if len(text_bytes) % 2 != 0:
                text_bytes = text_bytes[:-1]
            text = text_bytes.decode("utf-16-be", errors="replace")
        elif alphabet == 0:
            # 7-bit GSM
            header_septets = (udh_octets * 8 + 6) // 7 if udh_octets else 0
            text_septets = max(0, udl - header_septets)
            text = decode_7bit_gsm(user_data, text_septets, bit_offset=header_septets * 7)
        elif alphabet == 1:
            warnings.append("8-bit binary SMS preserved")
            text = user_data[udh_octets:].hex().upper()
        else:
            warnings.append(f"Unsupported DCS alphabet code {alphabet}")
            text = user_data[udh_octets:].hex().upper()

        return DecodedPdu(
            sender=sender or None,
            timestamp_raw=ts_raw,
            timestamp_iso=ts_iso,
            text=text,
            concat_info=header_info.get("concat"),
            is_submit=is_submit,
            raw_pdu=clean,
            decoded=not warnings,
            warnings=tuple(warnings),
        )
    except Exception as exc:
        return DecodedPdu(
            sender=None,
            timestamp_raw=None,
            timestamp_iso=None,
            text=f"[PDU decode error: {exc}]",
            raw_pdu=clean,
            decoded=False,
            warnings=(str(exc),),
        )
