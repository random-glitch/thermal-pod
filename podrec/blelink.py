"""BLE peripheral for the pod: one GATT service, a status characteristic that notifies about once a
second, and a command characteristic. Talks to BlueZ over D-Bus (python3-dbus + python3-gi, both in
apt on Raspberry Pi OS); no pip packages needed.

The link is advisory. Nothing here is on the recording path: if BlueZ, the adapter or the tablet
goes away, the Recorder carries on.
"""
import sys
import os

import dbus
import dbus.exceptions
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import podproto  # noqa: E402

BLUEZ = "org.bluez"
OM = "org.freedesktop.DBus.ObjectManager"
PROPS = "org.freedesktop.DBus.Properties"
ADAPTER = "org.bluez.Adapter1"
GATT_MGR = "org.bluez.GattManager1"
ADV_MGR = "org.bluez.LEAdvertisingManager1"
GATT_SVC = "org.bluez.GattService1"
GATT_CHR = "org.bluez.GattCharacteristic1"
ADV = "org.bluez.LEAdvertisement1"

BASE = "/org/thermalpod"


class InvalidArgs(dbus.exceptions.DBusException):
    _dbus_error_name = "org.freedesktop.DBus.Error.InvalidArgs"


class Failed(dbus.exceptions.DBusException):
    _dbus_error_name = "org.bluez.Error.Failed"


class Application(dbus.service.Object):
    def __init__(self, bus):
        self.services = []
        self.path = BASE
        super().__init__(bus, BASE)

    @dbus.service.method(OM, out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        out = {}
        for svc in self.services:
            out[svc.path] = svc.props()
            for chr_ in svc.chars:
                out[chr_.path] = chr_.props()
        return out


class Service(dbus.service.Object):
    def __init__(self, bus, index, uuid):
        self.path = f"{BASE}/service{index}"
        self.uuid = uuid
        self.chars = []
        super().__init__(bus, self.path)

    def props(self):
        return {GATT_SVC: {"UUID": self.uuid, "Primary": True,
                           "Characteristics": dbus.Array([c.path for c in self.chars], signature="o")}}

    @dbus.service.method(PROPS, in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        if iface != GATT_SVC:
            raise InvalidArgs()
        return self.props()[GATT_SVC]


class Characteristic(dbus.service.Object):
    def __init__(self, bus, index, svc, uuid, flags):
        self.path = f"{svc.path}/char{index}"
        self.svc, self.uuid, self.flags = svc, uuid, flags
        self.value = b""
        self.notifying = False
        super().__init__(bus, self.path)

    def props(self):
        return {GATT_CHR: {"Service": dbus.ObjectPath(self.svc.path), "UUID": self.uuid,
                           "Flags": dbus.Array(self.flags, signature="s")}}

    @dbus.service.method(PROPS, in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        if iface != GATT_CHR:
            raise InvalidArgs()
        return self.props()[GATT_CHR]

    @dbus.service.method(GATT_CHR, in_signature="a{sv}", out_signature="ay")
    def ReadValue(self, options):
        return dbus.Array([dbus.Byte(b) for b in self.value], signature="y")

    @dbus.service.method(GATT_CHR, in_signature="aya{sv}")
    def WriteValue(self, value, options):
        raise Failed("not permitted")

    @dbus.service.method(GATT_CHR)
    def StartNotify(self):
        self.notifying = True

    @dbus.service.method(GATT_CHR)
    def StopNotify(self):
        self.notifying = False

    @dbus.service.signal(PROPS, signature="sa{sv}as")
    def PropertiesChanged(self, iface, changed, invalidated):
        pass

    def set_value(self, value):
        self.value = bytes(value)
        if self.notifying:
            self.PropertiesChanged(GATT_CHR, {"Value": dbus.Array([dbus.Byte(b) for b in self.value], signature="y")}, [])


class CommandChar(Characteristic):
    def __init__(self, bus, index, svc, pod):
        super().__init__(bus, index, svc, podproto.COMMAND_UUID, ["write", "write-without-response"])
        self.pod = pod

    @dbus.service.method(GATT_CHR, in_signature="aya{sv}")
    def WriteValue(self, value, options):
        try:
            op, arg = podproto.parse_command(bytes(value))
        except ValueError as e:
            print("bad command:", e, file=sys.stderr)
            raise InvalidArgs(str(e))
        print(f"command {podproto.CMD_NAMES[op]} {arg}", file=sys.stderr)
        self.pod.command(op, arg)


class Advertisement(dbus.service.Object):
    def __init__(self, bus):
        self.path = f"{BASE}/adv0"
        super().__init__(bus, self.path)

    def props(self):
        return {ADV: {"Type": "peripheral",
                      "ServiceUUIDs": dbus.Array([podproto.SERVICE_UUID], signature="s"),
                      "LocalName": podproto.LOCAL_NAME,
                      # BlueZ's default is 1.28 s, which makes a short scan miss the pod
                      "MinInterval": dbus.UInt32(100), "MaxInterval": dbus.UInt32(200)}}

    @dbus.service.method(PROPS, in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        if iface != ADV:
            raise InvalidArgs()
        return self.props()[ADV]

    @dbus.service.method(ADV)
    def Release(self):
        print("advertisement released by BlueZ", file=sys.stderr)


class Link:
    def __init__(self, pod, notify_ms=1000):
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SystemBus()
        self.pod = pod
        self.notify_ms = notify_ms
        self.loop = GLib.MainLoop()

        self.app = Application(self.bus)
        svc = Service(self.bus, 0, podproto.SERVICE_UUID)
        self.status_chr = Characteristic(self.bus, 0, svc, podproto.STATUS_UUID, ["read", "notify"])
        svc.chars = [self.status_chr, CommandChar(self.bus, 1, svc, pod)]
        self.app.services = [svc]
        self.adv = Advertisement(self.bus)

    def _adapter(self):
        om = dbus.Interface(self.bus.get_object(BLUEZ, "/"), OM)
        for path, ifaces in om.GetManagedObjects().items():
            if GATT_MGR in ifaces and ADV_MGR in ifaces:
                return path
        raise SystemExit("no Bluetooth adapter with LE GATT + advertising support")

    def _tick(self):
        try:
            self.status_chr.set_value(self.pod.status().pack())
        except Exception as e:  # noqa: BLE001 - never let a status glitch kill the link
            print("status error:", e, file=sys.stderr)
        return True

    def run(self):
        adapter = self._adapter()
        obj = self.bus.get_object(BLUEZ, adapter)
        dbus.Interface(obj, PROPS).Set(ADAPTER, "Powered", dbus.Boolean(True))

        def ok(what):
            return lambda *a: print(what, "registered", file=sys.stderr)

        def bad(what):
            def f(e):
                print(what, "FAILED:", e, file=sys.stderr)
                self.loop.quit()
            return f

        dbus.Interface(obj, GATT_MGR).RegisterApplication(
            self.app.path, {}, reply_handler=ok("GATT app"), error_handler=bad("GATT app"))
        dbus.Interface(obj, ADV_MGR).RegisterAdvertisement(
            self.adv.path, {}, reply_handler=ok("advertisement"), error_handler=bad("advertisement"))
        self._tick()
        GLib.timeout_add(self.notify_ms, self._tick)
        self.loop.run()

    def quit(self):
        GLib.idle_add(self.loop.quit)
