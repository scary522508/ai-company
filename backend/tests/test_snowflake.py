"""Tests for core.snowflake module."""
import time
import threading
import pytest
from app.core.snowflake import Snowflake, snowflake_id, snowflake_id_str


class TestSnowflake:
    """Test the Snowflake ID generator."""

    def test_generate_returns_positive_int(self):
        sf = Snowflake(machine_id=1)
        sid = sf.generate()
        assert isinstance(sid, int)
        assert sid > 0

    def test_generate_unique_ids(self):
        sf = Snowflake(machine_id=1)
        ids = {sf.generate() for _ in range(1000)}
        assert len(ids) == 1000, "All IDs should be unique"

    def test_singleton_behavior(self):
        sf1 = Snowflake(machine_id=1)
        sf2 = Snowflake(machine_id=2)  # Should return same instance
        assert sf1 is sf2

    def test_thread_safety(self):
        sf = Snowflake(machine_id=1)
        ids = []
        errors = []

        def generate_n(n):
            try:
                for _ in range(100):
                    ids.append(sf.generate())
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=generate_n, args=(100,)) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert len(ids) == 1000
        assert len(set(ids)) == 1000, "Thread-safe unique IDs"

    def test_to_string(self):
        sf = Snowflake(machine_id=1)
        sid = sf.generate()
        assert Snowflake.to_string(sid) == str(sid)

    def test_from_string(self):
        sf = Snowflake(machine_id=1)
        sid = sf.generate()
        assert Snowflake.from_string(str(sid)) == sid

    def test_monotonic_increasing(self):
        sf = Snowflake(machine_id=1)
        ids = [sf.generate() for _ in range(100)]
        for i in range(1, len(ids)):
            assert ids[i] > ids[i - 1], "IDs should be monotonically increasing"

    def test_max_machine_id(self):
        from app.core.snowflake import MAX_MACHINE_ID
        assert MAX_MACHINE_ID == 1023

    def test_max_sequence(self):
        from app.core.snowflake import MAX_SEQUENCE
        assert MAX_SEQUENCE == 4095


class TestConvenienceFunctions:
    def test_snowflake_id(self):
        sid = snowflake_id()
        assert isinstance(sid, int)
        assert sid > 0

    def test_snowflake_id_str(self):
        sid_str = snowflake_id_str()
        assert isinstance(sid_str, str)
        int(sid_str)  # Should not raise

    def test_epoch_constant(self):
        from app.core.snowflake import EPOCH
        # EPOCH is 2024-01-01 00:00:00 UTC in ms
        assert EPOCH == 1704067200000
