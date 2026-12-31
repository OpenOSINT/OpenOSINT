"""Sites sherlock's maintainers list as giving false positives.

A copy of false_positive_exclusions.txt from the sherlock-project/sherlock repository (MIT licence),
taken on 2026-12-17. sherlock downloads that file only together with its online site list, which
OpenOSINT does not use. Refresh it when sherlock releases a new version.
"""

FALSE_POSITIVE_SITES: frozenset[str] = frozenset({
    "APClips",
    "Airliners",
    "AniWorld",
    "Apple Developer",
    "Apple Discussions",
    "Archive.org",
    "Championat",
    "Chatujme.cz",
    "Codolio",
    "DeviantArt",
    "Discord.bio",
    "GaiaOnline",
    "GeeksforGeeks",
    "Hashnode",
    "Hubski",
    "Instapaper",
    "Linktree",
    "Memrise",
    "ObservableHQ",
    "Odysee",
    "PCGamer",
    "Rarible",
    "Realmeye",
    "Reddit",
    "ReverbNation",
    "RocketTube",
    "Scribd",
    "Shelf",
    "SlideShare",
    "Spotify",
    "TryHackMe",
    "Velomania",
    "Vero",
    "Wikipedia",
    "YandexMusic",
    "authorSTREAM",
    "dailykos",
    "fixya",
    "hunting",
    "igromania",
    "interpals",
    "mercadolivre",
    "opennet",
    "phpRU",
    "social.tchncs.de",
    "xHamster",
})

# Never sent a request, by the scan or by the fallback list. dmoj.ca redirects sherlock to a 1 MB gzip
# file that unpacks to 1 GB, and with enough memory sherlock then reports an account for any name.
# sherlock_guard.py repeats this name, because it cannot import from openosint.
NEVER_QUERIED: frozenset[str] = frozenset({"DMOJ"})
