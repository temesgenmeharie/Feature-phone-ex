"""AT Command Capability Registry and safety classification."""

from dataclasses import dataclass
from enum import Enum


class SafetyClassification(str, Enum):
    READ_ONLY = "read_only"
    CONFIG_NON_DESTRUCTIVE = "config_non_destructive"
    DESTRUCTIVE_BLOCKED = "destructive_blocked"


class DestructiveCommandBlockedError(PermissionError):
    """Raised when a destructive or write-modifying AT command is attempted."""


@dataclass(frozen=True)
class CommandSpec:
    command: str
    description: str
    purpose: str
    expected_response: str
    device_compatibility: str
    safety: SafetyClassification


COMMAND_REGISTRY: dict[str, CommandSpec] = {
    "AT": CommandSpec(
        command="AT",
        description="Modem attention check",
        purpose="Verify serial link and AT parser readiness",
        expected_response="OK",
        device_compatibility="Universal (Hayes / GSM 07.07)",
        safety=SafetyClassification.READ_ONLY,
    ),
    "ATE0": CommandSpec(
        command="ATE0",
        description="Disable command echo",
        purpose="Prevent echoed commands from polluting parsed responses",
        expected_response="OK",
        device_compatibility="Universal (Hayes)",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+GMI": CommandSpec(
        command="AT+GMI",
        description="Request manufacturer identification",
        purpose="Device identification",
        expected_response="Manufacturer string + OK",
        device_compatibility="GSM 07.07 (Nokia, Tecno, Itel, Samsung)",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+GMM": CommandSpec(
        command="AT+GMM",
        description="Request model identification",
        purpose="Device identification",
        expected_response="Model string + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+GMR": CommandSpec(
        command="AT+GMR",
        description="Request firmware revision",
        purpose="Firmware identification",
        expected_response="Revision string + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+GSN": CommandSpec(
        command="AT+GSN",
        description="Request product serial number / IMEI",
        purpose="IMEI acquisition",
        expected_response="15-digit IMEI + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CGSN": CommandSpec(
        command="AT+CGSN",
        description="Request IMEI (extended)",
        purpose="IMEI acquisition fallback",
        expected_response="15-digit IMEI + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "ATI": CommandSpec(
        command="ATI",
        description="Request product information",
        purpose="Device identification fallback for feature phones",
        expected_response="Product identification string + OK",
        device_compatibility="Universal (Hayes / V.250 / GSM 07.07)",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CGMI": CommandSpec(
        command="AT+CGMI",
        description="Request manufacturer identification (standard GSM)",
        purpose="Device manufacturer identification fallback",
        expected_response="Manufacturer string + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CGMM": CommandSpec(
        command="AT+CGMM",
        description="Request model identification (standard GSM)",
        purpose="Device model identification fallback",
        expected_response="Model string + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CGMR": CommandSpec(
        command="AT+CGMR",
        description="Request firmware revision (standard GSM)",
        purpose="Firmware identification fallback",
        expected_response="Revision string + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CPIN?": CommandSpec(
        command="AT+CPIN?",
        description="Query SIM PIN status",
        purpose="Check whether SIM is READY or PIN-locked without bypassing security",
        expected_response="+CPIN: READY / SIM PIN + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CSCS": CommandSpec(
        command="AT+CSCS",
        description="Query or select TE character set",
        purpose="Determine/configure non-destructive text encoding (GSM/UCS2/UTF-8)",
        expected_response="+CSCS: ... + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+CPBS": CommandSpec(
        command="AT+CPBS",
        description="Phonebook memory storage selection/query",
        purpose="Inspect supported phonebook/call-log storages (SM, ME, MC, RC, DC)",
        expected_response="+CPBS: ... + OK",
        device_compatibility="GSM 07.07 (device-dependent storages)",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+CPBR": CommandSpec(
        command="AT+CPBR",
        description="Read phonebook / call-log entries",
        purpose="Extract contacts or phonebook-style call history",
        expected_response="+CPBR: index,number,type,text + OK",
        device_compatibility="GSM 07.07 (optional on some feature phones)",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CPMS": CommandSpec(
        command="AT+CPMS",
        description="Preferred SMS message storage query/selection",
        purpose="Inspect SMS capacity and select SM/ME storage for reading",
        expected_response="+CPMS: ... + OK",
        device_compatibility="GSM 07.05",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+CMGF": CommandSpec(
        command="AT+CMGF",
        description="SMS message format (0=PDU, 1=Text)",
        purpose="Query or set read format for SMS extraction",
        expected_response="+CMGF: (0,1) + OK",
        device_compatibility="GSM 07.05",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+CFUN": CommandSpec(
        command="AT+CFUN",
        description="Set phone functionality level",
        purpose="Wake modem from low-power / flight mode to full functionality (AT+CFUN=1)",
        expected_response="OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+EGMR": CommandSpec(
        command="AT+EGMR",
        description="MediaTek Extended Global Modem Request",
        purpose="Read IMEI or device parameters on MediaTek chipsets (read-only mode 0)",
        expected_response="+EGMR: ... + OK",
        device_compatibility="MediaTek Feature Phones (MT6261, MT65xx, etc.)",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CMGL": CommandSpec(
        command="AT+CMGL",
        description="List SMS messages",
        purpose="Extract stored SMS messages in text or PDU mode",
        expected_response="+CMGL: ... + OK",
        device_compatibility="GSM 07.05",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CMGR": CommandSpec(
        command="AT+CMGR",
        description="Read SMS message by index",
        purpose="Sequentially extract individual stored SMS messages",
        expected_response="+CMGR: ... + OK",
        device_compatibility="GSM 07.05",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CRSM": CommandSpec(
        command="AT+CRSM",
        description="Restricted SIM access (GSM 11.11 / 3GPP TS 51.011)",
        purpose="Direct binary/record reading of SIM Elementary Files (EF_ADN, EF_SMS, EF_LND)",
        expected_response="+CRSM: sw1,sw2,response + OK",
        device_compatibility="3GPP TS 27.007 / GSM 11.11",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CPBF": CommandSpec(
        command="AT+CPBF",
        description="Find phonebook entries by text string",
        purpose="Search contact entries when range reading is constrained",
        expected_response="+CPBF: index,number,type,text + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CSMS": CommandSpec(
        command="AT+CSMS",
        description="Select Message Service",
        purpose="Query SMS service capabilities and message types",
        expected_response="+CSMS: ... + OK",
        device_compatibility="GSM 07.05",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+CSCA": CommandSpec(
        command="AT+CSCA",
        description="Service Centre Address",
        purpose="Query SMS center number / provider SMS gateway",
        expected_response="+CSCA: number,type + OK",
        device_compatibility="GSM 07.05",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CLCC": CommandSpec(
        command="AT+CLCC",
        description="List current calls",
        purpose="Inspect active and held calls without state modification",
        expected_response="+CLCC: ... + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CIND": CommandSpec(
        command="AT+CIND",
        description="Indicator control and status",
        purpose="Query handset hardware and signal indicators",
        expected_response="+CIND: ... + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CSQ": CommandSpec(
        command="AT+CSQ",
        description="Signal quality query",
        purpose="Measure RSSI and channel bit error rate",
        expected_response="+CSQ: rssi,ber + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+COPS": CommandSpec(
        command="AT+COPS",
        description="Operator selection query",
        purpose="Acquire registered mobile network operator name and PLMN",
        expected_response="+COPS: mode,format,oper + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CREG": CommandSpec(
        command="AT+CREG",
        description="Network registration status",
        purpose="Acquire cellular network registration and LAC/cell ID",
        expected_response="+CREG: n,stat[,lac,ci] + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CGREG": CommandSpec(
        command="AT+CGREG",
        description="GPRS network registration status",
        purpose="Acquire packet data network registration",
        expected_response="+CGREG: n,stat + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CCLK": CommandSpec(
        command="AT+CCLK",
        description="Clock / date-time query",
        purpose="Acquire handset real-time clock timestamp for forensic timeline correlation",
        expected_response="+CCLK: yy/mm/dd,hh:mm:ss+tz + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+CBC": CommandSpec(
        command="AT+CBC",
        description="Battery charge query",
        purpose="Check device battery level during forensic acquisition",
        expected_response="+CBC: bcs,bcl + OK",
        device_compatibility="GSM 07.07",
        safety=SafetyClassification.READ_ONLY,
    ),
    "AT+ESUO": CommandSpec(
        command="AT+ESUO",
        description="MediaTek UART interface configuration/query",
        purpose="Query UART and port multiplexing configuration on MediaTek chipsets",
        expected_response="+ESUO: ... + OK",
        device_compatibility="MediaTek Feature Phones",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
    "AT+CMEE": CommandSpec(
        command="AT+CMEE",
        description="Report Mobile Equipment Error syntax",
        purpose="Configure detailed +CME ERROR diagnostic reporting (0=disable, 1=numeric, 2=verbose)",
        expected_response="OK",
        device_compatibility="GSM 07.07 / 3GPP TS 27.007",
        safety=SafetyClassification.CONFIG_NON_DESTRUCTIVE,
    ),
}

# Explicit blocklist of destructive / write-modifying AT command prefixes
BLOCKED_COMMAND_PREFIXES: tuple[str, ...] = (
    "AT+EGMR=1",   # Block MediaTek parameter write/IMEI modification
    "AT+CRSM=214", # Block SIM UPDATE RECORD (write to SIM EF)
    "AT+CRSM=220", # Block SIM UPDATE BINARY (write to SIM EF)
    "AT+CRSM=216", # Block SIM REHABILITATE
    "AT+CRSM=222", # Block SIM INVALIDATE
    "AT+CCLK=",    # Block setting handset clock (forensic evidence tampering)
    "AT+CMGD",     # Delete SMS
    "AT+CMGW",     # Write SMS to memory
    "AT+CMGS",     # Send SMS
    "AT+CPBW",     # Write/delete phonebook entry
    "AT+CLCK",     # Facility lock modification
    "AT+CPWD",     # Change password
    "AT+CFUN=0",   # Minimum functionality / radio power-off
    "AT+CFUN=1,1", # Power cycle / modem reset
    "AT&F",        # Factory reset
    "ATZ",         # Soft reset
    "ATD",         # Dial call
    "ATA",         # Answer call
    "ATH",         # Hang up
)


def normalize_command_key(raw_cmd: str) -> str:
    """Extract canonical prefix for registry lookup (e.g., 'AT+CPBR=1,50' -> 'AT+CPBR')."""
    cmd = raw_cmd.strip().upper()
    if "=" in cmd:
        return cmd.split("=", 1)[0]
    return cmd


def validate_command_safety(raw_cmd: str) -> SafetyClassification:
    """Ensure no destructive AT command is ever transmitted during forensic acquisition."""
    cmd = raw_cmd.strip().upper()
    for blocked in BLOCKED_COMMAND_PREFIXES:
        if cmd.startswith(blocked):
            raise DestructiveCommandBlockedError(
                f"Blocked destructive/non-read-only AT command: {raw_cmd!r}"
            )

    key = normalize_command_key(cmd)
    spec = COMMAND_REGISTRY.get(key)
    if spec is None:
        # Unknown commands are not blocked outright if read-query, but any '=' write requires explicit allowlist
        if "=" in cmd and not cmd.endswith("=?"):
            raise DestructiveCommandBlockedError(
                f"Unregistered state-changing AT command blocked: {raw_cmd!r}"
            )
        return SafetyClassification.READ_ONLY

    if spec.safety == SafetyClassification.DESTRUCTIVE_BLOCKED:
        raise DestructiveCommandBlockedError(f"Blocked AT command: {raw_cmd!r}")
    return spec.safety

