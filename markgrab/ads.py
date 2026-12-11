"""Tell ads from the real video. Pure string checks, no network: the callers measure durations.

Three signals are used together, because no single one is reliable:
  * the URL points at an ad network or ad-serving path (is_ad_url),
  * the HTML element carrying it sits in an ad container (is_ad_attr),
  * it is very short (callers compare a measured duration with AD_MAX_S)."""
from __future__ import annotations

import re

AD_MAX_S = 45.0  # pre-rolls, bumpers and previews are shorter than this; the main video usually is not

_AD_HOSTS = (
    "doubleclick", "googlesyndication", "googleadservices", "adservice", "adsystem",
    "exoclick", "exosrv", "juicyads", "trafficjunky", "adsterra", "popads", "popcash", "propellerads", "tsyndicate",
    "realsrv", "magsrv", "adnxs", "adsrvr", "ad-delivery", "imasdk", "moatads", "pubmatic", "rubiconproject",
    "outbrain", "taboola", "criteo", "clickadu", "hilltopads", "ero-advertising", "trafficstars", "bidgear",
    "adcash", "mgid", "yllix", "plugrush", "tubecorporate", "a-ads", "adserver", "adtng",
)
_AD_URL = re.compile(
    r"(%s)|(/|[?&=_.-])(ads?|adv|advert\w*|vast|vmap|vpaid|preroll|pre-roll|midroll|postroll|sponsor\w*|"
    r"banner|bumper|adserving|tracking|pixel)([/?&=_.-]|$)" % "|".join(re.escape(h) for h in _AD_HOSTS),
    re.I)
_AD_ATTR = re.compile(r"(^|[\s_-])(ads?|advert\w*|advertisement|preroll|sponsor\w*|ima-ad|vast)($|[\s_-])", re.I)


def is_ad_url(url: str) -> bool:
    """True for URLs of ad networks or ad-serving paths (VAST/VMAP tags, pre-roll files, trackers)."""
    return bool(url and _AD_URL.search(url))


def is_ad_attr(*values: str | None) -> bool:
    """True when a class/id/data attribute marks the element as an ad container."""
    return any(v and _AD_ATTR.search(v) for v in values)
