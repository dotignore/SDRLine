"""Слить новые проходы в единый metadata/accumulation.npz (max-hold + номер прохода).

Запускается после каждого прохода (из capture_loop.bat). Каждый новый проход дополняет
один накопительный файл, а его собственные файлы удаляются (кроме самого свежего прохода,
чтобы просмотрщик мог стартовать как обычно). Раскраска кусочков по проходам — в view_iq.py.

Запуск вручную: python accumulate.py [--no-prune]
"""

import datetime
import sys
from pathlib import Path


def _ensure_venv():
    """При нехватке зависимостей перезапуститься в локальном .venv."""
    try:
        import numpy  # noqa: F401
        import scipy  # noqa: F401
        return
    except ImportError:
        pass
    local = Path(__file__).resolve().parent / ".venv" / (
        "Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if local.is_file() and local.resolve() != Path(sys.executable).resolve():
        import subprocess
        raise SystemExit(subprocess.call([str(local), str(Path(__file__).resolve()), *sys.argv[1:]]))
    print("Нет numpy/scipy. Запустите view_iq.bat один раз (создаст .venv) или установите зависимости.",
          file=sys.stderr)
    raise SystemExit(1)


def _log(msg, log_file=None):
    stamp = datetime.datetime.now().strftime("[%H:%M:%S.%f")[:-3] + "]"
    line = f"{stamp} {msg}"
    print(line, flush=True)
    if log_file is not None:
        try:
            log_file.write(line + "\n")
            log_file.flush()
        except OSError:
            pass


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    _ensure_venv()
    from persistence import merge_new_passes
    root = Path(__file__).resolve().parent
    log_dir = root / "logs"
    log_dir.mkdir(exist_ok=True)
    log_file = None
    try:
        log_file = (log_dir / "accumulate.log").open("a", encoding="utf-8")
    except OSError:
        pass
    try:
        _log(f"=== accumulate.py запуск; аргументы: {' '.join(sys.argv[1:]) or '—'} ===", log_file)
        data_directory = root / "swap"
        metadata_directory = root / "metadata"
        prune = "--no-prune" not in sys.argv[1:]
        pass_count, points, added = merge_new_passes(data_directory, metadata_directory, prune=prune)
        result = (f"accumulation.npz: проходов={pass_count}, точек={points}, влито новых={added}"
                  + ("" if prune else "  (без удаления файлов)"))
        _log(result, log_file)
    except Exception as exc:
        _log(f"ОШИБКА: {exc}", log_file)
        raise
    finally:
        if log_file is not None:
            try:
                log_file.close()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
