import utime
import ujson
import machine
from machine import UART, Pin

ROOM_NAME       = "BEDROOM"

SIM_ONLY_MODE   = False
DEMO_MODE       = True
PIN_RADAR_RX    = 6
PIN_RADAR_TX    = 7
RADAR_BAUD      = 256000

PIN_LINK_TX     = 21
PIN_LINK_RESET  = 20

USE_EXT_SIM_BTN = False
PIN_BTN_SIM     = 4
PIN_BTN_BOOT    = 9
PIN_LED         = 8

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
IMPACT_SPIKE_FORCE     = 88
IMPACT_CALM_AVG_MAX    = 45
IMPACT_DELTA_ENERGY    = 30
IMPACT_DIST_JUMP_CM    = 25
MOTION_ACTIVE_THRESH   = 30
IMMOBILITY_MOV_MAX     = 62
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

led         = Pin(PIN_LED, Pin.OUT, value=1)
btn_boot    = Pin(PIN_BTN_BOOT, Pin.IN, Pin.PULL_UP)
btn_sim     = Pin(PIN_BTN_SIM, Pin.IN, Pin.PULL_UP) if USE_EXT_SIM_BTN else None
uart_tx_pin = Pin(PIN_LINK_TX, Pin.OUT, value=1)
in_reset    = Pin(PIN_LINK_RESET, Pin.IN, Pin.PULL_DOWN)
uart        = UART(1, baudrate=RADAR_BAUD, tx=PIN_RADAR_TX, rx=PIN_RADAR_RX, rxbuf=1024)

def soft_uart_send_byte(b):
    irq_state = machine.disable_irq()
    try:
        t = utime.ticks_us()
        uart_tx_pin.value(0)
        t = utime.ticks_add(t, 104)
        while utime.ticks_diff(t, utime.ticks_us()) > 0:
            pass
        for i in range(8):
            uart_tx_pin.value((b >> i) & 1)
            t = utime.ticks_add(t, 104)
            while utime.ticks_diff(t, utime.ticks_us()) > 0:
                pass
        uart_tx_pin.value(1)
        t = utime.ticks_add(t, 104)
        while utime.ticks_diff(t, utime.ticks_us()) > 0:
            pass
    finally:
        machine.enable_irq(irq_state)

def send_uart_event(state_name, dist_cm, mov_e, still_e, reason="", rem_sec=None, occupied=None):
    pkt = {
        "room": ROOM_NAME,
        "st": state_name,
        "dist": int(dist_cm),
        "mov": int(mov_e),
        "still": int(still_e),
        "reason": reason
    }
    if rem_sec is not None:
        pkt["rem_sec"] = int(rem_sec)
    if occupied is not None:
        pkt["occupied"] = bool(occupied)
    line = (ujson.dumps(pkt) + "\n").encode("utf-8")
    for b in line:
        soft_uart_send_byte(b)
        utime.sleep_us(200)

print("RADAR [{}] UART MODE (TX:GPIO21, RST:GPIO20)".format(ROOM_NAME))

def set_led(on):
    led.value(0 if on else 1)

def update_led(state, now_ms):
    if state == ST_CALIBRATION:
        set_led(((now_ms // 150) % 2) == 0)
    elif state in (ST_PRE_ALARM, ST_EMERGENCY):
        set_led(((now_ms // 200) % 2) == 0)
    elif state in (ST_IMPACT_DETECTED, ST_IMMOBILITY_CHECK):
        set_led(((now_ms // 350) % 2) == 0)
    elif state in (ST_ACTIVE, ST_BED_ZONE):
        set_led(((now_ms // 1000) % 2) == 0)
    else:
        set_led(False)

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
        print("[WARN] Radar did not respond!")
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

utime.sleep_ms(350)
if not SIM_ONLY_MODE:
    ld2410_configure(RADAR_MAX_GATE, 3)

rx_buf = bytearray()
state = ST_EMPTY if SIM_ONLY_MODE else ST_CALIBRATION
prev_sent_state = -1
prev_occupied = None
noise_mov = 12
noise_still = 18

calib_start_ms = utime.ticks_ms()
calib_peak_mov = 0
calib_peak_still = 0
last_calib_sec = -1

ema_mov = 0.0
ema_dist = 0.0
has_ema_dist = False

last_eff_dist = 0
last_mov_e = 0
last_still_e = 0
last_target_present = False

last_motion_ms = utime.ticks_ms()
no_target_since_ms = 0
impact_time_ms = 0
check_enter_ms = 0
immobility_start_ms = 0
recovery_accum_ms = 0
still_streak_ms = 0
last_loop_frame_ms = utime.ticks_ms()
lost_target_start_ms = 0
pre_alarm_start_ms = 0
last_log_ms = 0
alarm_reason = ""

last_settle_sec = -1
last_immob_sec = -1
last_pre_sec = -1

pending_reset = False
reset_high_ms = 0
reset_fired   = False
btn_prev = False
btn_down_ms = 0
btn_long_fired = False
sim_down_ms = 0
sim_handled = False

while True:
    now_ms = utime.ticks_ms()

    if in_reset.value() == 1:
        if reset_high_ms == 0:
            reset_high_ms = now_ms
        elif (not reset_fired) and utime.ticks_diff(now_ms, reset_high_ms) >= 60:
            reset_fired = True
            pending_reset = True
    else:
        reset_high_ms = 0
        reset_fired = False

    if pending_reset:
        pending_reset = False
        if state != ST_CALIBRATION:
            state = ST_ACTIVE if last_target_present else ST_EMPTY
        alarm_reason = ""
        last_motion_ms = now_ms
        no_target_since_ms = 0
        lost_target_start_ms = 0
        recovery_accum_ms = 0
        still_streak_ms = 0
        last_settle_sec = -1
        last_immob_sec = -1
        last_pre_sec = -1
        ema_mov = float(last_mov_e)
        prev_sent_state = state
        occ_now = (state != ST_EMPTY) and (state != ST_CALIBRATION)
        if state != ST_CALIBRATION:
            prev_occupied = occ_now
        send_uart_event("RESET_OK", last_eff_dist, last_mov_e, last_still_e, "RESET_OK", None, occ_now)
        print("[RESET] Normal operation ({})".format(ST_NAMES[state]))

    trigger_btn = False

    if btn_sim is not None:
        s_now = (btn_sim.value() == 0)
        if s_now:
            if sim_down_ms == 0:
                sim_down_ms = now_ms
            elif (not sim_handled) and utime.ticks_diff(now_ms, sim_down_ms) >= 40:
                sim_handled = True
                trigger_btn = True
        else:
            sim_down_ms = 0
            sim_handled = False

    b_now = (btn_boot.value() == 0)
    if b_now and not btn_prev:
        btn_down_ms = now_ms
        btn_long_fired = False
    elif b_now and btn_prev:
        if (not SIM_ONLY_MODE) and (not btn_long_fired) and utime.ticks_diff(now_ms, btn_down_ms) >= 2500 and state != ST_CALIBRATION:
            btn_long_fired = True
            state = ST_CALIBRATION
            calib_start_ms = now_ms
            calib_peak_mov = 0
            calib_peak_still = 0
            last_calib_sec = -1
            alarm_reason = ""
            prev_sent_state = -1
            prev_occupied = None
            print("[CALIBRATION] Recalibrating...")
    elif (not b_now) and btn_prev:
        if (not btn_long_fired) and utime.ticks_diff(now_ms, btn_down_ms) >= 40:
            trigger_btn = True
    btn_prev = b_now

    if trigger_btn:
        if state in (ST_PRE_ALARM, ST_EMERGENCY):
            pending_reset = True
        else:
            alarm_reason = "SIMULATED FALL"
            state = ST_PRE_ALARM
            pre_alarm_start_ms = now_ms
            last_pre_sec = -1
            print("[SIM] Button pressed -> Simulating fall!")

    if state == ST_PRE_ALARM:
        rem_pre = (PRE_ALARM_DURATION_MS - utime.ticks_diff(now_ms, pre_alarm_start_ms) + 999) // 1000
        if rem_pre < 0:
            rem_pre = 0
        if rem_pre != last_pre_sec and rem_pre > 0:
            last_pre_sec = rem_pre
            print("[PRE_ALARM] Siren in {}s...".format(rem_pre))
        if state != prev_sent_state:
            prev_sent_state = state
            prev_occupied = True
            send_uart_event("PRE_ALARM", last_eff_dist, last_mov_e, last_still_e, alarm_reason, rem_pre, True)
        if utime.ticks_diff(now_ms, pre_alarm_start_ms) >= PRE_ALARM_DURATION_MS:
            state = ST_EMERGENCY
            print("[EMERGENCY -> HUB] {}".format(alarm_reason))

    if state == ST_EMERGENCY:
        if state != prev_sent_state:
            prev_sent_state = state
            prev_occupied = True
            send_uart_event("EMERGENCY", last_eff_dist, last_mov_e, last_still_e, alarm_reason, 0, True)

    if state not in (ST_PRE_ALARM, ST_EMERGENCY):
        prev_sent_state = state

    if SIM_ONLY_MODE:
        update_led(state, now_ms)
        utime.sleep_ms(20)
        continue

    n = uart.any()
    if n:
        chunk = uart.read(n)
        if chunk:
            rx_buf.extend(chunk)
            if len(rx_buf) > 1024:
                rx_buf = rx_buf[-256:]

    data, rx_buf = parse_ld2410_stream(rx_buf)
    if data is None:
        update_led(state, now_ms)
        utime.sleep_ms(20)
        continue

    dt_ms = utime.ticks_diff(now_ms, last_loop_frame_ms)
    if dt_ms < 0 or dt_ms > 500:
        dt_ms = 100
    last_loop_frame_ms = now_ms

    eff_dist = get_eff_dist(data)
    in_range = (MIN_RANGE_CM <= eff_dist <= MAX_RANGE_CM)
    target_present = (data["target_state"] != 0) and in_range
    in_bed_zone = BED_ZONE_ENABLED and target_present and (BED_ZONE_MIN_CM <= eff_dist <= BED_ZONE_MAX_CM)

    last_eff_dist = eff_dist
    last_mov_e = data["moving_energy"]
    last_still_e = data["still_energy"]
    last_target_present = target_present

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
            print("[READY]", ST_NAMES[state])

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
                elif data["moving_energy"] >= IMPACT_SPIKE_FORCE and delta_mov >= 25:
                    impact_cond = True

            if impact_cond:
                state = ST_IMPACT_DETECTED
                impact_time_ms = now_ms
                last_settle_sec = -1
                print("[IMPACT] mov={} dist={}cm".format(data["moving_energy"], eff_dist))
            elif utime.ticks_diff(now_ms, last_motion_ms) >= SILENT_CRISIS_MS:
                alarm_reason = "SILENT CRISIS"
                state = ST_PRE_ALARM
                pre_alarm_start_ms = now_ms
                last_pre_sec = -1

            ema_mov = ema_mov * 0.95 + data["moving_energy"] * 0.05
            if eff_dist > 0:
                ema_dist = (ema_dist * 0.90 + eff_dist * 0.10) if has_ema_dist else float(eff_dist)
                has_ema_dist = True

    elif state == ST_IMPACT_DETECTED:
        elapsed_s = utime.ticks_diff(now_ms, impact_time_ms)
        rem_settle = (IMPACT_SETTLE_MS - elapsed_s + 999) // 1000
        if rem_settle != last_settle_sec and rem_settle > 0:
            last_settle_sec = rem_settle
            print("[IMPACT] Settling: {}s...".format(rem_settle))
        if elapsed_s >= IMPACT_SETTLE_MS:
            if not target_present:
                state = ST_EMPTY
            else:
                state = ST_IMMOBILITY_CHECK
                check_enter_ms = now_ms
                immobility_start_ms = now_ms
                recovery_accum_ms = 0
                still_streak_ms = 0
                lost_target_start_ms = 0
                last_immob_sec = -1

    elif state == ST_IMMOBILITY_CHECK:
        if not target_present:
            if lost_target_start_ms == 0:
                lost_target_start_ms = now_ms
            elif utime.ticks_diff(now_ms, lost_target_start_ms) >= LOST_TARGET_CANCEL_MS:
                state = ST_EMPTY
        else:
            lost_target_start_ms = 0
            if data["moving_energy"] >= IMMOBILITY_MOV_MAX:
                still_streak_ms = 0
                recovery_accum_ms += dt_ms
                if recovery_accum_ms >= RECOVERY_ACCUM_MS:
                    state = ST_ACTIVE
                    last_motion_ms = now_ms
                    ema_mov = float(data["moving_energy"])
                    print("[RECOVERED] Motion detected -> Cancelled!")
            else:
                still_streak_ms += dt_ms
                if still_streak_ms >= 400:
                    recovery_accum_ms = 0
                elapsed_i = utime.ticks_diff(now_ms, immobility_start_ms)
                rem_immob = (IMMOBILITY_CONFIRM_MS - elapsed_i + 999) // 1000
                if rem_immob != last_immob_sec and rem_immob > 0:
                    last_immob_sec = rem_immob
                    print("[IMMOBILITY] Confirming fall in {}s...".format(rem_immob))
                if elapsed_i >= IMMOBILITY_CONFIRM_MS:
                    alarm_reason = "FALL + IMMOBILITY"
                    state = ST_PRE_ALARM
                    pre_alarm_start_ms = now_ms
                    last_pre_sec = -1
            if state == ST_IMMOBILITY_CHECK and utime.ticks_diff(now_ms, check_enter_ms) >= IMMOBILITY_MAX_WAIT_MS:
                state = ST_ACTIVE
                last_motion_ms = now_ms
                ema_mov = float(data["moving_energy"])

    if state != ST_CALIBRATION and state not in (ST_PRE_ALARM, ST_EMERGENCY):
        cur_occupied = (state != ST_EMPTY)
        if cur_occupied != prev_occupied:
            prev_occupied = cur_occupied
            occ_state = "ACTIVE" if cur_occupied else "EMPTY"
            send_uart_event(occ_state, eff_dist, data["moving_energy"], data["still_energy"], "", None, cur_occupied)
            if cur_occupied:
                print("[ROOM] Person IN ROOM -> Sent over UART")
            else:
                print("[ROOM] Room EMPTY -> Sent over UART")

    update_led(state, now_ms)

    if utime.ticks_diff(now_ms, last_log_ms) >= 1500 and state not in (ST_CALIBRATION, ST_IMPACT_DETECTED, ST_IMMOBILITY_CHECK, ST_PRE_ALARM):
        last_log_ms = now_ms
        print("[{} | {}] dist={}cm mov={} still={}".format(
            ROOM_NAME, ST_NAMES[state], eff_dist, data["moving_energy"], data["still_energy"]))

    utime.sleep_ms(20)