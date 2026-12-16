"""Возврат неиспользуемой памяти операционной системе."""

import gc
import sys


def release_memory() -> None:
    """Собирает мусор и просит ОС забрать освободившиеся страницы памяти.

    Безопасно вызывать после «тяжёлых» операций (запуск бота, разбор PDF).
    Любая ошибка молча игнорируется: это только оптимизация.
    """
    gc.collect()
    try:
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.K32EmptyWorkingSet(kernel32.GetCurrentProcess())
        elif sys.platform.startswith("linux"):
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass
