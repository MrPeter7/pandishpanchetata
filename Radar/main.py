import utime
import ujson
import network
import espnow
from machine import UART, Pin

# ==============================================================================
# НАСТРОЙКИ НА САТЕЛИТА
# ==============================================================================
ROOM_NAME    = "BANYA"     # Име на стаята ("BANYA", "SPALNYA", ...)
ESPNOW_CH    = 11          # Фиксиран канал 11 по плана

DEMO_MODE    = True
PIN_RADAR_RX = 6           # Към TX на HLK-LD2410C
PIN_RADAR_TX = 7           # Към RX на HLK-LD2410C
RADAR_BAUD   = 256000

PIN_BUZZER   = 3
PIN_BTN_EXT  = 4
PIN_BTN_BOOT = 9
PIN_LED      = 8           # Active LOW

BED_ZONE_ENABLED = False
BED_ZONE_MIN_CM  = 30
BED_ZONE_MAX_CM  = 100

CALIBRATION_MS = 10000
MIN_RANGE_CM   = 35

if DEMO_MODE:
    RADAR_MAX_GATE         = 2
    MAX_RANGE_CM           = 180
    IMPACT_SETTLE_MS       = 2000
    IMMOBILITY_CONFIRM_MS  = 5000
    PRE_ALARM_DURATION_MS  = 5000
    SILENT_CRISIS_MS       = 60000
else:
    RADAR_MAX_GATE         = 6
    MAX_RANGE_CM           = 500
    IMPACT_SETTLE_MS       = 2500
    IMMOBILITY_CONFIRM_MS  = 15000
    PRE_ALARM_DURATION_MS  = 15000
    SILENT_CRISIS_MS       = 1800000

IMPACT_ABS_ENERGY      = 78
IMPACT_CALM_AVG_MAX    = 45
IMPACT_DELTA_ENERGY    = 30
IMPACT_DIST_JUMP_CM    = 25
MOTION_ACTIVE_THRESH   = 30
IMMOBILITY_MOV_MAX     = 35
RECOVERY_ACCUM_MS      = 1200
IMMOBILITY_MAX_WAIT_MS = 15000
LOST_TARGET_CANCEL_MS  = 3000
EMPTY_DEBOUNCE_MS      = 2000

ST_CALIBRATION      = 0
ST_EMPTY            = 1
ST_ACTIVE           = 2
ST_BED_ZONE         = 3
ST_IMPACT_DETECTED  = 4
ST_IMMOBILITY_CHECK = 5
ST_PRE_ALARM        = 6
ST_EMERGENCY        = 7

ST_NAMES = {
    ST_CALIBRATION:      "CALIBRATION",
    ST_EMPTY:            "EMPTY",
    ST_ACTIVE:           "ACTIVE",
    ST_BED_ZONE:         "BED_ZONE",
    ST_IMPACT_DETECTED:  "IMPACT_DETECTED",
    ST_IMMOBILITY_CHECK: "IMMOBILITY_CHECK",
    ST_PRE_ALARM:        "PRE_ALARM",
    ST_EMERGENCY:        "EMERGENCY",
}

# ==============================================================================
# ESP-NOW ИНИЦИАЛИЗАЦИЯ (КАНАЛ 11)
# ==============================================================================
sta = network.WLAN(network.STA_IF)
sta.active(True)
sta.disconnect()
sta.config(channel=ESPNOW_CH)
# Ако има загуба на пакети при някои клонинги SuperMini, махни '#' на долния ред:
sta.config(txpower=11)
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
print("Сателит [{}] MAC: {} | ESP-NOW Канал: {}".format(ROOM_NAME, my_mac, ESPNOW_CH))

def send_espnow_event(state_name, dist_cm, mov_e, still_e, reason=""):
    pkt = {
        "room": ROOM_NAME,
        "st": state_name,
        "dist": int(dist_cm),
        "mov": int(mov_e),
        "still": int(still_e),
        "reason": reason
    }
    try:
        e.send(BROADCAST_MAC, ujson.dumps(pkt))
    except Exception as ex:
        print("[ESP-NOW ERR]", ex)

# ==============================================================================
# ПЕРИФЕРИЯ И UART
# ==============================================================================
buzzer   = Pin(PIN_BUZZER, Pin.OUT, value=0)
led      = Pin(PIN_LED, Pin.OUT, value=1)
btn_ext  = Pin(PIN_BTN_EXT, Pin.IN, Pin.PULL_UP)
btn_boot = Pin(PIN_BTN_BOOT, Pin.IN, Pin.PULL_UP)

uart = UART(1, baudrate=RADAR_BAUD, tx=PIN_RADAR_TX, rx=PIN_RADAR_RX, rxbuf=1024)

def set_led(on):
    led.value(0 if on else 1)

def btn_pressed():
    return (btn_ext.value() == 0) or (btn_boot.value() == 0)

def update_outputs(state, now_ms):
    if state == ST_CALIBRATION:
        buzzer.value(0)
        set_led(((now_ms // 150) % 2) == 0)
    elif state == ST_PRE_ALARM:
        pulse = (now_ms % 500) < 200
        buzzer.value(1 if pulse else 0)
        set_led(pulse)
    elif state == ST_EMERGENCY:
        urgent = (now_ms % 400) < 300
        buzzer.value(1 if urgent else 0)
        set_led(True)
    elif state in (ST_IMPACT_DETECTED, ST_IMMOBILITY_CHECK):
        buzzer.value(0)
        set_led(((now_ms // 250) % 2) == 0)
    elif state in (ST_ACTIVE, ST_BED_ZONE):
        buzzer.value(0)
        set_led(((now_ms // 1000) % 2) == 0)
    else:
        buzzer.value(0)
        set_led(False)

# ==============================================================================
# HLK-LD2410C ПРОТОКОЛ
# ==============================================================================
def ld2410_send_cmd(cmd_word, payload=b""):
    intra_len = 2 + len(payload)
    frame = bytearray(b"\xFD\xFC\xFB\xFA")
    frame.append(intra_len & 0xFF)
    frame.append((intra_len >> 8) & 0xFF)
    frame.append(cmd_word & 0xFF)
    frame.append((cmd_word >> 8) & 0xFF)
    frame.extend(payload)
    frame.extend(b"\x04\x03\x02\x01")

    while uart.any():
        uart.read()
    uart.write(frame)

    expected_ack = cmd_word | 0x0100
    rx = bytearray()
    t_start = utime.ticks_ms()
    while utime.ticks_diff(utime.ticks_ms(), t_start) < 500:
        n = uart.any()
        if n:
            chunk = uart.read(n)
            if chunk:
                rx.extend(chunk)
                idx = rx.find(b"\xFD\xFC\xFB\xFA")
                while idx >= 0 and len(rx) >= idx + 10:
                    flen = rx[idx + 4] | (rx[idx + 5] << 8)
                    total = 6 + flen + 4
                    if flen < 4 or flen > 64:
                        rx = rx[idx + 1:]
                        idx = rx.find(b"\xFD\xFC\xFB\xFA")
                        continue
                    if len(rx) < idx + total:
                        break
                    foot = idx + 6 + flen
                    if rx[foot:foot + 4] == b"\x04\x03\x02\x01":
                        ack_cmd = rx[idx + 6] | (rx[idx + 7] << 8)
                        status  = rx[idx + 8] | (rx[idx + 9] << 8)
                        if ack_cmd == expected_ack:
                            return status == 0x0000
                    rx = rx[idx + 1:]
                    idx = rx.find(b"\xFD\xFC\xFB\xFA")
        utime.sleep_ms(10)
    return False

def ld2410_configure(max_gate, unmanned_sec):
    ok = False
    for _ in range(3):
        if ld2410_send_cmd(0x00FF, b"\x01\x00"):
            ok = True
            break
        utime.sleep_ms(100)
    if not ok:
        print("[WARN] Радарът не отговори!")
        return False

    cfg = bytearray([
        0x00, 0x00, max_gate, 0x00, 0x00, 0x00,
        0x01, 0x00, max_gate, 0x00, 0x00, 0x00,
        0x02, 0x00, unmanned_sec & 0xFF, (unmanned_sec >> 8) & 0xFF, 0x00, 0x00
    ])
    ld2410_send_cmd(0x0060, cfg)
    ld2410_send_cmd(0x0062)
    ld2410_send_cmd(0x00FE)
    return True

def parse_ld2410_stream(rx_buf):
    latest = None
    while len(rx_buf) >= 10:
        hdr = rx_buf.find(b"\xF4\xF3\xF2\xF1")
        if hdr < 0:
            if len(rx_buf) > 3:
                rx_buf = rx_buf[-3:]
            break
        if hdr > 0:
            rx_buf = rx_buf[hdr:]
        if len(rx_buf) < 6:
            break
        plen = rx_buf[4] | (rx_buf[5] << 8)
        if plen < 13 or plen > 64:
            rx_buf = rx_buf[1:]
            continue
        total = 6 + plen + 4
        if len(rx_buf) < total:
            break
        foot = 6 + plen
        if (rx_buf[foot:total] == b"\xF8\xF7\xF6\xF5" and
            rx_buf[7] == 0xAA and
            rx_buf[foot - 2] == 0x55 and rx_buf[foot - 1] == 0x00 and
            rx_buf[6] in (1, 2)):
            latest = {
                "target_state":  rx_buf[8],
                "moving_dist":   rx_buf[9]  | (rx_buf[10] << 8),
                "moving_energy": rx_buf[11],
                "still_dist":    rx_buf[12] | (rx_buf[13] << 8),
                "still_energy":  rx_buf[14],
                "detect_dist":   rx_buf[15] | (rx_buf[16] << 8),
            }
            rx_buf = rx_buf[total:]
        else:
            rx_buf = rx_buf[1:]
    return latest, rx_buf

def get_eff_dist(d):
    if d["detect_dist"] > 0:
        return d["detect_dist"]
    if (d["target_state"] & 0x01) and d["moving_dist"] > 0:
        return d["moving_dist"]
    if (d["target_state"] & 0x02) and d["still_dist"] > 0:
        return d["still_dist"]
    return 0

# ==============================================================================
# ГЛАВЕН ЦИКЪЛ
# ==============================================================================
utime.sleep_ms(350)
ld2410_configure(RADAR_MAX_GATE, 3)

rx_buf = bytearray()
state = ST_CALIBRATION
prev_sent_state = -1
noise_mov = 12
noise_still = 18

calib_start_ms = utime.ticks_ms()
calib_peak_mov = 0
calib_peak_still = 0
last_calib_sec = -1

ema_mov = 0.0
ema_dist = 0.0
has_ema_dist = False

last_motion_ms = utime.ticks_ms()
no_target_since_ms = 0
impact_time_ms = 0
check_enter_ms = 0
immobility_start_ms = 0
recovery_accum_ms = 0
last_loop_frame_ms = utime.ticks_ms()
lost_target_start_ms = 0
pre_alarm_start_ms = 0
last_log_ms = 0
last_tx_ms = 0
last_frame_ms = utime.ticks_ms()
alarm_reason = ""

btn_prev = False
btn_down_ms = 0
btn_long_fired = False

while True:
    now_ms = utime.ticks_ms()

    # Проверка за входящи ESP-NOW команди от Хъба (напр. отдалечен RESET)
    remote_reset = False
    while e.any():
        host, msg = e.irecv(0)
        if msg:
            try:
                cmd_pkt = ujson.loads(msg)
                if cmd_pkt.get("cmd") == "RESET":
                    remote_reset = True
                    print("[ESP-NOW RX] Получен отдалечен RESET от Хъба!")
            except Exception:
                pass

    # Локален бутон
    b_now = btn_pressed()
    btn_click = False
    btn_long = False
    if b_now and not btn_prev:
        btn_down_ms = now_ms
        btn_long_fired = False
    elif b_now and btn_prev:
        if not btn_long_fired and utime.ticks_diff(now_ms, btn_down_ms) >= 2500:
            btn_long_fired = True
            btn_long = True
    elif not b_now and btn_prev:
        if not btn_long_fired and utime.ticks_diff(now_ms, btn_down_ms) >= 40:
            btn_click = True
    btn_prev = b_now

    if btn_long:
        state = ST_CALIBRATION
        calib_start_ms = now_ms
        calib_peak_mov = 0
        calib_peak_still = 0
        last_calib_sec = -1
        alarm_reason = ""

    # Четене от радара
    n = uart.any()
    if n:
        chunk = uart.read(n)
        if chunk:
            rx_buf.extend(chunk)
            if len(rx_buf) > 1024:
                rx_buf = rx_buf[-256:]

    data, rx_buf = parse_ld2410_stream(rx_buf)
    if data is None:
        update_outputs(state, now_ms)
        utime.sleep_ms(20)
        continue

    dt_ms = utime.ticks_diff(now_ms, last_loop_frame_ms)
    if dt_ms < 0 or dt_ms > 500:
        dt_ms = 100
    last_loop_frame_ms = now_ms
    last_frame_ms = now_ms

    eff_dist = get_eff_dist(data)
    in_range = (MIN_RANGE_CM <= eff_dist <= MAX_RANGE_CM)
    target_present = (data["target_state"] != 0) and in_range
    in_bed_zone = BED_ZONE_ENABLED and target_present and (BED_ZONE_MIN_CM <= eff_dist <= BED_ZONE_MAX_CM)

    if state == ST_CALIBRATION:
        elapsed = utime.ticks_diff(now_ms, calib_start_ms)
        rem_sec = (CALIBRATION_MS - elapsed + 999) // 1000
        if rem_sec != last_calib_sec and rem_sec > 0:
            last_calib_sec = rem_sec
            print("[CALIBRATION] {}s (mov={}, still={})".format(
                rem_sec, data["moving_energy"], data["still_energy"]))
        if in_range:
            calib_peak_mov = max(calib_peak_mov, data["moving_energy"])
            calib_peak_still = max(calib_peak_still, data["still_energy"])
        if elapsed >= CALIBRATION_MS:
            noise_mov   = 30 if calib_peak_mov > 25 else (calib_peak_mov + 5)
            noise_still = 35 if calib_peak_still > 30 else (calib_peak_still + 5)
            ema_mov = float(data["moving_energy"])
            ema_dist = float(eff_dist)
            has_ema_dist = (eff_dist > 0)
            last_motion_ms = now_ms
            state = ST_ACTIVE if (target_present and (data["moving_energy"] > noise_mov or data["still_energy"] > noise_still)) else ST_EMPTY
            print(">>> КАЛИБРАЦИЯ ГОТОВА:", ST_NAMES[state])

    elif state == ST_EMPTY:
        if target_present and (data["moving_energy"] > noise_mov or data["still_energy"] > noise_still):
            last_motion_ms = now_ms
            ema_mov = float(data["moving_energy"])
            ema_dist = float(eff_dist)
            has_ema_dist = (eff_dist > 0)
            state = ST_BED_ZONE if in_bed_zone else ST_ACTIVE

    elif state in (ST_ACTIVE, ST_BED_ZONE):
        if not target_present:
            if no_target_since_ms == 0:
                no_target_since_ms = now_ms
            elif utime.ticks_diff(now_ms, no_target_since_ms) >= EMPTY_DEBOUNCE_MS:
                state = ST_EMPTY
                no_target_since_ms = 0
                has_ema_dist = False
        else:
            no_target_since_ms = 0
            if in_bed_zone and state == ST_ACTIVE and data["moving_energy"] < 55:
                state = ST_BED_ZONE
            elif (not in_bed_zone) and state == ST_BED_ZONE:
                state = ST_ACTIVE

            if data["moving_energy"] >= MOTION_ACTIVE_THRESH and data["moving_energy"] > noise_mov:
                last_motion_ms = now_ms

            delta_mov = data["moving_energy"] - ema_mov
            dist_jump = abs(eff_dist - int(ema_dist)) if has_ema_dist else 0

            impact_cond = False
            if not in_bed_zone and data["moving_energy"] >= IMPACT_ABS_ENERGY:
                if ema_mov <= IMPACT_CALM_AVG_MAX and delta_mov >= IMPACT_DELTA_ENERGY:
                    impact_cond = True
                elif delta_mov >= IMPACT_DELTA_ENERGY and dist_jump >= IMPACT_DIST_JUMP_CM:
                    impact_cond = True

            if impact_cond:
                state = ST_IMPACT_DETECTED
                impact_time_ms = now_ms
                print("!!! [IMPACT] mov={} dist={}cm !!!".format(data["moving_energy"], eff_dist))
            elif utime.ticks_diff(now_ms, last_motion_ms) >= SILENT_CRISIS_MS:
                alarm_reason = "ТИХА КРИЗА"
                state = ST_PRE_ALARM
                pre_alarm_start_ms = now_ms

            ema_mov = ema_mov * 0.95 + data["moving_energy"] * 0.05
            if eff_dist > 0:
                ema_dist = (ema_dist * 0.90 + eff_dist * 0.10) if has_ema_dist else float(eff_dist)
                has_ema_dist = True

    elif state == ST_IMPACT_DETECTED:
        if utime.ticks_diff(now_ms, impact_time_ms) >= IMPACT_SETTLE_MS:
            if not target_present:
                state = ST_EMPTY
            else:
                state = ST_IMMOBILITY_CHECK
                check_enter_ms = now_ms
                immobility_start_ms = now_ms
                recovery_accum_ms = 0
                lost_target_start_ms = 0

    elif state == ST_IMMOBILITY_CHECK:
        if not target_present:
            if lost_target_start_ms == 0:
                lost_target_start_ms = now_ms
            elif utime.ticks_diff(now_ms, lost_target_start_ms) >= LOST_TARGET_CANCEL_MS:
                state = ST_EMPTY
        else:
            lost_target_start_ms = 0
            if data["moving_energy"] >= IMMOBILITY_MOV_MAX:
                immobility_start_ms = now_ms
                recovery_accum_ms += dt_ms
                if recovery_accum_ms >= RECOVERY_ACCUM_MS:
                    state = ST_ACTIVE
                    last_motion_ms = now_ms
                    ema_mov = float(data["moving_energy"])
                    print("[RECOVERED] Отмяна!")
            else:
                if utime.ticks_diff(now_ms, immobility_start_ms) >= IMMOBILITY_CONFIRM_MS:
                    alarm_reason = "ПАДАНЕ + НЕПОДВИЖНОСТ"
                    state = ST_PRE_ALARM
                    pre_alarm_start_ms = now_ms
            if state == ST_IMMOBILITY_CHECK and utime.ticks_diff(now_ms, check_enter_ms) >= IMMOBILITY_MAX_WAIT_MS:
                state = ST_ACTIVE
                last_motion_ms = now_ms
                ema_mov = float(data["moving_energy"])

    elif state == ST_PRE_ALARM:
        if btn_click or remote_reset:
            state = ST_ACTIVE if target_present else ST_EMPTY
            alarm_reason = ""
            last_motion_ms = now_ms
            ema_mov = float(data["moving_energy"])
            print(">>> [OK] Алармата е ОТМЕНЕНА!")
        elif utime.ticks_diff(now_ms, pre_alarm_start_ms) >= PRE_ALARM_DURATION_MS:
            state = ST_EMERGENCY
            print("!!! [EMERGENCY] {} !!!".format(alarm_reason))

    elif state == ST_EMERGENCY:
        if btn_click or remote_reset:
            state = ST_ACTIVE if target_present else ST_EMPTY
            alarm_reason = ""
            last_motion_ms = now_ms
            ema_mov = float(data["moving_energy"])
            print(">>> [RESET] Аварията е нулирана!")

    # Изпращане по ESP-NOW: веднага при смяна на състояние или периодично
    tx_interval = 1000 if state in (ST_PRE_ALARM, ST_EMERGENCY) else 2000
    if state != prev_sent_state or utime.ticks_diff(now_ms, last_tx_ms) >= tx_interval:
        prev_sent_state = state
        last_tx_ms = now_ms
        send_espnow_event(ST_NAMES[state], eff_dist, data["moving_energy"], data["still_energy"], alarm_reason)

    update_outputs(state, now_ms)

    if utime.ticks_diff(now_ms, last_log_ms) >= 1000 and state != ST_CALIBRATION:
        last_log_ms = now_ms
        print("[{} -> ESP-NOW] dist={}cm mov={} still={}".format(
            ST_NAMES[state], eff_dist, data["moving_energy"], data["still_energy"]))

    utime.sleep_ms(20)