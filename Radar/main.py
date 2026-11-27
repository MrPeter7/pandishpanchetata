import utime
import ujson
from machine import UART, Pin

# ==============================================================================
# НАСТРОЙКИ
# ==============================================================================
DEMO_MODE = True           # True = бързи таймери (5с неподвижност -> 5с Pre-Alarm)
                           # False = реална стая (15с -> 15с)

PIN_RADAR_RX = 6           # Свържи към TX на HLK-LD2410C
PIN_RADAR_TX = 7           # Свържи към RX на HLK-LD2410C
RADAR_BAUD   = 256000

PIN_BUZZER   = 3           # Активен зумер (опционално)
PIN_BTN_EXT  = 4           # Външен бутон към GND (опционално)
PIN_BTN_BOOT = 9           # Вграден BOOT бутон на SuperMini
PIN_LED      = 8           # Вграден LED на SuperMini (Active LOW)

BED_ZONE_ENABLED = False   # True = игнорира падания в зона легло (30-100 cm)
BED_ZONE_MIN_CM  = 30
BED_ZONE_MAX_CM  = 100

CALIBRATION_MS = 10000     # 10 сек начална калибрация (остави празно пред радара!)
MIN_RANGE_CM   = 35        # Игнорира отблясъци директно пред сензора (< 35 cm)

if DEMO_MODE:
    RADAR_MAX_GATE        = 2       # ~1.5 - 2.25 m обсег на радара
    MAX_RANGE_CM          = 180     # Софтуерно игнориране над 180 cm
    IMPACT_SETTLE_MS      = 2000    # 2 сек изчакване след удара
    IMMOBILITY_CONFIRM_MS = 5000    # 5 сек НЕПРЕКЪСНАТА неподвижност -> Pre-Alarm
    PRE_ALARM_DURATION_MS = 5000    # 5 сек Pre-Alarm -> Emergency
    SILENT_CRISIS_MS      = 60000   # 60 сек пълно немърдане -> Pre-Alarm
else:
    RADAR_MAX_GATE        = 6       # ~4.5 - 5.25 m
    MAX_RANGE_CM          = 500
    IMPACT_SETTLE_MS      = 2500
    IMMOBILITY_CONFIRM_MS = 15000
    PRE_ALARM_DURATION_MS = 15000
    SILENT_CRISIS_MS      = 1800000 # 30 минути

# Прагове за детекция (0..100 енергия от LD2410C)
IMPACT_ABS_ENERGY     = 78   # Минимална енергия за удар/падане
IMPACT_CALM_AVG_MAX   = 45   # Скок от спокойно състояние (avg <= 45 -> mov >= 78)
IMPACT_DELTA_ENERGY   = 30   # Или скок +30 над базовата линия с промяна в дистанцията
IMPACT_DIST_JUMP_CM   = 25   # Реална промяна на разстоянието (>= 25 cm)

MOTION_ACTIVE_THRESH  = 30   # Над това считаме, че има нормално движение
IMMOBILITY_MOV_MAX    = 35   # Под това считаме, че лицето НЕ мърда (над 35 нулира таймера!)
RECOVERY_ACCUM_MS     = 1200 # Натрупано движение >= 1.2 сек отменя тревогата
IMMOBILITY_MAX_WAIT_MS = 15000 # Ако 15с след удара ту мърда, ту спира -> отмени като нормално
LOST_TARGET_CANCEL_MS = 3000 # Ако излезе изцяло от обсег за 3 сек -> отмяна
EMPTY_DEBOUNCE_MS     = 2000

# Състояния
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

def save_calib(noise_mov, noise_still):
    try:
        with open("radar_calib.json", "w") as f:
            ujson.dump({"noise_mov": noise_mov, "noise_still": noise_still}, f)
        print("Калибрация записана (noise_mov={}, noise_still={})".format(
            noise_mov, noise_still))
    except Exception as e:
        print("Грешка при запис:", e)

# ==============================================================================
# HLK-LD2410C ПРОТОКОЛ
# ==============================================================================
def ld2410_send_cmd(cmd_word, payload=b""):
    intra_len = 2 + len(payload)
    frame = bytearray()
    frame.extend(b"\xFD\xFC\xFB\xFA")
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
        print("[WARN] Радарът не отговори на Enable Config! Провери TX/RX жиците.")
        return False

    cfg = bytearray([
        0x00, 0x00, max_gate, 0x00, 0x00, 0x00,
        0x01, 0x00, max_gate, 0x00, 0x00, 0x00,
        0x02, 0x00, unmanned_sec & 0xFF, (unmanned_sec >> 8) & 0xFF, 0x00, 0x00
    ])
    if ld2410_send_cmd(0x0060, cfg):
        print("HLK-LD2410C: Max Gate = {} (~{:.2f}m), Timeout = {}s".format(
            max_gate, max_gate * 0.75, unmanned_sec))

    if ld2410_send_cmd(0x0062):
        print("HLK-LD2410C: Engineering Mode активиран")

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
print("==================================================")
print(" ТЕСТ HLK-LD2410C (ПОСТАВИ НЕПОДВИЖНО НА МАСА!)")
print(" Режим:", "DEMO" if DEMO_MODE else "PRODUCTION", "| Обсег:", MIN_RANGE_CM, "-", MAX_RANGE_CM, "cm")
print("==================================================")

ld2410_configure(RADAR_MAX_GATE, 3)

rx_buf = bytearray()
state = ST_CALIBRATION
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
last_frame_ms = utime.ticks_ms()
alarm_reason = "Няма"

btn_prev = False
btn_down_ms = 0
btn_long_fired = False

while True:
    now_ms = utime.ticks_ms()

    # Бутон (кратко натискане = отмяна, задържане 2.5с = рекалибрация)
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
        print(">>> Стартирам нова 10-сек КАЛИБРАЦИЯ (оставете зоната празна)! <<<")
        state = ST_CALIBRATION
        calib_start_ms = now_ms
        calib_peak_mov = 0
        calib_peak_still = 0
        last_calib_sec = -1

    # Четене от UART
    n = uart.any()
    if n:
        chunk = uart.read(n)
        if chunk:
            rx_buf.extend(chunk)
            if len(rx_buf) > 1024:
                rx_buf = rx_buf[-256:]

    data, rx_buf = parse_ld2410_stream(rx_buf)
    if data is None:
        if (utime.ticks_diff(now_ms, last_frame_ms) > 3000 and
            utime.ticks_diff(now_ms, last_log_ms) > 3000):
            print("[WARN] Няма данни от радара! Провери: 5V, GND, GPIO6<-TX, GPIO7->RX")
            last_log_ms = now_ms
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

    # --------------------------------------------------------------------------
    # STATE MACHINE
    # --------------------------------------------------------------------------
    if state == ST_CALIBRATION:
        elapsed = utime.ticks_diff(now_ms, calib_start_ms)
        rem_sec = (CALIBRATION_MS - elapsed + 999) // 1000
        if rem_sec != last_calib_sec and rem_sec > 0:
            last_calib_sec = rem_sec
            print("[CALIBRATION] Не мърдайте радара и освободете зоната... {}s (mov={}, still={})".format(
                rem_sec, data["moving_energy"], data["still_energy"]))

        if in_range:
            if data["moving_energy"] > calib_peak_mov:
                calib_peak_mov = data["moving_energy"]
            if data["still_energy"] > calib_peak_still:
                calib_peak_still = data["still_energy"]

        if elapsed >= CALIBRATION_MS:
            noise_mov   = 30 if calib_peak_mov > 25 else (calib_peak_mov + 5)
            noise_still = 35 if calib_peak_still > 30 else (calib_peak_still + 5)
            if calib_peak_mov > 40:
                print("[CALIBRATION] ВНИМАНИЕ: Засечено движение! За по-точно, остави празно и задръж BOOT.")
            save_calib(noise_mov, noise_still)

            ema_mov = float(data["moving_energy"])
            ema_dist = float(eff_dist)
            has_ema_dist = (eff_dist > 0)
            last_motion_ms = now_ms
            state = ST_ACTIVE if (target_present and (data["moving_energy"] > noise_mov or data["still_energy"] > noise_still)) else ST_EMPTY
            print(">>> КАЛИБРАЦИЯТА ЗАВЪРШИ! Режим:", ST_NAMES[state])

    elif state == ST_EMPTY:
        if target_present and (data["moving_energy"] > noise_mov or data["still_energy"] > noise_still):
            last_motion_ms = now_ms
            ema_mov = float(data["moving_energy"])
            ema_dist = float(eff_dist)
            has_ema_dist = (eff_dist > 0)
            state = ST_BED_ZONE if in_bed_zone else ST_ACTIVE
            print("[EVENT] Влизане в зоната ({} cm) -> {}".format(eff_dist, ST_NAMES[state]))

    elif state in (ST_ACTIVE, ST_BED_ZONE):
        if not target_present:
            if no_target_since_ms == 0:
                no_target_since_ms = now_ms
            elif utime.ticks_diff(now_ms, no_target_since_ms) >= EMPTY_DEBOUNCE_MS:
                state = ST_EMPTY
                no_target_since_ms = 0
                has_ema_dist = False
                print("[EVENT] Зоната е празна -> EMPTY")
        else:
            no_target_since_ms = 0

            if in_bed_zone and state == ST_ACTIVE and data["moving_energy"] < 55:
                state = ST_BED_ZONE
                print("[ZONE] В зона Легло ({} cm)".format(eff_dist))
            elif (not in_bed_zone) and state == ST_BED_ZONE:
                state = ST_ACTIVE
                print("[ZONE] Извън зона Легло ({} cm)".format(eff_dist))

            if data["moving_energy"] >= MOTION_ACTIVE_THRESH and data["moving_energy"] > noise_mov:
                last_motion_ms = now_ms

            delta_mov = data["moving_energy"] - ema_mov
            dist_jump = abs(eff_dist - int(ema_dist)) if has_ema_dist else 0

            impact_cond = False
            if not in_bed_zone and data["moving_energy"] >= IMPACT_ABS_ENERGY:
                # Вариант А: рязък скок от спокойно състояние
                if ema_mov <= IMPACT_CALM_AVG_MAX and delta_mov >= IMPACT_DELTA_ENERGY:
                    impact_cond = True
                # Вариант Б: силен скок + реална промяна на дистанцията
                elif delta_mov >= IMPACT_DELTA_ENERGY and dist_jump >= IMPACT_DIST_JUMP_CM:
                    impact_cond = True

            if impact_cond:
                state = ST_IMPACT_DETECTED
                impact_time_ms = now_ms
                print("!!! [IMPACT] РЯЗЪК СКОК! mov={} (avg={:.0f}), dist={}cm (jump={}cm) !!!".format(
                    data["moving_energy"], ema_mov, eff_dist, dist_jump))
            elif utime.ticks_diff(now_ms, last_motion_ms) >= SILENT_CRISIS_MS:
                alarm_reason = "ТИХА КРИЗА (продължителна неподвижност)"
                state = ST_PRE_ALARM
                pre_alarm_start_ms = now_ms
                print("!!! [PRE_ALARM]", alarm_reason, "!!!")

            # Бавна EMA, за да не пада от 1-2 нулеви кадъра
            ema_mov = ema_mov * 0.95 + data["moving_energy"] * 0.05
            if eff_dist > 0:
                if has_ema_dist:
                    ema_dist = ema_dist * 0.90 + eff_dist * 0.10
                else:
                    ema_dist = float(eff_dist)
                    has_ema_dist = True

    elif state == ST_IMPACT_DETECTED:
        if utime.ticks_diff(now_ms, impact_time_ms) >= IMPACT_SETTLE_MS:
            if not target_present:
                state = ST_EMPTY
                print("[INFO] След удара няма цел -> EMPTY")
            else:
                state = ST_IMMOBILITY_CHECK
                check_enter_ms = now_ms
                immobility_start_ms = now_ms
                recovery_accum_ms = 0
                lost_target_start_ms = 0
                print("[CHECK] Проверка за неподвижност (нужни са {} сек покой)...".format(
                    IMMOBILITY_CONFIRM_MS // 1000))

    elif state == ST_IMMOBILITY_CHECK:
        if not target_present:
            if lost_target_start_ms == 0:
                lost_target_start_ms = now_ms
            elif utime.ticks_diff(now_ms, lost_target_start_ms) >= LOST_TARGET_CANCEL_MS:
                state = ST_EMPTY
                print("[CANCEL] Целта напусна обсега -> EMPTY")
        else:
            lost_target_start_ms = 0

            # Ако има активно движение, НУЛИРАМЕ брояча за неподвижност и трупаме време за възстановяване!
            if data["moving_energy"] >= IMMOBILITY_MOV_MAX:
                immobility_start_ms = now_ms
                recovery_accum_ms += dt_ms
                if recovery_accum_ms >= RECOVERY_ACCUM_MS:
                    state = ST_ACTIVE
                    last_motion_ms = now_ms
                    ema_mov = float(data["moving_energy"])
                    print("[RECOVERED] Лицето се движи/изправи (mov={}) -> отмяна!".format(
                        data["moving_energy"]))
            else:
                # Само при истинска тишина (mov < 35) времето за неподвижност тече!
                if utime.ticks_diff(now_ms, immobility_start_ms) >= IMMOBILITY_CONFIRM_MS:
                    alarm_reason = "ПАДАНЕ + НЕПОДВИЖНОСТ"
                    state = ST_PRE_ALARM
                    pre_alarm_start_ms = now_ms
                    print("!!! [PRE_ALARM] {}! Натисни BOOT (GPIO9) или GPIO4 за отмяна! !!!".format(alarm_reason))

            # Предпазител: ако твърде дълго ту мърда, ту спира без да стои неподвижно -> не е безсъзнание
            if state == ST_IMMOBILITY_CHECK and utime.ticks_diff(now_ms, check_enter_ms) >= IMMOBILITY_MAX_WAIT_MS:
                state = ST_ACTIVE
                last_motion_ms = now_ms
                ema_mov = float(data["moving_energy"])
                print("[RECOVERED] Продължително променливо движение -> отмяна!")

    elif state == ST_PRE_ALARM:
        if btn_click:
            state = ST_ACTIVE if target_present else ST_EMPTY
            last_motion_ms = now_ms
            ema_mov = float(data["moving_energy"])
            print(">>> [OK] Алармата е ОТМЕНЕНА с бутон! <<<")
        elif utime.ticks_diff(now_ms, pre_alarm_start_ms) >= PRE_ALARM_DURATION_MS:
            state = ST_EMERGENCY
            print("======================================================")
            print("  [EMERGENCY] ТРЕВОГА:", alarm_reason)
            print("  Разстояние: {} cm | Присъствие still={}".format(
                eff_dist, data["still_energy"]))
            print("  Натисни BOOT (GPIO9) или GPIO4 за нулиране.")
            print("======================================================")

    elif state == ST_EMERGENCY:
        if btn_click:
            state = ST_ACTIVE if target_present else ST_EMPTY
            last_motion_ms = now_ms
            ema_mov = float(data["moving_energy"])
            print(">>> [RESET] Аварията е нулирана ->", ST_NAMES[state])

    update_outputs(state, now_ms)

    # Лог на всеки 500 ms
    if utime.ticks_diff(now_ms, last_log_ms) >= 500 and state != ST_CALIBRATION:
        last_log_ms = now_ms
        if state == ST_IMMOBILITY_CHECK:
            imm_s = utime.ticks_diff(now_ms, immobility_start_ms) // 1000
            print("[IMMOBILITY] dist={}cm mov={} | Покой: {}/{}s | Движение: {}ms".format(
                eff_dist, data["moving_energy"], imm_s, IMMOBILITY_CONFIRM_MS // 1000, recovery_accum_ms))
        elif state == ST_PRE_ALARM:
            rem_s = (PRE_ALARM_DURATION_MS - utime.ticks_diff(now_ms, pre_alarm_start_ms) + 999) // 1000
            print("[PRE_ALARM] Натисни бутон до {}s!".format(rem_s))
        elif state == ST_EMERGENCY:
            print("[EMERGENCY] {} | dist={}cm still={} (чака RESET)".format(
                alarm_reason, eff_dist, data["still_energy"]))
        else:
            still_s = (utime.ticks_diff(now_ms, last_motion_ms) // 1000) if target_present else 0
            print("[{}] st={} dist={}cm mov={} (avg={:.0f}) still={} | тишина={}s".format(
                ST_NAMES[state], data["target_state"], eff_dist,
                data["moving_energy"], ema_mov, data["still_energy"], still_s))

    utime.sleep_ms(20)