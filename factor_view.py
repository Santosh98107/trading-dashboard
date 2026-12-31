"""Display-only split of the signal's score reasons into bullish (+), bearish (-) and neutral notes. Never changes a score or a signal.
Reason texts come from the scoring code, e.g. "Price below EMA20 (+1 bearish)" or "SuperTrend bearish (+2)": the number there is how much it ADDED to that side.
Here a bearish reason is shown with a minus sign, a bullish one with a plus sign, so + always reads as bullish and - as bearish."""
import re

_SIGNED = re.compile(r"\((?:\+)?([\d.]+)\s*(bullish|bearish)\)", re.I)
_PLAIN = re.compile(r"\(\+([\d.]+)\)")
_BULL = ("bullish", "above", "rising", "higher highs", "supportive of bullish")
_BEAR = ("bearish", "below", "falling", "lower lows")


def side_of(text):
    """'bull', 'bear' or 'neutral' for one reason line."""
    t = str(text)
    m = _SIGNED.search(t)
    if m:
        return "bull" if m.group(2).lower() == "bullish" else "bear"
    low = t.lower()
    if "-di dominant" in low or "weakening" in low:        # scoring adds these to the bearish side
        return "bear"
    if "+di dominant" in low or "improving" in low:
        return "bull"
    nb, nr = sum(k in low for k in _BULL), sum(k in low for k in _BEAR)
    if nb == nr:
        return "neutral"
    return "bull" if nb > nr else "bear"


def signed(text, side):
    """Rewrite the points in a reason: '(+1 bearish)' -> '(-1 bearish)', '(+2)' on a bearish line -> '(-2)'; bullish lines keep '+'."""
    t = str(text)
    if side == "bear":
        t = _SIGNED.sub(lambda m: f"(-{m.group(1)} {m.group(2).lower()})", t)
        t = _PLAIN.sub(lambda m: f"(-{m.group(1)})", t)
    elif side == "bull":
        t = _SIGNED.sub(lambda m: f"(+{m.group(1)} {m.group(2).lower()})", t)
    return t


def split(reasons):
    bull, bear, other = [], [], []
    for r in reasons or []:
        s = side_of(r)
        (bull if s == "bull" else bear if s == "bear" else other).append(signed(r, s))
    return bull, bear, other
