import os
import time

from services.tts.tts_service import TTSService


def test_tts_cache_stats_counts_mp3(tmp_path):
    service = TTSService(cache_dir=str(tmp_path))

    # Put an MP3-headed blob (starts with b'ID3') into cache, with size > 1MB so cache_size_mb > 0
    service._put_cache("k", b"ID3" + b"x" * (1024 * 1024))

    stats = service.get_stats()
    assert stats["cache_entries"] == 1
    assert stats["cache_size_mb"] > 0


def test_tts_cache_evicts_lru_entries_at_the_documented_cap(tmp_path):
    service = TTSService(
        cache_dir=str(tmp_path),
        cache_max_entries=2,
        cache_ttl_seconds=10**12,
    )
    service._put_cache("first", b"ID3first")
    service._put_cache("second", b"ID3second")
    os.utime(tmp_path / "first.mp3", (100, 100))
    os.utime(tmp_path / "second.mp3", (200, 200))

    # A hit refreshes first's mtime, making second the least-recently used.
    assert service._get_cached("first") == b"ID3first"
    service._put_cache("third", b"ID3third")

    assert sorted(path.name for path in tmp_path.iterdir()) == ["first.mp3", "third.mp3"]


def test_tts_cache_removes_expired_entries_on_access(tmp_path):
    service = TTSService(
        cache_dir=str(tmp_path),
        cache_max_entries=10,
        cache_ttl_seconds=5,
    )
    service._put_cache("stale", b"ID3stale")
    stale_path = tmp_path / "stale.mp3"
    expired_at = time.time() - 10
    os.utime(stale_path, (expired_at, expired_at))

    assert service._get_cached("stale") is None
    assert not stale_path.exists()


def test_tts_cache_profile_serialization_has_unambiguous_field_boundaries(tmp_path):
    service = TTSService(cache_dir=str(tmp_path))

    key_a = service._cache_key("text", "endpoint:x", "model|part", "voice", 1.0)
    key_b = service._cache_key("text", "endpoint:x", "model", "part|voice", 1.0)

    assert key_a != key_b
