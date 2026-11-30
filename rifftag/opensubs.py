"""Subtitle downloads from OpenSubtitles.com (REST API v1).

Dave asked for it 2026-11-29 ("a button to download srt files for video"),
after replacing FileBot, which does the same thing from the same site.

Why OpenSubtitles.com: it is the biggest library, it is what FileBot, Plex
and Kodi's add-ons use, and it matches by **file hash** — a fingerprint of
the exact video file — so a hit is a subtitle timed for *that* release, not
just the same film. Name search is the fallback.

What the API needs (learned from subliminal's provider, MIT, since the
official Stoplight docs are JavaScript-only and could not be fetched):

* every request carries ``Api-Key`` (each user's own *consumer* key from
  opensubtitles.com/consumers — a key baked into a GPL program would be
  public the day it shipped, same reasoning as TMDB) and a ``User-Agent``
  naming the app and version (``RiffTag v0.8``);
* **searching** needs only the key; **downloading** needs a logged-in user:
  ``POST /login`` with username + password gives a bearer token (about 24 h)
  and a ``base_url`` (VIP accounts get ``vip-api.``);
* ``GET /subtitles`` wants its parameters sorted and lower-case, otherwise
  the server answers with a redirect;
* ``POST /download {file_id}`` returns a short-lived ``link`` plus
  ``remaining`` (downloads left today). Free accounts get a small daily
  allowance; the reply's ``reset_time_utc`` says when it refills.

Parsing is split from fetching so the shapes are tested from recorded JSON
and the suite never touches the network.
"""

from __future__ import annotations

import json
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import subtitles, tmdb

API_HOST = "api.opensubtitles.com"
TIMEOUT = 30
#: a login token lasts about a day; renew a little early
TOKEN_LIFETIME = 23 * 3600

#: files the download is offered for (what RiffTag lists as video)
VIDEO_EXTS = (".mkv", ".mp4", ".m4v", ".webm", ".avi", ".mov")

KEY_HINT = ("OpenSubtitles needs a free account and API key.\n"
            "1. Sign up at opensubtitles.com.\n"
            "2. Go to opensubtitles.com/consumers → New consumer, and copy "
            "its API key.\n"
            "3. Put the key, your username and password into Options → "
            "OpenSubtitles account.")
LOGIN_HINT = ("OpenSubtitles did not accept the username or password — "
              "check them in Options → OpenSubtitles account.")
API_KEY_HINT = ("OpenSubtitles did not accept the API key — check it in "
                "Options → OpenSubtitles account (it is the consumer's API "
                "key, not your password).")

#: languages offered in the picker: OpenSubtitles code -> name
LANGUAGES: list[tuple[str, str]] = [
    ("en", "English"), ("es", "Spanish"), ("fr", "French"), ("de", "German"),
    ("it", "Italian"), ("pt-pt", "Portuguese"), ("pt-br", "Portuguese (BR)"),
    ("nl", "Dutch"), ("sv", "Swedish"), ("no", "Norwegian"),
    ("da", "Danish"), ("fi", "Finnish"), ("pl", "Polish"),
    ("ru", "Russian"), ("uk", "Ukrainian"), ("cs", "Czech"),
    ("el", "Greek"), ("tr", "Turkish"), ("ar", "Arabic"), ("he", "Hebrew"),
    ("hi", "Hindi"), ("ja", "Japanese"), ("ko", "Korean"),
    ("zh-cn", "Chinese (simplified)"), ("zh-tw", "Chinese (traditional)"),
    ("vi", "Vietnamese"), ("th", "Thai"), ("id", "Indonesian"),
    ("hu", "Hungarian"), ("ro", "Romanian"), ("hr", "Croatian"),
    ("sr", "Serbian"), ("bg", "Bulgarian"),
]


class OpenSubsError(Exception):
    """Anything the user should be told, worded for them."""


class QuotaError(OpenSubsError):
    """The daily download allowance is used up."""


class TokenExpired(OpenSubsError):
    """A 401 on an authorised call: log in again and retry once."""


def is_video(path: Path | str) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTS


# --- the file hash -------------------------------------------------------

_CHUNK = 65536


def movie_hash(path: Path | str) -> str | None:
    """OpenSubtitles' fingerprint: file size plus the 64-bit little-endian
    words of the first and last 64 KiB, summed modulo 2**64, as 16 hex
    digits. Reads 128 KiB however big the film is. ``None`` for files under
    128 KiB, which the algorithm is not defined for."""
    path = Path(path)
    size = path.stat().st_size
    if size < _CHUNK * 2:
        return None
    total = size
    with open(path, "rb") as f:
        for offset in (0, size - _CHUNK):
            f.seek(offset)
            words = struct.unpack(f"<{_CHUNK // 8}Q", f.read(_CHUNK))
            total = (total + sum(words)) & 0xFFFFFFFFFFFFFFFF
    return f"{total:016x}"


# --- results ---------------------------------------------------------------

@dataclass
class Result:
    file_id: int
    file_name: str = ""
    language: str = ""              # OpenSubtitles code, e.g. "en", "pt-br"
    release: str = ""
    downloads: int = 0
    hash_match: bool = False
    hearing_impaired: bool = False
    machine_translated: bool = False
    title: str = ""
    year: str = ""
    season: int | None = None
    episode: int | None = None

    @property
    def flags(self) -> str:
        return ", ".join(w for w, on in (
            ("exact file match", self.hash_match),
            ("SDH", self.hearing_impaired),
            ("machine-translated", self.machine_translated)) if on)

    @property
    def what(self) -> str:
        """The film or episode OpenSubtitles thinks this belongs to."""
        name = self.title + (f" ({self.year})" if self.year else "")
        if self.season is not None and self.episode is not None:
            name += f" S{self.season:02d}E{self.episode:02d}"
        return name


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_search(data: dict) -> list[Result]:
    out = []
    for item in data.get("data") or []:
        a = item.get("attributes") or {}
        files = a.get("files") or []
        if not files or not _int(files[0].get("file_id")):
            continue
        fd = a.get("feature_details") or {}
        out.append(Result(
            file_id=int(files[0]["file_id"]),
            file_name=str(files[0].get("file_name") or ""),
            language=str(a.get("language") or ""),
            release=str(a.get("release") or ""),
            downloads=_int(a.get("download_count")) or 0,
            hash_match=bool(a.get("moviehash_match")),
            hearing_impaired=bool(a.get("hearing_impaired")),
            machine_translated=bool(a.get("machine_translated")
                                    or a.get("ai_translated")),
            title=str(fd.get("title") or fd.get("parent_title") or ""),
            year=str(fd.get("year") or ""),
            season=_int(fd.get("season_number")),
            episode=_int(fd.get("episode_number"))))
    return out


def rank(results: list[Result]) -> list[Result]:
    """Best first: an exact file match, then human-made over machine-made,
    then plain over SDH, then the most downloaded. Duplicates (the same
    file found by hash *and* by name) are dropped."""
    seen, unique = set(), []
    for r in results:
        if r.file_id in seen:
            # keep the hash flag if the hash search found it too
            for u in unique:
                if u.file_id == r.file_id:
                    u.hash_match = u.hash_match or r.hash_match
            continue
        seen.add(r.file_id)
        unique.append(r)
    return sorted(unique, key=lambda r: (not r.hash_match,
                                         r.machine_translated,
                                         r.hearing_impaired,
                                         -r.downloads))


def sidecar_path(video: Path, language: str, sdh: bool = False,
                 ext: str = ".srt") -> Path:
    """``Movie (2001).eng.srt`` beside the video — the three-letter code
    Dave's own sidecars use, and what :mod:`rifftag.subtitles` reads back
    when embedding. Never overwrites: a second English file becomes
    ``.eng.2.srt`` (the embedder ignores the number)."""
    video = Path(video)
    base = language.split("-")[0].lower()
    code = subtitles._LANGS.get(base, (base or "und", ""))[0]
    stem = f"{video.stem}.{code}" + (".sdh" if sdh else "")
    candidate = video.with_name(stem + ext)
    n = 2
    while candidate.exists():
        candidate = video.with_name(f"{stem}.{n}{ext}")
        n += 1
    return candidate


class Found(list):
    """Search results plus a one-line account of how they were found, so an
    empty list can say *what* was looked for (Dave saw "nothing" once,
    2026-11-29, and there was no way to tell why)."""
    note: str = ""


def _found(results, note: str) -> "Found":
    out = Found(results)
    out.note = note
    return out


@dataclass
class Feature:
    """A film or show as OpenSubtitles knows it."""
    title: str
    year: str = ""
    tmdb_id: int | None = None
    imdb_id: int | None = None
    subtitles: int = 0


def _norm(text: str) -> str:
    """Titles compared without case, punctuation or spaces:
    "Mr. Robot" == "mr robot"."""
    return "".join(ch for ch in str(text).casefold() if ch.isalnum())


def parse_features(data: dict) -> list[Feature]:
    out = []
    for item in data.get("data") or []:
        a = item.get("attributes") or {}
        f = Feature(title=str(a.get("title") or a.get("original_title") or ""),
                    year=str(a.get("year") or ""),
                    tmdb_id=_int(a.get("tmdb_id")) or None,
                    imdb_id=_int(a.get("imdb_id")) or None,
                    subtitles=_int(a.get("subtitles_count")) or 0)
        if f.tmdb_id or f.imdb_id:
            out.append(f)
    return out


def pick_feature(features: list[Feature], title: str,
                 year: str = "") -> Feature | None:
    """Same title (and year, when known); among those, the one with the most
    subtitles — so a review show or "making of" that merely mentions the
    film's name never wins. ``None`` rather than a guess."""
    same = [f for f in features if _norm(f.title) == _norm(title)]
    if year:
        dated = [f for f in same if f.year[:4] == str(year)[:4]]
        same = dated or [f for f in same if not f.year]
    return max(same, key=lambda f: f.subtitles, default=None)


# --- the client ------------------------------------------------------------

class OpenSubtitles:
    name = "OpenSubtitles"

    def __init__(self, api_key: str = "", username: str = "",
                 password: str = "", *, token: str = "",
                 base_url: str = "", user_agent: str = "RiffTag v1"):
        self.api_key = (api_key or "").strip()
        self.username = (username or "").strip()
        self.password = password or ""
        self.token = token or ""
        self.host = (base_url or API_HOST).strip().removeprefix(
            "https://").strip("/").removesuffix("/api/v1")
        self.user_agent = user_agent
        #: set by download(): what the server says is left today
        self.remaining: int | None = None
        self.reset_time = ""

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    @property
    def can_download(self) -> bool:
        return bool(self.api_key and (self.token
                                      or (self.username and self.password)))

    # -- transport --

    def _request(self, method: str, path: str, *, params=None, body=None,
                 auth: bool = False):
        if not self.api_key:
            raise OpenSubsError(KEY_HINT)
        url = f"https://{self.host}/api/v1/{path}"
        if params:
            # sorted, lower-case keys and values: anything else is answered
            # with a redirect, which costs a round trip and can drop headers
            clean = sorted((str(k).lower(), str(v).lower())
                           for k, v in params.items() if v not in (None, ""))
            url += "?" + urllib.parse.urlencode(clean)
        headers = {"Api-Key": self.api_key, "User-Agent": self.user_agent,
                   "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, data=data, headers=headers,
                                         method=method)
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT) as r:
                    raw = r.read()
                break
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))   # rate limit: ride it out
                    continue
                raise self._http_error(exc, path) from exc
            except urllib.error.URLError as exc:
                raise OpenSubsError(
                    f"Could not reach OpenSubtitles: {exc.reason}") from exc
            except TimeoutError as exc:
                raise OpenSubsError("OpenSubtitles did not answer in time.") from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OpenSubsError(
                "OpenSubtitles sent something that was not JSON.") from exc

    @staticmethod
    def _message(exc: urllib.error.HTTPError) -> str:
        try:
            data = json.loads(exc.read().decode("utf-8"))
        except Exception:
            return ""
        return str(data.get("message") or data.get("errors") or "")

    def _http_error(self, exc: urllib.error.HTTPError, path: str):
        message = self._message(exc)
        if exc.code == 401 and path == "login":
            return OpenSubsError(LOGIN_HINT)
        if exc.code in (401, 403) and "key" in message.lower():
            return OpenSubsError(API_KEY_HINT)
        if exc.code == 401:
            return TokenExpired("OpenSubtitles asked us to log in again.")
        if exc.code == 406 and path == "download":
            return QuotaError(
                "Today's OpenSubtitles download allowance is used up."
                + (f"\n{message}" if message else ""))
        if exc.code == 429:
            return OpenSubsError("OpenSubtitles is rate limiting us. Wait a "
                                 "few seconds and try again.")
        return OpenSubsError(f"OpenSubtitles returned {exc.code} {exc.reason}"
                             + (f": {message}" if message else ""))

    # -- account --

    def login(self) -> str:
        if not (self.username and self.password):
            raise OpenSubsError(KEY_HINT)
        data = self._request("POST", "login", body={
            "username": self.username, "password": self.password})
        token = data.get("token") or ""
        if not token:
            raise OpenSubsError(LOGIN_HINT)
        self.token = token
        if data.get("base_url"):
            self.host = str(data["base_url"]).removeprefix(
                "https://").strip("/").removesuffix("/api/v1")
        return token

    # -- search --

    def find_feature(self, guess) -> Feature | None:
        """The film or show itself, from ``GET /features``.

        Needed because ``/subtitles?query=`` is a loose word match: for "The
        Man Who Invented Christmas" (2017) only 10 of its first 50 hits were
        that film — the rest were *Mark Felt: The Man Who…*, *The Christmas
        Cottage* and the like (Dave, 2026-11-29). Searching by the feature's
        TMDB/IMDb id afterwards returns that film and nothing else."""
        if not guess.title:
            return None
        tv = guess.kind == "tv" and guess.season is not None
        params = {"query": guess.title, "type": "tvshow" if tv else "movie"}
        if guess.year and not tv:
            params["year"] = guess.year
        features = parse_features(self._request("GET", "features",
                                                 params=params))
        return pick_feature(features, guess.title, "" if tv else guess.year)

    def search(self, video: Path | str, language: str = "en",
               query: str = "", year: str = "") -> list[Result]:
        """Best first: the exact-file hash match, then subtitles for the film
        (or episode) identified by name, and only if that fails a loose name
        search filtered to matching titles. ``query`` replaces the file name;
        ``year`` fills in when the name has none (e.g. from the year tag)."""
        video = Path(video)
        found: list[Result] = []
        try:
            h = movie_hash(video)
        except OSError:
            h = None
        if h and not query:
            found += parse_search(self._request("GET", "subtitles", params={
                "moviehash": h, "languages": language}))
        # guess() takes a file name and drops the extension, so a typed
        # "Mr. Robot" needs one added or it would search for "Mr".
        guess = tmdb.guess(query + ".mkv" if query else video.name)
        if not guess.year and year and guess.kind == "movie":
            guess.year = str(year)[:4]
        if not guess.title:
            return _found(rank(found), "Could not read a title from the "
                          "file name — type one above.")
        tv = guess.kind == "tv" and guess.season is not None
        asked = (f"{guess.title} S{guess.season:02d}E{guess.episode:02d}"
                 if tv else guess.title + (f" ({guess.year})"
                                           if guess.year else ""))
        hashed = "exact-file match: " + ("found" if found else
                                          "none" if h else "not possible for this file")

        feature = self.find_feature(guess)
        if feature is not None:
            if tv:
                params = {"season_number": guess.season,
                          "episode_number": guess.episode,
                          "languages": language}
                if feature.tmdb_id:
                    params["parent_tmdb_id"] = feature.tmdb_id
                else:
                    params["parent_imdb_id"] = feature.imdb_id
            elif feature.tmdb_id:
                params = {"tmdb_id": feature.tmdb_id, "languages": language}
            else:
                params = {"imdb_id": feature.imdb_id, "languages": language}
            by_id = parse_search(self._request("GET", "subtitles",
                                               params=params))
            if by_id:
                return _found(rank(found + by_id),
                              f"Searched for “{asked}”; {hashed}.")

        params = {"query": guess.title, "languages": language}
        if tv:
            params.update(season_number=guess.season,
                          episode_number=guess.episode, type="episode")
        elif guess.year:
            params.update(year=guess.year, type="movie")
        loose = parse_search(self._request("GET", "subtitles", params=params))
        if not tv:
            same = [r for r in loose if _norm(r.title) == _norm(guess.title)]
            loose = same or loose
        where = ("OpenSubtitles knows the film but has no subtitles in this "
                 "language" if feature is not None else
                 "OpenSubtitles has no film by that exact name")
        return _found(rank(found + loose),
                      f"Searched for “{asked}”; {hashed}. {where}"
                      + ("; the closest name matches are listed."
                         if loose else "."))

    # -- download --

    def fetch(self, result: Result) -> bytes:
        """The subtitle file's bytes. Logs in first if needed, and once more
        if the saved token has expired."""
        if not self.token:
            self.login()
        try:
            data = self._request("POST", "download",
                                 body={"file_id": result.file_id}, auth=True)
        except TokenExpired:
            if not self.password:
                raise OpenSubsError(LOGIN_HINT) from None
            self.login()                     # stale token: one retry
            data = self._request("POST", "download",
                                 body={"file_id": result.file_id}, auth=True)
        self.remaining = _int(data.get("remaining"))
        self.reset_time = str(data.get("reset_time") or "")
        link = data.get("link")
        if not link:
            if self.remaining is not None and self.remaining <= 0:
                raise QuotaError(
                    "Today's OpenSubtitles download allowance is used up"
                    + (f" (resets in {self.reset_time})." if self.reset_time
                       else "."))
            raise OpenSubsError(str(data.get("message")
                                    or "OpenSubtitles gave no download link."))
        request = urllib.request.Request(link, headers={
            "User-Agent": self.user_agent})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as r:
                content = r.read()
        except (urllib.error.URLError, TimeoutError) as exc:
            raise OpenSubsError(f"Download failed: {exc}") from exc
        if not content:
            raise OpenSubsError("OpenSubtitles sent an empty file.")
        return content

    def download(self, video: Path | str, result: Result) -> Path:
        """Save the subtitle beside ``video`` and return its path. Written
        to a temp name and renamed, so a failed download leaves nothing."""
        content = self.fetch(result)
        ext = Path(result.file_name).suffix.lower()
        dest = sidecar_path(Path(video), result.language,
                            result.hearing_impaired,
                            ext if ext in subtitles.SUB_EXTS else ".srt")
        tmp = dest.with_name("." + dest.name + ".part")
        tmp.write_bytes(content)
        os.replace(tmp, dest)
        return dest
