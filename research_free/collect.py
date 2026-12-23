"""Every-3-hours collector (free models). Fetch Malappuram news -> write posts -> validate -> send to the Apps Script bridge
(Sheet rows + ONE prompt file + ONE email). Usage: python research_free/collect.py [--dry]"""
import datetime, difflib, json, os, random, re, sys, time
from pathlib import Path
import requests
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import llm, sources, run, allnews

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
BRIDGE_URL, BRIDGE_KEY = os.environ.get("BRIDGE_URL", ""), os.environ.get("BRIDGE_KEY", "")
def _slot_count():
    """stories per round: no practical limit (owner 25 Oct: every news published today in the district is written and posted, priority first)"""
    return 200


SET_NEWS = int(os.environ.get("SET_NEWS_COUNT", "0") or 0) or _slot_count()
MAX_MANJERI = int(os.environ.get("MAX_MANJERI", "0") or 0) or SET_NEWS     # Manjeri page: the same count per round, as far as local news exists
CAROUSEL_EVERY = int(os.environ.get("CAROUSEL_EVERY", "5"))   # 1 carousel (best story) per 5 stories, all others reel only
MAX_MALAPPURAM = int(os.environ.get("MAX_MALAPPURAM", "0") or 0) or SET_NEWS       # Malappuram page: district news, same count per round
MAX_KONDOTTY = int(os.environ.get("MAX_KONDOTTY", "0") or 0) or SET_NEWS     # Kondotty page (once live): the same count per round
ARCHIVE = HERE / "archive"
DRY = "--dry" in sys.argv
IMG_BUDGET = int(os.environ.get("IMG_BUDGET_MIN", "22")) * 60
IMG_MAX = int(os.environ.get("IMG_MAX_PER_RUN", "40"))     # credit guard: at most this many automatic images per run     # minutes spent on automatic images per send
DEADLINE = time.time() + int(os.environ.get("BUDGET_MIN", "22")) * 60
llm.DEADLINE[0] = DEADLINE

TEMPLATE = ("ONE single continuous photograph from one camera angle (not a collage, grid, strips or panels). Ultra-sharp photorealistic documentary-style news photo, tall vertical portrait (9:16 if possible, highest resolution), "
            "MAXIMUM CLARITY: 4K, tack-sharp focus across the whole frame, deep depth of field, shot like a professional full-frame camera with a 35mm lens at f/8, crisp fine detail and edges, clean noise-free image, balanced high dynamic range, natural lighting; no blur, no soft focus, no motion blur, no haze, no painterly, plastic or over-smoothed AI look. {scene} "
            "Natural colours, realistic light, sharp detail, modern news-photography look. STRICT: no text, letters, numbers, signboard writing, logos or watermarks anywhere in the image; "
            "no recognisable real person, politician or celebrity face (show people only from behind, far away or blurred); no blood, injuries or dead bodies. "
            "Keep the top-right corner and the lower third of the image visually simple (sky, road, wall, field) because Malayalam text will be placed there.")


BRIEF_SYSTEM = """You are the photo editor of a Malayalam local-news page for Malappuram district, Kerala, India. You plan the 3 photographs that illustrate ONE news story.
You get the English headline, place, category and the article text. Work in two steps and return both.

STEP 1 - "facts": read the article and list ONLY what a camera could see, copied in meaning from the article:
 what happened (the event itself), the exact place and its type (village road, NH 66 stretch, bus stand, government school, hospital, collectorate,
 police station, temple, mosque, lake, river, paddy field, market, harbour, fishing boat, house, hill road), the people by role and their number,
 vehicles, objects, animals, crops, buildings, weather, time of day. Write "unknown" for anything the article does not say. Never invent.

STEP 2 - "scenes": 3 different photographs of THIS event, each 100-150 words of plain English (a reader who sees only the
 cover must already know WHICH news it is):
 1. COVER - the main event itself: the main action exactly as the article describes it, in its real place (this is the picture people see first).
 2. WIDE establishing shot: the real place type with Malappuram / Kerala character, the event visible in it.
 3. DETAIL close-up of the one object or sign of the event that tells the story (the damaged vehicle part, the seized goods, the
    water on the road, the paddy crop, the transformer, the closed shop shutter, the handed-over documents) - no faces.
Every scene is written in THIS order: SUBJECT + ACTION of this news in the first sentence; PLACE (type and look); PEOPLE (role, number, clothes,
 what they do; from behind or far away); VEHICLES / OBJECTS (exact types from the article); TIME + LIGHT + WEATHER; CAMERA (angle, 35 mm).
 Every scene MUST contain at least THREE concrete facts from STEP 1 (place type, action, objects, numbers) - never a generic scene.
REGIONAL REALISM (always): Malappuram, Kerala town or village - lush green landscape, coconut palms, areca nut and rubber trees, laterite
 compound walls, red-tiled and concrete houses with sloping roofs, paddy fields, narrow tar roads, the new six-lane NH 66, red-and-yellow KSRTC
 buses and colourful private buses, autorickshaws, two-wheelers; men in shirts with mundu (dhoti) or trousers, women in churidar or saree,
 many with a headscarf; Kerala Police in khaki uniform; KSEB linemen; monsoon rain; Bharathapuzha river at Kuttippuram / Ponnani, Chaliyar river
 at Nilambur / Areekode / Edavanna, Ponnani harbour and fishing boats, Nilambur teak forests, Karipur airport.
CATEGORY GUIDE: accident = the vehicles after the crash on that road, police and onlookers at a distance, no injured people; death or crime =
 the place only (house exterior, police jeep, police station gate), never a body or weapon; power cut = KSEB substation / transformer / linemen /
 a dark street; rain or flood = water on that road or field, people wading; prices or market = the goods and the market stalls; protest = a crowd
 with flags or placards seen from behind; government scheme or meeting = officials at a table in a government hall, people queuing;
 school or exam = students in Kerala school uniform from behind; temple or mosque festival = the temple, mosque or church exterior, lamps,
 decorations, devotees from behind; seized goods (MDMA, ganja, liquor, hawala cash, sand) = the goods laid out on a table with police in khaki
 behind; civic problem = the problem itself (garbage heap, pothole with rain water, overflowing drain, broken street light, people waiting with
 water pots, workers fixing it).
NEVER: readable text, letters, numbers, signboards, logos, brand or company names, product labels, watermarks, a recognisable face of any real person or politician, blood, injuries,
 dead bodies, weapons pointed at people, collages or split frames. People only from behind, far away or slightly blurred.
Return ONLY JSON: {"facts": "...", "scenes": ["scene 1", "scene 2", "scene 3"]}"""

# owner 29 Oct: the news scene comes FIRST (some image models read only the start of a long prompt), the photo style after it
IMG_TEMPLATE = ("{scene} "
                "Photorealistic press photograph from Malappuram district, Kerala, India. One single continuous frame (no collage, no panels), "
                "tall vertical 9:16 composition, the main subject in the centre, shot on a full-frame camera, sharp focus across the frame, natural light, "
                "true-to-life colours, documentary photojournalism. No text, no letters, no numbers, no signboards, no logos, no watermarks, "
                "no brand names, no company logos, no product labels, no recognisable faces. Keep the lower third visually simple (road, wall, ground, sky).")


_STOP = {"the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "with", "near", "by", "from", "as", "is", "are", "was", "were", "after",
         "over", "into", "malappuram", "manjeri", "kerala", "district", "news", "says", "said", "held", "two", "three", "four"}


def _key_words(t):
    return {w for w in re.findall(r"[a-z]{4,}", (t or "").lower()) if w not in _STOP}


def scene_ok(scene, headline):
    """the scene shows THIS news: long enough and it names at least two main words of the headline (or all when the headline is short)"""
    if len((scene or "").split()) < 60:
        return False
    need = _key_words(headline)
    if not need:
        return True
    have = _key_words(scene) | {w.rstrip("s") for w in _key_words(scene)}
    return sum(1 for w in need if w in have or w.rstrip("s") in have) >= min(2, len(need))


def image_scenes(art, d):
    """detailed image prompts built from the article itself (not a generic scene). owner 29 Oct: when the COVER scene is too short or does
    not name the main things of the headline, the plan is sent back once."""
    user = f"HEADLINE: {d.get('english_headline', '')}\nPLACE: {d.get('location', '')}\nCATEGORY: {d.get('category', '')}\nARTICLE:\n{(art.get('text') or '')[:3000]}"
    best = []
    for attempt in range(2):
        try:
            data, _ = llm.ask_json(BRIEF_SYSTEM, user)
        except Exception:
            if not llm.claude_available():
                if best:
                    break
                raise
            data, _ = llm.ask_claude(BRIEF_SYSTEM, user, max_tokens=2500)
        sc = [s.strip() for s in (data.get("scenes") or []) if isinstance(s, str) and len(s.strip()) > 40][:3]
        if sc and scene_ok(sc[0], d.get("english_headline", "")):
            return sc
        best = best or sc
        user += ("\n\nYOUR COVER SCENE WAS TOO GENERIC OR TOO SHORT. Scene 1 must start with the main event of THIS headline and name its "
                 "place type, people, vehicles or objects; every scene 100-150 words.")
    return best


def bridge(action, **kw):
    r = requests.get(BRIDGE_URL, params={"action": action, "key": BRIDGE_KEY, **kw}, timeout=120)
    r.raise_for_status()
    return r.json()


# what Malappuram readers care about most (higher = picked first, so it is never missed)
# owner 11 Nov: the goal of every reel is NEW FOLLOWERS. People follow a local page for news they will need again (power / water cuts,
# road closures, holidays, health alerts, jobs, deadlines) and for news about their own place they are proud of; crime and accidents bring
# views but few follows, so they come last. Order of the queue only - see low_interest() for what is not written at all.
INTEREST = [
    (10, ("വൈദ്യുതി മുടങ്ങും", "വൈദ്യുതി മുടക്കം", "വൈദ്യുതി തടസ്സ", "വൈദ്യുതി വിതരണം തടസ്സ", "പവർകട്ട്", "ലോഡ് ഷെഡ്ഡിങ്",
          "വൈദ്യുതി നിയന്ത്രണ")),
    (9, ("മഴ", "കാലാവസ്ഥ", "വെള്ളപ്പൊക്ക", "ഉരുൾപൊട്ട", "കടലാക്രമണ", "അവധി", "സ്കൂളുകൾക്ക് അവധി", "വിദ്യാഭ്യാസ സ്ഥാപനങ്ങൾക്ക് അവധി",
         "കുടിവെള്ളം മുടങ്ങും", "ജലവിതരണം മുടങ്ങും", "ജലവിതരണം തടസ്സ", "ഗതാഗതം നിരോധി", "ഗതാഗത നിയന്ത്രണ", "വഴിതിരിച്ചു",
         "ഹർത്താൽ", "പണിമുടക്ക്", "ബസ് സമരം")),
    (9, ("ഷിഗെല്ല", "മഞ്ഞപ്പിത്ത", "നിപ", "ഡെങ്കി", "എലിപ്പനി", "കോളറ", "ഭക്ഷ്യവിഷബാധ", "പകർച്ചവ്യാധി", "ജാഗ്രതാ നിർദേശ",
         "ഹോട്ടൽ അടപ്പിച്ചു", "അടച്ചുപൂട്ടി", "പഴകിയ ഭക്ഷണം", "മിന്നൽ പരിശോധന")),
    (9, ("വില", "പച്ചക്കറി", "മത്സ്യ", "അരി", "സ്വർണവില", "ഇന്ധന", "വിപണി")),
    (8, ("തൊഴിൽ മേള", "ജോലി ഒഴിവ്", "ഒഴിവ്", "നിയമനം", "അഭിമുഖം", "പരീക്ഷ", "റിക്രൂട്ട്")),
    (7, ("സ്കൂൾ", "കോളേജ്", "വിദ്യാർഥി", "ഫലം", "സ്കോളർഷിപ്പ്", "പ്രവേശനം", "സർവകലാശാല")),
    (7, ("റേഷൻ", "പെൻഷൻ", "ക്ഷേമ", "പദ്ധതി", "സബ്സിഡി", "കളക്ടർ", "അറിയിപ്പ്", "ക്യാമ്പ്", "അദാലത്ത്", "മസ്റ്ററിങ്", "അവസാന തീയതി",
         "അപേക്ഷ ക്ഷണിച്ചു")),
    # local pride / feel-good: people send these to friends and follow "their" page
    (7, ("വൈറൽ", "ട്രെൻഡ്", "ഇൻസ്റ്റഗ്രാമിൽ", "അഭിമാനം", "റെക്കോർഡ്", "ഒന്നാം സ്ഥാനം", "ഒന്നാം റാങ്ക്", "സ്വർണ മെഡൽ", "സത്യസന്ധത",
         "തിരികെ നൽകി", "കൈത്താങ്ങ്", "സെവൻസ്", "ഫുട്ബോൾ", "ടൂറിസം", "സഞ്ചാരികൾ", "മാതൃക", "നന്മ", "സൗഹാർദ", "മതത്തിന്റെ അതിരുകൾ",
         "വാതിൽ തുറന്ന്", "കൈകോർത്ത്", "ഒരു രൂപയ്ക്ക്", "സൗജന്യ")),
    # wild animals / stray dogs near homes: a warning people pass on
    (8, ("കാട്ടാന", "പുലി", "കടുവ", "കാട്ടുപന്നി", "തെരുവുനായ", "നായയുടെ കടി", "പാമ്പ്")),
    (6, ("ബസ്", "റോഡ്", "ഗതാഗത", "ട്രെയിൻ", "പാലം", "ദേശീയപാത", "വിമാനത്താവള", "കരിപ്പൂർ")),
    (6, ("കുടിവെള്ള", "കൊതുക്", "മാലിന്യ", "ഓട", "വെള്ളം", "പനി")),
    (5, ("ഉത്സവ", "ക്ഷേത്ര", "നേർച്ച", "പെരുന്നാൾ")),
    (4, ("അപകട", "രക്ഷാപ്രവർത്തന", "തീപിടിത്ത", "മരിച്ചു")),
    (3, ("അറസ്റ്റ്", "പിടിയിൽ")),
]


def interest(art):
    t = art.get("title", "") + " " + art.get("text", "")[:600]
    head = art.get("title", "")
    best = 2
    for score, keys in INTEREST:
        for k in keys:
            if k in head:
                best = max(best, score + 1)
            elif k in t:
                best = max(best, score)
    return best


# owner 11 Nov (goal: followers): news few people watch is not written at all - it would take one of the day's few reel slots and lower the
# page's average watch time. Never for a power cut or useful / urgent news (NEVER_LOW). Off: config "selection": {"skip_low_interest": false}
LOW_EDITORIAL_URL = re.compile(r"editorial|/opinion|/columns?/|mukhaprasangam|/article-?column", re.I)
LOW_FEATURE = re.compile(r"എങ്ങനെ|ടിപ്സ്|ഗുണങ്ങൾ|ലക്ഷണങ്ങൾ|പാചക|റെസിപ്പി|രുചിയൂറും|അറിയേണ്ട(?:തെല്ലാം)?|ശ്രദ്ധിക്കേണ്ട കാര്യങ്ങൾ")
LOW_CEREMONY = re.compile(r"ഉദ്ഘാടന|ഉദ്ഘാടനം|ശിലാസ്ഥാപന|സമ്മേളന|കൺവെൻഷൻ|സെമിനാർ|ശിൽപശാല|പുരസ്കാര|അവാർഡ്|ആദരി|ആദരം|അനുമോദന|"
                          r"അനുസ്മരണ|ചരമവാർഷിക|വാർഷികാഘോഷ|ദിനാചരണ|ബോധവൽക്കരണ|ഭാരവാഹി|പ്രസിഡന്റായി|സെക്രട്ടറിയായി|"
                          r"ധർണ|പ്രതിഷേധ|നിവേദനം|ആവശ്യപ്പെട്ടു|ആരോപിച്ചു|ആരോപണം|പ്രസ്താവന|വിമർശിച്ചു|"
                          r"കോടതിയലക്ഷ്യ|ഹൈക്കോടതി|ജാമ്യാപേക്ഷ|ഹർജി|സഹകരണ സംഘ|കോ-?ഓപ്പ?റേറ്റീവ്|"
                          r"നിർദേശം സമർപ്പി|ശുപാർശ|സാധ്യതാ പഠന|ഡിപിആർ|"
                          r"യുഡിഎഫ്|എൽഡിഎഫ്|സിപിഎം|സിപിഐ|ബിജെപി|കോൺഗ്രസ്|മുസ്ലിം ലീഗ്|യൂത്ത് ലീഗ്|ഡിവൈഎഫ്ഐ|എസ്എഫ്ഐ|കെഎസ്‌?യു|എംഎസ്എഫ്")
NEVER_LOW = re.compile(r"വൈദ്യുതി|പവർ\s*കട്ട്|ലോഡ്\s*ഷെഡ്ഡി|മരിച്ചു|മരണം|മരിച്ച|അപകട|അറസ്റ്റ്|പിടിയിൽ|തീപിടിത്ത|കാണാതായ|മുങ്ങി|"
                       r"കാട്ടാന|പുലി|കടുവ|ഉരുൾപൊട്ട|വെള്ളപ്പൊക്ക|കനത്ത മഴ|അലർട്ട്|മുന്നറിയിപ്പ്|അവധി|കുടിവെള്ളം മുടങ്ങ|ജലവിതരണം|"
                       r"ഗതാഗത നിയന്ത്രണ|ഗതാഗതം നിരോധ|ഷിഗെല്ല|മഞ്ഞപ്പിത്ത|നിപ|ഡെങ്കി|എലിപ്പനി|കോളറ|ഭക്ഷ്യവിഷബാധ|തൊഴിൽ മേള|ഒഴിവ്|"
                       r"ഹർത്താൽ|പണിമുടക്ക്|ബസ് സമരം|അവസാന തീയതി")


def _selection():
    try:
        return json.loads((HERE.parent / "poster" / "config.json").read_text(encoding="utf-8")).get("selection") or {}
    except Exception:
        return {}


# owner 18 Nov: post only the kinds of reels that performed. poster/insights.py measures each topic against the page median and lists
# the weak ones in learned.json skip_topics; those are not written. Safety news (power cuts, weather alerts) is always written.
ALWAYS_TOPICS = {"power_cut", "weather", "public_alert", "gold_price", "train_service"}


def _weak_topic(title):
    try:
        import learned
        t = learned.topic(title)
        if learned.viral_like(title):      # owner 25 Nov: a story like our viral reels is written whatever its topic
            return ""
        return t if t not in ALWAYS_TOPICS and t in (learned.load().get("skip_topics") or []) else ""
    except Exception:
        return ""


def low_interest(title, url=""):
    """'' = worth writing; else why Malappuram viewers would not watch it"""
    t, u = allnews.norm(title or ""), url or ""
    if not _selection().get("skip_low_interest", True):
        return ""
    weak = _weak_topic(t)
    if weak:
        return f"'{weak}' reels perform poorly on our pages (insights)"
    if NEVER_LOW.search(t):
        return ""
    if LOW_EDITORIAL_URL.search(u):
        return "editorial / opinion, not news"
    if LOW_FEATURE.search(t) and not allnews.has_place(t):
        return "feature / tips / recipe, not a Malappuram event"
    m = LOW_CEREMONY.search(t)
    if m:
        return f"ceremony / politics / court / proposal ({m.group(0)}) - few viewers"
    return ""


def _start_at():
    """the moment automatic collecting was last started (research_free/START_AT, UTC). News published before it is never collected."""
    try:
        return datetime.datetime.fromisoformat((HERE / "START_AT").read_text().strip().replace("Z", "+00:00"))
    except Exception:
        return None


def fresh(published):
    try:
        t = datetime.datetime.fromisoformat(published)
        d = t.astimezone(IST).date()
    except Exception:
        return True
    st = _start_at()
    if st is not None and t.tzinfo is not None and t < st:
        return False      # published before the automation was started: already covered by the posted/e-mailed news
    # owner 26 Oct: news published TODAY or YESTERDAY (IST) that is not posted yet; late-evening news is no longer lost after midnight
    return (datetime.datetime.now(IST).date() - d).days < FRESH_DAYS


FRESH_DAYS = int(os.environ.get("FRESH_DAYS", "2") or 1)      # 2 = today + yesterday, 1 = today only


def _fr():
    sys.path.insert(0, str(HERE.parent / "poster"))
    import freshness
    return freshness


def is_dup(art, d, recent):
    for r in recent:
        if r.get("source") and r["source"] == art["url"]:
            return True
        if _fr().similar(r.get("headline_ml", ""), (d or {}).get("malayalam_headline", art["title"]), 0.72, r.get("researched")):
            return True
    return False


def score(n):
    """how likely readers are to open / share it: topic interest + how many outlets carry it + how fresh it is"""
    s = interest({"title": n.get("title", ""), "text": n.get("snippet", "")})
    m = n.get("mentions", 1)
    s += 2 if m >= 3 else (1 if m == 2 else 0)
    try:
        import learned
        # topics our own Instagram insights show people watch / like / share. x4 (owner 18 Nov 'post viral reels'): the measured
        # weight (-0.5 .. +1.5) must outweigh the hand-made INTEREST order, where crime (3-4) and accidents (4-5) sat below school news (7)
        s += 4 * learned.boost(n.get("title", ""))
    except Exception:
        pass
    try:
        age_h = (datetime.datetime.now(IST) - datetime.datetime.fromisoformat(n["published"])).total_seconds() / 3600
        s += 1 if age_h < 6 else 0
    except Exception:
        pass
    return s


# collect / write split (owner 26 Oct): the 4-hourly round only COLLECTS and queues every eligible news by priority;
# the writer round (every 20 min) takes the queue in priority order, writes the story, and the posting job posts it at once.
MODE = os.environ.get("COLLECT_MODE", "both")      # collect | write | both
QUEUE = ARCHIVE / "queue.json"
QFIELDS = ("key", "url", "title", "source", "published", "via", "query", "snippet", "outlets", "alts", "mentions", "area", "score", "queued_at", "verified")


def load_queue():
    """news collected earlier and not written yet (kept 2 days; the freshness check still applies when it is written)"""
    try:
        q = json.loads(QUEUE.read_text(encoding="utf-8"))
    except Exception:
        return []
    cut = (datetime.datetime.now(IST) - datetime.timedelta(days=2)).isoformat()
    return [dict(x, outlets=list(x.get("outlets") or []), alts=list(x.get("alts") or [x["url"]])) for x in q if x.get("queued_at", "") >= cut]


def save_queue(items):
    now = datetime.datetime.now(IST).isoformat()
    out, seen = [], set()
    for n in sorted(items, key=lambda x: (not x.get("verified"), -x.get("score", 0))):
        if n["key"] in seen or n.get("manual"):
            continue
        seen.add(n["key"])
        out.append({k: (n.get(k) if k != "queued_at" else n.get("queued_at") or now) for k in QFIELDS})
    ARCHIVE.mkdir(exist_ok=True)
    QUEUE.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return len(out)


# words papers use for the same thing (one is replaced by the other before headlines are compared)
SAME_WORDS = {"ജില്ലാ കളക്ടർ": "കളക്ടർ", "കലക്ടർ": "കളക്ടർ", "പൊലീസ്": "പോലീസ്", "മരണപ്പെട്ടു": "മരിച്ചു", "മരണമടഞ്ഞു": "മരിച്ചു",
              "അന്തരിച്ചു": "മരിച്ചു", "ആശുപത്രിയിൽ": "ആശുപത്രി", "പിടികൂടി": "അറസ്റ്റ്", "പിടിയിൽ": "അറസ്റ്റ്", "റാലി": "ജാഥ"}


def _stems(t):
    try:
        t = allnews.norm(t)
    except Exception:
        t = t or ""
    for a, b in SAME_WORDS.items():
        t = t.replace(a, b)
    return {w[:4] for w in re.findall(r"[\u0D00-\u0D7F]{4,}", t)}


def same_news(a, b, filed=None, days=3):
    """the same event in different words (കലക്ടറുടെ വസതിയുടെ മതിൽ ഇടിഞ്ഞു ~ കളക്ടർ ബംഗ്ലാവിന്റെ മതിൽ തകർന്നു): shared word stems.
    Two shared words in short headlines matched old, other news: at least 3 shared stems, and only against stories filed in the last `days` days"""
    x, y = _stems(a), _stems(b)
    if len(x) < 3 or len(y) < 3 or _fr().different_numbers(a, b) or _fr().different_power_cut(a, b):
        return False
    f = _fr().pub_date(filed) if filed else None
    if f and (datetime.datetime.now(_fr().IST).date() - f).days > days:
        return False
    shared = len(x & y)
    return shared >= 3 and shared / min(len(x), len(y)) >= 0.5


_EVENT_DF = {}


def same_event_filed(art, recent, days=1):
    """story id of a story filed in the last `days` day(s) that reports the same event as this article (shared rare word stems of
    the article text and that story's reel script), else ''. The same event from another outlet under another headline (the headlines
    differ by one number) is not written again."""
    fr = _fr()
    scripts = [r.get("reel_script") or "" for r in recent if r.get("reel_script")]
    if not scripts:
        return ""
    key = len(scripts)
    if key not in _EVENT_DF:
        _EVENT_DF.clear()
        _EVENT_DF[key] = fr.event_df(scripts)
    df = _EVENT_DF[key]
    mine = fr.pub_date(art.get("published")) or datetime.datetime.now(fr.IST).date()
    text = (art.get("title") or "") + " " + (art.get("text") or "")[:2500]
    for r in recent:
        s = r.get("reel_script") or ""
        if not s:
            continue
        od = fr.pub_date(r.get("researched")) or fr.pub_date(r.get("published"))
        if od and abs((mine - od).days) > days:
            continue
        if fr.same_event(s, text, df):
            return r.get("story_id") or "a filed story"
    return ""


def open_article(n):
    """resolved link + article (title, date, text) of a news item; raises when it cannot be opened"""
    links = [u for u in [n["url"]] + n.get("alts", []) if u]
    links = list(dict.fromkeys([u for u in links if "news.google.com" not in u] + links))      # a direct publisher link first
    url, last = None, None
    for u in links[:4]:
        try:
            url = allnews.resolve(u)
            break
        except Exception as e:
            last = e
    if url is None:
        raise last or RuntimeError("no link")
    art = allnews.article_any(url)
    art["url"] = url
    for k in ("text", "title"):      # old chillu spellings and zero-width marks -> one spelling
        if art.get(k):
            art[k] = allnews.norm(art[k])
    art["title"] = art.get("title") or n["title"]
    art["published"] = art.get("published") or n["published"]
    art["manual"] = bool(n.get("manual"))      # file_story() skips the district check for a link given by hand
    return art


def local_score(n, text=""):
    """priority: real local news first (Manjeri / Kondotty, a district place in the headline), then topic interest, outlets and freshness"""
    s = score(n)
    if n.get("area") in ("R", "K"):
        s += 4
    if allnews.has_place(n.get("title", "")):
        s += 3
    elif allnews.has_place(text[:600]):
        s += 1
    return round(s, 2)


def recheck_once(st, url):
    """stories on a paper's own Malappuram page, and 'duplicates' found by the old letter-only match, are checked once more.
    The old verdict is removed, so the writer (a separate run) does not skip the item as 'checked earlier'; a new check sets a new one.
    True when this item gets its second check now (st is changed in place)."""
    if st.get("r27b") or not ((st.get("s") == "notdistrict" and allnews.url_district(url) == allnews.DISTRICT_KEY) or st.get("s") == "dup"):
        return False
    st["r27b"] = 1
    st.pop("s", None)
    return True


def verify_candidates(items, state, log):
    """collect round: open every candidate now, keep only real Malappuram-district news of today / yesterday, merge the same event
    reported by several outlets. The queue then holds only news that will really be written (no time lost on other districts)."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [n for n in items if not n.get("verified")]

    def check(n):
        try:
            return n, open_article(n), None
        except Exception as e:
            return n, None, e
    kept = {"ok": 0, "old": 0, "notdistrict": 0, "notext": 0, "open": 0}
    results = []
    with ThreadPoolExecutor(max_workers=int(os.environ.get("VERIFY_WORKERS", "4"))) as ex:
        results = list(ex.map(check, todo))
    again = [n for n, art, err in results if err is not None]
    if again:      # second try, two at a time, after a pause (Google's link decoder limits bursts)
        time.sleep(20)
        with ThreadPoolExecutor(max_workers=2) as ex:
            second = {id(n): (n, a, e) for n, a, e in ex.map(check, again)}
        results = [second.get(id(n), (n, a, e)) if e is not None else (n, a, e) for n, a, e in results]
    if True:
        for n, art, err in results:
            stt = state.setdefault(n["key"], {"n": 0})
            stt["t"] = datetime.datetime.now(IST).isoformat()
            if err is not None:
                n["status"] = f"could not open the article: {str(err)[:60]}"      # stays in the queue, tried again later
                stt["n"] = stt.get("n", 0) + 1
                kept["open"] += 1
                continue
            if len(art["text"]) < 20 or len(body_words(art)) < HEADLINE_ONLY_MIN:      # empty page, or only the headline
                n["status"], stt["s"] = "article has no text beyond its headline", "notext"; kept["notext"] += 1
                continue
            if not malayalam_source(art) and not n.get("manual"):      # Malayalam sources only
                n["status"], stt["s"] = "not a Malayalam-language article", "notext"; kept["notext"] += 1
                continue
            if not fresh(art["published"]) and not n.get("manual"):
                n["status"], stt["s"] = "old", "old"; kept["old"] += 1
                continue
            # ONLY Malappuram-district news - a district place in the headline or in the opening lines (not just a sidebar or a
            # long list of districts), and a headline that names no other district / town and is not state-wide
            if (not allnews.local_ok(art["url"], art["title"]) or not allnews.local_ok(art["url"], n.get("title", "") or art["title"])
                    or not (allnews.has_place(art["title"]) or allnews.has_place(art["text"][:300]) or allnews.url_district(art["url"]) == allnews.DISTRICT_KEY
                            or allnews.kerala_power_alert(art["title"], art["text"]))
                    or allnews.outside_district(art["title"])):      # a story on the paper's own Malappuram page is Malappuram news even when it names no town
                n["status"], stt["s"] = "not Malappuram district news (article names no Malappuram place)", "notdistrict"; kept["notdistrict"] += 1
                continue
            n.update(url=art["url"], title=art["title"], published=art["published"], verified=True)
            n["area"] = allnews.area_of_story(art["title"], art["text"])
            n["score"] = local_score(n, art["text"])
            kept["ok"] += 1
    # the same event from several outlets = one item (the highest priority one; the outlets add to its priority)
    good = sorted([n for n in items if n.get("verified") and str(n["status"]).startswith("collected")], key=lambda x: -x["score"])
    merged = []
    for n in good:
        twin = next((m for m in merged if difflib.SequenceMatcher(None, m["title"], n["title"]).ratio() > 0.6), None)
        if twin:
            n["status"] = "duplicate of a queued news"
            twin["alts"] = list(dict.fromkeys(twin.get("alts", []) + [n["url"]] + n.get("alts", [])))
            twin["mentions"] = twin.get("mentions", 1) + 1
        else:
            merged.append(n)
    log.append(f"checked at collection: {kept['ok']} real local news, {len(good) - len(merged)} duplicates merged, {kept['old']} old, "
               f"{kept['notdistrict']} other district / state-wide, {kept['notext']} empty, {kept['open']} could not be opened (tried again later)")


def mark_run(kind):
    """research_free/archive/last_run.json: when the last collect / write round ran (the posting check restarts an overdue one)"""
    if DRY:
        return
    f = ARCHIVE / "last_run.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d[kind] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    ARCHIVE.mkdir(exist_ok=True)
    f.write_text(json.dumps(d), encoding="utf-8")


def load_state():
    try:
        st = json.loads((ARCHIVE / "state.json").read_text(encoding="utf-8"))
    except Exception:
        st = {}
    cut = (datetime.datetime.now(IST) - datetime.timedelta(days=5)).isoformat()
    return {k: v for k, v in st.items() if v.get("t", "") >= cut}


def save_state(st):
    ARCHIVE.mkdir(exist_ok=True)
    (ARCHIVE / "state.json").write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


PRIORITY_ONLY = [False]


def assign_carousel(group):
    """reels carry the reach; a carousel only for the most promising story in every CAROUSEL_EVERY per area (High importance always gets one)"""
    for a in ("R", "N", "K"):
        grp = sorted([x for x in group if x.get("_area") == a], key=lambda x: -x["_score"])
        top = max(1, -(-len(grp) // CAROUSEL_EVERY)) if grp else 0
        for i, x in enumerate(grp):
            x["slides_spec"]["carousel"] = (i < top or str(x.get("importance", "")).strip() == "High") and os.environ.get("CAROUSEL_ON", "0") == "1"      # reels only for now


STYLE = ""      # the full photo style is in IMG_TEMPLATE (the old square / "dramatic golden hour" prefix fought the 9:16 news-photo template)


def _upload_image(data):
    cloud, preset = os.environ.get("CLOUDINARY_CLOUD"), os.environ.get("CLOUDINARY_PRESET")
    if not cloud or not preset:
        raise RuntimeError("Cloudinary secrets missing")
    r = requests.post(f"https://api.cloudinary.com/v1_1/{cloud}/image/upload", data={"upload_preset": preset, "folder": "news360"},
                      files={"file": ("img.jpg", data)}, timeout=300)
    r.raise_for_status()
    return r.json()["secure_url"]


_RECENT_IMG = []
IMG_DOWN = [False]
IMG_SPENT = [0.0]      # seconds spent on images in this run (stories are now sent one by one)


def reuse_images(st, need):
    """earlier posted stories' pictures that fit this news: same category and place first, then same category (partial match).
    Returns `need` picture URLs, or [] when nothing suitable exists."""
    if os.environ.get("REUSE_IMAGES", "0") != "1":      # owner 25 Oct: never reuse earlier pictures, always make fresh ones
        return []
    if not _RECENT_IMG:
        try:
            _RECENT_IMG.extend(bridge("recent").get("rows", []))
        except Exception as e:
            print("recent pictures not available:", str(e)[:120]); _RECENT_IMG.append({})
    cat, loc = (st.get("category") or "").strip(), (st.get("location") or "").strip()
    best, best_score = None, 0
    for r in _RECENT_IMG:
        if not r.get("story_id") or not str(r.get("post_status", "")).lower().startswith(("posted", "partly")):
            continue
        try:
            imgs = json.loads(r.get("images") or "[]")
        except Exception:
            continue
        if len(imgs) < need or "NOIMAGE" in str(imgs):
            continue
        score = (2 if cat and r.get("category") == cat else 0) + (2 if loc and loc.split(",")[0].strip() and loc.split(",")[0].strip() in str(r.get("location", "")) else 0)
        if score >= 2 and score > best_score:
            best, best_score = imgs, score
    return list(best[:need]) if best else []


def make_images(group, log=None):
    """AUTO images: every scene prompt -> NVIDIA image API -> Cloudinary. A story gets story["images"] only when ALL its images were made;
    the bridge then queues it for posting at once and leaves it out of the images-needed email. Any failure -> the e-mail flow as before."""
    if os.environ.get("AUTO_IMAGES", "0") != "1" or not (os.environ.get("FAL_KEY") or os.environ.get("NVIDIA_API_KEY") or os.environ.get("CLOUDFLARE_API_TOKEN")) or DRY:
        return
    try:
        import imagegen
    except Exception as e:
        print("imagegen import failed:", e)
        return
    from concurrent.futures import ThreadPoolExecutor
    t0 = time.time()
    for st in group:
        if time.time() - t0 > IMG_BUDGET or IMG_SPENT[0] > IMG_BUDGET:
            st["auto_images"] = True
            msg = "image budget used up: the remaining stories get their images in the posting job"
            print(msg); log is not None and log.append(msg)
            break
        prompts = [p.strip() for p in str(st.get("prompts", "")).split("\n---\n") if p.strip()]
        if not prompts:
            continue
        if IMG_DOWN[0]:
            st["auto_images"] = True
            continue
        sid = st.get("english_headline", "")[:40]
        if IMG_MAX and sum(imagegen.USED.values()) + len(prompts) > IMG_MAX:
            st["auto_images"] = True
            msg = f"image cap {IMG_MAX} per run reached (credit guard): the remaining stories get their images in the posting job"
            print(msg); log is not None and log.append(msg)
            break
        reused = reuse_images(st, len(prompts))
        if reused:
            st["images"] = reused
            print(f"earlier pictures reused for '{sid}'")
            if log is not None:
                log.append(f"earlier picture reused for '{sid}' (matching news)")
            continue
        try:
            def one(ip):
                i, pr = ip
                data = None
                for k in range(2):      # a picture that does not show this news is made once more with another seed
                    data = imagegen.generate((STYLE + pr)[:1800], seed=random.randint(1, 10**6), cheap=i > 0)      # cover: dev; scenes 2-3: schnell
                    if imagegen.matches(data, st.get("english_headline", "")):
                        break
                return _upload_image(data)
            # credit guard: the first image is made alone; if it fails, the rest of this story is NOT attempted (no credits wasted on half a story)
            first = one((0, prompts[0]))
            rest = []
            if len(prompts) > 1:
                with ThreadPoolExecutor(max_workers=2) as ex:
                    rest = list(ex.map(one, list(enumerate(prompts))[1:]))
            urls = [first] + rest
            st["images"] = urls
            print(f"images made: {len(urls)} for '{sid}'")
        except Exception as e:
            print(f"images NOT made for '{sid}': {str(e)[:200]}")
            st["auto_images"] = True      # the bridge queues it as "Auto images": the posting job tries the image models again within minutes
            if log is not None:
                log.append(f"auto images failed for '{sid}': {str(e)[:120]} -> images-needed email")
            # last check: earlier pictures again (a partial match is accepted); otherwise this story waits for the owner's e-mail
            again = reuse_images(st, len(prompts))
            if again:
                st["images"] = again
                if log is not None:
                    log.append(f"earlier picture reused (second check) for '{sid}'")
                continue
            if "all image models failed" in str(e):
                IMG_DOWN[0] = True      # no image model works right now (credits/limit): the next stories go straight to the posting job's retry
                break
    IMG_SPENT[0] += time.time() - t0
    if log is not None:
        log.append(f"auto images: {sum(1 for x in group if x.get('images'))} of {len(group)} stories ({imagegen.USED})")


def pending_ids(max_hours=2):
    """stories of earlier rounds still waiting for the owner's images (not older than a day): they are listed again in this round's e-mail"""
    if not BRIDGE_URL or DRY:
        return []
    try:
        rows = bridge("recent").get("rows", [])
    except Exception as e:
        print("pending list not available:", e)
        return []
    out, now = [], datetime.datetime.now(IST)
    TODAY[0] = 0
    mon = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    for r in rows:
        m = re.search(r"(\d{1,2}) (\w{3}) (\d{4}), (\d{1,2}):(\d{2})", str(r.get("researched", "")))
        if not m or m.group(2).lower() not in mon:
            continue
        t = datetime.datetime(int(m.group(3)), mon.index(m.group(2).lower()) + 1, int(m.group(1)), int(m.group(4)), int(m.group(5)), tzinfo=IST)
        if t.date() == now.date() and not str(r.get("post_status", "")).lower().startswith("skipped"):
            TODAY[0] += 1          # stories written today (each one is one reel per page it goes to)
        if str(r.get("post_status", "")).strip() != "Awaiting images":
            continue
        if (now - t).total_seconds() <= max_hours * 3600:
            out.append(r["story_id"])
    return out


REOFFER = []
TODAY = [0]
DAILY_CAP = int(os.environ.get("DAILY_CAP", "1000"))      # owner: after 40 posts in a day only the main / important news is written and posted


def send_batch(group, log=None, images=True):
    """write these stories to the Sheet (stories without all images: "Auto images" = the posting job makes them, or the images-needed e-mail);
    returns True when the bridge accepted them. Retried, because a story that is not saved here is lost."""
    if not group or not BRIDGE_URL or DRY:
        return False
    assign_carousel(group)
    if images:
        make_images(group, log)           # AI image API; stories whose images could not all be made are marked auto_images
    if os.environ.get("AUTO_IMAGES", "0") == "1":
        for x in group:
            if not x.get("images"):
                x["auto_images"] = True
    clean = [{k: v for k, v in x.items() if not k.startswith("_")} for x in group]
    last = None
    for k in range(3):
        try:
            r = requests.post(BRIDGE_URL, params={"key": BRIDGE_KEY}, data=json.dumps({"action": "addStories", "stories": clean, "reoffer_ids": REOFFER}), timeout=180)
            print("bridge:", r.status_code, r.text[:300])
            r.raise_for_status()
            if not r.json().get("ok"):
                raise RuntimeError(r.text[:200])
            REOFFER[:] = []      # earlier stories still waiting for images are listed once per round, not with every story
            return True
        except Exception as e:
            last = e
            time.sleep(10 * (k + 1))
    try:
        raise last
    except Exception as e:
        print("bridge failed:", e)
        if log is not None:
            log.append(f"addStories failed: {e}")
        return False


_LAST_TRIGGER = [0.0]


def trigger_workflow(name, inputs=None, log=None):
    """start another workflow now (GitHub's own schedule is often late or skipped); never fails the run"""
    tok, repo = os.environ.get("GH_TOKEN"), os.environ.get("GH_REPO")
    if not tok or not repo or DRY:
        return False
    try:
        r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/{name}/dispatches", timeout=30,
                          headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"},
                          json={"ref": "main", "inputs": inputs or {}})
        msg = f"{name} started" if r.status_code == 204 else f"{name} not started ({r.status_code} {r.text[:80]})"
    except Exception as e:
        msg = f"{name} not started ({str(e)[:80]})"
    print(msg, flush=True)
    if log is not None:
        log.append(msg)
    return msg.endswith("started")


def trigger_posting(log=None):
    """start the posting workflow now (a story with pictures was just saved) instead of waiting for its schedule; at most every 8 minutes.
    Never fails the run: without a token the normal schedule posts it."""
    tok, repo = os.environ.get("GH_TOKEN"), os.environ.get("GH_REPO")
    if not tok or not repo or DRY or time.time() - _LAST_TRIGGER[0] < 480:
        return
    try:
        r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/post.yml/dispatches", timeout=30,
                          headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"},
                          json={"ref": "main", "inputs": {"dry_run": "false", "prebuild": "false"}})
        _LAST_TRIGGER[0] = time.time()
        msg = "posting job started at once" if r.status_code == 204 else f"posting job not started ({r.status_code}): the schedule posts it"
    except Exception as e:
        msg = f"posting job not started ({str(e)[:80]}): the schedule posts it"
    print(msg, flush=True)
    if log is not None:
        log.append(msg)


def body_words(art):
    """words of the article BEYOND its headline. A page that is only a headline
    (breaking-news stub, video page) gives the writer nothing to report, so it invents details."""
    W = r"[\w\u0D00-\u0D7F\u200c\u200d]+"      # \w alone splits Malayalam words at every vowel sign / virama
    title = set(re.findall(W, (art.get("title") or "").lower()))
    return [w for w in re.findall(W, (art.get("text") or "").lower()) if w not in title and len(w) > 1]


def malayalam_source(art):
    """news is taken ONLY from Malayalam-language articles (owner rule carried over from the Namakkal pages: English pages gave the worst
    reels - the writer's translation was garbled and the facts could not be checked against the article)."""
    t = (art.get("text") or "") + " " + (art.get("title") or "")
    ml = len(re.findall(r"[\u0D00-\u0D7F]", t))
    en = len(re.findall(r"[A-Za-z]", t))
    return ml >= max(40, en)          # mostly Malayalam letters


HEADLINE_ONLY_MIN = 12      # fewer new words than this after the headline = nothing to report (a 2-line police brief has ~20)


def file_story(art, res, errors_log, recent, scenes=None):
    """quality gate for one written story; returns the story dict, or (None, reason)"""
    if isinstance(res, Exception):
        return None, f"all free models failed: {str(res)[:80]}"
    try:
        d, model, errors, att = res
        d["scenes"], d["malayalam_headline"]
    except Exception as e:
        return None, f"bad draft: {e}"
    HARD = ("not grounded", "numbers not found", "fact-check", "source/outlet", "not a JSON", "missing key")
    # owner 25 Oct: a draft is NOT rejected for length, word count or validator problems. It is rewritten by the models (free, then Claude),
    # and whatever is left goes out with the problems written in its verification note for the owner to see.
    hard = list(errors)
    # a draft whose words mostly do NOT come from a Malayalam article is made up -> never filed (fake news rule).
    # Only for Malayalam articles: an English article has no Malayalam words to compare with, so the check would always fail there.
    if not art.get("manual"):
        try:
            why = allnews.written_elsewhere(d.get("malayalam_headline") or "", d.get("reel_script") or "")
        except Exception:
            why = ""
        if why:      # another district's news written for Malappuram 360
            return None, why
    m_ = next((re.search(r"not grounded: only (\d+)%", e) for e in errors if "not grounded: only" in e), None)
    ml_words = len(re.findall(r"[\u0D00-\u0D7F]{4,}", art.get("text") or ""))
    if m_ and int(m_.group(1)) < 50 and ml_words >= 60:
        return None, f"not news: draft not grounded in the article (only {m_.group(1)}% of its words come from it) - likely made up"
    try:
        sys.path.insert(0, str(HERE.parent / "poster"))
        import freshness
        why = freshness.stale_reason(d.get("malayalam_headline", ""), d.get("english_headline", ""), d.get("category", ""), art.get("published", ""))
        if why:
            return None, "stale: " + why
        spec_ = d.get("slides_spec") if isinstance(d.get("slides_spec"), dict) else {}
        why = freshness.no_news(" ".join([d.get("malayalam_headline", ""), str(spec_.get("hl1", "")), str(spec_.get("hl2", ""))]),
                                d.get("reel_script", ""), d.get("instagram_caption", "") or d.get("caption", ""))
        if why:      # a draft that only says "the article has no details" is not news
            return None, why
        why = freshness.old_event(d.get("malayalam_headline", "") + " " + d.get("reel_script", ""))
        if why:      # an old event re-told in a new article
            return None, why
        for k_ in ("reel_script", "caption"):      # a real story keeps its facts; only the "not in the article" sentences go
            if d.get(k_):
                d[k_] = freshness.strip_no_news(d[k_])
        import verify as verify_
        for k_ in ("malayalam_headline", "reel_script", "caption", "location", "slides_spec"):      # other-script letters -> Malayalam
            if d.get(k_):
                d[k_] = verify_.clean_obj(d[k_])
    except ImportError:
        pass
    if is_dup(art, d, recent):
        return None, "duplicate after write"
    if isinstance(d.get("slides_spec"), dict):
        d["slides_spec"]["v"] = 3          # the poster only reads format v3
    if not scenes:
        try:
            scenes = image_scenes(art, d)
        except Exception as e:
            print("image brief failed, using the writer's scenes:", str(e)[:120], flush=True)
            scenes = d["scenes"]
    prompts = "\n---\n".join(IMG_TEMPLATE.format(scene=s.strip()) for s in scenes)
    ver = f"FREE-MODEL DRAFT ({model}) - not checked by Claude yet" + (f"; validator problems: {'; '.join(errors)}" if errors else "")
    return {"malayalam_headline": d["malayalam_headline"], "english_headline": d["english_headline"], "category": d["category"], "location": d["location"],
            "importance": d["importance"], "scope": d.get("scope", ""), "post_to": d["post_to"], "slides_spec": d["slides_spec"], "reel_script": d["reel_script"],
            "caption": d["caption"], "prompts": prompts, "source": art["url"], "published": art["published"], "verification": ver,
            "note": f"free-model draft {model}, {att} attempt(s), {len(errors)} validator problem(s)",
            "post_time": "right after your reply, same day"}, ""


DISTRICT_WIDE_WORDS = ("കളക്ടർ", "ജില്ലാ ഭരണകൂട", "ജില്ലാ കളക്ടർ", "തൊഴിൽ മേള", "ജോലി ഒഴിവ്", "നിയമനം", "അപേക്ഷ ക്ഷണിച്ചു", "അപേക്ഷിക്കാം",
                       "ക്യാമ്പ്", "അദാലത്ത്", "റേഷൻ", "പെൻഷൻ", "ജില്ലയിലെ എല്ലാ", "ജില്ലയിൽ മുഴുവൻ", "ജില്ലയിലുടനീളം", "വോട്ടർ പട്ടിക",
                       "സ്കോളർഷിപ്പ്", "വിദ്യാഭ്യാസ വായ്പ", "പൊതുപരീക്ഷ", "ജില്ലാതല", "വിദ്യാഭ്യാസ സ്ഥാപനങ്ങൾക്ക് അവധി", "സ്കൂളുകൾക്ക് അവധി")
LOCAL_EVENT = ("അപകട", "കൊല", "മോഷണ", "അറസ്റ്റ്", "പിടിയിൽ", "ആത്മഹത്യ", "മരിച്ചു", "തീപിടിത്ത")


def district_wide(story):
    """news that people in the whole district need (not one village's event): posted on Malappuram 360 with Manjeri 360 as collaborator"""
    head = allnews.norm(" ".join(str(story.get(k, "")) for k in ("malayalam_headline", "category")))
    if any(w in head for w in LOCAL_EVENT):
        return False
    if str(story.get("scope", "")).strip().lower().startswith("district"):
        return True
    return any(w in head for w in DISTRICT_WIDE_WORDS)


def instagram_recent(log=None):
    """headlines of what both Instagram pages ALREADY show (last 50 posts each), as sheet-like rows, so nothing already posted is written or posted again"""
    rows = []
    try:
        sys.path.insert(0, str(HERE.parent / "poster"))
        import post
        for page in ("manjeri", "malappuram") + (("kondotty",) if allnews.kondotty_live() else ()):
            try:
                tok = post.bridge_get("token", page=page)["token"]
                uid, _ = post.ig_account(tok)
                for m in post.ig("GET", f"{uid}/media", tok, fields="caption,timestamp", limit=50).get("data", []):
                    head = re.sub(r"^[^\w]+", "", (m.get("caption") or "").strip().split("\n")[0]).strip()
                    if head:
                        rows.append({"story_id": "IG-" + page, "headline_ml": head, "headline_en": "", "researched": m.get("timestamp"), "source": "", "post_status": "posted"})
            except Exception as e:
                if log is not None:
                    log.append(f"instagram check {page} failed: {str(e)[:120]}")
    except Exception as e:
        if log is not None:
            log.append(f"instagram check unavailable: {str(e)[:120]}")
    if log is not None:
        log.append(f"instagram check: {len(rows)} recent posts read from all pages")
    return rows


def main():
    if MODE == "write" and not load_queue() and not os.environ.get("MANUAL_URL", "").strip():
        print("write round: the queue is empty - nothing to write until the next collection")
        mark_run("write")
        return
    recent = []
    if BRIDGE_URL:
        rr = bridge("recent")
        if rr.get("ok"):
            recent = rr["rows"]
        elif DRY:
            print("bridge 'recent' not available yet (Apps Script not updated):", rr)
        else:
            raise SystemExit(f"bridge 'recent' failed: {rr}")
    seen_src = {r.get("source") for r in recent}
    ig_log = []
    if BRIDGE_URL and not DRY:
        recent += instagram_recent(ig_log)
    today = datetime.datetime.now(IST).strftime("%A %d %B %Y")
    out, log = [], []
    state = load_state()
    REOFFER[:] = pending_ids()
    log.append(f"earlier stories still waiting for images: {REOFFER}")
    log += ig_log
    if MODE == "write":
        news = [n for n in load_queue() if n.get("verified") and allnews.local_ok(n["url"], n.get("title", ""))]
        log.append(f"write round: {len(news)} news waiting in the queue (written in priority order)")
    else:
        news = allnews.collect(log)                               # EVERY item from every source
        have = {n["key"] for n in news}
        news += [q for q in load_queue() if q["key"] not in have]      # earlier collected, not written yet: stays in the queue
    for n in news:
        n["score"] = score(n)
        n["status"] = "collected"
        n["story"] = ""
    for r in recent:   # already posted/filed earlier: never write them twice
        for n in news:
            if r.get("source") and (r["source"] == n["url"] or r["source"] in n["alts"]):
                n["status"] = "already filed"
            elif n["title"] and _fr().similar(r.get("headline_ml", ""), n["title"], 0.6, r.get("researched")):
                n["status"] = "already filed"
    for n in news:
        st = state.get(n["key"], {})
        if not recheck_once(st, n.get("url", "")) and (st.get("s") in ("filed", "dup", "notext", "old", "notdistrict") or st.get("n", 0) >= 10):
            n["status"] = n["status"] if n["status"] != "collected" else "checked earlier: " + st.get("s", "failed")
    manual_links = [u.strip() for u in re.split(r"[\s,]+", os.environ.get("MANUAL_URL", "")) if u.strip().startswith("http")]
    for mu in manual_links:     # owner 26 Oct: links given by hand are written whatever their date; still skipped if already filed or no article text
        news.insert(0, {"key": mu, "url": mu, "title": "", "source": "manual", "published": "", "via": "district-list",
                        "query": "manual", "snippet": "", "outlets": ["manual link"], "alts": [mu], "mentions": 3,
                        "area": "N", "score": 999, "status": "collected", "story": "", "manual": True})
        log.append(f"manual link added: {mu}")
    queues = {"R": [], "N": [], "K": []}
    rechecks = 0
    for n in sorted(news, key=lambda x: -x["score"]):
        if n["status"] == "collected" and (allnews.other_district(n["title"]) or (n["area"] == "N" and allnews.outside_district(n["title"], n.get("via", "")))):
            n["status"] = "not Malappuram district news (state-wide / other district)"
            continue
        lowi = low_interest(n["title"], n.get("url", "")) if n["status"] == "collected" and not n.get("manual") else ""
        if lowi:      # owner 11 Nov: only news that brings followers is written
            n["status"] = "not written: " + lowi
            continue
        if n["status"] == "collected" and fresh(n["published"]):
            queues[n["area"]].append(n)
        elif n["status"] == "collected" and n.get("via") in ("district-list", "listing") and rechecks < 60:
            # a district page item has no feed date: open the article and use ITS date (checked when opened)
            rechecks += 1
            queues[n["area"]].append(n)
        elif n["status"] == "collected":
            n["status"] = "old"
    for a_ in ("R", "N", "K"):      # links given by hand go first, before any time is used up
        queues[a_] = [q for q in queues[a_] if q.get("manual")] + [q for q in queues[a_] if not q.get("manual")]
    if os.environ.get("TOWN_NEAR", "0") == "1" and not PRIORITY_ONLY[0] and len(queues["R"]) < MAX_MANJERI:
        # off by default (only real Manjeri news goes to Manjeri 360; all other district news to Malappuram 360)
        have = {q["key"] for q in queues["R"]}
        near = [q for q in queues["N"] if q["key"] not in have and any(f in allnews.norm(q["title"]) for w in allnews.TOWN_NEAR for f in allnews._forms(w))]
        queues["R"] += near[:MAX_MANJERI - len(queues["R"])]
        log.append(f"Manjeri short of news: {len(near[:MAX_MANJERI])} items from nearby places added to its list")
    from collections import Counter
    log.append("candidate filter: " + ", ".join(f"{k.split(':')[0][:40]}={v}" for k, v in Counter(n["status"] for n in news).most_common()))
    log.append(f"to write: {len(queues['R'])} Manjeri + {len(queues['K'])} Kondotty + {len(queues['N'])} other district candidates "
               f"(max {MAX_MANJERI} + {MAX_KONDOTTY} + {MAX_MALAPPURAM} stories)")
    target, done, tried = {"R": MAX_MANJERI, "N": MAX_MALAPPURAM, "K": MAX_KONDOTTY}, {"R": 0, "N": 0, "K": 0}, {"R": 0, "N": 0, "K": 0}
    if TODAY[0] >= DAILY_CAP:
        log.append(f"daily cap: {TODAY[0]} stories already written today (cap {DAILY_CAP}) - only main / important news is written now")
    if os.environ.get("WRITE_STORIES", "1") == "0" or TODAY[0] >= DAILY_CAP:      # archive-only round: collect and store everything, write nothing, send no email
        # priority scan: only a really urgent local story (accident / death / fire / blast / murder / flood / power shutdown, or reported by 3+
        # outlets) is written between the three normal rounds; if the writer rates it High it is filed and its images-needed email goes at once
        PRIO = ("മരിച്ചു", "മരണം", "അപകട", "സ്ഫോടന", "കൊല", "തീപിടിത്ത", "വൈദ്യുതി മുടങ്ങും", "വൈദ്യുതി മുടക്കം", "വെള്ളപ്പൊക്ക", "ഉരുൾപൊട്ട", "ആത്മഹത്യ", "അറസ്റ്റ്")
        target = {"R": 1, "N": 2, "K": 1}
        for a_ in ("R", "N", "K"):
            queues[a_] = [q for q in queues[a_] if q["mentions"] >= 3 or any(w in q["title"] for w in PRIO)][:4]
        PRIORITY_ONLY[0] = True
        log.append("archive round: priority scan only (urgent local news, if any)")
    if MODE == "collect":
        try:
            verify_candidates(queues["R"] + queues["N"] + queues["K"], state, log)
        except Exception as e:
            log.append(f"checking at collection failed (the writer checks each news instead): {str(e)[:120]}")
        target = {"R": 0, "N": 0, "K": 0}
        log.append("collect round: nothing is written now - the writer job takes the queue by priority and posts each story at once")
    # Manjeri / Kondotty news -> ONE post on that town's page with Malappuram 360 invited as collaborator; every other district news -> Malappuram 360
    tries_cap = {"R": MAX_MANJERI * 10, "N": MAX_MALAPPURAM * 10, "K": MAX_KONDOTTY * 10}
    log.append(f"candidates waiting: {len(queues['R'])} Manjeri, {len(queues['K'])} Kondotty, {len(queues['N'])} Malappuram; time left {int((DEADLINE - time.time()) / 60)} min")

    def prepare(n, area):
        """worker thread: open the article, check it, write the story and its image brief. Never raises; returns a result dict."""
        try:
            links = [u for u in [n["url"]] + n.get("alts", []) if u]
            links = list(dict.fromkeys([u for u in links if "news.google.com" not in u] + links))      # a direct publisher link first, Google redirects last
            url, last = None, None
            for u in links[:4]:
                try:
                    url = allnews.resolve(u)
                    break
                except Exception as e:
                    last = e
            if url is None:
                raise last or RuntimeError("no link")
            art = allnews.article_any(url)
            art["url"] = url
            for k in ("text", "title"):      # old chillu spellings / zero-width marks: normalise so the writer copies one spelling
                if art.get(k):
                    art[k] = allnews.norm(art[k])
            art["title"] = art.get("title") or n["title"]
            art["published"] = art.get("published") or n["published"]
        except Exception as e:
            return {"skip": f"could not open the article: {str(e)[:60]}", "log": f"skip ({area}) could not open: {n['title'][:50]} [{n['url'][:60]}] {str(e)[:80]}"}
        if url in seen_src or any(r.get("source") == url for r in recent):
            return {"skip": "already filed", "s": "dup", "log": f"skip ({area}) already filed: {art['title'][:50]}"}
        bw = len(body_words(art))
        if len(art["text"]) < 20 or bw < HEADLINE_ONLY_MIN:      # owner 25 Oct: never skipped for length - but a page with only a headline has no facts
            return {"skip": "article has no text beyond its headline", "s": "notext", "log": f"skip ({area}) only a headline, {bw} words of text: {art['title'][:50]} [{url[:60]}]"}
        if not malayalam_source(art) and not n.get("manual"):      # Malayalam sources only (a link given by hand is still written)
            return {"skip": "not a Malayalam-language article", "s": "notext", "log": f"skip ({area}) not a Malayalam article: {art['title'][:50]} [{url[:60]}]"}
        if not fresh(art["published"]) and not n.get("manual"):      # a link the owner gives by hand is written whatever its date
            return {"skip": "old", "s": "old", "log": f"skip ({area}) too old ({art['published'] or 'no date'}): {art['title'][:50]}"}
        if ((not (allnews.has_place(n["title"]) or allnews.has_place(art["title"]) or allnews.has_place(art["text"][:300])
                  or allnews.url_district(art["url"]) == allnews.DISTRICT_KEY or allnews.kerala_power_alert(art["title"], art["text"]))
                 and n.get("via", "") != "district-list")
                or not allnews.local_ok(art["url"], art["title"])) and not n.get("manual"):
            return {"skip": "not Malappuram district news (article names no Malappuram place)", "s": "notdistrict", "log": f"skip ({area}) no Malappuram place in article: {art['title'][:50]}"}
        lowi = "" if n.get("manual") else low_interest(art["title"], art["url"])
        if lowi:      # owner 11 Nov: the article's own headline (a feed title can differ) - checked before any model call
            return {"skip": "not written: " + lowi, "s": "notext", "log": f"skip ({area}) low interest ({lowi}): {art['title'][:50]}"}
        if not n.get("manual") and any(_fr().similar(r.get("headline_ml", ""), art["title"], 0.55, r.get("researched"))
                                       or same_news(r.get("headline_ml", ""), art["title"], r.get("researched")) for r in recent):      # already posted / written
            return {"skip": "already filed", "s": "dup", "log": f"skip ({area}) similar to a filed story: {art['title'][:50]}"}
        if not n.get("manual") and any(_fr().same_day_recurring(r, {"headline_ml": art["title"]}) for r in recent):      # one daily price report a day
            return {"skip": "already filed", "s": "dup", "log": f"skip ({area}) today's price is already filed: {art['title'][:50]}"}
        dup = "" if n.get("manual") else same_event_filed(art, recent)
        if dup:      # the same event from another outlet under another headline is not written again
            return {"skip": "already filed", "s": "dup", "log": f"skip ({area}) same event as {dup}: {art['title'][:50]}"}
        area = allnews.area_of_story(art["title"], art["text"])      # Manjeri / Kondotty page only for that town and the villages around it
        art["interest"] = interest(art)
        print(f"writing [{area}]: {art['title'][:60]}", flush=True)
        try:
            res = run.write(art, today)
        except Exception as e:
            res = e
        scenes = None
        if not isinstance(res, Exception):
            try:
                scenes = image_scenes(art, res[0])
            except Exception as e:
                print("image brief failed, using the writer's scenes:", str(e)[:120], flush=True)
        return {"art": art, "res": res, "scenes": scenes, "area": area}

    for a_ in ("R", "N", "K"):      # owner 26 Oct: ONE priority order (highest first) across both pages; links given by hand first
        queues[a_].sort(key=lambda q: (not q.get("manual"), not q.get("verified"), -q.get("score", 0)))

    def next_item():
        """the highest-priority waiting news of either page; the same event already filed this round is never written again"""
        while True:
            open_ = [a for a in ("R", "N", "K") if queues[a] and done[a] < target[a] and tried[a] < tries_cap[a]]
            if not open_:
                return None
            area = max(open_, key=lambda a: (queues[a][0].get("manual", False), bool(queues[a][0].get("verified")), queues[a][0].get("score", 0)))
            q = queues[area].pop(0)
            if q["title"] and any(difflib.SequenceMatcher(None, q["title"], t).ratio() > 0.8 for t in filed_titles):      # owner 25 Oct: only the same event
                q["status"] = "duplicate of a story filed this round"
                continue
            return q, area

    from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
    workers = max(1, int(os.environ.get("WRITE_WORKERS", "3")))      # stories written at the same time (the models answer in parallel)
    reserve = int(os.environ.get("RESERVE_MIN", "6")) * 60           # no new story is started this close to the deadline
    turn, filed_titles, unsent = [0], [], []
    running = {}
    pool = ThreadPoolExecutor(max_workers=workers)
    while True:
        while len(running) < workers and time.time() < DEADLINE - reserve:
            nx = next_item()
            if not nx:
                break
            n, area = nx
            tried[area] += 1
            log.append(f"try ({area}) manual={bool(n.get('manual'))}: {(n.get('title') or n.get('url') or '')[:60]}")
            stt = state.setdefault(n["key"], {"n": 0})
            stt["n"] = stt.get("n", 0) + 1
            stt["t"] = datetime.datetime.now(IST).isoformat()
            running[pool.submit(prepare, n, area)] = (n, stt)
        if not running or time.time() > DEADLINE + 240:
            break
        fin, _ = wait(list(running), timeout=30, return_when=FIRST_COMPLETED)
        for f in fin:
            n, stt = running.pop(f)
            r = f.result()
            if r.get("skip"):
                n["status"] = r["skip"]
                if r.get("s"):
                    stt["s"] = r["s"]
                log.append(r["log"])
                continue
            art, area = r["art"], r["area"]
            story, why = file_story(art, r["res"], log, recent, r["scenes"])
            if not story:
                n["status"] = "not filed: " + why
                log.append(f"NOT filed ({area}) {art['title'][:50]}: {why}")
                continue
            if PRIORITY_ONLY[0] and str(story.get("importance", "")).strip() != "High":
                n["status"] = "checked: not urgent, left for the next normal round"
                log.append(f"not urgent ({area}) {art['title'][:50]}")
                continue
            # Manjeri news: Manjeri 360 post (Manjeri logo), Malappuram 360 invited as collaborator. Kondotty news: the same on Kondotty 360.
            # District-wide news (Collector / government announcements, district jobs, schemes, camps, holidays ...): Malappuram 360 post
            # (Malappuram logo), Manjeri 360 invited as collaborator - people in Manjeri need it too. Every other district news: Malappuram 360 only.
            if area == "R":
                story["post_to"] = "Manjeri 360 (collab: Malappuram 360)"
            elif area == "K":
                story["post_to"] = "Kondotty 360 (collab: Malappuram 360)"
            elif district_wide(story):
                story["post_to"] = "Malappuram 360 (collab: Manjeri 360)"
            else:
                story["post_to"] = "Malappuram 360"
            story["_area"], story["_score"] = area, n["score"]
            out.append(story)
            recent.append({"headline_ml": story["malayalam_headline"], "source": art["url"]})
            filed_titles.append(art["title"])
            n["status"], n["story"], stt["s"] = "filed", story["malayalam_headline"], "filed"
            done[area] += 1
            # saved in the Sheet at once (images first): a story written in this round is never lost if the run is stopped later
            if time.time() > DEADLINE:
                story["auto_images"] = True      # no time left for images here: the posting job makes them within minutes
            if not DRY:
                if send_batch([story], log):
                    trigger_posting(log)      # posts within minutes (pictures still missing are made by that job's check step)
                else:
                    unsent.append(story)
    pool.shutdown(wait=False, cancel_futures=True)
    log.append(f"candidate loop ended: left R={len(queues['R'])} K={len(queues['K'])} N={len(queues['N'])}, tried={tried}, done={done}, time left {int((DEADLINE - time.time()) / 60)} min")
    log.append(f"carousel for {sum(1 for x in out if x['slides_spec'].get('carousel'))} of {len(out)} stories, the rest reel only")
    log.append(f"filed: {done['R']} Manjeri + {done['K']} Kondotty + {done['N']} Malappuram (targets {MAX_MANJERI} + {MAX_KONDOTTY} + {MAX_MALAPPURAM})")
    # the queue: every eligible news not written yet (new, not tried this round, or a try that can be repeated) - highest priority first
    # owner 26 Oct: ONLY news that was opened and checked (real Malappuram-district news that can be written) goes into the queue.
    # A link that could not be opened is not queued - the next collection finds it again and checks it then.
    waiting = [n for n in news if str(n["status"]).startswith(("collected", "could not open", "not filed"))
               and (n.get("verified") or n.get("manual")) and allnews.local_ok(n["url"], n.get("title", ""))]
    for k in (["collect"] if MODE == "collect" else ["write"] if MODE == "write" else ["collect", "write"]):
        mark_run(k)
    left = 0
    try:
        left = save_queue(waiting)
        log.append(f"queue: {left} news waiting to be written")
    except Exception as e:
        log.append(f"queue not saved: {e}")
    progressed = sum(done.values()) > 0 or time.time() > DEADLINE - 300      # wrote something, or ran out of time with news left
    if left and (MODE == "collect" or (MODE == "write" and progressed)):
        # the writer goes on at once (after this run has saved the queue - both share one concurrency group, so it starts when this one ends);
        # a writer round that could not write anything does not restart itself (no loop) - its 20-minute schedule tries again
        trigger_workflow("write_stories.yml", None, log)
    for n in news:
        if n["status"] == "collected":
            n["status"] = "queued for writing" if MODE == "collect" else "collected (not in this round's top)"
    # --- the list of ELIGIBLE news only: Malappuram-district news of today / yesterday that was not posted before.
    # Other-district, old and already posted items are dropped silently (they used to fill the "All News" tab: 24,000 rows in 5 days).
    NOT_ELIGIBLE = ("old", "not Malappuram", "already filed", "checked earlier", "duplicate of a story filed")
    news = [n for n in news if not str(n["status"]).startswith(NOT_ELIGIBLE)]
    rows = [{"source": ", ".join(n["outlets"])[:80], "area": {"R": "Manjeri", "K": "Kondotty"}.get(n["area"], "Malappuram district"), "url": n["url"], "title": n["title"],
             "published": n["published"][:16].replace("T", " "), "mentions": n["mentions"], "score": n["score"], "status": n["status"], "story": n["story"]} for n in news]
    try:
        import csv
        ARCHIVE.mkdir(exist_ok=True)
        f = ARCHIVE / (datetime.datetime.now(IST).strftime("%Y-%m") + ".csv")
        new = not f.exists()
        with open(f, "a", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["collected_ist", "source", "area", "url", "title", "published", "mentions", "score", "status", "story"])
            stamp = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M")
            for r in rows:
                w.writerow([stamp, r["source"], r["area"], r["url"], r["title"], r["published"], r["mentions"], r["score"], r["status"], r["story"]])
        save_state(state)
    except Exception as e:
        log.append(f"archive file not written: {e}")
    if BRIDGE_URL and not DRY and rows:
        try:
            for i in range(0, len(rows), 60):
                rr = requests.post(BRIDGE_URL, params={"key": BRIDGE_KEY}, data=json.dumps({"action": "archiveNews", "rows": rows[i:i + 60]}), timeout=180)
                log.append(f"All News sheet: {rr.text[:100]}")
        except Exception as e:
            log.append(f"All News sheet not updated: {e}")
    Path(HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "collect.json").write_text(json.dumps({"log": log, "llm": llm.LOG, "stories": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(log), f"\nstories: {len(out)}")
    if unsent and not DRY:
        for st in unsent:
            st["auto_images"] = st.get("auto_images") or not st.get("images")
        if not send_batch(unsent, log, images=False):      # last try for stories the bridge refused earlier
            raise RuntimeError("addStories failed for the final batch")
    elif not out and REOFFER and not DRY and MODE != "write":      # the reminder e-mail only from the 4-hourly round, never every 20 min
        try:      # no new story, but earlier stories still wait for images: ask for those again
            rr = requests.post(BRIDGE_URL, params={"key": BRIDGE_KEY}, data=json.dumps({"action": "reoffer", "ids": REOFFER}), timeout=180)
            print("reoffer:", rr.status_code, rr.text[:200])
        except Exception as e:
            print("reoffer failed:", e)
    elif not out and not DRY and os.environ.get("NO_NEWS_EMAIL", "") in ("1", "true", "yes"):
        # tell the owner why there is no email with prompts this time (never fails the run)
        try:
            why = "\n".join("- " + x[:170] for x in log if not x.startswith("source ")) or "- no new story this round"
            requests.post(BRIDGE_URL, params={"key": BRIDGE_KEY}, data=json.dumps({"action": "addStories", "stories": [], "no_news": why[:1500]}), timeout=120)
        except Exception as e:
            print("no-news email not sent:", e)


if __name__ == "__main__":
    main()
