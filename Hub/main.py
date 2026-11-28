import utime
import ujson
import network
import espnow
from machine import Pin, PWM

# ==============================================================================
# НАСТРОЙКИ НА ХЪБА (ПАСИВЕН БЪЗАР + БУТОН)
# ==============================================================================
ESPNOW_CH    = 11

PIN_BUZZER   = 3       # Пасивен бъзар (SIG/+ към GPIO3, - към GND)
PIN_BTN_EXT  = 4       # Външен бутон (между GPIO4 и GND)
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

my_mac = ":".join("{:02X}".format(b) for b in sta.config("mac"))
print("==================================================")
print(" ГЛАВНО ESP (ХЪБ) | Пасивен бъзар | Канал {}".format(ESPNOW_CH))
print(" Моят MAC: {}".format(my_mac))
print(" Чакам PRE_ALARM / EMERGENCY от радара...")
print("==================================================")

# ==============================================================================
# ПЕРИФЕРИЯ И PWM ДРАЙВЕР ЗА ПАСИВЕН БЪЗАР
# ==============================================================================
buzzer_pwm = PWM(Pin(PIN_BUZZER))
led        = Pin(PIN_LED, Pin.OUT, value=1)
btn_ext    = Pin(PIN_BTN_EXT, Pin.IN, Pin.PULL_UP)
btn_boot   = Pin(PIN_BTN_BOOT, Pin.IN, Pin.PULL_UP)

last_pwm_freq = 0
last_pwm_on   = False

def buzzer_off():
    global last_pwm_on
    if last_pwm_on:
        try:
            buzzer_pwm.duty_u16(0)
        except AttributeError:
            buzzer_pwm.duty(0)
        last_pwm_on = False

def buzzer_tone(freq_hz):
    global last_pwm_freq, last_pwm_on
    if freq_hz != last_pwm_freq:
        buzzer_pwm.freq(freq_hz)
        last_pwm_freq = freq_hz
    if not last_pwm_on:
        try:
            buzzer_pwm.duty_u16(32768)  # 50% за максимална сила на пасивния бъзар
        except AttributeError:
            buzzer_pwm.duty(512)
        last_pwm_on = True

def play_confirm_beep():
    buzzer_tone(1800)
    utime.sleep_ms(50)
    buzzer_tone(2600)
    utime.sleep_ms(70)
    buzzer_off()

# Изключваме при старт
try:
    buzzer_pwm.duty_u16(0)
except AttributeError:
    buzzer_pwm.duty(0)

def set_led(on):
    led.value(0 if on else 1)

def btn_pressed():
    return (btn_ext.value() == 0) or (btn_boot.value() == 0)

def mac_str(mac_bytes):
    return ":".join("{:02X}".format(b) for b in mac_bytes)

# ==============================================================================
# ГЛАВЕН ЦИКЪЛ
# ==============================================================================
rooms = {}
ignore_alarms_until = {}
btn_down_ms = 0
btn_handled = False

while True:
    now_ms = utime.ticks_ms()

    # 1) Натискане на бутона -> веднага спира сирената и връща другото ESP в нормална работа
    b_now = btn_pressed()
    if b_now:
        if btn_down_ms == 0:
            btn_down_ms = now_ms
        elif (not btn_handled) and utime.ticks_diff(now_ms, btn_down_ms) >= 40:
            btn_handled = True

            for rname in rooms:
                rooms[rname]["st"] = "OK"
                rooms[rname]["reason"] = ""
                ignore_alarms_until[rname] = utime.ticks_add(now_ms, 2500)

            payload = ujson.dumps({"cmd": "RESET"})
            targets = list(known_peers) if known_peers else [BROADCAST_MAC]

            for _ in range(3):
                for t_mac in targets:
                    try:
                        e.send(t_mac, payload)
                    except Exception:
                        pass
                utime.sleep_ms(25)

            play_confirm_beep()
            print(">>> [RESET] Бутонът е натиснат! Пратих команда към радара да продължи нормално. <<<")
    else:
        btn_down_ms = 0
        btn_handled = False

    # 2) Приемане на сигнали от радара (само PRE_ALARM, EMERGENCY или RESET_OK)
    while e.any():
        host, msg = e.irecv(0)
        if not msg:
            continue

        if host and host not in known_peers:
            ensure_peer(host)
            known_peers.add(host)

        try:
            pkt    = ujson.loads(msg)
            room   = pkt.get("room", "UNKNOWN")
            st     = pkt.get("st", "?")
            dist   = pkt.get("dist", 0)
            still  = pkt.get("still", 0)
            reason = pkt.get("reason", "")

            if st == "RESET_OK":
                rooms[room] = {"st": "OK", "reason": ""}
                print("✅ [{}] Продължава да работи нормално!".format(room))
                continue

            # Игнориране на закъснели пакети веднага след натискане на бутона
            ign_until = ignore_alarms_until.get(room, 0)
            if st in ("PRE_ALARM", "EMERGENCY") and ign_until != 0:
                if utime.ticks_diff(ign_until, now_ms) > 0:
                    continue
                else:
                    ignore_alarms_until[room] = 0

            prev_st = rooms.get(room, {}).get("st", "")
            rooms[room] = {"st": st, "reason": reason}

            if st == "PRE_ALARM" and prev_st != "PRE_ALARM":
                print("⚠️ [PRE_ALARM от {}] {} (изчаквам потвърждение...)".format(room, reason))
            elif st == "EMERGENCY" and prev_st != "EMERGENCY":
                print("🚨 [EMERGENCY от {}] ТРЕВОГА: {}! (dist={}cm still={})".format(
                    room, reason, dist, still))

        except Exception:
            print("[RX RAW от {}]: {}".format(mac_str(host), msg))

    # 3) Пасивният бъзар СВИРИ САМО ПРИ EMERGENCY!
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