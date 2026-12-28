"""Read only the already connected glove's optional 1 Hz SDK diagnostic stream."""
import math

MAX_AGE_MS = 3000


def temperatures(frame):
    mcu = None
    imus = {}
    alerts = []
    for entry in frame.components:
        i = entry.id
        if type(i) is not int or entry.state != 'online':
            continue
        if i == 0 and entry.kind == 'device':
            name, alarm = 'mcu_temperature', 7
        elif 30 <= i <= 35 and entry.kind == 'imu':
            name, alarm = 'temperature', 6
        else:
            continue
        # The SDK already handles threshold hysteresis and automatic clearing.
        if any(code.active is True and code.code == alarm for code in entry.codes):
            alerts.append(i)
        for sample in entry.values:
            value = sample.value
            if (sample.name != name or sample.unit != 'degC' or sample.valid is not True
                    or sample.statistic not in ('now', 'last', 'last_1s')
                    or type(value) not in (int, float) or not math.isfinite(value)):
                continue
            if i == 0:
                mcu = value
            else:
                imus[str(i)] = value
            break
    if mcu is None and not imus and not alerts:
        return None
    return dict(serial=frame.serial_number, mcu_c=mcu, imu_c=imus, alerts=alerts)


class GloveHealth:
    def __init__(self, glove, serial):
        self.serial = serial
        self.sub = None
        self.latest = None
        self.seq = -1
        self.received = 0.
        self.next_check = 0.
        try:
            self.sub = glove.diagnostics().subscribe()
        except Exception:
            # Older SDKs or firmware can still provide normal skeleton frames.
            pass

    def snapshot(self, now):
        if self.sub is None:
            return None
        if now >= self.next_check:
            self.next_check = now + .25
            try:
                # recv is nonblocking. Drop a backlog rather than dating old
                # temperatures with the current display time.
                for _ in range(4):
                    frame = self.sub.recv()
                    if frame is None:
                        break
                    seq = frame.header.seq
                    if frame.serial_number == self.serial and type(seq) is int and seq > self.seq:
                        self.seq = seq
                        self.latest = temperatures(frame)
                        self.received = now
                else:
                    self.latest = None
            except Exception:
                self.latest = None
        age = (now - self.received) * 1000
        if self.latest and 0 <= age <= MAX_AGE_MS:
            return dict(self.latest, age_ms=age)
        return None

    def close(self):
        if self.sub is not None:
            try:
                if self.sub.close() is False:
                    return False
            except Exception:
                return False
            self.sub = None
        return True
