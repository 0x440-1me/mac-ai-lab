import os
import re
import struct
from pathlib import Path

SHARD = re.compile(r"^(.*)-(\d{5})-of-(\d{5})(\.gguf)$", re.I)
SIDE = re.compile(r"(?:^|[-_/. ])(mmproj|projector|mtp|tts|vocoder|vae|clip.vision|text.encoder|embedding|reranker|stable.diffusion|flux|wan2|ltxv|whisper)(?:$|[-_/. 0-9])", re.I)
OTHER_ARCH = {"clip", "stable-diffusion", "flux", "t5encoder", "bert", "nomic-bert", "whisper", "wavtokenizer-dec", "w2v-bert", "qwen3vl-vision", "unet"}
TYPES = {0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}

def contained(path, base):
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False

def card(path):
    """Inspect bounded GGUF metadata without materializing the tokenizer vocabulary."""
    lim = 0
    elements = 0
    def check(n):
        if n < 0 or f.tell()+n > lim: raise ValueError()
    def take(n):
        check(n)
        b=f.read(n)
        if len(b) != n: raise ValueError()
        return b
    def advance(n):
        check(n)
        f.seek(n,os.SEEK_CUR)
    def length():
        return struct.unpack("<Q",take(8))[0]
    def skip(t, depth=0):
        nonlocal elements
        if depth>2: raise ValueError()
        if t in TYPES: advance(TYPES[t])
        elif t==8: advance(length())
        elif t==9:
            sub,count=struct.unpack("<IQ",take(12))
            if sub in TYPES: advance(count*TYPES[sub])
            else:
                elements+=count
                if elements>1_000_000: raise ValueError()
                for _ in range(count): skip(sub,depth+1)
        else: raise ValueError()
    try:
        with path.open("rb") as f:
            lim=min(os.fstat(f.fileno()).st_size,64*1024*1024)
            if take(4)!=b"GGUF": return False,"Not a GGUF container"
            ver,nt,nkv=struct.unpack("<IQQ",take(20))
            if ver not in (2,3) or nt==0: return False,"Unsupported GGUF version or empty tensor list"
            for _ in range(min(4096,nkv)):
                n=length()
                if n>16384: raise ValueError()
                key=take(n); t=struct.unpack("<I",take(4))[0]
                if key==b"general.architecture" and t==8:
                    n=length()
                    if n==0 or n>256: raise ValueError()
                    arch=take(n).decode("utf-8")
                    if not re.fullmatch(r"[a-zA-Z0-9_-]+",arch): raise ValueError()
                    if arch in OTHER_ARCH: return False,arch+" is not an eligible text model"
                    return True,arch+" • engine compatibility checked at load"
                skip(t)
    except (ValueError,UnicodeError,struct.error):
        return False,"Cannot identify model architecture in the bounded GGUF header"
    except OSError:
        return False,"Cannot read this model"
    return False,"No language-model architecture found in the inspected GGUF header"

def integer(v, low, high, label):
    if isinstance(v,bool) or not isinstance(v,int) or not low<=v<=high: raise ValueError("Invalid "+label)
    return v

