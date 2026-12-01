"""Unit and integration tests for logical extraction improvements (CRSM, OBEX, CMGR, and fallbacks)."""

import pytest

from app.extraction.interfaces import ExtractionCategory, ExtractionContext, ExtractionStatus
from app.extraction.obex import (
    OBEX_CONNECT,
    OBEX_GET_FINAL,
    build_obex_connect_packet,
    build_obex_get_packet,
    parse_vcard_call_logs,
    parse_vcards,
    parse_vmessages,
)
from app.extraction.parsers import (
    parse_cmgr_pdu_lines,
    parse_cmgr_text_lines,
    parse_cpbr_lines,
)
from app.extraction.sim_card import (
    decode_sim_alpha_identifier,
    decode_sim_bcd_number,
    parse_crsm_adn_record,
    parse_crsm_sms_record,
)
from app.serial.registry import (
    DestructiveCommandBlockedError,
    SafetyClassification,
    validate_command_safety,
)


def test_registry_blocks_crsm_writes_and_allows_reads():
    """Verify write operations to SIM elementary files are blocked while reads are safe."""
    assert validate_command_safety("AT+CRSM=192,28474") == SafetyClassification.READ_ONLY
    assert validate_command_safety("AT+CRSM=178,28474,1,4,28") == SafetyClassification.READ_ONLY
    assert validate_command_safety("AT+CMGR=1") == SafetyClassification.READ_ONLY
    assert validate_command_safety("AT+CLCC") == SafetyClassification.READ_ONLY

    # Ensure blocked write commands raise DestructiveCommandBlockedError
    with pytest.raises(DestructiveCommandBlockedError):
        validate_command_safety("AT+CRSM=214,28474,1,4,28,FFFF")
    with pytest.raises(DestructiveCommandBlockedError):
        validate_command_safety("AT+CRSM=220,28474,0,0,28,FFFF")
    with pytest.raises(DestructiveCommandBlockedError):
        validate_command_safety("AT+CCLK=\"26/11/26,12:00:00+00\"")


def test_parsers_cpbr_with_timestamp():
    """Verify +CPBR response parsing handles optional timestamp parameter."""
    lines = [
        '+CPBR: 1,"+251911223344",145,"Forensics Lab","26/11/26,10:30:00+12"',
        '+CPBR: 2,"0911000000",129,"Local Contact"',
    ]
    records = parse_cpbr_lines(lines, storage="SM")
    assert len(records) == 2
    assert records[0]["record_index"] == 1
    assert records[0]["phone_number"] == "+251911223344"
    assert records[0]["name"] == "Forensics Lab"
    assert records[0]["timestamp_raw"] == "26/11/26,10:30:00+12"
    assert records[0]["timestamp_iso"] is not None

    assert records[1]["record_index"] == 2
    assert records[1]["phone_number"] == "0911000000"
    assert records[1]["name"] == "Local Contact"
    assert records[1]["timestamp_raw"] is None


def test_parsers_cmgr_text_and_pdu():
    """Verify parse_cmgr_text_lines and parse_cmgr_pdu_lines."""
    text_lines = [
        'AT+CMGR=1',
        '+CMGR: "REC READ","+251911223344",,"26/11/26,10:00:00+12"',
        'Case Evidence SMS Content',
        'OK',
    ]
    parsed_text = parse_cmgr_text_lines(text_lines, storage="SM", index=1)
    assert parsed_text is not None
    assert parsed_text["message_index"] == 1
    assert parsed_text["status"] == "REC READ"
    assert parsed_text["sender_or_recipient"] == "+251911223344"
    assert parsed_text["content"] == "Case Evidence SMS Content"

    # PDU mode: Deliver PDU
    # 0791447758100650040B9144872000302300006211028003004005E8329BFD06
    pdu_lines = [
        'AT+CMGR=2',
        '+CMGR: 1,,28',
        '0791447758100650040B9144872000302300006211028003004005E8329BFD06',
        'OK',
    ]
    parsed_pdu = parse_cmgr_pdu_lines(pdu_lines, storage="SM", index=2)
    assert parsed_pdu is not None
    assert parsed_pdu["message_index"] == 2
    assert parsed_pdu["content"] == "hello"


def test_obex_packet_building_and_parsing():
    """Verify OBEX CONNECT, GET, and vCard/vMessage parsing."""
    conn_pkt = build_obex_connect_packet()
    assert conn_pkt[0] == OBEX_CONNECT

    get_pkt = build_obex_get_packet("telecom/pb.vcf", mime_type="text/x-vcard")
    assert get_pkt[0] == OBEX_GET_FINAL

    # vCard Contacts
    sample_vcard = """
BEGIN:VCARD
VERSION:2.1
FN:John Doe
TEL;CELL:+1234567890
END:VCARD
BEGIN:VCARD
VERSION:2.1
N:Smith;Jane;;;
TEL;HOME:0987654321
END:VCARD
"""
    contacts = parse_vcards(sample_vcard)
    assert len(contacts) == 2
    assert contacts[0]["name"] == "John Doe"
    assert contacts[0]["phone_number"] == "+1234567890"
    assert contacts[1]["name"] == "Smith Jane"
    assert contacts[1]["phone_number"] == "0987654321"

    # vCard Call Logs
    sample_call_vcard = """
BEGIN:VCARD
VERSION:2.1
TEL:+1122334455
X-IRMC-CALL-DATETIME;DIALED:20261126T143000Z
END:VCARD
BEGIN:VCARD
VERSION:2.1
TEL:+9988776655
X-IRMC-CALL-DATETIME;MISSED:20261126T150000
END:VCARD
"""
    calls = parse_vcard_call_logs(sample_call_vcard)
    assert len(calls) == 2
    assert calls[0]["call_type"] == "DIALED"
    assert calls[0]["phone_number"] == "+1122334455"
    assert calls[1]["call_type"] == "MISSED"
    assert calls[1]["phone_number"] == "+9988776655"

    # vMessage SMS
    sample_vmsg = """
BEGIN:VMSG
VERSION:1.1
BEGIN:VCARD
TEL:+15551234
END:VCARD
BEGIN:VBODY
Date:26/11/26,11:00:00+00
BODY:Investigation SMS Text
END:VBODY
END:VMSG
"""
    msgs = parse_vmessages(sample_vmsg)
    assert len(msgs) == 1
    assert msgs[0]["sender_or_recipient"] == "+15551234"
    assert msgs[0]["content"] == "Investigation SMS Text"


def test_sim_card_crsm_decoders():
    """Verify SIM BCD, Alpha Identifier, and EF_ADN / EF_SMS decoding."""
    # BCD number with international TON (0x91 = 145)
    # Number "2519112233F4" -> low/high nibble: 52 91 11 22 33 4F
    bcd_hex = "52911122334F"
    decoded_num = decode_sim_bcd_number(bcd_hex, length_bytes=6, ton_npi=145)
    assert decoded_num == "+25191122334"

    # Alpha Identifier in GSM 7-bit / ASCII
    alpha_raw = b"Investigator\xff\xff\xff"
    assert decode_sim_alpha_identifier(alpha_raw) == "Investigator"

    # Alpha Identifier in full UCS2 (0x80 prefix)
    ucs2_raw = b"\x80\x00T\x00e\x00s\x00t\xff\xff"
    assert decode_sim_alpha_identifier(ucs2_raw) == "Test"
