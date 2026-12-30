#!/usr/bin/env python3
import hashlib, pathlib, struct, subprocess, sys, time, wave
root = pathlib.Path.home()/".local/share/deepfield-engine-test"
here = pathlib.Path(__file__).resolve().parent
src = pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else here/"test.wav"
dst = pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else here/"original-engine-output.wav"
if dst.exists():
    raise SystemExit(f"Output already exists: {dst}. Use a different filename.")
with wave.open(str(src),"rb") as f:
    if (f.getframerate(),f.getnchannels(),f.getsampwidth()) != (48000,2,2):
        raise SystemExit("Input must be 48 kHz stereo 16-bit PCM WAV.")
    audio = f.readframes(f.getnframes())
duration = len(audio)/192000
params=struct.pack("<31i",1,*([0]*30))
cmd=["qemu-aarch64","-E",f"LD_LIBRARY_PATH={root/'libs'}",str(root/"linker64"),str(root/"process_preset")]
t=time.perf_counter()
r=subprocess.run(cmd,input=params+audio,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=max(30,duration*4))
elapsed=time.perf_counter()-t
if r.returncode or len(r.stdout)!=len(audio):
    sys.stderr.write(r.stderr.decode(errors="replace"))
    raise SystemExit(f"Engine failed (return={r.returncode}, bytes={len(r.stdout)}/{len(audio)})")
with wave.open(str(dst),"wb") as f:
    f.setnchannels(2);f.setsampwidth(2);f.setframerate(48000);f.writeframes(r.stdout)
digest=hashlib.sha256(r.stdout).hexdigest()
print(f"PASS: {duration:.2f}s processed in {elapsed:.2f}s ({duration/elapsed:.2f}x real-time)")
print("Processed PCM SHA256:",digest)
if src == here/"test.wav":
    print("Reference output:", "exact match" if digest=="d0b04621627d90c5a2b98d9dca7a33080c7726d9130ae77a323fca5a30cbf7eb" else "different; compare signal before proceeding")
print("Saved:",dst)
