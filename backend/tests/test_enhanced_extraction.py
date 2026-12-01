"""Tests for enhanced extraction logic: PDU extension alphabet, UDH concatenation,
UCS-2 hex decoding, Android content query parser, and UDisk media cataloging.
"""

from pathlib import Path
from app.extraction.pdu import (
    decode_7bit_gsm,
    decode_pdu_address,
    decode_sms_deliver_pdu,
    parse_user_data_header,
)
from app.extraction.parsers import (
    annotate_concatenated_messages,
    decode_ucs2_hex,
    parse_cpbr_lines,
    parse_cpbr_range,
)
from app.extraction.udisk_extractor import UDiskForensicExtractor


def test_decode_ucs2_hex():
    # "0041006C0069" -> "Ali"
    assert decode_ucs2_hex("0041006C0069") == "Ali"
    # Plain text remains unchanged
    assert decode_ucs2_hex("John Doe") == "John Doe"
    # Quoted UCS-2 hex
    assert decode_ucs2_hex('"0042006F0062"') == "Bob"


def test_parse_cpbr_with_ucs2_and_optional_name():
    lines = [
        '+CPBR: 1,"0911223344",129,"0041006C0069"',
        '+CPBR: 2,"+251922334455",145,"Doctor"',
        '+CPBR: 3,"999",129',  # No name field
    ]
    records = parse_cpbr_lines(lines, storage="SM")
    assert len(records) == 3
    assert records[0]["name"] == "Ali"
    assert records[0]["phone_number"] == "0911223344"
    assert records[1]["name"] == "Doctor"
    assert records[1]["phone_number"] == "+251922334455"
    assert records[2]["name"] is None
    assert records[2]["phone_number"] == "999"


def test_parse_cpbr_range_adaptive():
    # Standard format
    assert parse_cpbr_range(["+CPBR: (1-250)"]) == (1, 250)
    # Spaced format
    assert parse_cpbr_range(["+CPBR: ( 1 - 100 )"]) == (1, 100)
    # Fallback to status +CPBS: "<store>",<used>,<total>
    assert parse_cpbr_range(['+CPBS: "SM",5,200']) == (1, 200)


def test_gsm_extension_alphabet():
    # 0x1B followed by 0x65 packed into 7-bit GSM septets is 0x9B, 0x32 -> Euro symbol €
    euro_packed = bytes([0x9B, 0x32])
    assert decode_7bit_gsm(euro_packed, 2) == "€"


def test_pdu_alphanumeric_sender():
    # Alphanumeric sender address (TOA 0xD0 where type of number is 0x05)
    # e.g. "Google" encoded as 7-bit
    addr_hex = "C7F79B0C"  # 7-bit packed "Google"
    decoded = decode_pdu_address(addr_hex, addr_type=0xD0, digit_length=6)
    assert "G" in decoded


def test_parse_user_data_header_concat():
    # 8-bit concat: IE 0x00, len 3: ref 42, total 2, seq 1
    raw_udh = bytes([0x05, 0x00, 0x03, 0x2A, 0x02, 0x01])
    octets, info = parse_user_data_header(raw_udh)
    assert octets == 6
    assert info["concat"]["reference"] == 42
    assert info["concat"]["total"] == 2
    assert info["concat"]["sequence"] == 1


def test_annotate_concatenated_messages():
    messages = [
        {
            "message_index": 1,
            "sender_or_recipient": "+1234567890",
            "content": "Hello, this is part 1. ",
            "concat_info": {"reference": 99, "total": 2, "sequence": 1},
        },
        {
            "message_index": 2,
            "sender_or_recipient": "+1234567890",
            "content": "And this is part 2!",
            "concat_info": {"reference": 99, "total": 2, "sequence": 2},
        },
        {
            "message_index": 3,
            "sender_or_recipient": "+9876543210",
            "content": "Standalone message",
            "concat_info": None,
        },
    ]
    reassembled = annotate_concatenated_messages(messages)
    assert len(reassembled) == 2
    # Combined part 1 and 2
    combined = next(m for m in reassembled if m.get("is_concatenated"))
    assert combined["content"] == "Hello, this is part 1. And this is part 2!"
    assert combined["part_count"] == 2


def test_udisk_media_cataloging(tmp_path: Path):
    # Setup dummy directory simulating feature phone storage
    photos_dir = tmp_path / "Photos"
    photos_dir.mkdir()
    (photos_dir / "DSC_0001.jpg").write_bytes(b"\xFF\xD8\xFF\xE0" + b"\x00" * 50)

    audio_dir = tmp_path / "Audio"
    audio_dir.mkdir()
    (audio_dir / "ringtone.mp3").write_bytes(b"ID3" + b"\x00" * 40)

    sys_dir = tmp_path / "System"
    sys_dir.mkdir()
    (sys_dir / "envset.ini").write_bytes(b"volume=5\nbrightness=8\n")

    extractor = UDiskForensicExtractor(tmp_path)
    from app.extraction.interfaces import ExtractionContext
    ctx = ExtractionContext(
        case_id=1,
        acquisition_id=1,
        acquisition_uid="test_uid",
        evidence_dir=str(tmp_path / "evidence"),
    )
    outcomes = extractor.extract_all(ctx)
    dev_info = outcomes["device_info"].records[0]

    assert "media_catalog" in dev_info
    catalog = dev_info["media_catalog"]
    assert len(catalog["photos"]) == 1
    assert catalog["photos"][0]["path"].endswith("DSC_0001.jpg")
    assert len(catalog["audio"]) == 1
    assert len(catalog["system_files"]) == 1
