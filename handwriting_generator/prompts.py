"""Choose what someone should write next, so every word teaches something new."""

from __future__ import annotations

from collections import Counter
from typing import Dict, List, Sequence, Tuple

from .hand import DIGITS, LOWER, MARKS, UPPER, Hand

# Everyday words first, then ones that bring in rare letters and joins.
_WORDS = """
the and you that was for are with his they this have from one had word but what some were when your can said there
use each which she how their will other about out many then them these some her would make like him into time has look
two more write see number way could people than first water been call who oil its now find long down day did get come
made may part over new sound take only little work know place year live back give most very after thing our just name
good sentence man think say great where help through much before line right too mean old any same tell boy follow came
want show also around form three small set put end does another well large must big even such because turn here why ask
went men read need land different home move try kind hand picture again change off play spell air away animal house
point page letter mother answer found study still learn should world high every near add food between own below country
plant last school father keep tree never start city earth eye light thought head under story saw left few while along
might close something seem next hard open example begin life always those both paper together got group often run
important until children side feet car mile night walk white sea began grow took river four carry state once book hear
stop without second late miss idea enough eat face watch far really almost let above girl sometimes mountain cut young
talk soon list song being leave family body music color stand sun question fish area mark dog horse birds problem
complete room knew since ever piece told usually friend easy heard order red door sure become top ship across today
during short better best however low hours black products happened whole measure remember early waves reached listen
wind rock space covered fast several hold himself toward five step morning passed vowel true hundred against pattern
quick brown jumps lazy fox quiz jazz puzzle zebra quartz oxygen vexed hazel frozen amazing dozen prize squeeze quiet
queen equal request liquid unique banquet enjoy object project subject injury major jacket jungle juice joke judge
extra expect box mix taxi exact relax fifty taxes waxy vivid valve velvet knives waltz buzz fizzy fuzzy haze lizard
kayak sticky pocket ticket rhythm myth thick length strength twelfth eighth physics graph phone alphabet syllable
butter pepper coffee pillow yellow summer dinner happy muddy bubble giggle puppy accept occur assume balloon committee
bookkeeper success possess suggest middle difficult ugly hungry yogurt gym typing flying weight height knight wrinkle
awkward owl crowd bowl elbow swim twist dwarf obvious above oven woven bargain umbrella chimney column autumn island
""".split()

_NAMES = """
Alex Ben Chloe David Emma Frank Grace Henry Iris Jack Kate Liam Mary Noah Olive Peter Quinn Rose Sam Tess Uma Vera
Will Xavier Yusuf Zoe Anna Bella Carl Diego Ella Felix Gina Hugo Isaac Julia Kevin Lucy Max Nina Oscar Paula Queenie
Rob Sofia Tom Ursula Victor Wendy Xena York Zack Monday Friday January August October Europe India Kenya Quebec Zurich
""".split()

_FIGURES = """
2026 1984 37 450 1863 72 905 618 3 14 29 56 80 247 1395 6820
""".split()

_MARKED = """
well. yes, thanks! really? don't it's "hello" (maybe) half-way and/or 10:45 $6.80 50% #1 you&me home; note: me@home
Sam, soon. why? wow! I'll "yes" (or) e-mail
""".split()

# A pleasant thing to copy, rather than "the quick brown fox" ten times over. Each has
# every letter, capital and figure, so one page is enough to write anything.
PASSAGES: Tuple[Tuple[str, ...], ...] = (
    (
        "Dear Quinn, thank you for the quiet, lazy week.",
        "Kate and Oscar came by at 10:45 with six jars of",
        "plum jam, so we all drove to Lake View again and",
        "had a picnic near Grey House. It rained, of course!",
        "Could you visit in July or August? Emma, Ruby and",
        "Xavier get here on the 27th; they'd love to see",
        "Fort William, Bath & New York. It's only $38.69.",
        "My best to Uncle Pete, Tess and Sam. Zoe",
    ),
    (
        "On Monday 29 July, Grace and Henry moved into an",
        "old brick house on Quebec Drive. Tom fixed the roof,",
        "then Frank painted every bedroom a quiet yellow.",
        "\"Just one more box,\" said Xena, but Victor's van was",
        "still half full at 10:35! By August they had 48 jars",
        "of jam, two lazy cats and some basil. Kim, Paula and",
        "Zack go most weeks; Uncle Ed (he's 67) and Rose too.",
        "Call or write. With love, Nina, Iris, Sam, Lucy, Yusuf",
    ),
    (
        "Pack your bag tonight: tickets, passport, warm",
        "gloves and that funny orange hat. We'll meet Kate,",
        "Ben & Dora outside Liverpool Station at 8:20, by",
        "Exit 9. Remember what Quinn told us: always judge",
        "a journey by its lunch! Mia, Jo and Victor made some",
        "quite crazy pies. If it rains, so what? Call Amy or",
        "Yusuf on 555-0137, or text Xavier, Uma or Hal.",
        "Zoe's room is 46. Oh, and Fred says: Trust Grandpa. Nan",
    ),
    (
        "Notes from Tuesday: Omar, Isla, Sam and Anna agree",
        "the bridge project needs six extra weeks, maybe 7.",
        "The new budget is $43,900, about 12% above plan.",
        "Everyone liked the quieter engine; nobody missed",
        "the buzzing. Yusuf asked: \"Which colour, Xavier?\"",
        "We chose deep blue/grey, like Uncle Vic's old jacket.",
        "Email Bea, Fay & Kim at me@home. Call Dr. Max (#586).",
        "Good luck in Quito, Paris, Rome, Lima, Haifa and Zurich.",
        "See you in June - bring biscuits!",
    ),
)

# How often each letter and common pair turns up in English, roughly, per hundred.
_LETTERS = dict(zip("etaoinshrdlcumwfgypbvkjxqz", (
    12.7, 9.1, 8.2, 7.5, 7.0, 6.7, 6.3, 6.1, 6.0, 4.3, 4.0, 2.8, 2.8, 2.4, 2.4, 2.2, 2.0, 2.0, 1.9, 1.5, 1.0, .8, .15,
    .15, .1, .07)))
_PAIRS = dict(zip(
    "th he in er an re on at en nd ti es or te of ed is it al ar st to nt ng se ha as ou io le ve co me de hi ri ro ic "
    "ne ea ra ce li ch ll be ma si om ur ca el ta la ns di fo ho pe ec pr no ct us ac ot il tr ly nc et ut ss so rs un "
    "lo wa ge ie wh ee wi em ad ol rt po we na ul ni ts mo ow pa im mi ai sh ir su id os iv ia am fi ci vi pl ig tu ev "
    "ld ry mp fe bl ab gh ty op wo sa ay ex ke fr oo av ag if ap gr od bo sp rd do uc bu ei ov by rm ep tt oc fa ef cu "
    "rn sc gi da yo cr cl du ga qu ue ff ba ey ls va um pp ua up lu go ht ru ug ds lt pi rc rr eg au ck ew mu br bi pt "
    "ak pu ui rg ib tl ny ki rk ys ob mm fu ph og ms ye ud mb ip ub oi rl gu dr hr cc tw ft wn nu af hu nn eo vo rv nf "
    "xp gn sm fl iz ok nl my gl aw ju oa eq sy sl ps jo lf nv je nk kn gs dy hy ze ks xt bs ik dd pt pl zz".split(),
    range(200, 0, -1)))


def next_words(hand: Hand, count: int, skip: Sequence[str] = (), max_letters: int = 12) -> List[str]:
    """The most useful words to write next, given what this hand has already shown.

    Letters never seen matter most, then letters seen once or twice, then how
    pairs of letters join. The first few are always ordinary lowercase words.
    """
    letters, pairs = _seen(hand)
    done = Counter(w.text for w in hand.words) + Counter(skip) + Counter(skip)
    pool = [w for w in dict.fromkeys(_WORDS + _NAMES + _FIGURES + _MARKED) if len(w) <= max_letters]
    joins = 0.3 if hand.style == "print" else 1.0
    chosen: List[str] = []
    while pool and len(chosen) < count:
        best = max(pool, key=lambda w: _worth(w, letters, pairs, joins) / (1 + 2 * done[w]) ** 2)
        pool.remove(best)
        chosen.append(best)
        letters.update(best)
        pairs.update(a + b for a, b in zip(best, best[1:]))
    return chosen


def passage(hand: Hand) -> List[str]:
    """A short text to copy, picked for what this hand is still missing."""
    letters, pairs = _seen(hand)
    joins = 0.3 if hand.style == "print" else 1.0
    if not hand.words:
        return list(PASSAGES[0])
    return list(max(PASSAGES, key=lambda lines: sum(
        _worth(w, letters, pairs, joins) for w in " ".join(lines).split())))


def _seen(hand: Hand) -> Tuple[Counter, Counter]:
    letters: Counter = Counter()
    pairs: Counter = Counter()
    for w in hand.words:
        if w.status == "ok":
            letters.update(w.text)
            pairs.update(a + b for a, b in zip(w.text, w.text[1:]))
    return letters, pairs


def _worth(word: str, letters: Counter, pairs: Counter, joins: float) -> float:
    fresh: Dict[str, float] = {}
    for i, c in enumerate(word):
        seen = letters[c] + word[:i].count(c)
        fresh[f"{c}{seen}"] = _WEIGHT.get(c, 0.0) / (1 + seen) ** 1.6
    total = sum(fresh.values())
    for a, b in zip(word, word[1:]):
        total += joins * 0.012 * _PAIRS.get(a + b, 0) / (1 + pairs[a + b]) ** 1.5
    return total / (len(word) + 2.0) ** 0.75


_WEIGHT = {
    **{c: 3.0 + 0.35 * f for c, f in _LETTERS.items()}, **dict.fromkeys(UPPER, 1.15), **dict.fromkeys(DIGITS, 1.0),
    **dict.fromkeys(MARKS, 0.35), ".": 0.9, ",": 0.9, "'": 0.7, "?": 0.6, "!": 0.5,
}

assert set(_WEIGHT) == set(LOWER + UPPER + DIGITS + MARKS)

__all__ = ["PASSAGES", "next_words", "passage"]
