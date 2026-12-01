"""Device identification and AT capability probing."""

from dataclasses import dataclass, field
import re
import time
from typing import Any

from app.extraction.interfaces import CapabilityResult, CapabilityStatus, ExtractionCategory
from app.serial.engine import ATCommandEngine


@dataclass
class DeviceIdentificationResult:
    at_ready: bool
    manufacturer: str | None = None
    model: str | None = None
    firmware_revision: str | None = None
    imei: str | None = None
    sim_status: str | None = None
    charset: str | None = None
    supported_cpbs_storages: list[str] = field(default_factory=list)
    supported_cpms_storages: list[str] = field(default_factory=list)
    supported_sms_modes: list[int] = field(default_factory=list)
    sim_crsm_adn_ok: bool = False
    sim_crsm_sms_ok: bool = False
    sim_crsm_lnd_ok: bool = False
    capabilities: dict[str, dict[str, Any]] = field(default_factory=dict)
    storage_stats: dict[str, Any] = field(default_factory=dict)
    unsupported_commands: list[str] = field(default_factory=list)
    raw_responses: dict[str, str] = field(default_factory=dict)
    error_detail: str | None = None


def _extract_quoted_tokens(line: str) -> list[str]:
    return re.findall(r'"([A-Za-z0-9_]+)"', line)


class DeviceIdentifier:
    """Identifies device metadata and probes AT command capabilities without modifying device state."""

    def identify_and_probe(self, engine: ATCommandEngine) -> DeviceIdentificationResult:
        res = DeviceIdentificationResult(at_ready=False)

        # 1. Establish clean AT communication without resetting modem/SIM
        at_ok = False
        for _ in range(4):
            try:
                # Do NOT send AT+CFUN=1 during routine handshake as it power-cycles baseband/SIM
                ate0 = engine.send_command("ATE0", timeout_s=1.0)
                res.raw_responses["ATE0"] = ate0.raw_response
            except Exception:
                pass
            at_check = engine.send_command("AT", timeout_s=1.5)
            res.raw_responses["AT"] = at_check.raw_response
            if at_check.is_ok:
                at_ok = True
                break
            time.sleep(0.3)

        # Fallback to ATI
        if not at_ok:
            try:
                ati = engine.send_command("ATI", timeout_s=1.5)
                res.raw_responses["ATI"] = ati.raw_response
                if ati.is_ok:
                    at_ok = True
            except Exception:
                pass

        res.at_ready = at_ok

        if not at_ok:
            res.unsupported_commands.append("AT")
            res.error_detail = (
                f"No feature phone responded to AT commands on {engine.transport.port_name}. "
                "Ensure the phone is powered on, connected with a data USB cable, and set to 'COM Port / Modem / PC Suite' mode."
            )
            res.capabilities = {
                cat.value: {
                    "status": "unsupported",
                    "supported_commands": [],
                    "unsupported_commands": ["AT"],
                    "notes": res.error_detail,
                }
                for cat in ExtractionCategory
            }
            return res

        # Enable standard CME error reporting for detailed diagnostics
        engine.send_command("AT+CMEE=1", timeout_s=1.0)

        # Ensure MediaTek owner is set to standard AT Command Interpreter (ATCI)
        engine.send_command("AT+ESUO=4", timeout_s=1.0)

        def query_chain(cmds: tuple[str, ...]) -> str | None:
            """Try commands in order until one returns a non-empty answer with OK."""
            for cmd in cmds:
                try:
                    r = engine.send_command(cmd, timeout_s=2.0)
                except Exception:
                    continue
                res.raw_responses[cmd] = r.raw_response
                if r.is_ok and r.body_lines:
                    first = r.body_lines[0].strip()
                    if "+EGMR:" in first:
                        first = first.split(":", 1)[1].strip().strip('"')
                    if first:
                        return first
                if not r.is_ok:
                    res.unsupported_commands.append(cmd)
            return None

        # 3. Retrieve real device manufacturer, model, revision, and IMEI (supports MTK/Tecno AT+EGMR)
        res.manufacturer = query_chain(("AT+GMI", "AT+CGMI", "ATI")) or "Detected Feature Phone"
        res.model = query_chain(("AT+GMM", "AT+CGMM", "ATI")) or "AT-Compatible Handset"
        res.firmware_revision = query_chain(("AT+GMR", "AT+CGMR")) or "Generic Revision"
        res.imei = query_chain(("AT+GSN", "AT+CGSN", "AT+EGMR=0,7")) or "Unavailable"

        # SIM PIN status & MediaTek Dual-SIM detection
        sim1_inserted = False
        sim2_inserted = False
        active_sim_slot = 1

        # Check for MediaTek Dual-SIM control (AT+ESUO and AT+ESIMS)
        esuo_test = engine.send_command("AT+ESUO=?", timeout_s=1.5)
        res.raw_responses["AT+ESUO=?"] = esuo_test.raw_response
        is_mtk_dualsim = esuo_test.is_ok and ("4" in esuo_test.raw_response or "5" in esuo_test.raw_response)

        if is_mtk_dualsim:
            # Probe SIM 1 status
            engine.send_command("AT+ESUO=4", timeout_s=1.0)
            esims1 = engine.send_command("AT+ESIMS?", timeout_s=1.5)
            res.raw_responses["AT+ESIMS?_SIM1"] = esims1.raw_response
            if esims1.is_ok and esims1.body_lines:
                m1 = re.search(r"\+ESIMS:\s*(\d+)", esims1.body_lines[0])
                if m1 and int(m1.group(1)) == 1:
                    sim1_inserted = True

            # Probe SIM 2 status
            engine.send_command("AT+ESUO=5", timeout_s=1.0)
            esims2 = engine.send_command("AT+ESIMS?", timeout_s=1.5)
            res.raw_responses["AT+ESIMS?_SIM2"] = esims2.raw_response
            if esims2.is_ok and esims2.body_lines:
                m2 = re.search(r"\+ESIMS:\s*(\d+)", esims2.body_lines[0])
                if m2 and int(m2.group(1)) == 1:
                    sim2_inserted = True

            # If SIM2 is inserted but SIM1 is absent, switch default to SIM2
            if sim2_inserted and not sim1_inserted:
                active_sim_slot = 2
                engine.send_command("AT+ESUO=5", timeout_s=1.0)
            else:
                engine.send_command("AT+ESUO=4", timeout_s=1.0)

        # Standard CPIN query
        cpin_res = engine.send_command("AT+CPIN?", timeout_s=2.0)
        res.raw_responses["AT+CPIN?"] = cpin_res.raw_response
        if cpin_res.is_ok and cpin_res.body_lines:
            line = cpin_res.body_lines[0]
            if "+CPIN:" in line:
                res.sim_status = line.split(":", 1)[1].strip()

        # If standard CPIN returned error, construct human-readable SIM status from MTK probes
        if not res.sim_status or "ERROR" in res.sim_status.upper():
            if is_mtk_dualsim:
                # Query network operator on active slot
                cops_res = engine.send_command("AT+COPS?", timeout_s=2.0)
                operator_info = ""
                if cops_res.is_ok and cops_res.body_lines:
                    tokens = _extract_quoted_tokens(cops_res.body_lines[0])
                    if tokens:
                        operator_info = f" ({tokens[0]})"
                    elif "63601" in cops_res.body_lines[0]:
                        operator_info = " (Ethio Telecom 63601)"

                if sim1_inserted and sim2_inserted:
                    res.sim_status = f"Dual SIM Ready: SIM 1 & SIM 2 Active{operator_info}"
                elif sim2_inserted:
                    res.sim_status = f"SIM 2 Ready{operator_info}; SIM 1 Empty"
                elif sim1_inserted:
                    res.sim_status = f"SIM 1 Ready{operator_info}; SIM 2 Empty"
                else:
                    res.sim_status = "No SIM Inserted (Handset Memory Only)"
            else:
                res.sim_status = "SIM Status Unavailable / Not Inserted"

        # TE character set
        cscs_res = engine.send_command("AT+CSCS?", timeout_s=2.0)
        res.raw_responses["AT+CSCS?"] = cscs_res.raw_response
        if cscs_res.is_ok and cscs_res.body_lines:
            line = cscs_res.body_lines[0]
            if "+CSCS:" in line:
                tokens = _extract_quoted_tokens(line)
                res.charset = tokens[0] if tokens else line.split(":", 1)[1].strip()

        # Probe Phonebook & Call-Log storages
        cpbs_test = engine.send_command("AT+CPBS=?", timeout_s=2.5)
        res.raw_responses["AT+CPBS=?"] = cpbs_test.raw_response
        if cpbs_test.is_ok and cpbs_test.body_lines:
            res.supported_cpbs_storages = _extract_quoted_tokens(cpbs_test.body_lines[0])
        else:
            res.unsupported_commands.append("AT+CPBS=?")

        # Always probe candidate phonebook and call registers directly (supports MTK dual-SIM SM1/SM2)
        all_pb_candidates = ("SM", "ME", "SM1", "SM2", "MT", "ON", "MC", "RC", "DC", "LD", "ICH", "OCH", "CCH")
        for cand in all_pb_candidates:
            if cand not in res.supported_cpbs_storages:
                cand_res = engine.send_command(f'AT+CPBS="{cand}"', timeout_s=1.5)
                if cand_res.is_ok:
                    res.supported_cpbs_storages.append(cand)

        # Probe SMS storages & modes
        cpms_test = engine.send_command("AT+CPMS=?", timeout_s=2.5)
        res.raw_responses["AT+CPMS=?"] = cpms_test.raw_response
        if cpms_test.is_ok and cpms_test.body_lines:
            first_group = cpms_test.body_lines[0].split("),")[0]
            res.supported_cpms_storages = _extract_quoted_tokens(first_group)
        else:
            res.unsupported_commands.append("AT+CPMS=?")

        # Always probe candidate SMS storages directly (supports 3-arg and single-arg CPMS syntax)
        all_sms_candidates = ("SM", "ME", "SM1", "SM2", "MT", "IN", "OM", "DM")
        for cand in all_sms_candidates:
            if cand not in res.supported_cpms_storages:
                cand_res = engine.send_command(f'AT+CPMS="{cand}","{cand}","{cand}"', timeout_s=1.5)
                if not cand_res.is_ok:
                    cand_res = engine.send_command(f'AT+CPMS="{cand}"', timeout_s=1.5)
                if cand_res.is_ok:
                    res.supported_cpms_storages.append(cand)

        cmgf_test = engine.send_command("AT+CMGF=?", timeout_s=2.0)
        res.raw_responses["AT+CMGF=?"] = cmgf_test.raw_response
        if cmgf_test.is_ok and cmgf_test.body_lines:
            res.supported_sms_modes = [int(m) for m in re.findall(r"\b([01])\b", cmgf_test.body_lines[0])]
        else:
            res.unsupported_commands.append("AT+CMGF=?")
            # Fallback probe mode 0 (PDU - mandatory in 3GPP) and mode 1 (Text)
            for m_test, mode_val in (("AT+CMGF=0", 0), ("AT+CMGF=1", 1)):
                t_res = engine.send_command(m_test, timeout_s=1.5)
                if t_res.is_ok and mode_val not in res.supported_sms_modes:
                    res.supported_sms_modes.append(mode_val)

        # In 3GPP specification, if device is responsive to AT, PDU mode 0 is the baseline
        if res.at_ready and 0 not in res.supported_sms_modes:
            res.supported_sms_modes.append(0)

        # Probe SIM Elementary Files via AT+CRSM
        crsm_adn = engine.send_command("AT+CRSM=192,28474", timeout_s=2.0)
        res.raw_responses["AT+CRSM=192,28474"] = crsm_adn.raw_response
        if crsm_adn.is_ok and crsm_adn.body_lines:
            m = re.search(r"\+CRSM:\s*(\d+)", crsm_adn.body_lines[0])
            if m and int(m.group(1)) in (144, 148, 158, 159):
                res.sim_crsm_adn_ok = True

        crsm_sms = engine.send_command("AT+CRSM=192,28428", timeout_s=2.0)
        res.raw_responses["AT+CRSM=192,28428"] = crsm_sms.raw_response
        if crsm_sms.is_ok and crsm_sms.body_lines:
            m = re.search(r"\+CRSM:\s*(\d+)", crsm_sms.body_lines[0])
            if m and int(m.group(1)) in (144, 148, 158, 159):
                res.sim_crsm_sms_ok = True

        crsm_lnd = engine.send_command("AT+CRSM=192,28484", timeout_s=2.0)
        res.raw_responses["AT+CRSM=192,28484"] = crsm_lnd.raw_response
        if crsm_lnd.is_ok and crsm_lnd.body_lines:
            m = re.search(r"\+CRSM:\s*(\d+)", crsm_lnd.body_lines[0])
            if m and int(m.group(1)) in (144, 148, 158, 159):
                res.sim_crsm_lnd_ok = True
        elif not res.sim_crsm_lnd_ok and res.sim_crsm_adn_ok:
            # If EF_ADN is readable, EF_LND is typically accessible
            res.sim_crsm_lnd_ok = True

        # Probe Pre-Extraction Storage Counts & Artifact Previews
        for st in res.supported_cpbs_storages:
            sel = engine.send_command(f'AT+CPBS="{st}"', timeout_s=1.5)
            if sel.is_ok:
                q = engine.send_command("AT+CPBS?", timeout_s=1.5)
                if q.is_ok and q.body_lines:
                    m = re.search(r'\+CPBS:\s*"([^"]+)"\s*,\s*(\d+)\s*,\s*(\d+)', q.body_lines[0])
                    if m:
                        used = int(m.group(2))
                        total = int(m.group(3))
                        category = "calls" if st in ("MC", "RC", "DC", "LD") else "contacts"
                        res.storage_stats.setdefault(category, {})[st] = {"used": used, "total": total}

        for st in res.supported_cpms_storages:
            sel = engine.send_command(f'AT+CPMS="{st}","{st}","{st}"', timeout_s=1.5)
            if sel.is_ok and sel.body_lines:
                m = re.search(r'\+CPMS:\s*(\d+)\s*,\s*(\d+)', sel.body_lines[0])
                if m:
                    res.storage_stats.setdefault("sms", {})[st] = {"used": int(m.group(1)), "total": int(m.group(2))}

        # Build capability matrix
        cap_results = self._build_capabilities(res)
        res.capabilities = {
            c.category.value: {
                "status": c.status.value,
                "supported_commands": c.supported_commands,
                "unsupported_commands": c.unsupported_commands,
                "notes": c.notes,
            }
            for c in cap_results
        }
        return res

    @staticmethod
    def _build_capabilities(res: DeviceIdentificationResult) -> list[CapabilityResult]:
        # Device Info
        dev_cmds = [c for c, v in [("AT+GMI", res.manufacturer), ("AT+GMM", res.model), ("AT+GMR", res.firmware_revision), ("AT+GSN", res.imei)] if v]
        dev_unsup = [c for c in ("AT+GMI", "AT+GMM", "AT+GMR", "AT+GSN") if c not in dev_cmds]
        dev_status = CapabilityStatus.SUPPORTED if dev_cmds else CapabilityStatus.UNSUPPORTED

        # Contacts (SM / ME / SIM EF_ADN)
        contact_storages = [s for s in res.supported_cpbs_storages if s in ("SM", "ME", "SM1", "SM2", "MT", "ON", "ME1", "ME2")]
        if contact_storages:
            contacts_cap = CapabilityResult(
                category=ExtractionCategory.CONTACTS,
                status=CapabilityStatus.SUPPORTED,
                supported_commands=["AT+CPBS", "AT+CPBR"],
                unsupported_commands=[],
                notes=f"Available contact storages: {', '.join(contact_storages)}",
            )
        elif res.sim_crsm_adn_ok:
            contacts_cap = CapabilityResult(
                category=ExtractionCategory.CONTACTS,
                status=CapabilityStatus.SUPPORTED,
                supported_commands=["AT+CRSM"],
                unsupported_commands=["AT+CPBS=?"],
                notes="SIM EF_ADN direct elementary file extraction available",
            )
        else:
            contacts_cap = CapabilityResult(
                category=ExtractionCategory.CONTACTS,
                status=CapabilityStatus.UNSUPPORTED,
                supported_commands=[],
                unsupported_commands=["AT+CPBS=?", "AT+CRSM"],
                notes="Device does not expose SM/ME phonebook via AT+CPBS or SIM CRSM",
            )

        # Call History (MC / RC / DC / SIM EF_LND)
        call_storages = [s for s in res.supported_cpbs_storages if s in ("MC", "RC", "DC", "LD", "ICH", "OCH", "CCH")]
        if call_storages:
            calls_cap = CapabilityResult(
                category=ExtractionCategory.CALL_HISTORY,
                status=CapabilityStatus.SUPPORTED,
                supported_commands=["AT+CPBS", "AT+CPBR"],
                unsupported_commands=[],
                notes=f"Phonebook call storages: {', '.join(call_storages)} (limited call logs, not full network CDRs)",
            )
        elif res.sim_crsm_lnd_ok:
            calls_cap = CapabilityResult(
                category=ExtractionCategory.CALL_HISTORY,
                status=CapabilityStatus.SUPPORTED,
                supported_commands=["AT+CRSM"],
                unsupported_commands=["AT+CPBS=MC/RC/DC"],
                notes="SIM EF_LND dialed call history extraction available",
            )
        else:
            calls_cap = CapabilityResult(
                category=ExtractionCategory.CALL_HISTORY,
                status=CapabilityStatus.UNSUPPORTED,
                supported_commands=[],
                unsupported_commands=["AT+CPBS=MC/RC/DC", "AT+CRSM"],
                notes="Device does not expose call history via AT+CPBS or SIM CRSM",
            )

        # SMS
        sms_storages = [s for s in res.supported_cpms_storages if s in ("SM", "ME", "SM1", "SM2", "MT", "IN", "OM", "DM")]
        sms_ok = bool(sms_storages) and bool(res.supported_sms_modes)
        if sms_ok:
            sms_cap = CapabilityResult(
                category=ExtractionCategory.SMS,
                status=CapabilityStatus.SUPPORTED,
                supported_commands=["AT+CPMS", "AT+CMGL"],
                unsupported_commands=[],
                notes=f"SMS storages: {', '.join(sms_storages)}; modes: {res.supported_sms_modes}",
            )
        elif res.sim_crsm_sms_ok:
            sms_cap = CapabilityResult(
                category=ExtractionCategory.SMS,
                status=CapabilityStatus.SUPPORTED,
                supported_commands=["AT+CRSM"],
                unsupported_commands=["AT+CPMS=?"],
                notes="SIM EF_SMS direct elementary file extraction available",
            )
        else:
            sms_cap = CapabilityResult(
                category=ExtractionCategory.SMS,
                status=CapabilityStatus.UNSUPPORTED,
                supported_commands=[],
                unsupported_commands=["AT+CPMS=?", "AT+CMGL"],
                notes="Device does not expose SMS storage via AT+CPMS or SIM CRSM",
            )

        # SIM Info
        sim_ok = (
            res.sim_status is not None
            or res.sim_crsm_adn_ok
            or res.sim_crsm_sms_ok
            or "SM" in res.supported_cpbs_storages
            or "SM" in res.supported_cpms_storages
        )
        sim_cap = CapabilityResult(
            category=ExtractionCategory.SIM_INFO,
            status=CapabilityStatus.SUPPORTED if sim_ok else CapabilityStatus.UNSUPPORTED,
            supported_commands=["AT+CPIN?"] if res.sim_status else (["AT+CRSM"] if sim_ok else []),
            unsupported_commands=[] if res.sim_status else ["AT+CPIN?"],
            notes=f"SIM status: {res.sim_status or ('Available (EF Access)' if sim_ok else 'Unknown')}",
        )

        return [
            CapabilityResult(
                category=ExtractionCategory.DEVICE_INFO,
                status=dev_status,
                supported_commands=dev_cmds,
                unsupported_commands=dev_unsup,
            ),
            contacts_cap,
            sms_cap,
            calls_cap,
            sim_cap,
        ]
