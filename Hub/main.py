import utime
import ujson
import network
import espnow
from machine import Pin, PWM

ESPNOW_CH         = 11
PIN_BUZZER        = 3
BUZZER_IS_PASSIVE = True
BUZZER_ACTIVE_LOW = False
PIN_BTN_EXT       = 4
PIN_BTN_BOOT      = 9
PIN_LED           = 8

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

try:
    network.WLAN(network.AP_IF).active(False)
except Exception:
    pass

sta = network.WLAN(network.STA_IF)
sta.active(True)
utime.sleep_ms(100)
sta.disconnect()
utime.sleep_ms(100)
sta.config(channel=ESPNOW_CH)
try:
    sta.config(txpower=8.5)
except Exception:
    try:
        sta.config(txpower=8)
    except Exception:
        pass
try:
    sta.config(pm=sta.PM_NONE)
except Exception:
    pass

e = espnow.ESPNow()
e.active(True)
BROADCAST_MAC = b"\xff\xff\xff\xff\xff\xff"

def ensure_peer(mac_bytes):
    try:
        e.add_peer(mac_bytes)
    except OSError:
        pass
    try:
        e.mod_peer(mac_bytes, channel=0)
    except Exception:
        pass

ensure_peer(BROADCAST_MAC)
known_peers = set()

def send_reset_cmd():
    payload = ujson.dumps({"cmd": "RESET"})
    sent_ok = False
    for t_mac in known_peers:
        try:
            if e.send(t_mac, payload):
                sent_ok = True
        except Exception as ex:
            print("[TX ERR]", ex)
    if not sent_ok:
        try:
            e.send(BROADCAST_MAC, payload)
        except Exception as ex:
            print("[TX BCAST ERR]", ex)

my_mac = ":".join("{:02X}".format(b) for b in sta.config("mac"))
print("MAIN ESP (HUB) | CH:{} | MAC:{}".format(sta.config("channel"), my_mac))

led      = Pin(PIN_LED, Pin.OUT, value=1)
btn_ext  = Pin(PIN_BTN_EXT, Pin.IN, Pin.PULL_UP)
btn_boot = Pin(PIN_BTN_BOOT, Pin.IN, Pin.PULL_UP)

def set_led(on):
    led.value(0 if on else 1)

rooms = {}
pending_reset_rooms = {}
last_reset_tx_ms = 0
boot_down_ms = 0
boot_handled = False
ext_down_ms  = 0
ext_handled  = False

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
                pending_reset_rooms[rname] = utime.ticks_add(now_ms, 8000)
            send_reset_cmd()
            last_reset_tx_ms = now_ms
            play_confirm_beep()
            if pending_reset_rooms:
                print("[RESET] Button pressed! Waiting for radar confirmation...")
            else:
                print("[RESET] Button pressed! Sent broadcast RESET.")

        if pending_reset_rooms:
            expired = []
            for rname, exp_ms in pending_reset_rooms.items():
                if utime.ticks_diff(exp_ms, now_ms) <= 0:
                    expired.append(rname)
            for rname in expired:
                del pending_reset_rooms[rname]
                print("[WARN] {} did not confirm RESET!".format(rname))
            if pending_reset_rooms and utime.ticks_diff(now_ms, last_reset_tx_ms) >= 300:
                send_reset_cmd()
                last_reset_tx_ms = now_ms

        while e.any():
            host, msg = e.irecv(0)
            if not msg:
                continue
            if host and host not in known_peers:
                ensure_peer(host)
                known_peers.add(host)
            try:
                pkt     = ujson.loads(msg)
                room    = pkt.get("room", "UNKNOWN")
                st      = pkt.get("st", "?")
                dist    = pkt.get("dist", 0)
                still   = pkt.get("still", 0)
                reason  = pkt.get("reason", "")
                rem_sec = pkt.get("rem_sec", None)

                if st == "RESET_OK":
                    if room in pending_reset_rooms:
                        del pending_reset_rooms[room]
                    rooms[room] = {"st": "OK", "reason": "", "pre_end_ms": 0, "last_sec": -1}
                    print("[OK] {} confirmed and resumed normal operation!".format(room))
                    continue

                if room in pending_reset_rooms:
                    continue

                if st == "PRE_ALARM":
                    sec_val = int(rem_sec) if rem_sec is not None else 5
                    rooms[room] = {
                        "st": "PRE_ALARM",
                        "reason": reason,
                        "pre_end_ms": utime.ticks_add(now_ms, sec_val * 1000),
                        "last_sec": sec_val
                    }
                    print("[PRE_ALARM {}] Siren in {}s... ({})".format(room, sec_val, reason))
                elif st == "EMERGENCY":
                    rooms[room] = {"st": "EMERGENCY", "reason": reason, "pre_end_ms": 0, "last_sec": -1}
                    print("[EMERGENCY {}] ALARM: {} (dist={}cm still={})".format(room, reason, dist, still))
            except Exception:
                print("[RX RAW]", msg)

        for rname, info in rooms.items():
            if info["st"] == "PRE_ALARM" and info["pre_end_ms"] != 0:
                rem = (utime.ticks_diff(info["pre_end_ms"], now_ms) + 999) // 1000
                if rem > 0 and rem != info["last_sec"]:
                    info["last_sec"] = rem
                    print("[PRE_ALARM {}] Siren in {}s...".format(rname, rem))

        any_emergency = any(r["st"] == "EMERGENCY" for r in rooms.values())
        any_pre_alarm = any(r["st"] == "PRE_ALARM" for r in rooms.values())

        if any_emergency:
            tone = 2500 if ((now_ms // 200) % 2) == 0 else 3200
            buzzer_tone(tone)
            set_led(True)
        elif any_pre_alarm:
            buzzer_off()
            set_led(((now_ms // 250) % 2) == 0)
        else:
            buzzer_off()
            set_led(False)

        utime.sleep_ms(20)
finally:
    buzzer_off()
    set_led(False)