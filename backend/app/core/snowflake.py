"""标准雪花算法 ID 生成器

结构 (64 bit):
  - 1 bit:  符号位 (固定为 0)
  - 41 bits: 时间戳 (毫秒, 自定义纪元 2024-01-01)
  - 10 bits: 机器 ID (0-1023)
  - 12 bits: 序列号 (0-4095)
"""
import time
import threading
from typing import Optional

# 自定义纪元: 2024-01-01 00:00:00 UTC
EPOCH = 1704067200000

MACHINE_ID_BITS = 10
SEQUENCE_BITS = 12
MAX_MACHINE_ID = (1 << MACHINE_ID_BITS) - 1  # 1023
MAX_SEQUENCE = (1 << SEQUENCE_BITS) - 1  # 4095

MACHINE_ID_SHIFT = SEQUENCE_BITS
TIMESTAMP_SHIFT = SEQUENCE_BITS + MACHINE_ID_BITS


class Snowflake:
    _instance: Optional["Snowflake"] = None
    _lock = threading.Lock()

    def __new__(cls, machine_id: int = 0):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._machine_id = machine_id & MAX_MACHINE_ID
                cls._instance._sequence = 0
                cls._instance._last_timestamp = -1
        return cls._instance

    def generate(self) -> int:
        """生成一个雪花 ID"""
        current_timestamp = int(time.time() * 1000) - EPOCH

        if current_timestamp == self._last_timestamp:
            self._sequence = (self._sequence + 1) & MAX_SEQUENCE
            if self._sequence == 0:
                # 序列号溢出，等待下一毫秒
                while current_timestamp <= self._last_timestamp:
                    current_timestamp = int(time.time() * 1000) - EPOCH
        else:
            self._sequence = 0

        self._last_timestamp = current_timestamp

        return (
            (current_timestamp << TIMESTAMP_SHIFT)
            | (self._machine_id << MACHINE_ID_SHIFT)
            | self._sequence
        )

    @staticmethod
    def to_string(id: int) -> str:
        """转为字符串（前端使用字符串避免 JS 精度丢失）"""
        return str(id)

    @staticmethod
    def from_string(s: str) -> int:
        """从字符串解析"""
        return int(s)


# 全局默认实例
_default = Snowflake(machine_id=1)


def snowflake_id() -> int:
    """生成一个雪花 ID（便捷函数）"""
    return _default.generate()


def snowflake_id_str() -> str:
    """生成一个雪花 ID 字符串"""
    return str(_default.generate())
