"""Experimental Windows bridge for the already-installed older Vivo engine."""
import array
import os
import queue
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

RATE=48000
FRAMES=1024
FRAME_BYTES=4
BLOCK=FRAMES*FRAME_BYTES
PARAMS=struct.pack("<31i",1,*([0]*30))
WSL_COMMAND=["wsl.exe","--exec","bash","-lc",
    'root="$HOME/.local/share/deepfield-engine-test"; exec qemu-aarch64 -E LD_LIBRARY_PATH="$root/libs" "$root/linker64" "$root/process_preset"']

class Engine:
    def __init__(self, command=None):
        self.logs=[]
        self.p=subprocess.Popen(command or WSL_COMMAND,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,bufsize=0,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        threading.Thread(target=self._logs,daemon=True).start()
        try: self._write(PARAMS)
        except BaseException:
            self.close()
            raise
    def _logs(self):
        try:
            for line in iter(self.p.stderr.readline,b""):
                self.logs.append(line.decode(errors="replace").strip())
                self.logs=self.logs[-12:]
        except (ValueError,OSError): pass
    def _write(self,data):
        v=memoryview(data)
        while v:
            n=self.p.stdin.write(v)
            if not n: raise RuntimeError("Engine input pipe closed")
            v=v[n:]
    def process(self,data):
        if len(data) % BLOCK: raise ValueError("Expected whole 1024-frame blocks")
        self._write(data)
        out=bytearray()
        while len(out)<len(data):
            chunk=self.p.stdout.read(len(data)-len(out))
            if not chunk:
                raise RuntimeError("Engine stopped. " + " / ".join(self.logs[-2:]))
            out.extend(chunk)
        return bytes(out)
    def close(self):
        try: self.p.stdin.close()
        except (OSError,ValueError): pass
        try: self.p.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.p.terminate()
            try: self.p.wait(timeout=1)
            except subprocess.TimeoutExpired: self.p.kill()
        for pipe in (self.p.stdout,self.p.stderr):
            try: pipe.close()
            except (OSError,ValueError): pass

def gain(data, value):
    if value>=0.999: return data
    a=array.array("h",data)
    for i,s in enumerate(a): a[i]=max(-32768,min(32767,int(s*value)))
    return a.tobytes()

class Bridge:
    def __init__(self,sd,capture,playback):
        self.sd=sd
        self.capture=capture
        self.playback=playback
        self.stop_event=threading.Event()
        self.effect=True
        self.volume=.5
        self.iq=queue.Queue(maxsize=12)
        self.out=bytearray()
        self.lock=threading.Lock()
        self.primed=False
        self.underruns=0
        self.overruns=0
        self.blocks=0
        self.ms=0
        self.error=""
        self.engine=None
        self.streams=[]
        self.running=False
        self.thread=None
    def capture_callback(self,indata,frames,t,status):
        if status: self.overruns+=1
        try: self.iq.put_nowait(bytes(indata))
        except queue.Full:
            self.overruns+=1
            try: self.iq.get_nowait()
            except queue.Empty: pass
            try: self.iq.put_nowait(bytes(indata))
            except queue.Full: pass
    def output_callback(self,outdata,frames,t,status):
        n=frames*FRAME_BYTES
        if status: self.underruns+=1
        with self.lock:
            if not self.primed and len(self.out)>=3*BLOCK: self.primed=True
            if not self.primed:
                outdata[:]=b"\0"*n
                return
            if len(self.out)<n:
                self.out.clear()
                self.primed=False
                self.underruns+=1
                outdata[:]=b"\0"*n
                return
            outdata[:]=self.out[:n]
            del self.out[:n]
    def run(self):
        import ctypes
        com_initialized=False
        pending=bytearray()
        # Previous measurement found 480-frame intrinsic delay in the old engine.
        dry_delay=bytes(480*FRAME_BYTES)
        try:
            if os.name == "nt":
                hr=ctypes.windll.ole32.CoInitializeEx(None,0)
                if hr not in (0,1):
                    raise RuntimeError(f"Windows audio initialization failed: {hr}")
                com_initialized=True
            self.engine=Engine()
            # Warm-up outside the audio callbacks.
            for _ in range(4):
                if self.stop_event.is_set(): return
                self.engine.process(bytes(BLOCK))
            sd=self.sd
            sd.check_input_settings(device=self.capture,channels=2,dtype='int16',samplerate=RATE)
            sd.check_output_settings(device=self.playback,channels=2,dtype='int16',samplerate=RATE)
            self.streams.append(sd.RawInputStream(device=self.capture,channels=2,dtype='int16',
                samplerate=RATE,blocksize=FRAMES,latency='low',callback=self.capture_callback))
            self.streams.append(sd.RawOutputStream(device=self.playback,channels=2,dtype='int16',
                samplerate=RATE,blocksize=FRAMES,latency='low',callback=self.output_callback))
            for s in self.streams: s.start()
            self.running=True
            while not self.stop_event.is_set():
                if any(not stream.active for stream in self.streams):
                    raise RuntimeError("Playback device or virtual cable disconnected. Reconnect and restart.")
                try: pending.extend(self.iq.get(timeout=.1))
                except queue.Empty: continue
                while len(pending)>=BLOCK and not self.stop_event.is_set():
                    dry=bytes(pending[:BLOCK]);del pending[:BLOCK]
                    t=time.perf_counter()
                    wet=self.engine.process(dry)
                    elapsed=(time.perf_counter()-t)*1000
                    self.ms=.92*self.ms+.08*elapsed if self.blocks else elapsed
                    self.blocks+=1
                    aligned=dry_delay+dry
                    pass_through=aligned[:BLOCK]
                    dry_delay=aligned[BLOCK:]
                    data=gain(wet if self.effect else pass_through,self.volume)
                    with self.lock:
                        self.out.extend(data)
                        # Bound backlog when capture and playback clocks differ.
                        if len(self.out)>10*BLOCK:
                            del self.out[:len(self.out)-6*BLOCK]
                            self.overruns+=1
        except Exception as e:
            if not self.stop_event.is_set(): self.error=str(e)
        finally:
            self.running=False
            self.stop_event.set()
            for s in self.streams:
                try: s.abort();s.close()
                except Exception: pass
            if self.engine: self.engine.close()
            if com_initialized: ctypes.windll.ole32.CoUninitialize()
    def start(self):
        self.thread=threading.Thread(target=self.run,daemon=True)
        self.thread.start()
    def stop(self):
        self.stop_event.set()
        # Close the subprocess if a pipe write/read is stuck. Do not block GUI.
        if self.engine and self.engine.p.poll() is None:
            try: self.engine.p.terminate()
            except OSError: pass

def main():
    import tkinter as tk
    from tkinter import ttk,messagebox
    try: import sounddevice as sd
    except ImportError:
        raise SystemExit("Install sounddevice: py -m pip install sounddevice")
    mutex=None
    if os.name=="nt":
        import ctypes
        k=ctypes.windll.kernel32
        k.CreateMutexW.restype=ctypes.c_void_p
        mutex=k.CreateMutexW(None,False,"Local\\DeepFieldLiveOneClick")
        if k.GetLastError()==183:
            r=tk.Tk();r.withdraw()
            messagebox.showinfo("DeepField Live","DeepField Live is already open. Check the taskbar.")
            r.destroy()
            if mutex: k.CloseHandle(ctypes.c_void_p(mutex))
            return
    root=tk.Tk()
    root.title("DeepField Live — One Click")
    root.geometry("670x430")
    root.minsize(600,400)
    panel=ttk.Frame(root,padding=18);panel.pack(fill="both",expand=True)
    ttk.Label(panel,text="DeepField Live",font=("Segoe UI",23,"bold")).pack(anchor="w")
    ttk.Label(panel,text="Original older Vivo engine • all stereo playback devices").pack(anchor="w",pady=(0,16))
    ttk.Label(panel,text="Input — VB-CABLE (CABLE Output)").pack(anchor="w")
    ins=ttk.Combobox(panel,state="readonly",width=72);ins.pack(fill="x",pady=(4,10))
    ttk.Label(panel,text="Output — current Windows playback device").pack(anchor="w")
    outs=ttk.Combobox(panel,state="readonly",width=72);outs.pack(fill="x",pady=(4,10))
    msg=tk.StringVar(value="Connect headphones and select the devices.")
    status=ttk.Label(panel,textvariable=msg,wraplength=610);status.pack(anchor="w",pady=8)
    data_in=[];data_out=[];state={"bridge":None}
    def refresh():
        nonlocal data_in,data_out
        if state["bridge"] and state["bridge"].thread.is_alive(): return
        hosts=sd.query_hostapis()
        devices=sd.query_devices()
        data_in=[];data_out=[]
        wasapi_defaults={h["default_output_device"] for h in hosts if "WASAPI" in h["name"].upper()}
        for i,d in enumerate(devices):
            if "WASAPI" not in hosts[d["hostapi"]]["name"].upper(): continue
            name=d["name"]
            low=name.lower()
            if d["max_input_channels"]>=2 and "cable output" in low:
                data_in.append((i,name))
            if d["max_output_channels"]>=2 and "cable" not in low:
                data_out.append((i,name))
        ins["values"]=[f"{i}: {n}" for i,n in data_in]
        outs["values"]=[f"{i}: {n}" for i,n in data_out]
        if data_in: ins.current(0)
        outs.set("")
        preferred=next((j for j,(i,_) in enumerate(data_out) if i in wasapi_defaults),None)
        if preferred is None and len(data_out)==1: preferred=0
        if preferred is not None: outs.current(preferred)
        msg.set("Ready. Current Windows playback device selected." if data_in and preferred is not None else "Select a physical output device; never choose the virtual cable as output.")
    options=ttk.Frame(panel);options.pack(fill="x",pady=8)
    effect=tk.BooleanVar(value=True)
    level=tk.DoubleVar(value=50)
    def sync():
        b=state["bridge"]
        if b: b.effect=effect.get();b.volume=float(level.get())/100
    ttk.Checkbutton(options,text="DeepField ON",variable=effect,command=sync).pack(side="left")
    ttk.Label(options,text="Output level").pack(side="left",padx=(20,4))
    ttk.Scale(options,from_=0,to=100,variable=level,command=lambda _:sync()).pack(side="left",fill="x",expand=True)
    buttons=ttk.Frame(panel);buttons.pack(fill="x",pady=12)
    def start():
        if state["bridge"] and state["bridge"].thread.is_alive(): return
        if ins.current()<0 or outs.current()<0:
            messagebox.showerror("Device selection","Select CABLE Output and a physical playback endpoint.")
            return
        b=Bridge(sd,data_in[ins.current()][0],data_out[outs.current()][0])
        state["bridge"]=b;sync();b.start();msg.set("Starting WSL audio engine...")
    def stop():
        b=state["bridge"]
        if b: b.stop();msg.set("Stopping...")
    ttk.Button(buttons,text="Start",command=start).pack(side="left",padx=(0,8))
    ttk.Button(buttons,text="Stop",command=stop).pack(side="left",padx=(0,8))
    ttk.Button(buttons,text="Refresh devices",command=refresh).pack(side="left")
    ttk.Label(panel,text="Route only VLC to CABLE Input. Keep Windows audio on your usual device.").pack(anchor="w",pady=8)
    def tick():
        b=state["bridge"]
        if b:
            if b.error: msg.set("Error: "+b.error)
            elif b.running: msg.set(f"Live • engine {b.ms:.1f} ms / 21.3 ms block • dropouts {b.underruns} • overruns {b.overruns}")
            elif not b.thread.is_alive() and b.stop_event.is_set(): msg.set("Stopped. Restore VLC to its regular Windows output for normal playback.")
        root.after(500,tick)
    def close():
        stop()
        root.destroy()
    root.protocol("WM_DELETE_WINDOW",close)
    refresh();tick()
    if ins.current()>=0 and outs.current()>=0: root.after(250,start)
    root.mainloop()
    if mutex: k.CloseHandle(ctypes.c_void_p(mutex))
if __name__=="__main__": main()
