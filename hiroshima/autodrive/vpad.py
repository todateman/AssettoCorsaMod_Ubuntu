"""/dev/uinput で作る仮想 Xbox 360 コントローラー（標準ライブラリのみ）。"""
import fcntl
import os
import struct
import time

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT = 0x40045564, 0x40045565, 0x40045567
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
BTN = {"A": 0x130, "B": 0x131, "X": 0x133, "Y": 0x134, "LB": 0x136, "RB": 0x137, "BACK": 0x13a, "START": 0x13b,
       "GUIDE": 0x13c, "LS": 0x13d, "RS": 0x13e}
X, Y, LT, RX, RY, RT, HX, HY = 0, 1, 2, 3, 4, 5, 16, 17


class Pad:
    def __init__(self):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for e in (EV_KEY, EV_ABS):
            fcntl.ioctl(self.fd, UI_SET_EVBIT, e)
        for b in BTN.values():
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, b)
        mn, mx, fz, fl = [0] * 64, [0] * 64, [0] * 64, [0] * 64
        for a in (X, Y, RX, RY):
            mn[a], mx[a] = -32768, 32767
        for a in (LT, RT):
            mx[a] = 255
        for a in (HX, HY):
            mn[a], mx[a] = -1, 1
        for a in (X, Y, LT, RX, RY, RT, HX, HY):
            fcntl.ioctl(self.fd, UI_SET_ABSBIT, a)
        os.write(self.fd, struct.pack("80sHHHHi", b"Microsoft X-Box 360 pad", 3, 0x045e, 0x028e, 0x0110, 0)
                 + struct.pack("256i", *(mx + mn + fz + fl)))
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        self.last = {}

    def _emit(self, kind, code, value):
        now = time.time()
        os.write(self.fd, struct.pack("llHHi", int(now), int(now % 1 * 1e6), kind, code, value))

    def set(self, steer=None, gas=None, brake=None):
        """steer は右が正の -1〜1、gas・brake は 0〜1。"""
        new = {}
        if steer is not None:
            new[X] = int(round(max(-1.0, min(1.0, steer)) * 32767))
        if gas is not None:
            new[RT] = int(round(gas * 255))
        if brake is not None:
            new[LT] = int(round(brake * 255))
        changed = [(k, v) for k, v in new.items() if self.last.get(k) != v]
        for k, v in changed:
            self._emit(EV_ABS, k, v)
            self.last[k] = v
        if changed:
            self._emit(EV_SYN, 0, 0)

    def press(self, name, hold=0.12):
        for v in (1, 0):
            self._emit(EV_KEY, BTN[name], v)
            self._emit(EV_SYN, 0, 0)
            time.sleep(hold)

    def close(self):
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)
