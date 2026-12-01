import time
import serial

ser = serial.Serial("COM3", 115200, timeout=1.5)
try:
    cmds = [
        "AT",
        "AT+CBC",
        "AT+CCLK?",
        "AT+CIND?",
        "AT+CLCC",
        "AT+CSQ",
        "AT+CGATT?",
        "AT+CGREG?",
        "AT+COPS=?",
        "AT+CSCA?",
        "AT+ESUO=5",
        "AT+CPIN?",
        "AT+CSQ",
        "AT+ESUO=4",
        "AT+CPIN?",
        "AT+EIND?",
        "AT+EPCH?",
        "AT+EGMR=0,7",
        "AT+EGMR=0,10",
        "AT+EFSR=?",
        "AT+EFSF=?",
    ]
    for cmd in cmds:
        ser.write((cmd + "\r\n").encode("ascii"))
        time.sleep(0.3)
        resp = ser.read_all().decode("latin-1", errors="replace").strip()
        print(f"{cmd} => {repr(resp)}")
finally:
    ser.close()
