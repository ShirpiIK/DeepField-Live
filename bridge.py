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
        self.playback_lost=False
        self.last_output=time.monotonic()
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
        self.last_output=time.monotonic()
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
            self.last_output=time.monotonic()
            for s in self.streams: s.start()
            self.running=True
            while not self.stop_event.is_set():
                # A removed WASAPI output may stop callbacks even if PortAudio still reports it active.
                try: output_active=self.streams[1].active
                except Exception: output_active=False
                if not output_active or time.monotonic()-self.last_output>2.5:
                    self.playback_lost=True
                    raise RuntimeError("Playback device disconnected or stopped responding.")
                if not self.streams[0].active:
                    raise RuntimeError("Virtual cable disconnected. Reconnect and restart.")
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
    import ctypes
    import json
    import sounddevice as sd
    from windows_route import Router,active_devices,physical,internal,speaker_id,choose_external,external_devices,default_id,cable_id,set_default
    k=ctypes.windll.kernel32
    k.CreateMutexW.restype=ctypes.c_void_p
    mutex=k.CreateMutexW(None,False,"Local\\DeepFieldLiveOneClick")
    title="DeepField Live - Auto"
    if k.GetLastError()==183:
        u=ctypes.windll.user32
        u.FindWindowW.restype=ctypes.c_void_p
        hwnd=u.FindWindowW(None,title)
        if hwnd:
            u.ShowWindow(ctypes.c_void_p(hwnd),9)
            u.SetForegroundWindow(ctypes.c_void_p(hwnd))
        else:
            r=tk.Tk();r.withdraw()
            messagebox.showinfo("DeepField Live","DeepField Live is already open. Check the taskbar.")
            r.destroy()
        if mutex: k.CloseHandle(ctypes.c_void_p(mutex))
        return
    router=Router()
    root=tk.Tk()
    root.title(title);root.geometry("720x590");root.minsize(650,540)
    panel=ttk.Frame(root,padding=18);panel.pack(fill="both",expand=True)
    ttk.Label(panel,text="DeepField Live",font=("Segoe UI",23,"bold")).pack(anchor="w")
    ttk.Label(panel,text="System-wide original engine - automatic external audio",wraplength=620).pack(anchor="w",pady=(0,15))
    prefs_path=Path(__file__).resolve().with_name("preferences.json")
    try:
        prefs=json.loads(prefs_path.read_text(encoding="utf-8"))
        if not isinstance(prefs,dict): prefs={}
    except (OSError,ValueError): prefs={}
    auto=tk.BooleanVar(value=prefs.get("auto_switch",True) is not False)
    volume_sync=tk.BooleanVar(value=prefs.get("volume_sync",True) is not False)
    router.volume_sync_enabled=volume_sync.get()
    startup_path=Path(os.environ["APPDATA"])/"Microsoft"/"Windows"/"Start Menu"/"Programs"/"Startup"/"DeepField Live Auto.lnk"
    startup=tk.BooleanVar(value=startup_path.exists())
    effect=tk.BooleanVar(value=False)
    level=tk.DoubleVar(value=50)
    level_label=tk.StringVar(value="Effect output level: 50%")
    def save_preferences():
        try:
            tmp=prefs_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"auto_switch":auto.get(),"volume_sync":volume_sync.get()}),encoding="utf-8")
            os.replace(tmp,prefs_path)
        except OSError as e: show_status("Could not save preferences: "+str(e))
    msg=tk.StringVar(value="Looking for an external audio device...")
    windows_level=tk.StringVar(value="Windows volume: direct output")
    events=[]
    def show_status(message,record=True):
        msg.set(message)
        if record and (not events or events[-1][1]!=message):
            events.append((time.strftime("%H:%M:%S"),message))
            del events[:-50]
    def view_events():
        win=tk.Toplevel(root)
        win.title("Recent routing events");win.geometry("650x360")
        frame=ttk.Frame(win,padding=12);frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="Last 50 routing events (this session only)").pack(anchor="w")
        box=tk.Text(frame,wrap="word",height=15)
        scroll=ttk.Scrollbar(frame,orient="vertical",command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y");box.pack(side="left",fill="both",expand=True)
        box.insert("1.0","\n".join(f"{t}  {m}" for t,m in events) or "No routing events yet.")
        box.configure(state="disabled")
        box.see("end")

    ttk.Label(panel,text="Playback output").pack(anchor="w")
    outs=ttk.Combobox(panel,state="readonly",width=72);outs.pack(fill="x",pady=(4,10))
    ttk.Label(panel,textvariable=msg,wraplength=620).pack(anchor="w",pady=8)
    ttk.Label(panel,textvariable=windows_level).pack(anchor="w",pady=(0,8))
    state={"bridge":None,"target":None,"hold":None,"attempt":None,"last_candidates":None,"closing":False,"pending":None,"last_direct":None,"auto_target":None,"attempt_count":0,"retry_after":0.0}
    selections=[]
    def refresh(arr=None):
        nonlocal selections
        b=state["bridge"]
        if b and b.thread.is_alive(): return
        arr=active_devices() if arr is None else arr
        selections=list(physical(arr))
        old=state["target"]
        outs["values"]=[arr[i][0] for i in selections]
        preferred=old if old in selections else choose_external(arr) or speaker_id(arr)
        if preferred not in selections:
            try: preferred=default_id().casefold()
            except OSError: preferred=None
        if preferred in selections: outs.current(selections.index(preferred))
        elif selections: outs.current(0)
        else: outs.set("")
    def audio_indices(target,arr):
        sd._terminate();sd._initialize()
        hosts=sd.query_hostapis();devices=sd.query_devices()
        captures=[];outputs=[]
        endpoint=arr[target][0].casefold()
        for i,d in enumerate(devices):
            if "wasapi" not in hosts[d["hostapi"]]["name"].casefold(): continue
            name=d["name"].casefold()
            if d["max_input_channels"]>=2 and "cable output" in name: captures.append(i)
            if d["max_output_channels"]>=2 and name==endpoint: outputs.append(i)
        if not outputs:
            # Bluetooth exposes a generic registry name but PortAudio reports the paired model.
            # If Windows currently chose this endpoint, WASAPI's default is authoritative.
            defaults=[h["default_output_device"] for h in hosts if "wasapi" in h["name"].casefold()]
            if default_id().casefold()==target:
                for i in defaults:
                    if i>=0 and devices[i]["max_output_channels"]>=2 and "cable" not in devices[i]["name"].casefold():
                        outputs.append(i)
            if not outputs:
                # When cable is still the default, accept only a unique same-type external stereo device.
                desc=arr[target][1].casefold()
                for i,d in enumerate(devices):
                    name=d["name"].casefold()
                    if "wasapi" in hosts[d["hostapi"]]["name"].casefold() and d["max_output_channels"]>=2 and name.startswith(desc+" (") and "cable" not in name and "realtek" not in name:
                        outputs.append(i)
        if len(captures)!=1 or len(outputs)!=1:
            raise RuntimeError("Selected device is not an available 48 kHz stereo WASAPI endpoint.")
        return captures[0],outputs[0]
    def normal(reason,disconnected=False,hold=False,prefer_target=None):
        if hold: state["hold"]=state["target"] or choose_external(active_devices())
        state["pending"]=None
        b=state["bridge"]
        try:
            router.restore(force_speaker=disconnected,prefer_target=prefer_target)
        except Exception as e:
            # Preserve the recovery journal and show how to get direct audio back.
            reason="Restore failed: "+str(e)+". Select Speakers in Windows Sound output."
        if b: b.stop()
        effect.set(False)
        show_status(reason)
    def begin(target,arr,manual=False):
        if target not in physical(arr): return
        b=state["bridge"]
        if b and b.thread.is_alive():
            if state["target"]==target and (b.running or router.cable): return
            normal("Switching playback device...",prefer_target=target)
            state["pending"]=target
            return
        if state["attempt"]!=target: state["attempt_count"]=0
        state["attempt"]=target;state["attempt_count"]+=1
        state["retry_after"]=time.monotonic()+1.5
        try:
            # Make the selected physical endpoint audible immediately while the engine warms up.
            # Also makes the WASAPI default authoritative when the registry name differs from PortAudio.
            for role in (0,1):
                if default_id(role).casefold()!=target: set_default(target,role)
            capture,output=audio_indices(target,arr)
            b=Bridge(sd,capture,output)
            b.volume=float(level.get())/100
            state["bridge"]=b;state["target"]=target
            state["attempt"]=target
            if target in selections: outs.current(selections.index(target))
            effect.set(True)
            b.start()
            show_status("Starting original engine; normal Windows audio stays available until ready...")
        except Exception as e:
            state["attempt"]=target;effect.set(False);show_status("Could not start DeepField: "+str(e))
    def manual_on():
        arr=active_devices()
        i=outs.current()
        target=selections[i] if i>=0 and i<len(selections) else choose_external(arr) or speaker_id(arr)
        state["hold"]=None;state["attempt"]=None;state["attempt_count"]=0
        if target: begin(target,arr,manual=True)
    def toggle():
        if effect.get(): manual_on()
        else: normal("DeepField OFF - direct Windows audio.",hold=True)
    def auto_change():
        save_preferences()
        if auto.get():
            state["hold"]=None;state["attempt"]=None;state["attempt_count"]=0
            show_status("Auto mode enabled - waiting for external audio.")
        else:
            normal("Auto mode OFF. Use DeepField ON to enable manually.",hold=True)
    def volume_change():
        router.set_volume_sync(volume_sync.get())
        save_preferences()
        show_status("Windows volume sync "+("ON" if volume_sync.get() else "OFF - use the effect level slider."))
    def startup_change():
        try:
            if startup.get():
                pythonw=Path(sys.executable).with_name("pythonw.exe")
                if not pythonw.exists(): raise RuntimeError("pythonw.exe not found.")
                env=os.environ.copy()
                env.update({"DF_SHORTCUT":str(startup_path),"DF_PYTHONW":str(pythonw),"DF_BRIDGE":str(Path(__file__).resolve()),"DF_WORKDIR":str(Path(__file__).resolve().parent)})
                script="$ErrorActionPreference='Stop'; $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut($env:DF_SHORTCUT); $s.TargetPath=$env:DF_PYTHONW; $s.Arguments=([string][char]34)+$env:DF_BRIDGE+([string][char]34)+' --background'; $s.WorkingDirectory=$env:DF_WORKDIR; $s.Description='DeepField Live automatic stereo routing'; $s.Save()"
                subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",script],env=env,check=True,capture_output=True,timeout=10,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                if not startup_path.exists(): raise RuntimeError("Startup shortcut was not created.")
            elif startup_path.exists():
                startup_path.unlink()
            show_status("Start with Windows "+("ON" if startup.get() else "OFF"))
        except Exception as e:
            startup.set(startup_path.exists())
            show_status("Startup change failed: "+str(e))
    def set_level(_=None):
        b=state["bridge"]
        value=float(level.get())
        level_label.set(f"Effect output level: {value:.0f}%")
        if b: b.volume=value/100
    ttk.Checkbutton(panel,text="Auto switch when external stereo device connects",variable=auto,command=auto_change).pack(anchor="w",pady=4)
    ttk.Checkbutton(panel,text="Sync Windows keyboard volume and mute",variable=volume_sync,command=volume_change).pack(anchor="w",pady=4)
    ttk.Checkbutton(panel,text="Start with Windows (minimized)",variable=startup,command=startup_change).pack(anchor="w",pady=4)
    ttk.Checkbutton(panel,text="DeepField ON (manual control)",variable=effect,command=toggle).pack(anchor="w",pady=4)
    row=ttk.Frame(panel);row.pack(fill="x",pady=10)
    ttk.Label(row,textvariable=level_label).pack(side="left")
    ttk.Scale(row,from_=0,to=100,variable=level,command=set_level).pack(side="left",fill="x",expand=True,padx=12)
    buttons=ttk.Frame(panel);buttons.pack(fill="x",pady=10)
    ttk.Button(buttons,text="Start",command=manual_on).pack(side="left",padx=4)
    ttk.Button(buttons,text="Stop",command=lambda:normal("DeepField OFF - direct Windows audio.",hold=True)).pack(side="left",padx=4)
    ttk.Button(buttons,text="Refresh",command=refresh).pack(side="left",padx=4)
    ttk.Button(buttons,text="Minimize",command=root.iconify).pack(side="left",padx=4)
    ttk.Button(buttons,text="Recent events",command=view_events).pack(side="left",padx=4)
    ttk.Label(panel,text="Use Default audio device in VLC and other players. Calls on the dedicated communications endpoint are not rerouted.",wraplength=620).pack(anchor="w",pady=4)
    def tick():
        if state["closing"]: return
        try:
            arr=active_devices()
            candidate=choose_external(arr)
            external=external_devices(arr)
            ids=tuple(sorted(physical(arr)))
            previous=state["last_candidates"]
            changed=ids!=previous
            newly=[i for i in external if previous is not None and i not in previous]
            if len(newly)==1: state["auto_target"]=newly[0]
            if state["auto_target"] not in external: state["auto_target"]=None
            if state["auto_target"] in external: candidate=state["auto_target"]
            if changed:
                state["last_candidates"]=ids
                state["attempt"]=None;state["attempt_count"]=0
                if state["hold"] not in arr: state["hold"]=None
                refresh(arr)
            b=state["bridge"];target=state["target"]
            if auto.get() and len(newly)==1 and newly[0]!=target and b and b.thread.is_alive():
                # New USB/Bluetooth output wins even while Windows is still using the virtual cable.
                normal("External audio connected - switching...",prefer_target=newly[0])
                state["hold"]=None;state["pending"]=newly[0]
                root.after(250,tick)
                return
            current=default_id().casefold()
            if current in physical(arr): state["last_direct"]=current
            # A user selecting CABLE Input explicitly is asking to re-enable DeepField,
            # even after manually selecting a physical device (which pauses auto mode).
            if current==cable_id(arr) and not router.cable and not effect.get() and (not b or not b.thread.is_alive()):
                chosen=state["last_direct"] if state["last_direct"] in physical(arr) else candidate or speaker_id(arr)
                if chosen:
                    # Keep sound available during engine warmup and on startup failure.
                    for role in (0,1):
                        if default_id(role).casefold()==current: set_default(chosen,role)
                    state["hold"]=None;state["attempt"]=None
                    begin(chosen,arr,manual=True)
                    root.after(250,tick)
                    return
            if b and target is not None and target not in physical(arr):
                normal("Device disconnected - DeepField OFF, direct speaker audio.",disconnected=True)
                state["bridge"]=None if not b.thread.is_alive() else b
                state["target"]=None
                state["hold"]=None
                state["attempt"]=None
            elif b and target is not None and b.running and not router.cable and effect.get():
                try:
                    router.enable(target)
                    state["attempt_count"]=0
                    show_status("DeepField ON - all default-device audio -> "+arr[target][0])
                except Exception as e:
                    normal("Could not change Windows output: "+str(e),hold=True)
            elif b and target is not None and router.cable and b.running:
                if any(default_id(r).casefold()!=router.cable.casefold() for r in (0,1)):
                    normal("Windows output changed - DeepField OFF.",hold=True)
                else:
                    try: router.sync_volume()
                    except Exception: pass
                    show_status(f"DeepField ON - {arr[target][0]} | engine {b.ms:.1f} ms / 21.3 ms | dropouts {b.underruns}",record=False)
            elif b and not b.thread.is_alive():
                if b.error and effect.get():
                    retry=auto.get() and target==candidate and state["attempt_count"] in (1,2)
                    normal("Audio stopped: "+b.error,hold=not retry)
                state["bridge"]=None
                state["target"]=None
                refresh(arr)
            b=state["bridge"]
            if not b or not b.thread.is_alive():
                pending=state["pending"];state["pending"]=None
                if pending and pending in physical(arr): begin(pending,arr)
                elif auto.get() and candidate and candidate!=state["hold"] and (candidate!=state["attempt"] or (state["attempt_count"]<3 and time.monotonic()>=state["retry_after"])):
                    begin(candidate,arr)
                elif not candidate and not effect.get() and changed:
                    show_status("DeepField OFF - normal Windows sound. Waiting for external stereo device.")
        except Exception as e:
            if router.cable:
                normal("Audio routing stopped: "+str(e))
            else: show_status("Audio check: "+str(e))
        if router.cable and volume_sync.get() and router.last_cable_volume is not None:
            current_level,is_muted=router.last_cable_volume
            windows_level.set(f"Windows volume: {current_level*100:.0f}%"+(" (muted)" if is_muted else " (synced)"))
        elif router.cable:
            windows_level.set("Windows volume: sync OFF" if not volume_sync.get() else "Windows volume: unavailable")
        else:
            windows_level.set("Windows volume: direct output")
        root.after(250,tick)
    def exit_app():
        state["closing"]=True
        normal("Stopping...")
        root.destroy()
    ttk.Button(buttons,text="Exit",command=exit_app).pack(side="right",padx=4)
    root.protocol("WM_DELETE_WINDOW",root.iconify)
    try:
        router.recover()
    except Exception as e:
        auto.set(False);show_status("Restore previous audio route manually: "+str(e))
    # A second lightweight process restores only our own cable route if this app crashes.
    try:
        subprocess.Popen([sys.executable,str(Path(__file__).resolve()),"--watch",str(os.getpid())],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except OSError: pass
    refresh()
    if "--background" in sys.argv: root.iconify()
    root.after(350,tick)
    try: root.mainloop()
    finally:
        try: router.restore()
        except Exception: pass
        if state["bridge"]: state["bridge"].stop()
        if mutex: k.CloseHandle(ctypes.c_void_p(mutex))

def watchdog(pid):
    import ctypes
    from windows_route import Router
    k=ctypes.windll.kernel32
    k.OpenProcess.restype=ctypes.c_void_p
    handle=k.OpenProcess(0x00100000,False,pid)
    if not handle: return
    try: k.WaitForSingleObject(ctypes.c_void_p(handle),0xffffffff)
    finally: k.CloseHandle(ctypes.c_void_p(handle))
    try: Router().recover()
    except Exception: pass

if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--watch": watchdog(int(sys.argv[2]))
    else: main()
