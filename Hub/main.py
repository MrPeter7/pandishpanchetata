import utime
import ujson
import network
import espnow
from machine import Pin

# ==============================================================================
# НАСТРОЙКИ НА ХЪБА (ПРИЕМНИК ПО ESP-NOW)
# ==============================================================================
ESPNOW_CH    = 11      # Същият канал като Сателита!

PIN_BUZZER   = 3       # Активен зумер на Хъба (опционално)
PIN_BTN_EXT  = 4       # Външен бутон за отмяна/RESET (опционално)
PIN_BTN_BOOT = 9       # Вграден BOOT бутон на SuperMini
PIN_LED      = 8       # Вграден LED (Active LOW)

# ==============================================================================
# ESP-NOW ИНИЦИАЛИЗАЦИЯ
# ==============================================================================
sta = network.WLAN(network.STA_IF)
sta.active(True)
sta.disconnect()
sta.config(channel=ESPNOW_CH)
try:
    sta.config(pm=sta.PM_NONE)
except Exception:
    pass

e = espnow.ESPNow()
e.active(True)
BROADCAST_MAC = b"\xff\xff\xff\xff\xff\xff"
try:
    e.add_peer(BROADCAST_MAC)
except OSError as err:
    if err.args[0] != -12395:  # -12395 = вече е добавен (ESP_ERR_ESPNOW_EXIST)
        raise
try:
    e.mod_peer(BROADCAST_MAC, channel=0)
except Exception:
    pass

my_mac = ":".join("{:02X}".format(b) for b in sta.config("mac"))
print("==================================================")
print(" ХЪБ-ПРИЕМНИК (ESP-NOW Канал {})".format(ESPNOW_CH))
print(" Моят MAC: {}".format(my_mac))
print(" Чакам данни от Сателита... (Натисни BOOT за отдалечен RESET)")
print("==================================================")

# ==============================================================================
# ПЕРИФЕРИЯ
# ==============================================================================
buzzer   = Pin(PIN_BUZZER, Pin.OUT, value=0)
led      = Pin(PIN_LED, Pin.OUT, value=1)
btn_ext  = Pin(PIN_BTN_EXT, Pin.IN, Pin.PULL_UP)
btn_boot = Pin(PIN_BTN_BOOT, Pin.IN, Pin.PULL_UP)

def set_led(on):
    led.value(0 if on else 1)

def btn_pressed():
    return (btn_ext.value() == 0) or (btn_boot.value() == 0)

def mac_str(mac_bytes):
    return ":".join("{:02X}".format(b) for b in mac_bytes)

# Състояние на отдалечените стаи
rooms = {}
btn_prev = False
btn_down_ms = 0
last_hb_log = utime.ticks_ms()

while True:
    now_ms = utime.ticks_ms()

    # 1) Бутон на Хъба -> праща команда RESET по ESP-NOW към Сателита
    b_now = btn_pressed()
    if b_now and not btn_prev:
        btn_down_ms = now_ms
    elif (not b_now) and btn_prev:
        if utime.ticks_diff(now_ms, btn_down_ms) >= 40:
            try:
                e.send(BROADCAST_MAC, ujson.dumps({"cmd": "RESET"}))
                print(">>> [ESP-NOW TX] Изпратен отдалечен RESET към Сателита! <<<")
            except Exception as ex:
                print("[TX ERR]", ex)
    btn_prev = b_now

    # 2) Четене на всички пристигнали ESP-NOW пакети
    while e.any():
        host, msg = e.irecv(0)
        if msg:
            rssi = 0
            try:
                rssi = e.peers_table.get(host, [0, 0])[0]
            except Exception:
                pass

            try:
                pkt = ujson.loads(msg)
                room = pkt.get("room", "UNKNOWN")
                st   = pkt.get("st", "?")
                dist = pkt.get("dist", 0)
                mov  = pkt.get("mov", 0)
                still = pkt.get("still", 0)
                reason = pkt.get("reason", "")

                rooms[room] = {
                    "st": st,
                    "mac": mac_str(host),
                    "rssi": rssi,
                    "last_seen": now_ms,
                    "reason": reason
                }

                if st == "EMERGENCY":
                    print("🚨 [ALARM от {} | RSSI={}dBm] ТРЕВОГА: {}! (dist={}cm still={})".format(
                        room, rssi, reason, dist, still))
                    # ТУК по-късно ще пращаме по UART (GPIO21->GPIO20) към C3-2 за SMS!
                elif st == "PRE_ALARM":
                    print("⚠️ [PRE_ALARM от {} | RSSI={}dBm] {}".format(room, rssi, reason))
                else:
                    print("[RX {} | {} | RSSI={}dBm] st={} dist={}cm mov={} still={}".format(
                        room, mac_str(host), rssi, st, dist, mov, still))

            except Exception:
                print("[RX RAW от {}]: {}".format(mac_str(host), msg))

    # 3) Обща аларма на Хъба (ако някоя стая е в PRE_ALARM или EMERGENCY)
    any_emergency = any(r["st"] == "EMERGENCY" for r in rooms.values())
    any_pre_alarm = any(r["st"] == "PRE_ALARM" for r in rooms.values())
    any_active    = any(r["st"] in ("ACTIVE", "BED_ZONE", "IMPACT_DETECTED", "IMMOBILITY_CHECK") for r in rooms.values())

    if any_emergency:
        urgent = (now_ms % 400) < 300
        buzzer.value(1 if urgent else 0)
        set_led(True)
    elif any_pre_alarm:
        pulse = (now_ms % 500) < 200
        buzzer.value(1 if pulse else 0)
        set_led(pulse)
    elif any_active:
        buzzer.value(0)
        set_led(((now_ms // 1000) % 2) == 0)
    else:
        buzzer.value(0)
        set_led(False)

    # Проверка ако Сателитът е изгубил връзка (>10 сек без сигнал)
    if utime.ticks_diff(now_ms, last_hb_log) >= 5000:
        last_hb_log = now_ms
        for rname, info in rooms.items():
            age_s = utime.ticks_diff(now_ms, info["last_seen"]) // 1000
            if age_s > 10:
                print("[WARN] Сателит {} не отговаря от {} сек!".format(rname, age_s))

    utime.sleep_ms(20)