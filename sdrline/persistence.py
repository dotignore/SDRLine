"""Накопление нескольких проходов как бегущее СРЕДНЕЕ мощности (как в SDR++).

Идея: при непрерывном сканировании каждый проход (один полный проход 70–1000 МГц)
даёт свой спектр. Усредняя мощность по проходам (в линейных единицах), получаем
стабильную картину: случайные выбросы одного прохода усредняются и тонут, а
постоянные сигналы остаются — как усреднённый вид в SDR++. В накоплении хранится
поточечная сумма линейной мощности (sum_linear) и число проходов (pass_count);
held_db = среднее в дБ. (Раньше здесь был max-hold — он удерживал каждый выброс всех
проходов навсегда и давал «частокол», поэтому заменён на среднее.)
"""

from pathlib import Path
import re
import numpy as np

from sweep_spectrum import load_sweep, SweepSpectrum

# Префикс одного прохода: sweep_<ГГГГММДД>_<ЧЧММСС>_<мс>_<pid>. Общий у всех его
# файлов (манифест, IQ-сегменты, PSD, лог) в metadata и swap.
_SWEEP_PREFIX = re.compile(r"^(sweep_\d{8}_\d{6}_\d+_\d+)")


def _sweep_prefix(name):
    match = _SWEEP_PREFIX.match(name)
    return match.group(1) if match else None


def recent_manifests(metadata_directory, limit):
    """Последние `limit` манифестов проходов, от старого к новому (старый = проход 0)."""
    paths = sorted(Path(metadata_directory).glob("*.manifest.jsonl"),
                   key=lambda p: p.stat().st_mtime_ns)
    return paths[-limit:] if limit > 0 else paths


def load_passes(data_directory, metadata_directory, limit=6, recompute=False, progress=None):
    """Загрузить последние проходы (старый->новый). Возвращает список спектров."""
    passes = []
    for manifest in recent_manifests(metadata_directory, limit):
        try:
            # blend=False — грузим готовый склеенный PSD прохода (быстро), без пересчёта
            # с перекрытиями: для max-hold важны уровни по точкам, а не сглаживание стыков.
            spectrum = load_sweep(data_directory, metadata_directory, manifest=str(manifest),
                                  recompute=recompute, progress=progress, blend=False)
            passes.append(spectrum)
        except (OSError, ValueError):
            continue
    return passes


def max_hold(passes):
    """Поточечный максимум по проходам одной сетки.

    Возвращает (frequency_mhz, held_db, source_pass, pass_count):
    held_db — огибающая max-hold; source_pass — индекс прохода (0..N-1), держащего максимум
    в каждой точке; pass_count — сколько проходов участвовало.
    """
    if not passes:
        return None
    base = passes[0]
    frequency = base.frequency_mhz
    aligned = [p.power_db for p in passes
               if len(p.power_db) == len(frequency)
               and np.allclose(p.frequency_mhz[[0, -1]], frequency[[0, -1]])]
    if not aligned:
        return frequency, np.asarray(base.power_db), np.zeros(len(frequency), dtype=np.int32), 1
    stack = np.vstack(aligned)
    held = stack.max(axis=0)
    source = stack.argmax(axis=0).astype(np.int32)
    return frequency, held.astype(np.float32), source, stack.shape[0]


# ---------- единый накопительный файл (один файл вместо кучи проходов) ----------
ACCUMULATION_NAME = "accumulation.npz"

# Сколько последних проходов хранить ОТДЕЛЬНЫМИ спектрами внутри accumulation.npz —
# чтобы просмотрщик рисовал каждый проход своим цветом поверх усреднённого результата.
# Усреднение (sum_linear) по-прежнему учитывает ВСЕ проходы; отдельно хранится лишь
# «хвост» последних проходов, чтобы единственный файл не рос без предела.
PASS_LAYER_LIMIT = 12


def accumulation_path(metadata_directory):
    return Path(metadata_directory) / ACCUMULATION_NAME


def _mean_db(sum_linear, pass_count):
    """Среднее мощности (в линейных единицах) в дБ."""
    mean = np.asarray(sum_linear, dtype=np.float64) / max(int(pass_count), 1)
    return (10.0 * np.log10(np.maximum(mean, 1e-30))).astype(np.float32)


def apply_pass(sum_linear, pass_count, psd_db):
    """Влить один проход в накопление как бегущее СРЕДНЕЕ мощности (как в SDR++).

    Усредняем в линейных единицах (ваттах), а не в дБ: случайные выбросы одного
    прохода усредняются и тонут, стабильные сигналы остаются. Возвращает
    (sum_linear, pass_count): sum_linear — поточечная сумма линейной мощности,
    pass_count — сколько проходов уже влито. Среднее в дБ = _mean_db(sum_linear, N).
    """
    linear = np.power(10.0, np.asarray(psd_db, dtype=np.float64) / 10.0)
    if sum_linear is None:
        return linear, 1
    return sum_linear + linear, pass_count + 1


def read_accumulation(metadata_directory):
    """Прочитать накопление: (frequency_mhz, held_db, source_pass, pass_count) или None."""
    path = accumulation_path(metadata_directory)
    if not path.exists():
        return None
    try:
        # Контекст-менеджер закрывает zip-дескриптор .npz. На Windows незакрытый
        # NpzFile держит файл заблокированным и ломает атомарный tmp.replace() ниже.
        with np.load(path, allow_pickle=True) as data:
            return (np.asarray(data["frequency_mhz"]), data["held_db"].astype(np.float32),
                    data["source_pass"].astype(np.int32), int(data["pass_count"]))
    except (OSError, ValueError, KeyError):
        return None


def synthesize_spectrum(accumulation, metadata_directory):
    """Собрать объект спектра из накопления (когда полного прохода на диске нет)."""
    frequency, held, _source, _pass_count = accumulation
    frequency = np.asarray(frequency)
    step = float((frequency[1] - frequency[0]) * 1e6) if len(frequency) > 1 else 1000.0
    header = {"start_hz": int(round(frequency[0] * 1e6)), "stop_hz": int(round(frequency[-1] * 1e6))}
    manifest = Path(metadata_directory) / "accumulation.manifest.jsonl"
    spectrum = SweepSpectrum(frequency_mhz=frequency, power_db=np.asarray(held, dtype=np.float32),
                             step_hz=step, slices=(), manifest=manifest, header=header,
                             segments=(), blended=True)
    # Начала сегментов перестройки — для посегментной нормализации полки в просмотрщике.
    path = accumulation_path(metadata_directory)
    if path.exists():
        try:
            with np.load(path, allow_pickle=True) as data:
                if "segment_starts_mhz" in data.files:
                    starts = np.asarray(data["segment_starts_mhz"], dtype=np.float64)
                    if len(starts):
                        spectrum.segment_starts_mhz = starts
        except (OSError, ValueError, KeyError):
            pass
    return spectrum


def _write_accumulation(metadata_directory, frequency, sum_linear, pass_count, merged,
                        segment_starts_mhz=(), passes_db=None, pass_labels=()):
    path = accumulation_path(metadata_directory)
    tmp = path.with_name(path.name + ".tmp")
    # held_db — среднее мощности в дБ (для просмотрщика и всех читателей, формат прежний).
    # source_pass пишем нулями: при усреднении «какой проход держит максимум» нет смысла,
    # и раскраска проходов в просмотрщике просто отключается.
    # segment_starts_mhz — начала 56-МГц сегментов перестройки, нужны просмотрщику для
    # посегментной нормализации полки (выравнивание «горбов» формы тракта у краёв).
    # passes_db / pass_labels — спектры и метки последних проходов (отдельные цветные слои
    # в просмотрщике). Строки не той длины отбрасываем, чтобы vstack/savez не падал.
    held = _mean_db(sum_linear, pass_count)
    source = np.zeros(len(held), dtype=np.int32)
    rows = [np.asarray(r, dtype=np.float32) for r in (passes_db or []) if len(r) == len(held)]
    passes_arr = (np.vstack(rows) if rows
                  else np.empty((0, len(held)), dtype=np.float32))
    labels_arr = np.asarray([str(x) for x in pass_labels][-len(rows):] if rows else [],
                            dtype=np.str_)
    with open(tmp, "wb") as handle:   # файловый дескриптор — np.savez не дописывает .npz
        np.savez(handle, frequency_mhz=np.asarray(frequency),
                 held_db=held,
                 source_pass=source, pass_count=pass_count,
                 sum_linear=np.asarray(sum_linear, dtype=np.float64),
                 segment_starts_mhz=np.asarray(segment_starts_mhz, dtype=np.float64),
                 merged=np.array(sorted(merged)),
                 passes_db=passes_arr, pass_labels=labels_arr)
    tmp.replace(path)


def read_pass_layers(metadata_directory):
    """Отдельные проходы: (frequency_mhz, passes_db[K,M], pass_labels[K]) или None.

    passes_db — спектры последних проходов (дБ, БЕЗ нормализации), чтобы просмотрщик рисовал
    каждый проход отдельным цветным слоем. Результирующий усреднённый слой (held_db из
    read_accumulation) остаётся основной линией. None, если проходы ещё не сохранены.
    """
    path = accumulation_path(metadata_directory)
    if not path.exists():
        return None
    try:
        with np.load(path, allow_pickle=True) as data:
            if "passes_db" not in data.files:
                return None
            passes = np.asarray(data["passes_db"], dtype=np.float32)
            if passes.ndim != 2 or passes.shape[0] == 0:
                return None
            frequency = np.asarray(data["frequency_mhz"])
            if "pass_labels" in data.files and len(data["pass_labels"]) == passes.shape[0]:
                labels = [str(x) for x in data["pass_labels"].tolist()]
            else:
                labels = [str(i + 1) for i in range(passes.shape[0])]
            return frequency, passes, labels
    except (OSError, ValueError, KeyError):
        return None


def _prune_to(metadata_directory, data_directory, keep_prefixes, min_age_s=120):
    """Удалить ВСЕ файлы проходов из metadata и swap, кроме accumulation.npz и
    файлов проходов с префиксом из keep_prefixes.

    В отличие от удаления по списку слитых манифестов, чистит и «сироты» —
    сегменты/PSD/логи старых прогонов, чей манифест уже исчез (иначе swap растёт
    без предела). Файлы моложе min_age_s не трогаем: это может быть активный
    захват, ещё не дописавший манифест. Возвращает число удалённых файлов.
    """
    import time
    metadata_directory = Path(metadata_directory)
    keep = {p for p in keep_prefixes if p}
    # Проходы, у которых манифест ещё лежит на диске, — «известные». У активного,
    # ещё не дописавшего манифест захвата файлов без манифеста нет на диске как
    # «известных», поэтому их трогаем только по возрасту (min_age_s).
    known = {_sweep_prefix(m.name) for m in metadata_directory.glob("*.manifest.jsonl")}
    now = time.time()
    removed = 0
    for base in (metadata_directory, Path(data_directory)):
        if not base.is_dir():
            continue
        for item in base.iterdir():
            if not item.is_file() or item.name == ACCUMULATION_NAME:
                continue
            prefix = _sweep_prefix(item.name)
            if prefix is None or prefix in keep:
                continue  # не относится к проходу (чужой файл) или оставляем
            try:
                # Файл без манифеста и свежий — возможно, активный захват ещё пишет.
                if prefix not in known and now - item.stat().st_mtime < min_age_s:
                    continue
                item.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def merge_new_passes(data_directory, metadata_directory, prune=True, progress=None):
    """Слить все ещё не влитые проходы в accumulation.npz. Опционально удалить их файлы
    (оставляя самый свежий проход, чтобы просмотрщик мог стартовать как обычно).

    Возвращает (pass_count, points, added).
    """
    metadata_directory = Path(metadata_directory)
    path = accumulation_path(metadata_directory)
    frequency = sum_linear = None
    pass_count = 0
    merged = set()
    segment_starts = []
    passes_list = []   # спектры последних проходов (отдельные цветные слои в просмотрщике)
    pass_labels = []   # метки тех же проходов (префикс sweep_… → время)
    if path.exists():
        try:
            # with-блок обязателен: иначе открытый NpzFile блокирует файл на Windows
            # и tmp.replace() в _write_accumulation падает с PermissionError.
            with np.load(path, allow_pickle=True) as data:
                if "sum_linear" in data.files:
                    # Накопление уже в формате «среднее»: продолжаем.
                    frequency = np.asarray(data["frequency_mhz"])
                    sum_linear = data["sum_linear"].astype(np.float64)
                    pass_count = int(data["pass_count"])
                    merged = set(data["merged"].tolist())
                    if "segment_starts_mhz" in data.files:
                        segment_starts = data["segment_starts_mhz"].astype(np.float64).tolist()
                    if "passes_db" in data.files:
                        stored = np.asarray(data["passes_db"], dtype=np.float32)
                        if stored.ndim == 2 and stored.shape[0]:
                            passes_list = [np.asarray(r, dtype=np.float32) for r in stored]
                    if "pass_labels" in data.files:
                        pass_labels = [str(x) for x in data["pass_labels"].tolist()]
                # Иначе это старый max-hold файл — начинаем среднее заново (старые
                # проходы уже удалены и восстановить их линейную сумму нельзя).
        except (OSError, ValueError, KeyError):
            pass
    manifests = sorted(metadata_directory.glob("*.manifest.jsonl"), key=lambda q: q.stat().st_mtime_ns)
    added = 0
    for manifest in manifests:
        if manifest.name in merged:
            continue
        try:
            spectrum = load_sweep(data_directory, metadata_directory, manifest=str(manifest),
                                  recompute=False, progress=progress, blend=False)
        except (OSError, ValueError):
            continue  # проход ещё пишется или неполный — влиём позже
        psd = np.asarray(spectrum.power_db, dtype=np.float32)
        if sum_linear is not None and len(psd) != len(sum_linear):
            merged.add(manifest.name)   # другая сетка — пропускаем навсегда
            continue
        if sum_linear is None:
            frequency = np.asarray(spectrum.frequency_mhz)
        if not segment_starts and getattr(spectrum, "segments", None):
            segment_starts = [s["start_hz"] / 1e6 for s in spectrum.segments]
        sum_linear, pass_count = apply_pass(sum_linear, pass_count, psd)
        merged.add(manifest.name)
        added += 1
        # Запоминаем сам спектр прохода отдельным слоем (хвост последних PASS_LAYER_LIMIT).
        passes_list.append(np.asarray(psd, dtype=np.float32))
        pass_labels.append(_sweep_prefix(manifest.name) or manifest.stem)
        if len(passes_list) > PASS_LAYER_LIMIT:
            passes_list = passes_list[-PASS_LAYER_LIMIT:]
            pass_labels = pass_labels[-PASS_LAYER_LIMIT:]
        _write_accumulation(metadata_directory, frequency, sum_linear, pass_count, merged,
                            segment_starts, passes_list, pass_labels)
    # Чистка выполняется ВСЕГДА (даже когда вливать нечего). ЦЕЛЬ: в покое на диске
    # остаётся ровно ОДИН файл — accumulation.npz. Просмотрщик открывает его напрямую
    # (fallback synthesize_spectrum в view_iq), отдельный «последний проход» не нужен.
    # Сохраняем только НЕЗАВЕРШЁННЫЕ проходы (манифест есть, но ещё не в merged — они
    # дольются позже). Всё слитое и все «сироты» удаляются из metadata и swap.
    if prune:
        on_disk = {m.name for m in metadata_directory.glob("*.manifest.jsonl")}
        keep_prefixes = {_sweep_prefix(name) for name in on_disk - merged}  # незавершённые
        _prune_to(metadata_directory, data_directory, keep_prefixes)
    return pass_count, (0 if sum_linear is None else len(sum_linear)), added
