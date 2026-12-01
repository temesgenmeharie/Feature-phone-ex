"""Modular logical extraction plugins for feature phones."""

import logging
import re
from typing import Any

from app.extraction.interfaces import (
    CapabilityResult,
    CapabilityStatus,
    ExtractionCategory,
    ExtractionContext,
    ExtractionOutcome,
    ExtractionStatus,
    ExtractorPlugin,
)
from app.extraction.obex import (
    parse_vcard_call_logs,
    parse_vcards,
    parse_vmessages,
)
from app.extraction.parsers import (
    annotate_concatenated_messages,
    decode_ucs2_hex,
    parse_cmgl_pdu_lines,
    parse_cmgl_text_lines,
    parse_cmgr_pdu_lines,
    parse_cmgr_text_lines,
    parse_cpbr_lines,
    parse_cpbr_range,
)
from app.extraction.sim_card import (
    EF_ADN,
    EF_LND,
    EF_SMS,
    read_sim_contacts_crsm,
    read_sim_lnd_crsm,
    read_sim_sms_crsm,
)
from app.serial.engine import ATCommandEngine

logger = logging.getLogger(__name__)


def _quoted_tokens(line: str) -> list[str]:
    return re.findall(r'"([A-Za-z0-9_]+)"', line)


def _get_active_sim_slots(engine: ATCommandEngine) -> list[int]:
    """Return list of UART SIM slot owners to query (e.g. [4, 5] for MediaTek dual-SIM)."""
    esuo_test = engine.send_command("AT+ESUO=?")
    if esuo_test.is_ok and ("4" in esuo_test.raw_response or "5" in esuo_test.raw_response):
        # Query which SIM slot has a physical card inserted
        engine.send_command("AT+ESUO=5", timeout_s=1.0)
        esims2 = engine.send_command("AT+ESIMS?", timeout_s=1.0)
        sim2_inserted = esims2.is_ok and "+ESIMS: 1" in esims2.raw_response

        engine.send_command("AT+ESUO=4", timeout_s=1.0)
        esims1 = engine.send_command("AT+ESIMS?", timeout_s=1.0)
        sim1_inserted = esims1.is_ok and "+ESIMS: 1" in esims1.raw_response

        if sim2_inserted and not sim1_inserted:
            return [5, 4]
        return [4, 5]
    return [0]


class DeviceInfoExtractor(ExtractorPlugin):
    category = ExtractionCategory.DEVICE_INFO

    def probe_capabilities(self, engine: ATCommandEngine) -> CapabilityResult:
        r = engine.send_command("AT")
        return CapabilityResult(
            category=self.category,
            status=CapabilityStatus.SUPPORTED if r.is_ok else CapabilityStatus.UNSUPPORTED,
            supported_commands=["AT"] if r.is_ok else [],
        )

    def extract(self, engine: ATCommandEngine, context: ExtractionContext) -> ExtractionOutcome:
        info: dict[str, str | None] = {}
        raw: dict[str, str] = {}
        for key, cmd in (
            ("manufacturer", "AT+GMI"),
            ("model", "AT+GMM"),
            ("firmware_revision", "AT+GMR"),
            ("imei", "AT+GSN"),
        ):
            r = engine.send_command(cmd)
            raw[cmd] = r.raw_response
            info[key] = r.body_lines[0] if r.is_ok and r.body_lines else None

        if info.get("manufacturer") is None:
            r = engine.send_command("AT+CGMI")
            raw["AT+CGMI"] = r.raw_response
            if r.is_ok and r.body_lines:
                info["manufacturer"] = r.body_lines[0].replace("+CGMI:", "").strip()

        if info.get("model") is None:
            r = engine.send_command("AT+CGMM")
            raw["AT+CGMM"] = r.raw_response
            if r.is_ok and r.body_lines:
                info["model"] = r.body_lines[0].replace("+CGMM:", "").strip()

        if info.get("firmware_revision") is None:
            r = engine.send_command("AT+CGMR")
            raw["AT+CGMR"] = r.raw_response
            if r.is_ok and r.body_lines:
                info["firmware_revision"] = r.body_lines[0].replace("+CGMR:", "").strip()

        if info.get("imei") is None:
            r = engine.send_command("AT+CGSN")
            raw["AT+CGSN"] = r.raw_response
            info["imei"] = r.body_lines[0] if r.is_ok and r.body_lines else None

        # MediaTek MT6261 / Sagetel extended hardware forensics (AT+EGMR)
        soc_res = engine.send_command("AT+EGMR=0,0")
        raw["AT+EGMR=0,0"] = soc_res.raw_response
        if soc_res.is_ok and soc_res.body_lines:
            soc_val = soc_res.body_lines[0].replace("+EGMR:", "").strip().strip('"')
            info["soc_chipset"] = soc_val

        hw_res = engine.send_command("AT+EGMR=0,4")
        raw["AT+EGMR=0,4"] = hw_res.raw_response
        if hw_res.is_ok and hw_res.body_lines:
            hw_val = hw_res.body_lines[0].replace("+EGMR:", "").strip().strip('"')
            info["hardware_board"] = hw_val

        sn_res = engine.send_command("AT+EGMR=0,5")
        raw["AT+EGMR=0,5"] = sn_res.raw_response
        if sn_res.is_ok and sn_res.body_lines:
            sn_val = sn_res.body_lines[0].replace("+EGMR:", "").strip().strip('"')
            info["serial_number"] = sn_val

        imei1_res = engine.send_command("AT+EGMR=0,7")
        raw["AT+EGMR=0,7"] = imei1_res.raw_response
        if imei1_res.is_ok and imei1_res.body_lines:
            imei1 = imei1_res.body_lines[0].replace("+EGMR:", "").strip().strip('"')
            if imei1:
                info["imei"] = imei1
                info["imei1"] = imei1

        imei2_res = engine.send_command("AT+EGMR=0,10")
        raw["AT+EGMR=0,10"] = imei2_res.raw_response
        if imei2_res.is_ok and imei2_res.body_lines:
            imei2 = imei2_res.body_lines[0].replace("+EGMR:", "").strip().strip('"')
            if imei2:
                info["imei2"] = imei2

        # Network Operator
        cops_res = engine.send_command("AT+COPS?")
        raw["AT+COPS?"] = cops_res.raw_response
        if cops_res.is_ok and cops_res.body_lines:
            info["network_operator"] = cops_res.body_lines[0].replace("+COPS:", "").strip()

        status = ExtractionStatus.SUCCESS if any(info.values()) else ExtractionStatus.FAILED
        return ExtractionOutcome(category=self.category, status=status, records=[info], raw_artifacts=raw)


class ContactsExtractor(ExtractorPlugin):
    category = ExtractionCategory.CONTACTS

    CANDIDATE_STORAGES = ("SM", "ME", "SM1", "SM2", "MT", "ON")

    def probe_capabilities(self, engine: ATCommandEngine) -> CapabilityResult:
        # 1. Standard AT+CPBS=?
        r = engine.send_command("AT+CPBS=?")
        if r.is_ok and r.body_lines:
            storages = [s for s in _quoted_tokens(r.body_lines[0]) if s in self.CANDIDATE_STORAGES]
            if storages:
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=["AT+CPBS=?", "AT+CPBR"],
                    notes=f"Supported phonebook storages: {', '.join(storages)}",
                )

        # 2. Probe direct candidate storages
        for st in self.CANDIDATE_STORAGES:
            sel = engine.send_command(f'AT+CPBS="{st}"')
            if sel.is_ok:
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=[f'AT+CPBS="{st}"', "AT+CPBR"],
                    notes=f"Direct storage supported: {st}",
                )

        # 3. Direct SIM Elementary File EF_ADN access (3GPP TS 51.011)
        crsm_test = engine.send_command(f"AT+CRSM=192,{EF_ADN}")
        if crsm_test.is_ok and crsm_test.body_lines:
            line = crsm_test.body_lines[0]
            m = re.search(r"\+CRSM:\s*(\d+)", line)
            if m and int(m.group(1)) in (144, 148, 158, 159):
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=["AT+CRSM"],
                    notes="SIM EF_ADN direct elementary file extraction supported",
                )

        return CapabilityResult(
            category=self.category,
            status=CapabilityStatus.UNSUPPORTED,
            unsupported_commands=["AT+CPBS=?", "AT+CRSM"],
            notes="Device does not expose contact storage via AT+CPBS or AT+CRSM.",
        )

    def extract(self, engine: ATCommandEngine, context: ExtractionContext) -> ExtractionOutcome:
        raw: dict[str, str] = {}
        records: list[dict[str, Any]] = []
        limitations: list[str] = []
        cpbs_attempted = False

        # Step 1: Discover available storages
        storages: list[str] = []
        probe = engine.send_command("AT+CPBS=?")
        raw["AT+CPBS=?"] = probe.raw_response
        if probe.is_ok and probe.body_lines:
            storages = [s for s in _quoted_tokens(probe.body_lines[0]) if s in self.CANDIDATE_STORAGES]

        # Always probe candidate storages directly to cover firmware omitting CPBS=?
        for cand in self.CANDIDATE_STORAGES:
            if cand not in storages:
                test_sel = engine.send_command(f'AT+CPBS="{cand}"')
                raw[f"AT+CPBS={cand}_test"] = test_sel.raw_response
                if test_sel.is_ok:
                    storages.append(cand)

        # Step 2: Read contacts from AT+CPBS / AT+CPBR storages
        for storage in storages:
            cpbs_attempted = True
            sel = engine.send_command(f'AT+CPBS="{storage}"')
            raw[f"AT+CPBS={storage}"] = sel.raw_response
            if not sel.is_ok:
                limitations.append(f"Failed to select contact storage {storage}.")
                continue

            rng = engine.send_command("AT+CPBR=?")
            raw[f"AT+CPBR=?_{storage}"] = rng.raw_response
            start, end = parse_cpbr_range(rng.body_lines, default_end=100) if rng.is_ok else (1, 100)

            # Query storage status (+CPBS: "<storage>",<used>,<total>)
            stat_res = engine.send_command("AT+CPBS?")
            raw[f"AT+CPBS?_{storage}"] = stat_res.raw_response
            if stat_res.is_ok and stat_res.body_lines:
                m_stat = re.search(r'\+CPBS:\s*"?[^",]*"?\s*,\s*(\d+)\s*,\s*(\d+)', stat_res.body_lines[0])
                if m_stat:
                    max_total = int(m_stat.group(2))
                    if not rng.is_ok and max_total > 0:
                        end = min(max_total, 250)

            # Batch range read attempt (timeout 12s matching reference engine)
            read_res = engine.send_command(f"AT+CPBR={start},{end}", timeout_s=12.0)
            raw[f"AT+CPBR_{storage}"] = read_res.raw_response
            if read_res.is_ok and read_res.body_lines:
                parsed = parse_cpbr_lines(read_res.body_lines, storage=storage)
                if parsed:
                    records.extend(parsed)

            # Sequential read fallback if batch returned empty or error
            if not read_res.is_ok or not read_res.body_lines:
                consecutive_empty = 0
                max_probe = min(end + 1, 101)
                for idx in range(1, max_probe):
                    idx_res = engine.send_command(f"AT+CPBR={idx}", timeout_s=1.5)
                    if idx_res.is_ok and idx_res.body_lines:
                        parsed_idx = parse_cpbr_lines(idx_res.body_lines, storage=storage)
                        if parsed_idx:
                            records.extend(parsed_idx)
                            consecutive_empty = 0
                        else:
                            consecutive_empty += 1
                    else:
                        consecutive_empty += 1
                    if consecutive_empty >= 10:
                        break

        # Step 3: SIM Elementary File EF_ADN Fallback via AT+CRSM
        sim_contacts = read_sim_contacts_crsm(engine, max_records=100)
        if sim_contacts:
            records.extend(sim_contacts)
            raw["AT+CRSM_EF_ADN"] = f"Extracted {len(sim_contacts)} contacts directly from SIM EF_ADN"

        # Determine extraction status
        if records:
            status = ExtractionStatus.PARTIAL if limitations else ExtractionStatus.SUCCESS
        elif cpbs_attempted or any("AT+CRSM_EF_ADN" in k for k in raw):
            status = ExtractionStatus.SUCCESS
            limitations.append("No contacts stored in handset or SIM memory.")
        else:
            status = ExtractionStatus.UNSUPPORTED
            limitations.append("Device does not support standard AT+CPBS or SIM CRSM contact extraction.")

        return ExtractionOutcome(
            category=self.category,
            status=status,
            records=records,
            raw_artifacts=raw,
            limitations=limitations,
        )

class SmsExtractor(ExtractorPlugin):
    category = ExtractionCategory.SMS

    CANDIDATE_STORAGES = ("SM", "ME", "SM1", "SM2", "MT", "IN", "OM", "DM")

    def probe_capabilities(self, engine: ATCommandEngine) -> CapabilityResult:
        # 1. Standard AT+CPMS=?
        r = engine.send_command("AT+CPMS=?")
        if r.is_ok and r.body_lines:
            return CapabilityResult(
                category=self.category,
                status=CapabilityStatus.SUPPORTED,
                supported_commands=["AT+CPMS=?", "AT+CMGL"],
            )

        # 2. Probe candidate SMS storages directly
        for st in self.CANDIDATE_STORAGES:
            sel = engine.send_command(f'AT+CPMS="{st}","{st}","{st}"')
            if not sel.is_ok:
                sel = engine.send_command(f'AT+CPMS="{st}"')
            if sel.is_ok:
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=[f'AT+CPMS="{st}"', "AT+CMGL"],
                    notes=f"Direct SMS storage supported: {st}",
                )

        # 3. Direct SIM Elementary File EF_SMS access
        crsm_test = engine.send_command(f"AT+CRSM=192,{EF_SMS}")
        if crsm_test.is_ok and crsm_test.body_lines:
            line = crsm_test.body_lines[0]
            m = re.search(r"\+CRSM:\s*(\d+)", line)
            if m and int(m.group(1)) in (144, 148, 158, 159):
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=["AT+CRSM"],
                    notes="SIM EF_SMS direct elementary file extraction supported",
                )

        return CapabilityResult(
            category=self.category,
            status=CapabilityStatus.UNSUPPORTED,
            unsupported_commands=["AT+CPMS=?", "AT+CRSM"],
            notes="Device does not expose SMS storage via AT+CPMS or AT+CRSM.",
        )

    def extract(self, engine: ATCommandEngine, context: ExtractionContext) -> ExtractionOutcome:
        raw: dict[str, str] = {}
        records: list[dict[str, Any]] = []
        limitations: list[str] = [
            "Logical SMS extraction accesses stored messages exposed by handset firmware and SIM memory; deleted messages cannot be recovered without physical chip dump."
        ]
        cpms_attempted = False

        # Step 1: Discover SMS storages
        storages: list[str] = []
        cpms_test = engine.send_command("AT+CPMS=?")
        raw["AT+CPMS=?"] = cpms_test.raw_response
        if cpms_test.is_ok and cpms_test.body_lines:
            first_group = cpms_test.body_lines[0].split("),")[0]
            storages = [s for s in _quoted_tokens(first_group) if s in self.CANDIDATE_STORAGES]

        # Always probe candidate storages directly to cover firmware omitting CPMS=?
        for cand in self.CANDIDATE_STORAGES:
            if cand not in storages:
                sel = engine.send_command(f'AT+CPMS="{cand}","{cand}","{cand}"')
                if not sel.is_ok:
                    sel = engine.send_command(f'AT+CPMS="{cand}"')
                raw[f"AT+CPMS={cand}_test"] = sel.raw_response
                if sel.is_ok:
                    storages.append(cand)

        # Step 2: Determine supported SMS modes (Text vs PDU)
        cmgf_test = engine.send_command("AT+CMGF=?")
        raw["AT+CMGF=?"] = cmgf_test.raw_response
        modes = [int(m) for m in re.findall(r"\b([01])\b", " ".join(cmgf_test.body_lines))] if cmgf_test.is_ok else [1, 0]
        prefer_text = (1 in modes)

        # Step 3: Extract messages from AT+CPMS storages
        for storage in storages:
            cpms_attempted = True
            sel = engine.send_command(f'AT+CPMS="{storage}","{storage}","{storage}"')
            if not sel.is_ok:
                sel = engine.send_command(f'AT+CPMS="{storage}"')
            raw[f"AT+CPMS={storage}"] = sel.raw_response
            if not sel.is_ok:
                limitations.append(f"Could not select SMS storage {storage}.")
                continue

            stat_q = engine.send_command("AT+CPMS?")
            raw[f"AT+CPMS?_{storage}"] = stat_q.raw_response

            extracted_from_storage = False

            # Try preferred mode first (Text if supported, else PDU)
            if prefer_text:
                engine.send_command("AT+CMGF=1")
                txt_res = engine.send_command('AT+CMGL="ALL"', timeout_s=15.0)
                raw[f"AT+CMGL=ALL_{storage}"] = txt_res.raw_response
                if txt_res.is_ok and txt_res.body_lines:
                    txt_msgs = parse_cmgl_text_lines(txt_res.body_lines, storage=storage)
                    if txt_msgs:
                        records.extend(txt_msgs)
                        extracted_from_storage = True

            if not extracted_from_storage:
                engine.send_command("AT+CMGF=0")
                pdu_res = engine.send_command("AT+CMGL=4", timeout_s=15.0)
                raw[f"AT+CMGL=4_{storage}"] = pdu_res.raw_response
                if pdu_res.is_ok and pdu_res.body_lines:
                    pdu_msgs = parse_cmgl_pdu_lines(pdu_res.body_lines, storage=storage)
                    if pdu_msgs:
                        records.extend(pdu_msgs)
                        extracted_from_storage = True

            if not extracted_from_storage and not prefer_text:
                engine.send_command("AT+CMGF=1")
                txt_res = engine.send_command('AT+CMGL="ALL"', timeout_s=15.0)
                raw[f"AT+CMGL=ALL_{storage}"] = txt_res.raw_response
                if txt_res.is_ok and txt_res.body_lines:
                    txt_msgs = parse_cmgl_text_lines(txt_res.body_lines, storage=storage)
                    if txt_msgs:
                        records.extend(txt_msgs)
                        extracted_from_storage = True

            # Sequential AT+CMGR read fallback if batch listing failed
            if not extracted_from_storage:
                seq_msgs = []
                consecutive_empty = 0
                engine.send_command("AT+CMGF=0")
                for idx in range(1, 51):
                    cmgr_res = engine.send_command(f"AT+CMGR={idx}", timeout_s=1.5)
                    if cmgr_res.is_ok and cmgr_res.body_lines:
                        msg = parse_cmgr_pdu_lines(cmgr_res.body_lines, storage=storage, index=idx)
                        if msg:
                            seq_msgs.append(msg)
                            consecutive_empty = 0
                        else:
                            consecutive_empty += 1
                    else:
                        consecutive_empty += 1
                    if consecutive_empty >= 10:
                        break

                if not seq_msgs:
                    consecutive_empty = 0
                    engine.send_command("AT+CMGF=1")
                    for idx in range(1, 51):
                        cmgr_res = engine.send_command(f"AT+CMGR={idx}", timeout_s=1.5)
                        if cmgr_res.is_ok and cmgr_res.body_lines:
                            msg = parse_cmgr_text_lines(cmgr_res.body_lines, storage=storage, index=idx)
                            if msg:
                                seq_msgs.append(msg)
                                consecutive_empty = 0
                            else:
                                consecutive_empty += 1
                        else:
                            consecutive_empty += 1
                        if consecutive_empty >= 10:
                            break

                if seq_msgs:
                    records.extend(seq_msgs)
                    extracted_from_storage = True

        # Step 3: SIM Elementary File EF_SMS Fallback via AT+CRSM
        sim_sms = read_sim_sms_crsm(engine, max_records=50)
        if sim_sms:
            records.extend(sim_sms)
            raw["AT+CRSM_EF_SMS"] = f"Extracted {len(sim_sms)} messages directly from SIM EF_SMS"

        # Reassemble concatenated multi-part SMS messages
        if records:
            records = annotate_concatenated_messages(records)

        # Determine extraction status
        if records:
            status = ExtractionStatus.SUCCESS
        elif cpms_attempted or any("AT+CRSM_EF_SMS" in k for k in raw):
            status = ExtractionStatus.SUCCESS
            limitations.append("No SMS messages stored on handset or SIM card.")
        else:
            status = ExtractionStatus.UNSUPPORTED
            limitations.append("Device does not support AT+CPMS or SIM CRSM SMS extraction.")

        return ExtractionOutcome(
            category=self.category,
            status=status,
            records=records,
            raw_artifacts=raw,
            limitations=limitations,
        )


class CallHistoryExtractor(ExtractorPlugin):
    category = ExtractionCategory.CALL_HISTORY

    STORAGE_TO_CALL_TYPE = {
        "MC": "missed",
        "RC": "received",
        "DC": "dialed",
        "LD": "dialed",
        "ICH": "received",
        "OCH": "dialed",
        "CCH": "combined",
    }

    def probe_capabilities(self, engine: ATCommandEngine) -> CapabilityResult:
        # 1. Standard AT+CPBS=?
        r = engine.send_command("AT+CPBS=?")
        if r.is_ok and r.body_lines:
            storages = [s for s in _quoted_tokens(r.body_lines[0]) if s in self.STORAGE_TO_CALL_TYPE]
            if storages:
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=["AT+CPBS", "AT+CPBR"],
                    notes=f"Supported call storages: {', '.join(storages)}",
                )

        # 2. Probe direct candidate storages
        for st in self.STORAGE_TO_CALL_TYPE:
            sel = engine.send_command(f'AT+CPBS="{st}"')
            if sel.is_ok:
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=[f'AT+CPBS="{st}"', "AT+CPBR"],
                    notes=f"Direct call storage supported: {st}",
                )

        # 3. Direct SIM EF_LND access
        crsm_test = engine.send_command(f"AT+CRSM=192,{EF_LND}")
        if crsm_test.is_ok and crsm_test.body_lines:
            line = crsm_test.body_lines[0]
            m = re.search(r"\+CRSM:\s*(\d+)", line)
            if m and int(m.group(1)) in (144, 148, 158, 159):
                return CapabilityResult(
                    category=self.category,
                    status=CapabilityStatus.SUPPORTED,
                    supported_commands=["AT+CRSM"],
                    notes="SIM EF_LND direct call history extraction supported",
                )

        return CapabilityResult(
            category=self.category,
            status=CapabilityStatus.UNSUPPORTED,
            unsupported_commands=["AT+CPBS=MC/RC/DC", "AT+CRSM"],
            notes="Device does not expose call history via AT+CPBS or AT+CRSM.",
        )

    def extract(self, engine: ATCommandEngine, context: ExtractionContext) -> ExtractionOutcome:
        raw: dict[str, str] = {}
        records: list[dict[str, Any]] = []
        limitations: list[str] = [
            "Extracted call records originate from handset phonebook-style call registers (MC/RC/DC) or SIM EF_LND, "
            "not carrier/network CDRs; timestamps and durations are included where exposed by device firmware."
        ]
        cpbs_attempted = False

        # Step 1: Discover available call storages
        storages: list[str] = []
        probe = engine.send_command("AT+CPBS=?")
        raw["AT+CPBS=?"] = probe.raw_response
        if probe.is_ok and probe.body_lines:
            storages = [s for s in _quoted_tokens(probe.body_lines[0]) if s in self.STORAGE_TO_CALL_TYPE]

        # Always probe candidate call storages directly to cover firmware omitting CPBS=?
        for cand in self.STORAGE_TO_CALL_TYPE:
            if cand not in storages:
                sel = engine.send_command(f'AT+CPBS="{cand}"')
                raw[f"AT+CPBS={cand}_test"] = sel.raw_response
                if sel.is_ok:
                    storages.append(cand)

        # Step 2: Read call logs from AT+CPBS / AT+CPBR
        for storage in storages:
            cpbs_attempted = True
            sel = engine.send_command(f'AT+CPBS="{storage}"')
            raw[f"AT+CPBS={storage}"] = sel.raw_response
            if not sel.is_ok:
                limitations.append(f"Could not select call storage {storage}.")
                continue

            rng = engine.send_command("AT+CPBR=?")
            raw[f"AT+CPBR=?_{storage}"] = rng.raw_response
            start, end = parse_cpbr_range(rng.body_lines, default_end=50) if rng.is_ok else (1, 50)

            stat_res = engine.send_command("AT+CPBS?")
            raw[f"AT+CPBS?_{storage}"] = stat_res.raw_response
            if stat_res.is_ok and stat_res.body_lines:
                m_stat = re.search(r'\+CPBS:\s*"?[^",]*"?\s*,\s*(\d+)\s*,\s*(\d+)', stat_res.body_lines[0])
                if m_stat:
                    max_total = int(m_stat.group(2))
                    if not rng.is_ok and max_total > 0:
                        end = min(max_total, 100)

            # Batch read (timeout 12s matching reference engine)
            read_res = engine.send_command(f"AT+CPBR={start},{end}", timeout_s=12.0)
            raw[f"AT+CPBR_{storage}"] = read_res.raw_response
            batch_found = False
            if read_res.is_ok and read_res.body_lines:
                parsed_entries = parse_cpbr_lines(read_res.body_lines, storage=storage)
                if parsed_entries:
                    batch_found = True
                    for entry in parsed_entries:
                        records.append(
                            {
                                "call_type": self.STORAGE_TO_CALL_TYPE.get(storage, "unknown"),
                                "record_index": entry["record_index"],
                                "phone_number": entry["phone_number"],
                                "contact_name": entry.get("name"),
                                "timestamp_raw": entry.get("timestamp_raw"),
                                "timestamp_iso": entry.get("timestamp_iso"),
                                "duration_seconds": None,
                                "storage_location": storage,
                                "is_cdr_level": False,
                                "raw_entry": entry["raw_entry"],
                            }
                        )

            # Sequential read fallback if batch failed or returned empty
            if not batch_found:
                consecutive_empty = 0
                max_probe = min(end + 1, 51)
                for idx in range(1, max_probe):
                    idx_res = engine.send_command(f"AT+CPBR={idx}", timeout_s=1.5)
                    if idx_res.is_ok and idx_res.body_lines:
                        parsed_single = parse_cpbr_lines(idx_res.body_lines, storage=storage)
                        if parsed_single:
                            for entry in parsed_single:
                                records.append(
                                    {
                                        "call_type": self.STORAGE_TO_CALL_TYPE.get(storage, "unknown"),
                                        "record_index": entry["record_index"],
                                        "phone_number": entry["phone_number"],
                                        "contact_name": entry.get("name"),
                                        "timestamp_raw": entry.get("timestamp_raw"),
                                        "timestamp_iso": entry.get("timestamp_iso"),
                                        "duration_seconds": None,
                                        "storage_location": storage,
                                        "is_cdr_level": False,
                                        "raw_entry": entry["raw_entry"],
                                    }
                                )
                            consecutive_empty = 0
                        else:
                            consecutive_empty += 1
                    else:
                        consecutive_empty += 1
                    if consecutive_empty >= 10:
                        break

        # Step 3: SIM EF_LND Fallback via AT+CRSM
        sim_calls = read_sim_lnd_crsm(engine, max_records=30)
        if sim_calls:
            records.extend(sim_calls)
            raw["AT+CRSM_EF_LND"] = f"Extracted {len(sim_calls)} dialed calls directly from SIM EF_LND"

        # Step 4: Check current active calls via AT+CLCC
        clcc_res = engine.send_command("AT+CLCC", timeout_s=2.0)
        raw["AT+CLCC"] = clcc_res.raw_response

        # Determine extraction status
        if records:
            status = ExtractionStatus.SUCCESS
        elif cpbs_attempted or any("AT+CRSM_EF_LND" in k for k in raw):
            status = ExtractionStatus.SUCCESS
            limitations.append("No call history entries recorded on handset or SIM card.")
        else:
            status = ExtractionStatus.UNSUPPORTED
            limitations.append("Device does not expose call history via AT+CPBS or SIM CRSM.")

        return ExtractionOutcome(
            category=self.category,
            status=status,
            records=records,
            raw_artifacts=raw,
            limitations=limitations,
        )


class SimInfoExtractor(ExtractorPlugin):
    category = ExtractionCategory.SIM_INFO

    def probe_capabilities(self, engine: ATCommandEngine) -> CapabilityResult:
        r = engine.send_command("AT+CPIN?")
        return CapabilityResult(
            category=self.category,
            status=CapabilityStatus.SUPPORTED if r.is_ok else CapabilityStatus.UNSUPPORTED,
            supported_commands=["AT+CPIN?"] if r.is_ok else [],
        )

    def extract(self, engine: ATCommandEngine, context: ExtractionContext) -> ExtractionOutcome:
        raw: dict[str, str] = {}
        cpin = engine.send_command("AT+CPIN?")
        raw["AT+CPIN?"] = cpin.raw_response
        sim_status = (
            cpin.body_lines[0].split(":", 1)[1].strip()
            if cpin.is_ok and cpin.body_lines and ":" in cpin.body_lines[0]
            else "Unknown"
        )

        limitations: list[str] = []
        if "PIN" in sim_status.upper() or "PUK" in sim_status.upper():
            limitations.append(f"SIM is locked ({sim_status}); security bypass is prohibited.")
            return ExtractionOutcome(
                category=self.category,
                status=ExtractionStatus.PARTIAL,
                records=[{"sim_status": sim_status}],
                raw_artifacts=raw,
                limitations=limitations,
            )

        sim_pb = None
        if engine.send_command('AT+CPBS="SM"').is_ok:
            q = engine.send_command("AT+CPBS?")
            raw["AT+CPBS?_SM"] = q.raw_response
            if q.is_ok and q.body_lines:
                sim_pb = q.body_lines[0]

        sim_sms = None
        if engine.send_command('AT+CPMS="SM"').is_ok:
            q = engine.send_command("AT+CPMS?")
            raw["AT+CPMS?_SM"] = q.raw_response
            if q.is_ok and q.body_lines:
                sim_sms = q.body_lines[0]

        return ExtractionOutcome(
            category=self.category,
            status=ExtractionStatus.SUCCESS,
            records=[{"sim_status": sim_status, "sim_phonebook_usage": sim_pb, "sim_sms_usage": sim_sms}],
            raw_artifacts=raw,
            limitations=limitations,
        )


EXTRACTOR_REGISTRY: dict[ExtractionCategory, ExtractorPlugin] = {
    ExtractionCategory.DEVICE_INFO: DeviceInfoExtractor(),
    ExtractionCategory.CONTACTS: ContactsExtractor(),
    ExtractionCategory.SMS: SmsExtractor(),
    ExtractionCategory.CALL_HISTORY: CallHistoryExtractor(),
    ExtractionCategory.SIM_INFO: SimInfoExtractor(),
}


