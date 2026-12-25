"""Memory-budget estimates for local model profiles; not a hardware benchmark."""
import json
import ctypes
from functools import lru_cache
import math
import os
import platform
import re
import struct
import subprocess
from pathlib import Path
from gguf_catalog import TYPES, INT_TYPES, MAX_CONFIG, contained, unique_json_object

GIB=1024**3
MAX_HEADER=64*1024**2
GEOMETRY_KEYS=("block_count","embedding_length","attention.head_count","attention.head_count_kv",
               "attention.key_length","attention.value_length","attention.full_attention_interval",
               "full_attention_interval","nextn_predict_layers")
KV_BYTES={"f32":4.0,"f16":2.0,"bf16":2.0,"q8_0":34/32,"q5_0":22/32,"q5_1":24/32,
          "q4_0":18/32,"q4_1":20/32,"iq4_nl":18/32,"f8_e4m3":1.1}

def positive(value,max_value=10**7):
    return value if type(value) is int and 0<value<=max_value else None

def metal_working_set():
    # Apple's recommended max GPU working set, not a physical memory claim.
    try:
        metal=ctypes.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
        objc=ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        metal.MTLCreateSystemDefaultDevice.restype=ctypes.c_void_p
        device=metal.MTLCreateSystemDefaultDevice()
        if not device:return None
        reg=objc.sel_registerName;reg.argtypes=[ctypes.c_char_p];reg.restype=ctypes.c_void_p
        msg=objc.objc_msgSend;msg.argtypes=[ctypes.c_void_p,ctypes.c_void_p];msg.restype=ctypes.c_uint64
        result=int(msg(device,reg(b"recommendedMaxWorkingSetSize")))
        return positive(result,2**63-1)
    except (OSError,AttributeError,ValueError):return None

@lru_cache(maxsize=1)
def hardware():
    total=None;cores=os.cpu_count()
    if platform.system()=="Darwin":
        def sysctl(name):
            try:return subprocess.check_output(["/usr/sbin/sysctl","-n",name],text=True,timeout=2).strip()
            except (OSError,subprocess.SubprocessError):return ""
        try:total=int(sysctl("hw.memsize"))
        except ValueError:pass
        try:cores=int(sysctl("hw.logicalcpu"))
        except ValueError:pass
    else:
        try:total=os.sysconf("SC_PAGE_SIZE")*os.sysconf("SC_PHYS_PAGES")
        except (OSError,ValueError,AttributeError):pass
    return {"memory_bytes":total if isinstance(total,int) and total>0 else None,
            "cpu_cores":cores if isinstance(cores,int) and cores>0 else None,
            "unified_memory":platform.system()=="Darwin" and platform.machine().lower()=="arm64",
            "metal_working_set_bytes":metal_working_set() if platform.system()=="Darwin" and platform.machine().lower()=="arm64" else None}

def gguf_geometry(path):
    """Read only bounded GGUF metadata; reject inconsistent/missing geometry."""
    values={};arch=None;ambiguous=False;elements=0
    try:
        with Path(path).open("rb") as f:
            limit=min(os.fstat(f.fileno()).st_size,MAX_HEADER)
            def take(n):
                if n<0 or f.tell()+n>limit:raise ValueError()
                value=f.read(n)
                if len(value)!=n:raise ValueError()
                return value
            def advance(n):
                if n<0 or f.tell()+n>limit:raise ValueError()
                f.seek(n,os.SEEK_CUR)
            def u32():return struct.unpack("<I",take(4))[0]
            def u64():return struct.unpack("<Q",take(8))[0]
            def skip(typ,depth=0):
                nonlocal elements
                if depth>2:raise ValueError()
                if typ in TYPES:advance(TYPES[typ])
                elif typ==8:advance(u64())
                elif typ==9:
                    sub,count=u32(),u64()
                    if sub in TYPES:advance(count*TYPES[sub])
                    else:
                        elements+=count
                        if elements>1_000_000:raise ValueError()
                        for _ in range(count):skip(sub,depth+1)
                else:raise ValueError()
            if take(4)!=b"GGUF" or u32() not in (2,3):return {}
            nt,nkv=u64(),u64()
            if not nt or nkv>4096:return {}
            for _ in range(nkv):
                n=u64()
                if n>16384:raise ValueError()
                key=take(n).decode("utf-8");typ=u32()
                if key=="general.architecture":
                    if typ!=8:ambiguous=True;skip(typ);continue
                    n=u64()
                    if not 0<n<256:raise ValueError()
                    name=take(n).decode("utf-8")
                    if arch and arch!=name:ambiguous=True
                    arch=name
                elif any(key.endswith("."+part) for part in GEOMETRY_KEYS):
                    if typ in INT_TYPES:
                        value=int.from_bytes(take(TYPES[typ]),"little",signed=typ in (1,3,5,11))
                    else:skip(typ);value=None
                    if key in values and values[key]!=value:value=None
                    values[key]=value
                else:skip(typ)
            if not arch or ambiguous:return {}
            result={k:values.get(arch+"."+k) for k in GEOMETRY_KEYS}
            result["architecture"]=arch
            return result
    except (OSError,ValueError,UnicodeError,struct.error):return {}

def hf_geometry(path,root):
    try:
        config=Path(path)/"config.json"
        if not contained(config,root):return {}
        with config.open("rb") as f:raw=f.read(MAX_CONFIG+1)
        if len(raw)>MAX_CONFIG:return {}
        d=json.loads(raw,object_pairs_hook=unique_json_object)
        if not isinstance(d,dict):return {}
        d=d.get("text_config",d)
        if not isinstance(d,dict):return {}
        return {"architecture":d.get("model_type"),"block_count":d.get("num_hidden_layers"),
                "embedding_length":d.get("hidden_size"),"attention.head_count":d.get("num_attention_heads"),
                "attention.head_count_kv":d.get("num_key_value_heads",d.get("num_attention_heads")),
                "attention.key_length":d.get("head_dim"),"attention.value_length":d.get("head_dim"),
                "full_attention_interval":d.get("full_attention_interval"),"nextn_predict_layers":d.get("num_nextn_predict_layers")}
    except (OSError,ValueError,UnicodeError,RecursionError):return {}

def kv_geometry(geo,key_bytes,value_bytes):
    blocks=positive(geo.get("block_count"),4096);heads=positive(geo.get("attention.head_count"),4096)
    kv=positive(geo.get("attention.head_count_kv"),4096);embed=positive(geo.get("embedding_length"),1_000_000)
    kd=positive(geo.get("attention.key_length"),16384);vd=positive(geo.get("attention.value_length"),16384)
    if not kd and embed and heads and embed%heads==0:kd=embed//heads
    if not vd and embed and heads and embed%heads==0:vd=embed//heads
    if not all((blocks,heads,kv,kd,vd)) or kv>heads:return None
    arch=geo.get("architecture") or ""
    interval=positive(geo.get("full_attention_interval") or geo.get("attention.full_attention_interval"),1024)
    # Known hybrid Qwen metadata declares recurrent blocks between full-attention layers.
    hybrid=arch in ("qwen35","qwen35moe","qwen3_5","qwen3_5_moe","qwen4exp") and interval and interval>1
    mtp=geo.get("nextn_predict_layers")
    # Only apply reduced layer count to known layouts where MTP metadata gives
    # a bound on appended nonrecurrent blocks; otherwise use all layers.
    hybrid=hybrid and type(mtp) is int and 0<=mtp<blocks
    layers=min(blocks,math.ceil((blocks-mtp)/interval)+mtp) if hybrid else blocks
    def row_bytes(dim,element_bytes):
        return math.ceil(dim/32)*32*element_bytes if element_bytes not in (2,4) else dim*element_bytes
    return {"kv_bytes_per_token":math.ceil(layers*kv*(row_bytes(kd,key_bytes)+row_bytes(vd,value_bytes))*1.25),
            "layers":blocks,"attention_layers":layers,"kv_heads":kv,"key_length":kd,"value_length":vd,
            "hybrid":bool(hybrid),"architecture":arch if isinstance(arch,str) else "unknown"}

def estimate(name,row,settings,geo,hw):
    memory=hw.get("memory_bytes");weights=row.get("bytes")
    declared=positive(row.get("context_length"),2**31-1)
    result={"hardware":hw,"declared_context":declared,"weights_bytes":weights,
            "safe":False,"balanced_settings":{},"max_settings":{},"warnings":[]}
    notes=result["warnings"]
    if not hw.get("unified_memory"):
        notes.append("Unified-memory Apple Silicon could not be confirmed. No automatic memory maximum offered.");return result
    if not positive(memory,2**63-1) or not positive(weights,2**63-1):
        notes.append("Model size or physical memory could not be read. No automatic memory maximum offered.");return result
    # The operating system, other apps and memory-pressure margin are not
    # inference capacity. File size is an approximation to resident weights.
    reserve=max(6*GIB,math.ceil(.25*memory))
    gpu=positive(hw.get("metal_working_set_bytes"),2**63-1)
    fraction=max(.1,min(.75,math.floor((memory-reserve)/memory*20)/20)) if name=="vllm" else None
    if name=="vllm":
        device_budget=min(memory-reserve,int(gpu*fraction)) if gpu else min(memory-reserve,int(memory*.70*fraction))
    else:device_budget=min(memory-reserve,int(gpu*.85)) if gpu else min(memory-reserve,int(memory*.70))
    if row.get("sidecar_missing"):
        notes.append("A selected projector, adapter or draft could not be sized. No automatic fit claim; resolve its file reference first.");return result
    sidecars=row.get("sidecar_bytes",0)
    sidecars=sidecars if type(sidecars) is int and sidecars>=0 else 0
    weight_est=math.ceil((weights+sidecars)*(1.15 if name=="llama" else 1.20))
    scratch=3*GIB if name=="llama" else 4*GIB
    capacity=device_budget-weight_est-scratch
    result.update(reserve_bytes=reserve,device_budget_bytes=device_budget,sidecar_bytes=sidecars,weights_estimate_bytes=weight_est,scratch_bytes=scratch,kv_budget_bytes=max(0,capacity))
    if capacity<(GIB if name=="mlx" else 512*1024**2):
        notes.append("Weights plus runtime and system reserve leave no safe in-RAM KV budget. No Auto Tune profile is offered; use a smaller model or explicitly tune manually.")
        return result
    if name=="llama":
        kb=KV_BYTES.get(settings.get("cache_type_k"),2);vb=KV_BYTES.get(settings.get("cache_type_v"),2)
    elif name=="mlx":
        bits=settings.get("kv_bits","none")
        # Upstream quantizes only beyond a start token; f16 costs conservatively bound that mixed state.
        kb=vb=2
        if bits!="none":notes.append("MLX estimate conservatively uses 16-bit KV before and after quantization.")
    else:kb=vb=2
    geometry=kv_geometry(geo,kb,vb)
    if geometry is None:
        notes.append("KV geometry could not be determined from bounded metadata. Only an explicitly cautious 2,048-token starting profile is offered, not a memory maximum.")
        maximum=None;balanced=min(2048,declared or 2048)
    elif declared is None:
        notes.append("The model does not declare a reliable context limit. Only a cautious starting profile is offered.")
        maximum=None;balanced=min(2048,int(capacity//geometry["kv_bytes_per_token"]))
    else:
        if geometry["hybrid"]:
            capacity-=GIB # fixed recurrent-state / experimental hybrid reserve
            result["scratch_bytes"]+=GIB;result["kv_budget_bytes"]=max(0,capacity)
            notes.append("Hybrid attention interval used; an additional 1 GiB recurrent-state reserve is included.")
            if capacity<(GIB if name=="mlx" else 512*1024**2):
                notes.append("Insufficient estimated KV budget after recurrent-state reserve. No automatic profile is offered.");return result
        ceiling=1048576 if name=="llama" else 262144 if name=="vllm" else declared
        available=min(declared,ceiling,int(capacity//geometry["kv_bytes_per_token"]))
        alignment=512 if name=="vllm" else 256
        maximum=(available//alignment)*alignment
        balanced=min(maximum,max(512,(min(32768,maximum//2)//alignment)*alignment))
        result["geometry"]=geometry
        result["estimated_kv_max_bytes"]=maximum*geometry["kv_bytes_per_token"]
    if balanced<512 or maximum is not None and maximum<512:
        notes.append("Estimated safe context is below the runtime minimum. No automatic profile is offered.");return result
    result["balanced_context"]=balanced;result["estimated_max_context"]=maximum
    result["safe"]=True
    if name=="llama":
        base={"parallel":1,"gpu_layers":"auto","fit":True,"fit_target":min(32768,max(1024,math.ceil(reserve/GIB*1024*.5))),
              "threads":-1,"threads_batch":-1,"batch_size":1024,"ubatch_size":256,"cache_ram":512,
              "disk_cache":False,"load_mode":"auto","lazy_mode":"auto"}
        result["balanced_settings"]={**base,"ctx_size":balanced}
        if maximum is not None:result["max_settings"]={**base,"ctx_size":maximum}
    elif name=="vllm":
        base={"max_num_seqs":1,"max_num_batched_tokens":1024,"gpu_memory_utilization":fraction}
        result["balanced_settings"]={**base,"max_model_len":balanced}
        if maximum is not None:result["max_settings"]={**base,"max_model_len":maximum}
    else:
        # MLX-LM supplies output limit and cache controls, not a hard context flag.
        cache=max(1,min(8,int(capacity//GIB)))
        result["balanced_settings"]={"decode_concurrency":1,"prompt_concurrency":1,"prefill_step_size":512,
              "prompt_cache_size":1,"prompt_cache_gib":min(3,cache),"max_tokens":min(2048,balanced)}
        if maximum is not None:result["max_settings"]={**result["balanced_settings"],"prompt_cache_gib":cache}
        notes.append("MLX-LM does not expose a hard context-window setting; this is a planning estimate, not a configured context limit.")
    notes.append("Estimate assumes one active inference runtime and one sequence; other apps, cache and engine overhead vary. No throughput or out-of-memory guarantee. Save only after reviewing; start with Balanced and test.")
    return result

def for_model(name,engine,row,settings):
    root=engine.dir if name=="llama" else engine.model_dir
    path=Path(root)/row["id"]
    if not contained(path,root):raise ValueError("Unsafe model path")
    geo=gguf_geometry(path) if name=="llama" or row.get("format")=="gguf" else hf_geometry(path,root)
    row=dict(row)
    if name=="llama":
        catalog={m["id"]:m for m in engine.models()}
        # Account for all selected sidecars, including any complete draft shard set.
        sidecars={settings.get(k) for k in ("mmproj","lora","draft_model")} - {None,""}
        row["sidecar_missing"]=any(k not in catalog or not positive(catalog[k].get("bytes"),2**63-1) for k in sidecars)
        row["sidecar_bytes"]=sum(max(0,int(catalog.get(k,{}).get("bytes") or 0)) for k in sidecars)
    return estimate(name,row,settings,geo,hardware())

