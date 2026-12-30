"""Generate deterministic non-musical diagnostic audio: 31 seconds, stereo."""
import pathlib
import wave
import numpy as np
fs=48000; n=fs*3; rng=np.random.default_rng(381)
def noise():
    f=np.fft.rfftfreq(n,1/fs)
    spec=np.fft.rfft(rng.standard_normal(n))
    shape=np.zeros_like(f); m=(f>=60)&(f<=17000)
    shape[m]=(100/f[m])**0.5
    z=np.fft.irfft(spec*shape,n); z/=np.max(np.abs(z))
    fade=int(fs*.05)
    z[:fade]*=np.sin(np.linspace(0,np.pi/2,fade))**2
    z[-fade:]*=np.cos(np.linspace(0,np.pi/2,fade))**2
    return z
a,b=noise(),noise()
chunks=[np.zeros((2*fs,2))]
for z in [np.column_stack([a,b]),np.column_stack([a,a]),np.column_stack([a,-a]),np.column_stack([a,np.zeros(n)])]:
    for amp in [.063,.25]:
        chunks.extend([amp*z,np.zeros((fs//2,2))])
x=np.vstack(chunks+[np.zeros((fs,2))])
path=pathlib.Path(__file__).resolve().parent/"test.wav"
with wave.open(str(path),"wb") as w:
    w.setnchannels(2);w.setsampwidth(2);w.setframerate(fs)
    w.writeframes(np.round(x*32767).astype("<i2").tobytes())
print("Generated",path)
