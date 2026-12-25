import json
import os
import re
import struct
from pathlib import Path

SHARD = re.compile(r"^(.*)-(\d{5})-of-(\d{5})(\.gguf)$", re.I)
SIDE = re.compile(r"(?:^|[-_/. ])(mmproj|projector|mtp|tts|vocoder|vae|clip.vision|text.encoder|embedding|reranker|stable.diffusion|flux|wan2|ltxv|whisper)(?:$|[-_/. 0-9])", re.I)
OTHER_ARCH = {"clip", "stable-diffusion", "flux", "t5encoder", "bert", "nomic-bert", "whisper", "wavtokenizer-dec", "w2v-bert", "qwen3vl-vision", "unet"}
TYPES = {0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
INT_TYPES = {0,1,2,3,4,5,10,11}
# Reject impossible/sentinel lengths without conflating the UI's engine limits
# with actual declared model context (some models declare millions of tokens).
def context_integer(value):
    return value if type(value) is int and 0 < value <= 2**31-1 else None

def context_value(contexts, arch):
    key = arch + ".context_length"
    value = contexts.get(key)
    return (value,key) if value is not None else (None,None)

def record_context(contexts,key,value):
    # Duplicate declarations are ambiguous if inconsistent, and malformed
    # declarations should never be silently treated as a valid context.
    value=context_integer(value)
    if key in contexts and contexts[key]!=value: value=None
    contexts[key]=value

def contained(path, base):
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False

def inspect_card(path):
    """Return eligibility, reason, declared text-model context and exact key.

    Scan only the bounded metadata prefix, never tensor contents. Incomplete
    inspection retains the old architecture eligibility but no context claim.
    """
    lim=0
    elements=0
    arch=None
    arch_invalid=False
    contexts={}
    def classify(complete):
        if not arch: return False,"No language-model architecture found in the inspected GGUF header",None,None
        if arch in OTHER_ARCH: return False,arch+" is not an eligible text model",None,None
        value,key=context_value(contexts,arch) if complete and not arch_invalid else (None,None)
        return True,arch+" • engine compatibility checked at load",value,key
    def check(n):
        if n < 0 or f.tell()+n > lim: raise ValueError()
    def take(n):
        check(n)
        b=f.read(n)
        if len(b)!=n: raise ValueError()
        return b
    def advance(n):
        check(n)
        f.seek(n,os.SEEK_CUR)
    def length():
        return struct.unpack("<Q",take(8))[0]
    def skip(t,depth=0):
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
            if take(4)!=b"GGUF": return False,"Not a GGUF container",None,None
            ver,nt,nkv=struct.unpack("<IQQ",take(20))
            if ver not in (2,3) or nt==0: return False,"Unsupported GGUF version or empty tensor list",None,None
            for _ in range(min(4096,nkv)):
                n=length()
                if n>16384: raise ValueError()
                key=take(n);t=struct.unpack("<I",take(4))[0]
                if key==b"general.architecture":
                    if t!=8:
                        arch_invalid=True;skip(t);continue
                    n=length()
                    if n==0 or n>256: raise ValueError()
                    name=take(n).decode("utf-8")
                    if not re.fullmatch(r"[a-zA-Z0-9_-]+",name): raise ValueError()
                    if arch is not None and arch!=name: return False,"Conflicting GGUF architecture metadata",None,None
                    arch=name
                elif re.fullmatch(rb"[A-Za-z0-9_-]+\.context_length",key):
                    k=key.decode("ascii")
                    if t in INT_TYPES:
                        record_context(contexts,k,int.from_bytes(take(TYPES[t]),"little",signed=t in (1,3,5,11)))
                    else:
                        record_context(contexts,k,None);skip(t)
                else: skip(t)
            return classify(nkv<=4096)
    except (ValueError,UnicodeError,struct.error):
        if arch: return classify(False)
        return False,"Cannot identify model architecture in the bounded GGUF header",None,None
    except OSError:
        return False,"Cannot read this model",None,None

def card(path):
    """Stable two-element classification interface for older callers."""
    return inspect_card(path)[:2]

def integer(v, low, high, label):
    if isinstance(v,bool) or not isinstance(v,int) or not low<=v<=high: raise ValueError("Invalid "+label)
    return v


# Direct model config keys used by vLLM architecture conversion. Exclude
# encoder/Whisper-specific limits; do not infer from tokenizer or RoPE factors.
KEYS=("max_position_embeddings","n_positions","max_seq_len","seq_length",
      "model_max_length","max_sequence_length","max_seq_length","seq_len",
      "max_context_length","context_length")
MAX_CONFIG=2*1024*1024

def declared_hf_context(config):
    if not isinstance(config,dict): return None,None
    # Composite models put language context in text_config. Never choose
    # vision/audio limits or guess from outer metadata when it is present.
    prefix="config.json."
    if "text_config" in config:
        config=config["text_config"];prefix+="text_config."
        if not isinstance(config,dict): return None,None
    candidates=[(context_integer(config.get(key)),key) for key in KEYS]
    valid=[(value,key) for value,key in candidates if value is not None]
    if not valid: return None,None
    value,key=min(valid,key=lambda pair:pair[0])
    return value,prefix+key

def unique_json_object(pairs):
    result={}
    for key,value in pairs:
        if key in result: raise ValueError("Duplicate model config key")
        result[key]=value
    return result

def local_hf_context(directory,root):
    cfg=directory/"config.json"
    try:
        if not cfg.is_file() or not contained(cfg,root): return None,None
        with cfg.open("rb") as f:
            data=f.read(MAX_CONFIG+1)
        if len(data)>MAX_CONFIG: return None,None
        return declared_hf_context(json.loads(data,object_pairs_hook=unique_json_object))
    except (OSError,ValueError,UnicodeError,RecursionError): return None,None
