"""Reads who should do what, and by when, out of an informally worded request in English, Hindi or Kannada.

Nothing here touches the database or assigns anything. teamdesk.py checks every detail against the workspace,
asks about whatever is unclear, and waits for the sender to confirm.
"""
import difflib
import re
import unicodedata

# Devanagari and Kannada blocks share one layout, so a single table of offsets spells out both.
LETTERS = {
    1: "n", 2: "n", 3: "h", 5: "a", 6: "a", 7: "i", 8: "i", 9: "u", 10: "u", 11: "ri", 14: "e", 15: "e", 16: "ai",
    18: "o", 19: "o", 20: "au", 21: "k", 22: "kh", 23: "g", 24: "gh", 25: "n", 26: "ch", 27: "ch", 28: "j", 29: "jh",
    30: "n", 31: "t", 32: "th", 33: "d", 34: "dh", 35: "n", 36: "t", 37: "th", 38: "d", 39: "dh", 40: "n", 42: "p",
    43: "ph", 44: "b", 45: "bh", 46: "m", 47: "y", 48: "r", 50: "l", 51: "l", 53: "v", 54: "sh", 55: "sh", 56: "s",
    57: "h", 62: "a", 63: "i", 64: "i", 65: "u", 66: "u", 67: "ri", 70: "e", 71: "e", 72: "ai", 74: "o", 75: "o", 76: "au",
}
SPELLINGS = (("ee", "i"), ("oo", "u"), ("er", "r"), ("ch", "C"), ("sh", "s"), ("kh", "k"), ("gh", "g"), ("jh", "j"), ("th", "t"),
             ("dh", "d"), ("ph", "f"), ("bh", "b"), ("w", "v"), ("c", "k"), ("q", "k"), ("z", "j"), ("mb", "nb"), ("mp", "np"),
             ("a", ""))
INDIC = re.compile("[\u0900-\u097f\u0c80-\u0cff]")
HONORIFIC = re.compile(r"\s+(?:ji|sir|madam|ma['’]?am|bhai|anna|akka|जी|सर|ಅವರು|ಸರ್)$", re.I)


def sound(text):
    """How a name sounds, so that राहुल, ರಾಹುಲ್ and Rahul compare equal."""
    spelled = ""
    for char in unicodedata.normalize("NFD", text):
        code = ord(char)
        if 0x900 <= code < 0x980 or 0xC80 <= code < 0xD00:
            spelled += LETTERS.get((code - 0x900) % 0x80, "")
        elif char.isascii() and char.isalpha() or char == " ":
            spelled += char.lower()
    for written, heard in SPELLINGS:
        spelled = spelled.replace(written, heard)
    return re.sub(r"(.)\1+", r"\1", spelled).strip()


def match(people, spoken, exact=False):
    """Everyone a name could mean. A full name beats a first name, and matching spelling beats matching sound."""
    name = HONORIFIC.sub("", " ".join(spoken.split())).casefold()
    if not name:
        return []
    ending = re.fullmatch(r"(.+?) (\d{4})", name)
    if ending:
        return [member for member in match(people, ending[1], exact) if member["phone"].endswith(ending[2])]
    tests = [lambda full: full == name, lambda full: full.split()[0] == name, lambda full: name in full.split()]
    if not exact and (INDIC.search(name) or len(name) > 3) and all(map(sound, name.split())):
        heard = sound(name)
        tests += [lambda full: sound(full) == heard, lambda full: sound(full.split()[0]) == heard]
    for test in tests:
        found = [member for member in people if test(member["name"].casefold())]
        if found:
            return found
    return []


def similar(people, spoken):
    """People whose name is close to one that matched nobody. Offered as a question, never assumed."""
    heard = sound(spoken)
    names = {}
    for member in people:
        for spelling in {sound(member["name"]), sound(member["name"].split()[0])}:
            names.setdefault(spelling, []).append(member)
    close = difflib.get_close_matches(heard, names, 3, 0.7) if len(heard) > 1 else []
    return list({member["id"]: member for spelling in close for member in names[spelling]}.values())


def leading_name(people, text, exact=False):
    """Split "Rahul Sharma review it" into the matching people, the name as written, and the rest."""
    words = list(re.finditer(r"\S+", text))
    for count in range(min(4, len(words)), 0, -1):
        name = text[:words[count - 1].end()].rstrip(",:;-–")
        name = re.sub(r"['’]s$", "", name)
        found = match(people, name, exact)
        if found:
            return found, name, text[words[count - 1].end():].strip()
    return None


LEAD_IN = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|so|um+|uh+|and|please|pls|kindly|teamdesk|(?:can|could|will|would) you|"
                     r"i(?: would|['’]d)? (?:want|need|like)(?: you)? to|let['’]?s)[,.!]*\s+)+", re.I)
OBLIGED = r"(?:please|pls|kindly|should|must|needs? to|has to|have to|can you|could you|will)"
CONNECTOR = re.compile(rf"^[\s,:–-]*(?:(?:{OBLIGED}|to|for|that (?:he|she|they)|about)\b[\s,:]*)*"
                       r"(?:(?:a|the|this)\s+(?:new\s+)?(?:task|job)\s*(?:of|to|for|:)?\s*)?", re.I)


def request(people, name, text):
    return {"people": people, "member": name, "text": CONNECTOR.sub("", text, count=1).strip(), "due": []}


def named_last(people, text, words):
    """Read "the stock report to Rahul by Friday", where the person follows the work."""
    for found in reversed(list(re.finditer(rf"\s+(?:{words})\s+", text, re.I))):
        named = leading_name(people, text[found.end():], exact=True)
        if named:
            return request(named[0], named[1], f"{text[:found.start()]} {named[2]}")
    return None


def english(text, people):
    text = LEAD_IN.sub("", text)
    new = re.match(r"(?:(?:create|add|make|set up|assign|give)\s+(?:(?:a|an|the|one)\s+)?(?:new\s+)?|new\s+)(?:task|to-?do|job)\b[:,]?\s*(.+)", text, re.I)
    if new:
        first = re.match(r"(?:for|to)\s+", new[1], re.I)
        named = leading_name(people, new[1][first.end():]) if first else None
        return request(*named) if named else named_last(people, " " + new[1], "for|to")
    verb = re.match(r"(?:i )?(assign|ask|get|have|give|delegate|tell|inform|remind|request|need|want)\s+(.+)", text, re.I)
    if verb:
        named = leading_name(people, verb[2])
        if named and (verb[1].lower() in {"assign", "ask", "get", "have", "give", "delegate"}
                      or re.match(rf"[\s,]*(?:to|{OBLIGED})\b|\s*:", named[2], re.I)):
            return request(*named)
        return named_last(people, verb[2], "to") if verb[1].lower() in {"assign", "give", "delegate"} else None
    named = leading_name(people, text)
    if named and re.match(rf"{OBLIGED}\b", named[2], re.I):
        return request(*named)
    return None


def words(*groups):
    return {word: value for value, spellings in groups for word in spellings.split()}


# Hindi and Kannada, in their own scripts and as people type them in English letters.
DAYS = words(
    ("today", "आज aaj aj ಇಂದು ಇವತ್ತು indu ivattu"), ("tomorrow", "कल kal ನಾಳೆ naale nale"),
    ("day after tomorrow", "परसों परसो parso parson ನಾಡಿದ್ದು ನಾಳಿದ್ದು naadiddu nadiddu"),
    ("monday", "सोमवार somvar somwar ಸೋಮವಾರ somavara somavaara"), ("tuesday", "मंगलवार mangalvar mangalwar ಮಂಗಳವಾರ mangalavara mangalavaara"),
    ("wednesday", "बुधवार budhvar budhwar ಬುಧವಾರ budhavara budhavaara"),
    ("thursday", "गुरुवार गुरूवार बृहस्पतिवार guruvar guruwar ಗುರುವಾರ guruvara guruvaara"),
    ("friday", "शुक्रवार shukravar shukrawar shukrvar ಶುಕ್ರವಾರ shukravara shukravaara"),
    ("saturday", "शनिवार shanivar shaniwar ಶನಿವಾರ shanivara shanivaara"),
    ("sunday", "रविवार इतवार ravivar raviwar itvar ಭಾನುವಾರ ರವಿವಾರ bhanuvara bhanuvaara"),
)
PARTS = words(("am", "सुबह सवेरे subah savere ಬೆಳಿಗ್ಗೆ ಬೆಳಗ್ಗೆ beligge belagge bellige"),
              ("pm", "दोपहर शाम shaam sham shyam dopahar dopeher ಮಧ್ಯಾಹ್ನ ಸಂಜೆ madhyahna madhyana sanje"),
              ("night", "रात raat ರಾತ್ರಿ ratri raatri"))
NUMBERS = words(*((str(number), spellings) for number, spellings in enumerate((
    "एक ek ಒಂದು ondu", "दो do ಎರಡು eradu", "तीन teen ಮೂರು mooru muru", "चार char chaar ನಾಲ್ಕು naalku nalku",
    "पाँच पांच panch paanch ಐದು aidu", "छह छः छे chhe che chah ಆರು aaru aru", "सात saat ಏಳು elu", "आठ aath ಎಂಟು entu",
    "नौ nau ಒಂಬತ್ತು ombattu", "दस das ಹತ್ತು hattu", "ग्यारह gyarah ಹನ್ನೊಂದು hannondu", "बारह barah baarah ಹನ್ನೆರಡು hanneradu"), 1)))
QUARTERS = words((30, "साढ़े साढे sadhe saadhe"), (15, "सवा sava sawa"), (-15, "पौने paune"))
UNITS = words(("minutes", "मिनट minute minutes ನಿಮಿಷ ನಿಮಿಷದಲ್ಲಿ ನಿಮಿಷಗಳಲ್ಲಿ nimisha nimishadalli"),
              ("hours", "घंटे घंटा घण्टे ghante ghanta ಗಂಟೆಯಲ್ಲಿ ಗಂಟೆಗಳಲ್ಲಿ ganteyalli gantegalalli"),
              ("days", "दिन दिनों din ದಿನ ದಿನದಲ್ಲಿ ದಿನಗಳಲ್ಲಿ dina dinadalli dinagalalli"))
WITHIN = set("में mein me ಒಳಗೆ olage".split())
CLOCK = re.compile(r"(?:बजे|baje|ಗಂಟೆ\S*|gante\S*|ghantege)$")
DATE_ENDINGS = set("तक tak को ko से पहले pehle pahle ಒಳಗೆ ಒಳಗಾಗಿ olage olagagi ಮೊದಲು modalu ವೇಳೆಗೆ".split())
DAY_ENDING = re.compile("(?:ದೊಳಗೆ|ಯೊಳಗೆ|ದಂದು|ಕ್ಕೆ|ದ|dolage|yolage|dandu|kke)$")
JOINERS = set("या और ya aur ಅಥವಾ ಮತ್ತು athava mattu".split())
URGENT = set("अर्जेंट अर्जेन्ट ज़रूरी जरूरी zaroori jaruri urgent ತುರ್ತು turtu".split())
HINDI_AFTER_NAME = set("को से ko se".split())
KANNADA_AFTER_NAME = set("ಗೆ ಅವರಿಗೆ ge avarige".split())
KANNADA_ENDINGS = ("ಯವರಿಗೆ", "ನಿಗೆ", "ಳಿಗೆ", "ರಿಗೆ", "ಿಗೆ", "ಗೆ", "avarige", "nige", "lige", "ige", "ge")
HINDI_ASKS = set("कहो कहिए कहिये कहना कह कहें बोलो बोलिए बोलना बोल बोलें बताओ बता बताइए दो दीजिए दीजिये देना दे दें सौंपो सौंप सौंपना "
                 "kaho kahiye kehna kahna keh kah bolo boliye bolna bol bolen batao bata do dijiye dena de den saunpo saunp".split())
KANNADA_ASKS = set("ಹೇಳಿ ಹೇಳು ತಿಳಿಸಿ ತಿಳಿಸು ಕೊಡಿ ಕೊಡು ನೀಡಿ ವಹಿಸಿ ವಹಿಸು heli helu tilisi kodi kodu needi vahisi".split())
HINDI_EDGES = set("कि की का के को लिए काम टास्क एक यह ये तक ki ka ke ko kaa liye kaam task ek yeh ye tak".split())
KANNADA_EDGES = set("ಎಂದು ಅಂತ ಕೆಲಸ ಕೆಲಸವನ್ನು ಟಾಸ್ಕ್ ಒಂದು ಈ endu anta kelasa kelasavannu task ondu ee".split())


def spoken_time(tokens):
    """Take dates and times out of a Hindi or Kannada sentence. Returns English phrases and the words left over."""
    keys = [token.casefold() for token in tokens]
    keys = [key if key in DAYS or DAY_ENDING.sub("", key) not in DAYS else DAY_ENDING.sub("", key) for key in keys]
    used, days, clocks, spans, part, unclear = set(), [], [], [], None, False

    def number(index):
        key = keys[index] if index >= 0 else ""
        return key if re.fullmatch(r"\d{1,2}(?::\d{2})?", key) else NUMBERS.get(key)

    for index, key in enumerate(keys):
        amount = number(index - 1)
        if key in UNITS and amount and (index + 1 < len(keys) and keys[index + 1] in WITHIN or key.endswith(("ಲ್ಲಿ", "alli"))):
            spans.append(f"in {amount} {UNITS[key]}")
            used |= {index - 1, index, index + 1} if index + 1 < len(keys) and keys[index + 1] in WITHIN else {index - 1, index}
        elif key in DAYS:
            days.append(DAYS[key])
            used.add(index)
        elif key in PARTS:
            part = PARTS[key]
            used.add(index)
        elif CLOCK.match(key):
            used.add(index)
            if not amount:
                unclear = True
                continue
            used.add(index - 1)
            shift = QUARTERS.get(keys[index - 2]) if index > 1 else None
            if shift:
                used.add(index - 2)
                hour = int(amount) - (shift < 0)
                amount = f"{hour or 12}:{shift % 60:02d}"
            clocks.append(amount)
    if used:
        used |= {index for index, key in enumerate(keys) if key in DATE_ENDINGS and index - 1 in used}
        used |= {index for index, key in enumerate(keys) if key in JOINERS and {index - 1, index + 1} <= used}
    if part == "night" and any(int(clock.split(":")[0]) in (12, 1, 2, 3, 4) for clock in clocks):
        unclear = True  # "Night at 12" could be either side of midnight.
    if part and not clocks:
        clocks = [{"am": "10", "pm": "5", "night": "8"}[part]]
    half = {"am": " am", "pm": " pm", "night": " pm"}.get(part, "")
    clocks = [clock + half for clock in dict.fromkeys(clocks)]
    days = list(dict.fromkeys(days))
    phrases = spans + ([f"{day} {clock}".strip() for day in days or [""] for clock in clocks or [""]] if days or clocks else [])
    return ([] if unclear else phrases), unclear, [token for index, token in enumerate(tokens) if index not in used]


def trim(tokens, asks, edges):
    keys = [token.casefold() for token in tokens]
    start, end = 0, len(tokens)
    while start < end and keys[start] in asks | edges:
        start += 1
    while end > start and keys[end - 1] in asks:
        end -= 1
    while end > start and keys[end - 1] in edges:
        end -= 1
    return tokens[start:end]


def indian(text, people):
    text = re.sub("[\u200b-\u200d]", "", text)
    tokens = [token for token in (word.strip(",.!?।;:\"“”'’") for word in text.split()) if token]
    keys = [token.casefold() for token in tokens]
    for index in range(len(tokens)):
        for count in (3, 2, 1):
            following = index + count
            if following > len(tokens):
                continue
            name = " ".join(tokens[index:following])
            after = keys[following] if following < len(keys) else ""
            rest = keys[following:]
            if after in HINDI_AFTER_NAME:
                must = any(re.search(r"(?:ना|नी|ने|na|ni|ne)$", verb) and helper in {"है", "hai", "होगा", "hoga"}
                           for verb, helper in zip(rest, rest[1:]))
                language = (HINDI_ASKS, HINDI_EDGES) if must or HINDI_ASKS & set(rest[1:]) else None
                skip = 1
            else:
                language = (KANNADA_ASKS, KANNADA_EDGES) if KANNADA_ASKS & set(rest) else None
                skip = 1 if after in KANNADA_AFTER_NAME else 0
                ending = next((ending for ending in KANNADA_ENDINGS if not skip and name.casefold().endswith(ending)), None)
                if not skip and not ending:
                    language = None
                name = name[:-len(ending)] if ending and not skip else name
            found = match(people, name) if language else []
            if found:
                phrases, unclear, left = spoken_time(tokens[:index] + tokens[following + skip:])
                urgent = any(token.casefold() in URGENT for token in left)
                left = trim([token for token in left if token.casefold() not in URGENT], *language)
                return {"people": found, "member": name, "text": " ".join(left), "due": phrases, "unclear": unclear,
                        "priority": "high" if urgent else None}
    return None


def read(text, people):
    """Return the people, wording and deadline of a task request, or None when the message isn't one."""
    return indian(text, people) or (None if INDIC.search(text) else english(text, people))
