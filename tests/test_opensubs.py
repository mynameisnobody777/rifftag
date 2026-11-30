"""OpenSubtitles client: hash, parsing, ranking, naming, and the HTTP
conversation — all from fakes, never the network."""

import io
import json
import struct
import urllib.error
import urllib.parse

import pytest

from rifftag import opensubs


SEARCH = {"total_pages": 1, "data": [
    {"id": "1", "attributes": {
        "language": "en", "release": "Movie.2001.1080p.BluRay",
        "download_count": 900, "moviehash_match": False,
        "hearing_impaired": False, "machine_translated": False,
        "feature_details": {"title": "Movie", "year": 2001},
        "files": [{"file_id": 111, "file_name": "Movie.2001.srt"}]}},
    {"id": "2", "attributes": {
        "language": "en", "release": "Movie.2001.WEB",
        "download_count": 50, "moviehash_match": True,
        "hearing_impaired": False,
        "feature_details": {"title": "Movie", "year": 2001},
        "files": [{"file_id": 222, "file_name": "Movie.WEB.srt"}]}},
    {"id": "3", "attributes": {"language": "en", "files": []}},
    {"id": "4", "attributes": {
        "language": "en", "release": "Movie SDH", "download_count": 5000,
        "hearing_impaired": True,
        "files": [{"file_id": 333, "file_name": "sdh.srt"}]}},
    {"id": "5", "attributes": {
        "language": "en", "release": "MT", "download_count": 9999,
        "ai_translated": True,
        "files": [{"file_id": 444, "file_name": "mt.srt"}]}},
]}


def test_movie_hash_matches_the_published_algorithm(tmp_path):
    f = tmp_path / "v.mkv"
    data = bytes(range(256)) * 1024        # 256 KiB, varied content
    f.write_bytes(data)
    size = len(data)
    head = struct.unpack("<8192Q", data[:65536])
    tail = struct.unpack("<8192Q", data[-65536:])
    expect = (size + sum(head) + sum(tail)) & 0xFFFFFFFFFFFFFFFF
    assert opensubs.movie_hash(f) == f"{expect:016x}"
    assert len(opensubs.movie_hash(f)) == 16


def test_movie_hash_none_for_tiny_files(tmp_path):
    f = tmp_path / "tiny.mp4"
    f.write_bytes(b"x" * 1000)
    assert opensubs.movie_hash(f) is None


def test_parse_skips_entries_without_files():
    results = opensubs.parse_search(SEARCH)
    assert [r.file_id for r in results] == [111, 222, 333, 444]
    assert results[0].what == "Movie (2001)"
    assert results[3].machine_translated          # ai_translated counts


def test_rank_puts_exact_match_first_and_machine_last():
    ranked = opensubs.rank(opensubs.parse_search(SEARCH))
    assert [r.file_id for r in ranked] == [222, 111, 333, 444]


def test_rank_dedupes_and_keeps_hash_flag():
    a = opensubs.parse_search(SEARCH)
    b = opensubs.parse_search(SEARCH)
    a[0].hash_match = True                        # the hash search found 111
    ranked = opensubs.rank(b + a)
    assert len(ranked) == 4
    assert {r.file_id for r in ranked if r.hash_match} == {111, 222}


def test_sidecar_path_uses_three_letter_code_and_never_overwrites(tmp_path):
    video = tmp_path / "Movie (2001).mkv"
    video.write_bytes(b"")
    first = opensubs.sidecar_path(video, "en")
    assert first.name == "Movie (2001).eng.srt"
    first.write_text("x")
    assert opensubs.sidecar_path(video, "en").name == "Movie (2001).eng.2.srt"
    assert opensubs.sidecar_path(video, "pt-br").name == "Movie (2001).por.srt"
    assert opensubs.sidecar_path(video, "en", sdh=True).name == \
        "Movie (2001).eng.sdh.srt"


def test_sidecar_names_read_back_by_the_embedder(tmp_path):
    from rifftag import subtitles
    video = tmp_path / "Movie (2001).mkv"
    for lang, sdh in (("en", False), ("fr", False), ("en", True)):
        side = subtitles.parse_sidecar(video,
                                       opensubs.sidecar_path(video, lang, sdh))
        assert side.language == {"en": "eng", "fr": "fre"}[lang]
        assert side.sdh == sdh


# --- the HTTP conversation, faked ---

class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeServer:
    def __init__(self):
        self.calls = []
        self.handlers = {}

    def __call__(self, request, timeout=None):
        url = request.full_url
        parsed = urllib.parse.urlparse(url)
        body = json.loads(request.data) if request.data else None
        headers = {k.lower(): v for k, v in request.header_items()}
        self.calls.append((request.get_method(), parsed, body, headers))
        for key, handler in self.handlers.items():
            if key in url:
                out = handler(parsed, body, headers)
                if isinstance(out, Exception):
                    raise out
                return _Resp(out if isinstance(out, bytes)
                             else json.dumps(out).encode())
        raise AssertionError(f"unexpected request {url}")


def _http_error(code, message=""):
    return urllib.error.HTTPError(
        "u", code, "err", {}, io.BytesIO(json.dumps(
            {"message": message}).encode()))


@pytest.fixture
def server(monkeypatch):
    fake = FakeServer()
    monkeypatch.setattr(opensubs.urllib.request, "urlopen", fake)
    monkeypatch.setattr(opensubs.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def film(tmp_path):
    f = tmp_path / "Movie (2001).mkv"
    f.write_bytes(b"\x01" * 200_000)
    return f


FEATURES = {"data": [
    {"id": "9", "attributes": {"title": "Movie Reviews: Movie", "year": "2001",
                               "imdb_id": 99, "subtitles_count": 0}},
    {"id": "1", "attributes": {"title": "movie", "year": "2001",
                               "imdb_id": 6225520, "tmdb_id": 450322,
                               "subtitles_count": 67}},
    {"id": "2", "attributes": {"title": "Movie", "year": "1980",
                               "tmdb_id": 5, "subtitles_count": 300}},
]}


def _q(call):
    return dict(urllib.parse.parse_qsl(call[1].query))


def test_search_sends_key_agent_and_sorted_lowercase_params(server, film):
    server.handlers["/features"] = lambda p, b, h: FEATURES
    server.handlers["/subtitles"] = lambda p, b, h: SEARCH
    client = opensubs.OpenSubtitles("KEY", user_agent="RiffTag v0.7.2")
    results = client.search(film, "EN")
    hash_call, feature_call, by_id = server.calls
    for _m, parsed, _b, headers in server.calls:
        assert headers["api-key"] == "KEY"
        assert headers["user-agent"] == "RiffTag v0.7.2"
        keys = [k for k, _ in urllib.parse.parse_qsl(parsed.query)]
        assert keys == sorted(keys)
    assert _q(hash_call) == {"languages": "en",
                             "moviehash": opensubs.movie_hash(film)}
    assert _q(feature_call) == {"query": "movie", "type": "movie",
                                "year": "2001"}
    assert _q(by_id) == {"languages": "en", "tmdb_id": "450322"}
    assert results[0].file_id == 222


def test_pick_feature_wants_same_title_and_year():
    feats = opensubs.parse_features(FEATURES)
    assert opensubs.pick_feature(feats, "Movie", "2001").tmdb_id == 450322
    assert opensubs.pick_feature(feats, "Movie", "1980").tmdb_id == 5
    # no year: the one with the most subtitles
    assert opensubs.pick_feature(feats, "MOVIE").tmdb_id == 5
    assert opensubs.pick_feature(feats, "Other", "2001") is None


def test_year_tag_fills_in_for_a_title_only_name(server, tmp_path):
    f = tmp_path / "Movie.mkv"
    f.write_bytes(b"")
    server.handlers["/features"] = lambda p, b, h: FEATURES
    server.handlers["/subtitles"] = lambda p, b, h: SEARCH
    opensubs.OpenSubtitles("KEY").search(f, "en", year="2001-05-01")
    assert _q(server.calls[0])["year"] == "2001"
    assert _q(server.calls[1])["tmdb_id"] == "450322"


def test_unknown_film_falls_back_to_name_search_filtered(server, tmp_path):
    """The loose query brings back other films; only the matching title
    is kept (Dave's Mark Felt / Christmas Cottage results, 2026-11-29)."""
    f = tmp_path / "Movie (2001).mkv"
    f.write_bytes(b"")
    server.handlers["/features"] = lambda p, b, h: {"data": []}
    mixed = json.loads(json.dumps(SEARCH))
    mixed["data"][0]["attributes"]["feature_details"]["title"] = "Mark Felt"
    server.handlers["/subtitles"] = lambda p, b, h: mixed
    results = opensubs.OpenSubtitles("KEY").search(f, "en")
    assert [r.file_id for r in results] == [222]
    assert _q(server.calls[-1])["query"] == "movie"


def test_search_tv_episode_by_show_id(server, tmp_path):
    ep = tmp_path / "Mr. Robot - S02E03 - Name.mkv"
    ep.write_bytes(b"")                         # too small to hash
    server.handlers["/features"] = lambda p, b, h: {"data": [
        {"attributes": {"title": "mr. robot", "year": "2015",
                        "tmdb_id": 62560, "subtitles_count": 71}}]}
    server.handlers["/subtitles"] = lambda p, b, h: SEARCH
    opensubs.OpenSubtitles("KEY").search(ep, "en")
    feature_call, by_id = server.calls
    assert _q(feature_call) == {"query": "mr robot", "type": "tvshow"}
    assert _q(by_id) == {"episode_number": "3", "languages": "en",
                         "parent_tmdb_id": "62560", "season_number": "2"}


def test_typed_query_is_not_cut_at_the_dot(server, film):
    server.handlers["/features"] = lambda p, b, h: {"data": []}
    server.handlers["/subtitles"] = lambda p, b, h: {"data": []}
    opensubs.OpenSubtitles("KEY").search(film, "en", query="Mr. Robot")
    assert "/subtitles" not in server.calls[0][1].path, "typed: no hash"
    assert _q(server.calls[0])["query"] == "mr robot"


def test_no_key_is_a_friendly_error(film):
    with pytest.raises(opensubs.OpenSubsError, match="opensubtitles.com"):
        opensubs.OpenSubtitles("").search(film)


def _download_server(server, content=b"1\n00:00:01,000 --> 00:00:02,000\nHi\n"):
    server.handlers["/login"] = lambda p, b, h: {
        "token": "TOK", "base_url": "vip-api.opensubtitles.com"}
    server.handlers["/download"] = lambda p, b, h: {
        "link": "https://dl.example/file.srt", "remaining": 17,
        "file_name": "x.srt"}
    server.handlers["dl.example"] = lambda p, b, h: content


def test_download_logs_in_uses_base_url_and_saves_sidecar(server, film):
    _download_server(server)
    client = opensubs.OpenSubtitles("KEY", "dave", "pw")
    result = opensubs.Result(file_id=222, file_name="x.srt", language="en")
    path = client.download(film, result)
    assert path.name == "Movie (2001).eng.srt"
    assert path.read_bytes().startswith(b"1\n00:00:01")
    assert client.remaining == 17 and client.token == "TOK"
    methods = [(m, p.netloc, p.path) for m, p, _b, _h in server.calls]
    assert methods[0] == ("POST", "api.opensubtitles.com", "/api/v1/login")
    assert methods[1] == ("POST", "vip-api.opensubtitles.com",
                          "/api/v1/download")
    assert server.calls[0][2] == {"username": "dave", "password": "pw"}
    assert server.calls[1][2] == {"file_id": 222}
    assert server.calls[1][3]["authorization"] == "Bearer TOK"
    assert not list(film.parent.glob(".*.part"))


def test_saved_token_skips_login(server, film):
    _download_server(server)
    client = opensubs.OpenSubtitles("KEY", "dave", "pw", token="OLD")
    client.download(film, opensubs.Result(file_id=1, language="en"))
    assert "/login" not in [p.path[-6:] for _m, p, _b, _h in server.calls]
    assert server.calls[0][3]["authorization"] == "Bearer OLD"


def test_expired_token_logs_in_again_once(server, film):
    _download_server(server)
    first = {"n": 0}

    def download(p, b, h):
        first["n"] += 1
        if first["n"] == 1:
            return _http_error(401, "invalid token")
        return {"link": "https://dl.example/f.srt", "remaining": 3}
    server.handlers["/download"] = download
    client = opensubs.OpenSubtitles("KEY", "dave", "pw", token="OLD")
    client.download(film, opensubs.Result(file_id=1, language="en"))
    assert client.token == "TOK" and client.remaining == 3


def test_bad_password_is_explained(server, film):
    server.handlers["/login"] = lambda p, b, h: _http_error(401, "bad")
    client = opensubs.OpenSubtitles("KEY", "dave", "wrong")
    with pytest.raises(opensubs.OpenSubsError, match="username or password"):
        client.download(film, opensubs.Result(file_id=1))


def test_quota_used_up(server, film):
    _download_server(server)
    server.handlers["/download"] = lambda p, b, h: _http_error(
        406, "You have downloaded your allowed 20 subtitles for 24h")
    client = opensubs.OpenSubtitles("KEY", token="T")
    with pytest.raises(opensubs.QuotaError, match="allowance"):
        client.download(film, opensubs.Result(file_id=1))
    assert not list(film.parent.glob("*.srt"))


def test_quota_reported_in_body(server, film):
    _download_server(server)
    server.handlers["/download"] = lambda p, b, h: {
        "remaining": 0, "reset_time": "5 hours", "message": "quota"}
    with pytest.raises(opensubs.QuotaError, match="5 hours"):
        opensubs.OpenSubtitles("KEY", token="T").download(
            film, opensubs.Result(file_id=1))


def test_rate_limit_is_ridden_out(server, film):
    n = {"calls": 0}

    def search(p, b, h):
        n["calls"] += 1
        return _http_error(429) if n["calls"] == 1 else {"data": []}
    server.handlers["/subtitles"] = search
    server.handlers["/features"] = lambda p, b, h: {"data": []}
    opensubs.OpenSubtitles("KEY").search(film, "en", query="Movie")
    assert n["calls"] == 2


def test_is_video():
    assert opensubs.is_video("a.MKV") and opensubs.is_video("b.mp4")
    assert not opensubs.is_video("c.mp3")


def test_empty_search_says_what_it_looked_for(server, tmp_path):
    f = tmp_path / "Some Film (1999).mkv"
    f.write_bytes(b"")
    server.handlers["/features"] = lambda p, b, h: {"data": []}
    server.handlers["/subtitles"] = lambda p, b, h: {"data": []}
    results = opensubs.OpenSubtitles("KEY").search(f, "en")
    assert results == []
    assert "Some Film (1999)" in results.note
    assert "no film by that exact name" in results.note


def test_found_search_notes_the_route(server, film):
    server.handlers["/features"] = lambda p, b, h: FEATURES
    server.handlers["/subtitles"] = lambda p, b, h: SEARCH
    results = opensubs.OpenSubtitles("KEY").search(film, "en")
    assert "Movie (2001)" in results.note
