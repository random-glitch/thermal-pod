"""Bosch BMP280 / BME280 over Linux I2C, standard library only.

One class serves both chips. The chip id register tells them apart (BMP280 0x58, or 0x56/0x57 on engineering samples;
BME280 0x60), and humidity is read only from a BME280. The two parts share the same pressure and temperature
registers and compensation, so swapping a BME280 in later needs no configuration change.

The chip runs in *forced* mode: every sample is triggered by us, so its time is known to within the conversion
(~10 ms) rather than lost somewhere inside a free-running standby cycle. The IIR filter is off. The ground pipeline
filters with the whole flight in view, and it can't undo a filter applied on the chip.

Raw ADC words are returned alongside the compensated values, and `calibration()` gives the trim words for the channel
metadata, so the ground pipeline can recompute (or re-derive) everything from the log alone.

Compensation is the datasheet's double-precision version (BMP280 datasheet rev 1.26 §8.1, BME280 rev 1.24 §8.1).

Wiring on the pod: I2C-1 (GPIO2 SDA / GPIO3 SCL), 3V3, SDO to GND for address 0x76 (SDO high = 0x77). Keep the
sensor in outside air, out of the rotor wash and the Pi's heat, or the "air temperature" is the pod's temperature.
"""
import fcntl
import os
import struct
import time

I2C_SLAVE = 0x0703

REG_CALIB_TP = 0x88       # 24 bytes T1..P9, then 0xA0 unused, 0xA1 H1
REG_CHIP_ID = 0xD0
REG_RESET = 0xE0
REG_CALIB_H = 0xE1        # 7 bytes H2..H6 (BME280 only)
REG_CTRL_HUM = 0xF2
REG_STATUS = 0xF3
REG_CTRL_MEAS = 0xF4
REG_CONFIG = 0xF5
REG_DATA = 0xF7           # press[3] temp[3] (hum[2] on BME280)

BMP280_IDS = (0x56, 0x57, 0x58)
BME280_ID = 0x60

OSRS = {0: 0, 1: 1, 2: 2, 4: 3, 8: 4, 16: 5}   # oversampling factor -> register code (0 = skipped)


class I2CDevice:
    """A device on /dev/i2c-N. read(reg, n) and write(reg, value) are the only operations the driver needs, so a test
    can pass any object with those two methods instead."""

    def __init__(self, bus=1, addr=0x76):
        self.fd = os.open(f"/dev/i2c-{bus}", os.O_RDWR)
        fcntl.ioctl(self.fd, I2C_SLAVE, addr)

    def read(self, reg, n):
        os.write(self.fd, bytes([reg]))
        b = os.read(self.fd, n)
        if len(b) != n:
            raise OSError(f"short i2c read: {len(b)} of {n}")
        return b

    def write(self, reg, value):
        os.write(self.fd, bytes([reg, value]))

    def close(self):
        os.close(self.fd)


def parse_calibration(tp, h1=None, h=None):
    """tp: the 24 bytes at 0x88. h1: byte at 0xA1, h: the 7 bytes at 0xE1 (both BME280 only)."""
    w = struct.unpack("<HhhHhhhhhhhh", tp)
    c = dict(zip(("T1", "T2", "T3", "P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9"), w))
    if h is not None:
        c["H1"] = h1
        c["H2"] = struct.unpack_from("<h", h, 0)[0]
        c["H3"] = h[2]
        h4 = (h[3] << 4) | (h[4] & 0x0F)                # 12-bit signed, split across 0xE4 and the low nibble of 0xE5
        h5 = (h[5] << 4) | (h[4] >> 4)                  # 12-bit signed, the high nibble of 0xE5 and 0xE6
        c["H4"] = h4 - 4096 if h4 & 0x800 else h4
        c["H5"] = h5 - 4096 if h5 & 0x800 else h5
        c["H6"] = struct.unpack_from("<b", h, 6)[0]
    return c


def compensate_t(c, adc_t):
    """Returns (deg C, t_fine)."""
    v1 = (adc_t / 16384.0 - c["T1"] / 1024.0) * c["T2"]
    v2 = (adc_t / 131072.0 - c["T1"] / 8192.0) ** 2 * c["T3"]
    t_fine = v1 + v2
    return t_fine / 5120.0, t_fine


def compensate_p(c, adc_p, t_fine):
    """Pa, or None if the calibration would divide by zero (a dead or misread chip)."""
    v1 = t_fine / 2.0 - 64000.0
    v2 = v1 * v1 * c["P6"] / 32768.0
    v2 = v2 + v1 * c["P5"] * 2.0
    v2 = v2 / 4.0 + c["P4"] * 65536.0
    v1 = (c["P3"] * v1 * v1 / 524288.0 + c["P2"] * v1) / 524288.0
    v1 = (1.0 + v1 / 32768.0) * c["P1"]
    if v1 == 0:
        return None
    p = 1048576.0 - adc_p
    p = (p - v2 / 4096.0) * 6250.0 / v1
    v1 = c["P9"] * p * p / 2147483648.0
    v2 = p * c["P8"] / 32768.0
    return p + (v1 + v2 + c["P7"]) / 16.0


def compensate_h(c, adc_h, t_fine):
    """%RH, clamped to 0..100."""
    h = t_fine - 76800.0
    h = (adc_h - (c["H4"] * 64.0 + c["H5"] / 16384.0 * h)) * (
        c["H2"] / 65536.0 * (1.0 + c["H6"] / 67108864.0 * h * (1.0 + c["H3"] / 67108864.0 * h)))
    h = h * (1.0 - c["H1"] * h / 524288.0)
    return min(100.0, max(0.0, h))


class BMx280:
    def __init__(self, dev, osrs_t=1, osrs_p=4, osrs_h=1, sleep=time.sleep):
        self.dev = dev
        self.sleep = sleep
        self.chip_id = dev.read(REG_CHIP_ID, 1)[0]
        if self.chip_id == BME280_ID:
            self.model = "BME280"
        elif self.chip_id in BMP280_IDS:
            self.model = "BMP280"
        else:
            raise OSError(f"no BMP280/BME280: chip id 0x{self.chip_id:02x}")
        self.has_humidity = self.model == "BME280"
        self.osrs = {"t": osrs_t, "p": osrs_p, "h": osrs_h if self.has_humidity else 0}
        dev.write(REG_RESET, 0xB6)
        self.sleep(0.005)                               # start-up time after reset is 2 ms
        for _ in range(20):                             # status.im_update: NVM still copying into the image registers
            if not dev.read(REG_STATUS, 1)[0] & 0x01:
                break
            self.sleep(0.001)
        tp = dev.read(REG_CALIB_TP, 24)
        if self.has_humidity:
            self.cal = parse_calibration(tp, dev.read(0xA1, 1)[0], dev.read(REG_CALIB_H, 7))
        else:
            self.cal = parse_calibration(tp)
        dev.write(REG_CONFIG, 0x00)                     # IIR off, standby irrelevant in forced mode, no 3-wire SPI
        if self.has_humidity:
            dev.write(REG_CTRL_HUM, OSRS[self.osrs["h"]])   # only takes effect after the ctrl_meas write below
        self._meas = (OSRS[osrs_t] << 5) | (OSRS[osrs_p] << 2)
        dev.write(REG_CTRL_MEAS, self._meas)            # sleep mode until the first trigger

    def close(self):
        close = getattr(self.dev, "close", None)
        if close:
            close()

    def max_conversion_s(self):
        """Datasheet appendix B maximum measurement time for the configured oversampling."""
        t = 1.25 + 2.3 * self.osrs["t"]
        if self.osrs["p"]:
            t += 2.3 * self.osrs["p"] + 0.575
        if self.osrs["h"]:
            t += 2.3 * self.osrs["h"] + 0.575
        return t / 1000.0

    def calibration(self):
        return dict(self.cal)

    def settings(self):
        return {"model": self.model, "chip_id": f"0x{self.chip_id:02x}", "mode": "forced", "iir": "off",
                "osrs_t": self.osrs["t"], "osrs_p": self.osrs["p"], "osrs_h": self.osrs["h"]}

    def trigger(self):
        self.dev.write(REG_CTRL_MEAS, self._meas | 0x01)

    def wait(self, timeout_s=0.1):
        """Sleep the datasheet maximum, then poll status.measuring until it clears."""
        self.sleep(self.max_conversion_s())
        end = time.monotonic() + timeout_s
        while self.dev.read(REG_STATUS, 1)[0] & 0x08:
            if time.monotonic() > end:
                raise TimeoutError("BMx280 conversion did not finish")
            self.sleep(0.0005)

    def read_raw(self):
        """(adc_p, adc_t, adc_h or None) from the data registers. 0x80000 / 0x8000 mean 'skipped'."""
        b = self.dev.read(REG_DATA, 8 if self.has_humidity else 6)
        adc_p = (b[0] << 12) | (b[1] << 4) | (b[2] >> 4)
        adc_t = (b[3] << 12) | (b[4] << 4) | (b[5] >> 4)
        adc_h = (b[6] << 8) | b[7] if self.has_humidity else None
        return adc_p, adc_t, adc_h

    def compensate(self, adc_p, adc_t, adc_h=None):
        out = {"t_c": None, "p_pa": None}
        if adc_t != 0x80000:
            out["t_c"], t_fine = compensate_t(self.cal, adc_t)
            if adc_p != 0x80000:
                out["p_pa"] = compensate_p(self.cal, adc_p, t_fine)
            if adc_h is not None and adc_h != 0x8000:
                out["rh_pct"] = compensate_h(self.cal, adc_h, t_fine)
        return out

    def measure(self):
        """Trigger, wait, read. Returns the raw words and compensated values."""
        self.trigger()
        self.wait()
        adc_p, adc_t, adc_h = self.read_raw()
        out = {"adc_p": adc_p, "adc_t": adc_t}
        if adc_h is not None:
            out["adc_h"] = adc_h
        out.update(self.compensate(adc_p, adc_t, adc_h))
        return out
