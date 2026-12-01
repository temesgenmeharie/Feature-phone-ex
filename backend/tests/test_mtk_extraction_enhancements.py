import pytest
from app.extraction.interfaces import ExtractionCategory, ExtractionContext, ExtractionStatus
from app.extraction.extractors import ContactsExtractor, SmsExtractor, CallHistoryExtractor
from app.extraction.parsers import parse_cmgl_text_lines, parse_cpbr_lines, decode_ucs2_hex
from app.serial.engine import ATCommandEngine

class FakeTransport:
    def __init__(self, responses: dict[str, str] | None = None) -> None:
        self.port_name = "COM3"
        self.baud_rate = 115200
        self._open = True
        self._responses = responses or {}
        self._last_cmd = ""

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def is_open(self) -> bool:
        return self._open

    def write(self, data: bytes) -> int:
        self._last_cmd = data.decode("ascii", errors="replace").strip()
        return len(data)

    def read_until_terminal(self, terminal_tokens: tuple[str, ...], timeout_s: float = 3.0) -> str:
        return self._responses.get(self._last_cmd, "OK\r\n")

def test_decode_ucs2_hex():
    # Amharic / Unicode names
    assert decode_ucs2_hex("0041006C0069") == "Ali"
    # Plain text returns unchanged
    assert decode_ucs2_hex("John Doe") == "John Doe"
    assert decode_ucs2_hex(None) == ""

def test_parse_cmgl_text_quoted_and_unquoted():
    lines = [
        # Unquoted status format typical of MediaTek/Tecno
        '+CMGL: 1,REC READ,"+251911000000",,"26/11/07,18:12:00+12"',
        'Hello from MTK feature phone!',
        # Quoted format typical of Nokia
        '+CMGL: 2,"REC READ","+251922000000",,"26/11/08,09:30:00+12"',
        'Second message line 1',
        'Second message line 2',
        'OK'
    ]
    msgs = parse_cmgl_text_lines(lines, "SM")
    assert len(msgs) == 2
    assert msgs[0]["message_index"] == 1
    assert msgs[0]["status"] == "REC READ"
    assert msgs[0]["sender_or_recipient"] == "+251911000000"
    assert msgs[0]["content"] == "Hello from MTK feature phone!"
    assert msgs[1]["content"] == "Second message line 1\nSecond message line 2"

def test_parse_cpbr_lines_various_formats():
    lines = [
        '+CPBR: 1,"0911223344",129,"Abebe Bikila"',
        '+CPBR: 2,"+251911556677",145,"0041006C0069"', # UCS-2 "Ali"
        '+CPBR: 3,"0922334455",129,"Almaz","26/11/07,18:12:00"', # With timestamp
        'OK'
    ]
    records = parse_cpbr_lines(lines, "SM")
    assert len(records) == 3
    assert records[0]["name"] == "Abebe Bikila"
    assert records[1]["name"] == "Ali"
    assert records[2]["name"] == "Almaz"
    assert records[2]["timestamp_raw"] == "26/11/07,18:12:00"

def test_contacts_extractor_mock_mtk(tmp_path):
    responses = {
        "AT+CPBS=?": "ERROR\r\n",
        'AT+CPBS="SM"': "OK\r\n",
        'AT+CPBS="ME"': "OK\r\n",
        "AT+CPBS?": '+CPBS: "SM",2,250\r\nOK\r\n',
        "AT+CPBR=?": "ERROR\r\n",
        "AT+CPBR=1,250": '+CPBR: 1,"0911223344",129,"Test Contact"\r\nOK\r\n',
        "AT+CRSM=192,28474": "ERROR\r\n",
    }
    engine = ATCommandEngine(FakeTransport(responses))
    extractor = ContactsExtractor()
    ctx = ExtractionContext(1, 1, "test-uid", str(tmp_path))
    outcome = extractor.extract(engine, ctx)
    assert outcome.status in (ExtractionStatus.SUCCESS, ExtractionStatus.PARTIAL)
    assert len(outcome.records) >= 1
    assert outcome.records[0]["phone_number"] == "0911223344"

def test_call_history_extractor_mock_mtk(tmp_path):
    responses = {
        "AT+CPBS=?": "ERROR\r\n",
        'AT+CPBS="MC"': "OK\r\n",
        'AT+CPBS="RC"': "OK\r\n",
        'AT+CPBS="DC"': "OK\r\n",
        "AT+CPBS?": '+CPBS: "MC",1,50\r\nOK\r\n',
        "AT+CPBR=?": "ERROR\r\n",
        "AT+CPBR=1,50": '+CPBR: 1,"0911001122",129,"Incoming Missed"\r\nOK\r\n',
        "AT+CRSM=192,28484": "ERROR\r\n",
        "AT+CLCC": "OK\r\n",
    }
    engine = ATCommandEngine(FakeTransport(responses))
    extractor = CallHistoryExtractor()
    ctx = ExtractionContext(1, 1, "test-uid", str(tmp_path))
    outcome = extractor.extract(engine, ctx)
    assert outcome.status == ExtractionStatus.SUCCESS
    assert len(outcome.records) >= 1
    assert outcome.records[0]["call_type"] in ("missed", "received", "dialed")
    assert outcome.records[0]["phone_number"] == "0911001122"
