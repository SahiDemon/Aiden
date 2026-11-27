"""'Play my favorites' means Liked Songs: play a shuffled batch of saved tracks."""
import asyncio

from src.media.spotify_client import SpotifyClient


def make_client(total, tracks):
    c = SpotifyClient.__new__(SpotifyClient)
    calls = []

    async def fake_request(method, path, params=None, json_body=None):
        calls.append((method, path, dict(params or {})))
        if (params or {}).get("limit") == 1:
            return {"total": total}
        return {"items": tracks}

    c._api_request = fake_request
    return c, calls


def test_returns_shuffled_track_uris_from_a_random_window():
    tracks = [{"track": {"uri": f"spotify:track:{i}"}} for i in range(5)]
    c, calls = make_client(768, tracks)
    uris = asyncio.run(c.get_liked_track_uris(50))
    assert sorted(uris) == sorted(t["track"]["uri"] for t in tracks)
    assert calls[1][2]["limit"] == 50 and 0 <= calls[1][2]["offset"] <= 718


def test_empty_library_and_local_tracks():
    c, _ = make_client(0, [])
    assert asyncio.run(c.get_liked_track_uris()) == []
    tracks = [{"track": {"uri": "spotify:local:x", "is_local": True}}, {"track": None}, {"track": {"uri": "spotify:track:ok"}}]
    c, _ = make_client(3, tracks)
    assert asyncio.run(c.get_liked_track_uris()) == ["spotify:track:ok"]
