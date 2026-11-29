import gc
import utime
import ujson
from machine import Pin, PWM, UART

PIN_BUZZER          = 3
BUZZER_IS_PASSIVE   = True
BUZZER_ACTIVE_LOW   = False
PIN_BTN_EXT         = 4
PIN_BTN_BOOT        = 9
PIN_LED             = 8

PIN_LINK_RX         = 20
PIN_LINK_RESET      = 21
PIN_LINK_DUMMY_TX   = 10
LINK_BAUD           = 9600

WIFI_SSID           = "Пепи A34"
WIFI_PASSWORD       = "12345qwery"

# Линкът към твоя FastAPI сървър (Pinggy HTTPS или локалното IP на компютъра, напр. "http://192.168.1.50:8000")
API_BASE_URL        = "https://jhpls-2a01-5a8-553-4d9d-5024-825e-be04-f955.free.pinggy.net"
FAMILY_ID           = "fam_01"

ROOM_NAMES = {
    "HALL": "Хол",
    "BEDROOM": "Спалня",
    "BATHROOM": "Баня",
}

IDLE_LEVEL = 1 if BUZZER_ACTIVE_LOW else 0
ACT_LEVEL  = 0 if BUZZER_ACTIVE_LOW else 1

buzzer_pwm    = None
last_pwm_freq = 0
last_pwm_on   = False

def buzzer_off():
    global buzzer_pwm, last_pwm_on, last_pwm_freq
    if buzzer_pwm is not None:
        try:
            buzzer_pwm.deinit()
        except Exception:
            pass
        buzzer_pwm = None
    Pin(PIN_BUZZER, Pin.OUT, value=IDLE_LEVEL)
    last_pwm_on = False
    last_pwm_freq = 0

def buzzer_tone(freq_hz):
    global buzzer_pwm, last_pwm_freq, last_pwm_on
    if not BUZZER_IS_PASSIVE:
        if not last_pwm_on:
            Pin(PIN_BUZZER, Pin.OUT, value=ACT_LEVEL)
            last_pwm_on = True
        return
    if buzzer_pwm is None:
        buzzer_pwm = PWM(Pin(PIN_BUZZER))
        last_pwm_freq = 0
    if freq_hz != last_pwm_freq:
        buzzer_pwm.freq(freq_hz)
        last_pwm_freq = freq_hz
    if not last_pwm_on:
        try:
            buzzer_pwm.duty_u16(32768)
        except AttributeError:
            buzzer_pwm.duty(512)
        last_pwm_on = True

def play_confirm_beep():
    buzzer_tone(1800)
    utime.sleep_ms(50)
    buzzer_tone(2600)
    utime.sleep_ms(70)
    buzzer_off()

buzzer_off()

USE_WIFI = bool(WIFI_SSID and WIFI_SSID != "YOUR_WIFI_SSID" and API_BASE_URL)
sta = None
urequests = None
my_mac = "WIRED-HUB"

def connect_wifi(timeout_ms=5000):
    if not USE_WIFI or sta is None:
        return False
    if not sta.active():
        sta.active(True)
    if sta.isconnected():
        return True
    try:
        sta.connect(WIFI_SSID, WIFI_PASSWORD)
        start = utime.ticks_ms()
        while not sta.isconnected():
            if utime.ticks_diff(utime.ticks_ms(), start) >= timeout_ms:
                return False
            utime.sleep_ms(100)
        print("[WIFI] Connected! IP:", sta.ifconfig()[0])
        return True
    except Exception as ex:
        print("[WIFI ERR]", ex)
        return False

if USE_WIFI:
    gc.collect()
    print("[MEM] Free RAM before WiFi:", gc.mem_free())
    try:
        import network
        import urequests as _ureq
        urequests = _ureq
        sta = network.WLAN(network.STA_IF)
        sta.active(True)
        my_mac = ":".join("{:02X}".format(b) for b in sta.config("mac"))
        connect_wifi(5000)
        print("[MEM] Free RAM after WiFi:", gc.mem_free())
    except Exception as ex:
        print("[WIFI INIT ERR]", ex)
        sta = None

print("MAIN ESP (HUB) | UART + FASTAPI SQL | MAC:{}".format(my_mac))

def http_send(method, url, body_dict):
    gc.collect()
    resp = None
    try:
        data_bytes = ujson.dumps(body_dict).encode("utf-8")
        hdrs = {"Content-Type": "application/json; charset=utf-8"}
        try:
            resp = urequests.request(method, url, data=data_bytes, headers=hdrs, timeout=4)
        except TypeError:
            resp = urequests.request(method, url, data=data_bytes, headers=hdrs)
        print("[API]", method, url, "->", resp.status_code)
        return resp.status_code
    except Exception as ex:
        print("[API ERR]", ex, "| Free RAM:", gc.mem_free())
        return 0
    finally:
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        gc.collect()

def send_api_event(status, room="BEDROOM", occupied=False, dist=0, still=0, reason=""):
    if not USE_WIFI or urequests is None or sta is None:
        return
    if not sta.isconnected():
        if not connect_wifi(timeout_ms=2500):
            return

    base = API_BASE_URL.rstrip("/")
    room_code = str(room).upper()
    place = ROOM_NAMES.get(room_code, str(room))

    # 1. Обновяваме заетостта на стаята в SQL
    http_send(
        "POST",
        "{}/families/{}/rooms/{}".format(base, FAMILY_ID, room_code),
        {"occupied": bool(occupied)}
    )

    # 2. При падане -> създаваме ново събитие и активираме тревогата
    if status == "EMERGENCY":
        http_send(
            "POST",
            "{}/families/{}/events".format(base, FAMILY_ID),
            {
                "room_code": room_code,
                "place": place,
                "member_name": "Домашни сензори",
                "reason": str(reason) if reason else "FALL",
                "watch_source": False
            }
        )
    # 3. При Reset от бутона на ESP32 -> отменяме тревогата в SQL
    elif status == "OK":
        http_send(
            "POST",
            "{}/families/{}/acknowledge".format(base, FAMILY_ID),
            {"member_id": "esp32_hub"}
        )

led       = Pin(PIN_LED, Pin.OUT, value=1)
btn_ext   = Pin(PIN_BTN_EXT, Pin.IN, Pin.PULL_UP)
btn_boot  = Pin(PIN_BTN_BOOT, Pin.IN, Pin.PULL_UP)
out_reset = Pin(PIN_LINK_RESET, Pin.OUT, value=0)
uart_link = UART(1, baudrate=LINK_BAUD, tx=PIN_LINK_DUMMY_TX, rx=PIN_LINK_RX, rxbuf=1024)

def set_led(on):
    led.value(0 if on else 1)

rooms = {}
emergency_sent_rooms = set()
link_buf = b""

reset_pulse_end = 0
reset_wait_end  = 0
waiting_reset   = False

boot_down_ms = 0
boot_handled = False
ext_down_ms  = 0
ext_handled  = False

gc.collect()

try:
    while True:
        now_ms = utime.ticks_ms()
        do_reset = False

        if btn_boot.value() == 0:
            if boot_down_ms == 0:
                boot_down_ms = now_ms
            elif (not boot_handled) and utime.ticks_diff(now_ms, boot_down_ms) >= 40:
                boot_handled = True
                do_reset = True
        else:
            boot_down_ms = 0
            boot_handled = False

        if btn_ext.value() == 0:
            if ext_down_ms == 0:
                ext_down_ms = now_ms
            elif (not ext_handled) and utime.ticks_diff(now_ms, ext_down_ms) >= 40:
                ext_handled = True
                do_reset = True
        else:
            ext_down_ms = 0
            ext_handled = False

        if do_reset:
            for rname in rooms:
                rooms[rname]["st"] = "OK"
                rooms[rname]["reason"] = ""
                rooms[rname]["pre_end_ms"] = 0
                rooms[rname]["last_sec"] = -1
            out_reset.value(1)
            reset_pulse_end = utime.ticks_add(now_ms, 200)
            reset_wait_end  = utime.ticks_add(now_ms, 2500)
            waiting_reset   = True
            play_confirm_beep()
            print("[RESET] Button pressed! Sent UART RESET pulse...")

        if reset_pulse_end != 0 and utime.ticks_diff(now_ms, reset_pulse_end) >= 0:
            out_reset.value(0)
            reset_pulse_end = 0

        if waiting_reset and utime.ticks_diff(now_ms, reset_wait_end) >= 0:
            waiting_reset = False
            print("[WARN] Radar did not confirm RESET over UART!")

        n = uart_link.any()
        if n:
            chunk = uart_link.read(n)
            if chunk:
                link_buf += chunk
                if len(link_buf) > 2048:
                    link_buf = link_buf[-512:]
                while b"\n" in link_buf:
                    line, link_buf = link_buf.split(b"\n", 1)
                    line = line.strip()
                    if not line.startswith(b"{"):
                        continue
                    try:
                        pkt     = ujson.loads(line)
                        room    = pkt.get("room", "UNKNOWN")
                        st      = pkt.get("st", "?")
                        dist    = pkt.get("dist", 0)
                        still   = pkt.get("still", 0)
                        reason  = pkt.get("reason", "")
                        rem_sec = pkt.get("rem_sec", None)
                        occ     = bool(pkt.get("occupied", st != "EMPTY"))

                        if st == "RESET_OK":
                            waiting_reset = False
                            rooms[room] = {
                                "st": "ACTIVE" if occ else "EMPTY",
                                "occupied": occ,
                                "reason": "",
                                "pre_end_ms": 0,
                                "last_sec": -1
                            }
                            print("[OK] {} confirmed and resumed normal operation! (occupied={})".format(room, occ))
                            if room in emergency_sent_rooms:
                                emergency_sent_rooms.remove(room)
                                send_api_event("OK", room=room, occupied=occ, reason="Reset confirmed")
                            continue

                        if waiting_reset and st in ("PRE_ALARM", "EMERGENCY"):
                            continue

                        prev_info = rooms.get(room, {})
                        prev_st   = prev_info.get("st", "")
                        prev_occ  = prev_info.get("occupied", None)

                        if st in ("ACTIVE", "BED_ZONE", "EMPTY"):
                            rooms[room] = {
                                "st": st,
                                "occupied": occ,
                                "reason": "",
                                "pre_end_ms": 0,
                                "last_sec": -1
                            }
                            if prev_occ != occ:
                                if occ:
                                    print("[ROOM {}] Person IN ROOM (dist={}cm)".format(room, dist))
                                    send_api_event("OCCUPIED", room=room, occupied=True, dist=dist)
                                else:
                                    print("[ROOM {}] Room is EMPTY".format(room))
                                    send_api_event("EMPTY", room=room, occupied=False, dist=0)
                        elif st == "PRE_ALARM":
                            sec_val = int(rem_sec) if rem_sec is not None else 5
                            rooms[room] = {
                                "st": "PRE_ALARM",
                                "occupied": True,
                                "reason": reason,
                                "pre_end_ms": utime.ticks_add(now_ms, sec_val * 1000),
                                "last_sec": sec_val
                            }
                            print("[PRE_ALARM {}] Siren in {}s... ({})".format(room, sec_val, reason))
                            if prev_st != "PRE_ALARM":
                                send_api_event("PRE_ALARM", room=room, occupied=True, dist=dist, still=still, reason=reason)
                        elif st == "EMERGENCY":
                            rooms[room] = {
                                "st": "EMERGENCY",
                                "occupied": True,
                                "reason": reason,
                                "pre_end_ms": 0,
                                "last_sec": -1
                            }
                            print("[EMERGENCY {}] ALARM: {} (dist={}cm still={})".format(room, reason, dist, still))
                            if prev_st != "EMERGENCY" and room not in emergency_sent_rooms:
                                emergency_sent_rooms.add(room)
                                send_api_event("EMERGENCY", room=room, occupied=True, dist=dist, still=still, reason=reason)
                    except Exception:
                        pass

        for rname, info in rooms.items():
            if info["st"] == "PRE_ALARM" and info["pre_end_ms"] != 0:
                rem = (utime.ticks_diff(info["pre_end_ms"], now_ms) + 999) // 1000
                if rem > 0 and rem != info["last_sec"]:
                    info["last_sec"] = rem
                    print("[PRE_ALARM {}] Siren in {}s...".format(rname, rem))

        any_emergency = any(r["st"] == "EMERGENCY" for r in rooms.values())
        any_pre_alarm = any(r["st"] == "PRE_ALARM" for r in rooms.values())
        any_occupied  = any(r.get("occupied", False) for r in rooms.values())

        if any_emergency:
            tone = 2500 if ((now_ms // 200) % 2) == 0 else 3200
            buzzer_tone(tone)
            set_led(True)
        elif any_pre_alarm:
            buzzer_off()
            set_led(((now_ms // 250) % 2) == 0)
        elif any_occupied:
            buzzer_off()
            set_led(((now_ms // 1000) % 2) == 0)
        else:
            buzzer_off()
            set_led(False)

        utime.sleep_ms(20)
finally:
    out_reset.value(0)
    buzzer_off()
    set_led(False)