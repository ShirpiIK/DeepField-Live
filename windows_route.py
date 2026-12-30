"""Windows default audio routing, with restore on exit. No network or driver changes."""
import ctypes as c
import uuid
import winreg
import os
import json
from pathlib import Path

class GUID(c.Structure):
    _fields_=[("data",c.c_ubyte*16)]
    def __init__(self,s):
        super().__init__()
        self.data[:]=uuid.UUID(s).bytes_le

ole=c.windll.ole32
ole.CoInitializeEx.argtypes=[c.c_void_p,c.c_ulong]
ole.CoInitializeEx.restype=c.c_long
ole.CoCreateInstance.argtypes=[c.POINTER(GUID),c.c_void_p,c.c_ulong,c.POINTER(GUID),c.POINTER(c.c_void_p)]
ole.CoCreateInstance.restype=c.c_long
ole.CoTaskMemFree.argtypes=[c.c_void_p]
def check(hr):
    if hr<0: raise OSError("Windows audio HRESULT 0x%08X"%(hr & 0xffffffff))
def method(ptr,index,result,*args):
    table=c.cast(ptr,c.POINTER(c.POINTER(c.c_void_p)))[0]
    return c.WINFUNCTYPE(result,c.c_void_p,*args)(table[index])
def create(clsid,iid):
    ptr=c.c_void_p()
    check(ole.CoCreateInstance(c.byref(GUID(clsid)),None,1,c.byref(GUID(iid)),c.byref(ptr)))
    return ptr
def release(ptr):
    if ptr: method(ptr,2,c.c_ulong)(ptr)
def com_begin():
    hr=ole.CoInitializeEx(None,2)
    if hr not in (0,1,-2147417850): check(hr)
    return hr in (0,1)
def active_devices():
    """Render endpoint registry names correspond to the Windows audio picker."""
    base=r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
    result={}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,base) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            key=winreg.EnumKey(root,i)
            try:
                with winreg.OpenKey(root,key) as ep:
                    if winreg.QueryValueEx(ep,"DeviceState")[0]!=1: continue
                    with winreg.OpenKey(ep,"Properties") as prop:
                        desc=winreg.QueryValueEx(prop,"{a45c254e-df1c-4efd-8020-67d146a850e0},2")[0]
                        interface=winreg.QueryValueEx(prop,"{b3f8fa53-0004-438e-9003-51a46e139bfc},6")[0]
                        try: name=winreg.QueryValueEx(prop,"{a45c254e-df1c-4efd-8020-67d146a850e0},14")[0]
                        except OSError: name=f"{desc} ({interface})"
                        result["{0.0.0.00000000}."+key]=(name,desc,interface)
            except OSError: continue
    return result

def default_id(role=0):
    init=com_begin()
    enum=dev=None
    buf=c.c_void_p()
    try:
        enum=create("bcde0395-e52f-467c-8e3d-c4579291692e","a95664d2-9614-4f35-a746-de8db63617e6")
        dev=c.c_void_p()
        check(method(enum,4,c.c_long,c.c_int,c.c_int,c.POINTER(c.c_void_p))(enum,0,role,c.byref(dev)))
        check(method(dev,5,c.c_long,c.POINTER(c.c_void_p))(dev,c.byref(buf)))
        return c.wstring_at(buf)
    finally:
        if buf: ole.CoTaskMemFree(buf)
        release(dev);release(enum)
        if init: ole.CoUninitialize()
def set_default(endpoint,role):
    init=com_begin()
    policy=None
    try:
        # Windows desktop implements this policy interface; it is not a documented public API.
        policy=create("870af99c-171d-4f9e-af0d-e63df40c2bc9","f8679f50-850a-41cf-9c72-430f290290c8")
        check(method(policy,13,c.c_long,c.c_wchar_p,c.c_int)(policy,endpoint,role))
    finally:
        release(policy)
        if init: ole.CoUninitialize()

def endpoint_volume(endpoint, new=None):
    """Return (master volume scalar, mute) for a render endpoint, or set both."""
    init=com_begin()
    enum=dev=vol=None
    try:
        enum=create("bcde0395-e52f-467c-8e3d-c4579291692e","a95664d2-9614-4f35-a746-de8db63617e6")
        dev=c.c_void_p()
        check(method(enum,5,c.c_long,c.c_wchar_p,c.POINTER(c.c_void_p))(enum,endpoint,c.byref(dev)))
        vol=c.c_void_p()
        iid=GUID("5cdf2c82-841e-4546-9722-0cf74078229a")
        check(method(dev,3,c.c_long,c.POINTER(GUID),c.c_ulong,c.c_void_p,c.POINTER(c.c_void_p))(dev,c.byref(iid),23,None,c.byref(vol)))
        if new is not None:
            scalar,mute=new
            check(method(vol,7,c.c_long,c.c_float,c.c_void_p)(vol,max(0.0,min(1.0,float(scalar))),None))
            check(method(vol,14,c.c_long,c.c_int,c.c_void_p)(vol,int(bool(mute)),None))
        scalar=c.c_float();mute=c.c_int()
        check(method(vol,9,c.c_long,c.POINTER(c.c_float))(vol,c.byref(scalar)))
        check(method(vol,15,c.c_long,c.POINTER(c.c_int))(vol,c.byref(mute)))
        return scalar.value,bool(mute.value)
    finally:
        release(vol);release(dev);release(enum)
        if init: ole.CoUninitialize()

def same_volume(a,b):
    return a is not None and b is not None and abs(a[0]-b[0])<0.008 and a[1]==b[1]

def cable_id(arr):
    return next((i for i,d in arr.items() if d[1].casefold()=="cable input" and "vb-audio" in d[2].casefold()),None)
def physical(arr):
    return {i:d for i,d in arr.items() if "virtual cable" not in d[2].casefold() and "cable" not in d[1].casefold()}
def internal(d):
    return "realtek" in d[2].casefold() and "speaker" in d[1].casefold()
def speaker_id(arr):
    return next((i for i,d in physical(arr).items() if internal(d)),None)
def external_devices(arr):
    return {i:d for i,d in physical(arr).items() if not internal(d) and not any(x in d[0].casefold() for x in ("hands-free","hands free","ag audio","digital audio","hdmi","display audio","headset (intel"))}
def choose_external(arr):
    # Prefer Windows' chosen endpoint; exclude built-in laptop speakers and Bluetooth hands-free mono.
    candidates=external_devices(arr)
    try: current=default_id().casefold()
    except OSError: current=None
    if current in candidates: return current
    return next(iter(candidates)) if len(candidates)==1 else None
class Router:
    def __init__(self):
        self.cable=None
        self.saved={}
        self.target=None
        self.last_cable_volume=None
        self.last_target_volume=None
        self.volume_sync_enabled=True
        self.journal=Path(__file__).with_name("route-restore.json")
    def _write(self):
        self.journal.write_text(json.dumps({"cable":self.cable,"saved":self.saved,"target":self.target}),encoding="utf-8")
    def recover(self):
        if self.journal.exists():
            d=json.loads(self.journal.read_text(encoding="utf-8"))
            self.cable=d["cable"];self.saved={int(k):v for k,v in d["saved"].items()};self.target=d.get("target")
            self.restore()
    def enable(self,target):
        arr=active_devices()
        cable=cable_id(arr)
        if not cable or target not in physical(arr): raise RuntimeError("Need an active stereo CABLE Input and physical output.")
        if self.cable: self.restore()
        self.cable=cable;self.target=target
        self.saved={r:default_id(r).casefold() for r in (0,1)}
        self._write()
        if self.volume_sync_enabled: self.prime_volume()
        try:
            for r in (0,1):
                set_default(cable,r)
            if any(default_id(r).casefold()!=cable.casefold() for r in (0,1)):
                raise RuntimeError("Windows did not select CABLE Input.")
        except BaseException:
            self.restore()
            raise
    def prime_volume(self):
        self.last_cable_volume=self.last_target_volume=None
        if not self.cable or not self.target: return
        try:
            self.last_target_volume=endpoint_volume(self.target)
            self.last_cable_volume=endpoint_volume(self.cable,self.last_target_volume)
        except Exception:
            self.last_cable_volume=self.last_target_volume=None
    def set_volume_sync(self,enabled):
        self.volume_sync_enabled=bool(enabled)
        if enabled: self.prime_volume()
        else: self.last_cable_volume=self.last_target_volume=None
    def sync_volume(self):
        if not self.volume_sync_enabled or not self.cable or not self.target: return
        cable=endpoint_volume(self.cable); target=endpoint_volume(self.target)
        if self.last_cable_volume is not None and not same_volume(cable,self.last_cable_volume):
            # Keyboard changes the default virtual device, not the physical device.
            target=endpoint_volume(self.target,cable)
        elif self.last_target_volume is not None and not same_volume(target,self.last_target_volume):
            # Keep Windows volume indicator in sync with independent headset buttons.
            cable=endpoint_volume(self.cable,target)
        self.last_cable_volume=cable;self.last_target_volume=target
    def restore(self,force_speaker=False,prefer_target=None):
        if not self.cable: return
        arr=active_devices()
        dev=physical(arr)
        fallback=speaker_id(arr) or next(iter(dev),None)
        errors=[]
        for r in (0,1):
            try:
                if default_id(r).casefold()!=self.cable.casefold(): continue
                dest=(prefer_target if prefer_target in dev else fallback if force_speaker else (self.target if self.target in dev else self.saved.get(r) if self.saved.get(r) in dev else fallback))
                if not dest: raise RuntimeError("No active physical output found.")
                set_default(dest,r)
                if default_id(r).casefold()!=dest.casefold(): raise RuntimeError("Windows did not restore normal output.")
            except Exception as e: errors.append(str(e))
        if errors: raise RuntimeError("; ".join(errors))
        self.cable=None;self.saved={};self.target=None
        self.last_cable_volume=self.last_target_volume=None
        if self.journal.exists(): self.journal.unlink()
