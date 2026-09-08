# fennec_ai_dj/gpt_command_interpreter.py
"""
Ultra-robust free-form → JSON intent interpreter for Fennec AI DJ
2025-04-26 • self-contained (no external txt/json files)
"""

from __future__ import annotations
import os, re, json
from typing import Dict, List, Any
from dotenv import load_dotenv
from openai import OpenAI

# ─── OpenAI set-up ──────────────────────────────────────────────────────────
load_dotenv()
client   = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
PRIMARY  = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
FALLBACK = "gpt-3.5-turbo-0125"

# ─── tiny extension maps (trim / extend as you like) ────────────────────────
MOOD_VALENCE = {"sad":("<",0.3),"dark":("<",0.25),
                "happy":(">",0.7),"uplift":(">",0.7)}
ENERGY_MAP   = {"chill":("<",0.4),"calm":("<",0.4),
                "energetic":(">",0.7),"loud":(">",0.8)}
TEMPO_MAP    = {"slow":("<",90),"fast":(">",130)}
POPULARITY   = {"popular":(">",70),"obscure":("<",40)}
GENRES       = ["rock","metal","pop","rap","hip hop","jazz","blues","edm","house",
                "techno","country","folk","r&b","soul","lofi","classical"]
LANGUAGES    = ["english","spanish","french","german","turkish","japanese","korean",
                "italian","portuguese","russian","arabic","hindi"]

ERA_RE  = r"\b(60s|70s|80s|90s|2000s|2010s)\b"
ERA_DB  = {"60s":(1960,1969),"70s":(1970,1979),"80s":(1980,1989),
           "90s":(1990,1999),"2000s":(2000,2009),"2010s":(2010,2019)}

CONTROL  = {"skip":"skip","next":"skip","pause":"pause","stop":"pause",
            "resume":"resume"}
VOL_UP   = ["louder","volume up","turn it up","increase volume"]
VOL_DOWN = ["quieter","volume down","turn it down","decrease volume"]

# ─── static system prompt & 10 few-shot examples (inline) ───────────────────
SYSTEM_PROMPT = """
You convert user chat into ONE JSON object.

If music control:
 {"intent":"control","action":"skip"}
 {"intent":"control","action":"volume","direction":"up","amount":0.1}

Otherwise:
 {"intent":"recommend","filters":[ ... ],"limit":20}

Cheat-sheet:
sad → valence<0.3     happy → valence>0.7
chill → energy<0.4    energetic → energy>0.7
slow → tempo<90       fast → tempo>130
acoustic → acousticness>0.5
instrumental → instrumentalness>0.5
genre words → {"feature":"genre","op":"="}
language words → {"feature":"language","op":"="}
60s/70s/… → year between decade
"""

FEW_SHOTS = [
 {"u":"play a sad acoustic song",
  "a":{"intent":"recommend",
       "filters":[{"feature":"valence","op":"<","value":0.3},
                  {"feature":"acousticness","op":">","value":0.5}]}},

 {"u":"volume up a bit",
  "a":{"intent":"control","action":"volume","direction":"up","amount":0.1}},

 {"u":"some 80s rock that is popular",
  "a":{"intent":"recommend",
       "filters":[{"feature":"year","op":"between","value":[1980,1989]},
                  {"feature":"genre","op":"=","value":"rock"},
                  {"feature":"popularity","op":">","value":70}]}}
]

# ─── helpers ────────────────────────────────────────────────────────────────
def _simple_control(txt:str)->Dict|None:
    low=txt.lower()
    for w,a in CONTROL.items():
        if re.fullmatch(rf".*\b{re.escape(w)}\b.*",low):
            return {"intent":"control","action":a}
    if any(p in low for p in VOL_UP):
        return {"intent":"control","action":"volume","direction":"up","amount":0.1}
    if any(p in low for p in VOL_DOWN):
        return {"intent":"control","action":"volume","direction":"down","amount":0.1}
    return None

def _call_chat(model:str, user:str)->Dict|None:
    msgs=[{"role":"system","content":SYSTEM_PROMPT}]
    for ex in FEW_SHOTS:
        msgs.append({"role":"user","content":ex["u"]})
        msgs.append({"role":"assistant","content":json.dumps(ex["a"],ensure_ascii=False)})
    msgs.append({"role":"user","content":user})
    try:
        raw=client.chat.completions.create(
              model=model,temperature=0.15,max_tokens=120,messages=msgs
        ).choices[0].message.content.strip()
        return json.loads(raw)
    except Exception as e:
        print(f"LLM({model}) fail:",e)
        return None

def _word_in(t:str, arr:list[str])->str|None:
    for w in arr:
        if re.search(rf"\b{re.escape(w)}\b",t): return w
    return None

def _heuristic(txt:str)->Dict:
    tl=txt.lower()
    f:List[Dict[str,Any]]=[]

    for w,(op,val) in {**MOOD_VALENCE,**ENERGY_MAP,**TEMPO_MAP,**POPULARITY}.items():
        if w in tl: f.append({"feature":
                              "valence" if w in MOOD_VALENCE else
                              "energy"  if w in ENERGY_MAP   else
                              "tempo"   if w in TEMPO_MAP    else
                              "popularity",
                              "op":op,"value":val}); break

    if "acoustic" in tl: f.append({"feature":"acousticness","op":">","value":0.5})
    if "instrumental" in tl: f.append({"feature":"instrumentalness","op":">","value":0.5})

    g=_word_in(tl,GENRES)
    if g: f.append({"feature":"genre","op":"=","value":g})
    lang=_word_in(tl,LANGUAGES)
    if lang: f.append({"feature":"language","op":"=","value":lang})

    m=re.search(ERA_RE,tl)
    if m: f.append({"feature":"year","op":"between","value":list(ERA_DB[m.group(1)])})

    return {"intent":"recommend","filters":f or [{"feature":"popularity","op":">","value":50}],"limit":20}

# ─── public entry-point ─────────────────────────────────────────────────────
def interpret_command(text:str)->Dict:
    ctrl=_simple_control(text)
    if ctrl:
        print("🧠 interpreted:",ctrl); return ctrl

    obj=_call_chat(PRIMARY,text) or _call_chat(FALLBACK,text)
    if obj and "intent" in obj:
        print("🧠 interpreted:",obj); return obj

    obj=_heuristic(text)
    print("🧠 interpreted (fallback):",obj)
    return obj
