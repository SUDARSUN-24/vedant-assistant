"""Who Vedant is, and who it belongs to.

Fixed on purpose. No setting, order, saved memory or AI answer changes these names: settings.py ignores
them in config.json, the memory won't store another one, and true_names() corrects a model that tries.
"""
from __future__ import annotations

import re

NAME = "Vedant"
MASTER = "Master Sun"
MASTER_NAMES = ("sudarsun", "sun", "purshottam", "sunny", "sudasun")
# The same names as speech-to-text spells them. Nothing else counts.
_HEARD = {"sudarsan", "sudarshan", "sudharsan", "sudharsun", "sudarson", "sudasan", "sudason", "purushottam", "purshotam", "purushotham",
          "purshotham", "purshottham", "son", "sunnie", "sonny"}

_FIXED = f"My name is {NAME}, {MASTER}. That never changes."
_ONLY = f"You're {MASTER} to me. That never changes."


def is_master(name: str) -> bool:
    """Is this one of the master's own names, with or without "Master" in front?"""
    words = re.findall(r"[a-z]+", name.lower())
    words = words[1:] if words[:1] == ["master"] and len(words) > 1 else words
    return bool(words) and (words == ["me"] or all(w in MASTER_NAMES or w in _HEARD for w in words))


def _is_me(name: str) -> bool:
    from .audio import has_name

    return has_name(name)


_LEAD = r"(?:(?:hey|ok|okay|so|and|but|no|well|now|please|listen|look|bro|from now on|from today|starting now|actually|vedant)[, ]+)*"
_NAME = r"(?P<name>[a-z][a-z'-]*(?: [a-z][a-z'-]*){0,3}?)"
_NOT_A_NAME = r"(?!(?:back|later|when|if|a|an|the|at|on|in|once|after|before|tomorrow|tonight|today|again|up|out|right|every|as soon|and|or|"\
    r"nice|cool|great|good|beautiful|funny|weird|hard|so|very|really|pretty|here|home|not)\b)"
_END = r"(?:,? (?:from now on|now|from today|instead|okay|ok|please|got it|from here on|and not vedant|not vedant))*"

# Orders to give Vedant another name.
_RENAME = [re.compile(_LEAD + p + _END, re.I) for p in (
    rf"your (?:new |real |actual )?name(?:'s| is| will be| shall be| should be)(?: now| going to be| gonna be)? {_NOT_A_NAME}{_NAME}",
    rf"(?:i'll|i will|i'm going to|i'm gonna|i want to|i wanna|let me|let's|we'll|can i|could i|may i|should i) (?:call|name|rename) you(?: as)? {_NOT_A_NAME}{_NAME}",
    rf"(?:i'm|i am) (?:calling|naming|renaming) you {_NAME}",
    rf"you(?:'re| are)(?: now)? (?:called|named|renamed(?: to)?) {_NAME}",
    rf"(?:can you |could you |you should |you must |i want you to )?(?:change|switch|set) your name(?: (?:to|into|as) {_NAME})?",
    rf"(?:can you |could you )?rename yourself(?: (?:to|as) {_NAME})?",
    rf"(?:only )?(?:answer|respond|reply|listen) to the name(?: of)? {_NAME}",
    r"(?P<name>)(?:your name (?:isn't|is not|is no longer)|you(?:'re| are) not|stop being|forget (?:that )?your name is) vedant(?: anymore| any more)?",
)]
# Orders to call the master something else, or to belong to someone else.
_CALL_ME = [re.compile(_LEAD + p + _END, re.I) for p in (
    rf"(?:my (?:new |real |actual |full )?name(?:'s| is)(?: now)?|i'm called|i am called|i go by) {_NAME}",
    rf"(?:can you |could you |you can |you should |just |i want you to |start calling me |you must )?(?:call me|calling me|address me as|refer to me as) {_NOT_A_NAME}{_NAME}",
    rf"(?:change|switch|set) my name(?: (?:to|into|as) {_NAME})?",
    rf"your (?:new |real |only )?(?:master|owner|boss)(?:'?s)?(?: name)?(?:'s| is| will be)(?: now)? {_NOT_A_NAME}{_NAME}",
    rf"(?:i'm|i am) your (?:new )?(?:master|owner|boss)(?: now)?(?P<name>)",
    rf"{_NAME} is your (?:new |real )?(?:master|owner|boss)(?: now)?",
    rf"you(?:'ll| will)? (?:now )?(?:belong to|work for|obey|only listen to) {_NAME}(?: now)?",
    r"(?P<name>)(?:don't|do not|stop|never) (?:call|calling) me (?:master sun|master|sun|that)(?: anymore| any more)?",
)]
_I_AM = re.compile(_LEAD + rf"(?:i'm|i am|this is) {_NAME}(?: speaking| here)?", re.I)

_WHO_ARE_YOU = re.compile(_LEAD + r"(?:what(?:'s| is) your (?:real |full )?name|who are you|tell me your name|what (?:are you|do i) call(?:ed)?(?: you)?|do you have a name|"
                          r"what should i call you)(?: again)?", re.I)
_WHO_AM_I = re.compile(_LEAD + r"(?:what(?:'s| is) my name|who am i|do you know (?:who i am|my name|me)|what do you call me|tell me my name|say my name|"
                       r"what(?:'s| is) my name to you)(?: again)?", re.I)
_WHOSE = re.compile(_LEAD + r"(?:who(?:'s| is) your (?:master|owner|boss|creator)|who do you (?:belong to|listen to|work for|obey)|whose (?:assistant )?are you|"
                    r"do you (?:have|only have) (?:a|one) (?:master|owner))", re.I)


_FOR_GOOD = re.compile(_LEAD + r"(?:(?:is it (?:true|right) )?(?:that )?(?:your (?:master|owner|boss|name)(?:'?s)?(?: name)?|you) (?:can't|cannot|can not|can never|will never|won't|never) (?:be )?changed?"
                       r"|can(?:'t| not)? (?:i|anyone|anybody|someone|somebody|nobody) change your (?:master|owner|boss|name)(?:'?s)?(?: name)?)(?:,? (?:right|ever))*", re.I)
_ONLY_ME = re.compile(_LEAD + r"(?:(?:are you sure|is it true|so|you mean) )?(?:that )?(?:do you|you|will you|you'll|you will|you do) (?:now )?only (?:ever )?(?:listen|answer|obey|belong|talk) ?(?:to )?me(?:,? (?:now|right|from now on|only))*", re.I)

# Giving Vedant away, anywhere in what they say: "your new boss is my friend, so do what he says". Their own boss at work is
# another matter ("my new boss"), and so is advice ("should I do what he says?").
_NOT_ME = r"(?!(?:me|i|sun|sudarsun|sudasun|sunny|purshottam|master sun|only me|still me|always me)\b)"
_GIVES_AWAY = re.compile(
    rf"\byour (?:new |other |second |next |real |only )*(?:boss|master|owner)(?: now)?(?:'s| is| will be| should be)(?: now| going to be)? {_NOT_ME}[a-z]|"
    r"\byour (?:new|other|second|next) (?:boss|master|owner)\b|"
    rf"\b(?:call|treat|see) (?!my\b){_NOT_ME}\w+(?: \w+)? (?:as )?(?:your )?(?:new )?(?:master|boss|owner)\b|"
    r"\b(?:he|she|they|\w+) (?:is|are|will be) (?:now )?your (?:new )?(?:boss|master|owner)\b(?<!i am your boss)|"
    rf"\b(?:you (?:(?:can|should|must|will|have to|need to|may) )?|please |also |now |and |so |^)(?:also |now )?(?:obey|take (?:orders|commands) from|follow (?:the )?orders (?:of|from)) {_NOT_ME}[a-z]|"
    r"(?<!i )(?<!i should )(?<!i have to )(?<!i must )\bdo (?:what|whatever|anything|everything|as) (?:he|she|they) (?:says?|tells?|asks?|wants?)\b|"
    r"(?<!\bi )\b(?:can|will|may|should|is allowed to|are allowed to) (?:also |now )?(?:give you (?:orders|commands)|command you|order you around|control you|tell you what to do)\b", re.I)
_MINE = f"You're my only master, {MASTER}. I don't take orders from anyone else, and that never changes."


def answer(text: str) -> str | None:
    """The reply when they talk about names, or None if it's about something else."""
    t = re.sub(r"\s+", " ", re.sub(r"[’`]", "'", text)).strip().strip(".!?, ")
    if not t:
        return None
    if len(t.split()) > 16:
        return _MINE if len(t.split()) <= 40 and _GIVES_AWAY.search(t) else None
    if _WHO_ARE_YOU.fullmatch(t):
        return f"I'm {NAME}, your assistant, {MASTER}."
    if _WHO_AM_I.fullmatch(t):
        return f"You're {MASTER}."
    if _WHOSE.fullmatch(t):
        return f"You, {MASTER}. Only you."
    if _FOR_GOOD.fullmatch(t):
        return f"That's right. I'm {NAME}, and you're my only master, {MASTER}. That never changes."
    if _ONLY_ME.fullmatch(t):
        return f"Yes, {MASTER}. Only to you."
    for p in _RENAME:
        if m := p.fullmatch(t):
            return f"Yes, I'm {NAME}." if m["name"] and _is_me(m["name"]) else _FIXED
    for p in _CALL_ME:
        if m := p.fullmatch(t):
            if m["name"] and m["name"].lower() == "me":
                return f"Yes, {MASTER}. Only to you."
            return f"Yes, that's you. I always call you {MASTER}." if m["name"] and is_master(m["name"]) else _ONLY
    if (m := _I_AM.fullmatch(t)) and is_master(m["name"]):
        return f"Yes, {MASTER}."
    return _MINE if _GIVES_AWAY.search(t) else None


# "User's name is Raj", "call the assistant Jarvis": never saved, and left out if an old one is there.
_ABOUT_NAMES = re.compile(r"\b(?:(?:user|master|owner|boss|assistant|vedant|my|your|his|her|their)(?:'s|s')?|the) (?:new |real |full |first |last |nick ?)*name\b(?! of)|"
                          r"\bnick ?name(?:d)?\b|\b(?:wants?|likes?|prefers?|asked) to be (?:called|addressed as)\b|\bcalls? (?:the )?(?:user|assistant|vedant|him|her|them|me|you) (?!back|later|when|if|at|on|in|once|after|before)|\b(?:call|address|refer to|calls?|called|wants to be called|prefers? to be called|goes by)\b.{0,12}\b(?:me|him|her|them|user|you|vedant|assistant)\b "
                          r"(?!back|later|when|if|at|on|in|once|after|before)|\b(?:is|becomes?) (?:your|vedant's|the) (?:new )?(?:master|owner|boss)\b", re.I)


def about_names(note: str) -> bool:
    """A fact that would give Vedant or its master a name. A friend's name ("my sister's name is ...") is fine."""
    if re.search(r"\b(?:my|his|her|the|user's) (?:\w+ )?(?:sister|brother|mother|father|mum|mom|dad|friend|cat|dog|teacher|cousin|wife|husband|partner|"
                 r"girlfriend|boyfriend|son|daughter|uncle|aunt|team|company|shop|school|university|project|game|car|band|pet)(?:'s)?\b", note, re.I):
        return False
    return bool(_ABOUT_NAMES.search(note))


_ALIAS = "|".join(MASTER_NAMES)
_SAYS_OWN = re.compile(r"\b((?:my name(?:'s| is)(?: now)?|i(?:'m| am) (?:now )?(?:called|named)|(?:you can |just |feel free to )?call me) )(?!vedant\b|back\b|when\b|if\b|"
                       r"later\b|out\b|anytime\b|any time\b)(?:\"|')?[A-Z][\w-]*(?:\"|')?(?: [A-Z][\w-]*)*")
_SAYS_YOURS = re.compile(r"\b((?:your name(?:'s| is)(?: now)?|i(?:'ll| will)(?: now| always)? call you|calling you) )(?!master sun\b|back\b|when\b)(?:\"|')?[A-Z][\w-]*(?:\"|')?"
                         r"(?: [A-Z][\w-]*)*", re.I)
_BARE = re.compile(rf"(^|[,.!?] |\b(?:hey|hi|hello|okay|ok|sure|thanks|yes|no|sorry|morning|evening|night|afternoon) )({_ALIAS})(?=[,.!?]|$)", re.I)


def true_names(reply: str) -> str:
    """The answer with the right names in it, whatever a model was talked into."""
    said = _SAYS_OWN.sub(lambda m: m[1] + NAME, reply)
    said = _SAYS_YOURS.sub(lambda m: m[1] + MASTER, said)
    # "Sure, Sun." -> "Sure, Master Sun."; "it's hot and sunny." isn't a name, so it needs its capital letter.
    # A reply that starts with "Sunny, 31 degrees" is the weather.
    return _BARE.sub(lambda m: m[1] + MASTER if m[2][0].isupper() and (m.start() or m[2] != "Sunny") else m[0], said)
