"""Независимые методы оценки фона спектра в дБ. GUI здесь отсутствует.

Все функции принимают одномерный спектр и шаг частоты в Гц.
Результат — массив того же размера. Параметры методов меняются ниже.
Ни один метод не гарантирует восстановление шума под широкополосным сигналом.
"""

import numpy as np
from scipy import ndimage, sparse
from scipy.interpolate import BSpline
from scipy.optimize import linprog
from scipy.sparse.linalg import spsolve
from scipy.special import expit
from scipy.signal import lfilter, savgol_filter

WINDOW_HZ = 2_000_000
SMOOTHING_HZ = 150_000
QUANTILE = 0.25
CLIP_SIGMA = 3.0
MAX_ITERATIONS = 30
ASLS_LAMBDA = 1e7
ASLS_ASYMMETRY = 0.01
ARPLS_LAMBDA = 1e7
REGRESSION_KNOT_SPACING_HZ = 2_000_000
REGRESSION_MAX_POINTS = 4096
REGRESSION_CURVATURE_PENALTY = 0.01
MOVING_AVERAGE_WINDOW_HZ = 2_000_000  # Период SMA/EMA/WMA по частоте
LOCAL_POLYNOMIAL_DEGREE = 3
CLIP_GUARD_HZ = 15_000  # Запас вокруг обнаруженного пика, включая утечку FFT


def _width(y, step_hz):
    return min(len(y) if len(y) % 2 else len(y) - 1,
               max(3, int(round(WINDOW_HZ / step_hz)) | 1))


def _smooth(y, step_hz):
    return ndimage.gaussian_filter1d(y, max(0.5, SMOOTHING_HZ / step_hz), mode="reflect")


def _smooth_preserving_edges(y, step_hz):
    """Локальный полином с односторонним fit на краях вместо отражения спектра."""
    width = min(len(y) if len(y) % 2 else len(y) - 1,
                max(5, int(round(SMOOTHING_HZ / step_hz)) | 1))
    return savgol_filter(y, width, min(LOCAL_POLYNOMIAL_DEGREE, width - 1), mode="interp")


def running_median(y, step_hz):
    # nearest сохраняет монотонный спад до самого края; reflect создавал плато.
    median = ndimage.median_filter(y, size=_width(y, step_hz), mode="nearest")
    return _smooth_preserving_edges(median, step_hz)


def running_quantile(y, step_hz):
    return _smooth(ndimage.percentile_filter(
        y, percentile=QUANTILE * 100, size=_width(y, step_hz), mode="reflect"), step_hz)


def quantile_regression(y, step_hz):
    """Кубическая сплайн-регрессия с pinball loss и L1 штрафом кривизны.

    Для отзывчивости окна регрессия использует до REGRESSION_MAX_POINTS
    равномерно выбранных частотных точек. Все кривые выводятся на исходной сетке.
    """
    n = len(y)
    x = np.linspace(0, 1, n)
    count = max(4, int(np.ceil((n - 1) * step_hz / REGRESSION_KNOT_SPACING_HZ)))
    knots = np.r_[np.zeros(4), np.linspace(0, 1, count + 1)[1:-1], np.ones(4)]
    selected = np.unique(np.linspace(0, n - 1, min(n, REGRESSION_MAX_POINTS), dtype=int))
    design = sparse.csc_matrix(BSpline.design_matrix(x[selected], knots, 3))
    m, k = design.shape
    second = sparse.diags([np.ones(k - 2), -2 * np.ones(k - 2), np.ones(k - 2)],
                          [0, 1, 2], shape=(k - 2, k), format="csc")
    # B*c + u - v = y; t >= abs(D2*c). Коэффициенты c свободны по знаку.
    equality = sparse.hstack([design, sparse.eye(m), -sparse.eye(m),
                              sparse.csc_matrix((m, k - 2))], format="csc")
    zeros = sparse.csc_matrix((k - 2, 2 * m))
    inequality = sparse.vstack([
        sparse.hstack([second, zeros, -sparse.eye(k - 2)]),
        sparse.hstack([-second, zeros, -sparse.eye(k - 2)]),
    ], format="csc")
    cost = np.r_[np.zeros(k), np.full(m, QUANTILE / m),
                 np.full(m, (1 - QUANTILE) / m),
                 np.full(k - 2, REGRESSION_CURVATURE_PENALTY)]
    result = linprog(cost, A_ub=inequality, b_ub=np.zeros(2 * (k - 2)),
                     A_eq=equality, b_eq=y[selected],
                     bounds=[(None, None)] * k + [(0, None)] * (2 * m + k - 2),
                     method="highs")
    if not result.success:
        raise ValueError(f"Quantile regression: {result.message}")
    return BSpline(knots, result.x[:k], 3)(x)


def sigma_clipping_mad(y, step_hz):
    """Итеративное отсечение пиков по остаткам относительно локального тренда.

    MAD вычисляется после удаления формы фона: крутой спад фильтра не считается
    шумовым разбросом. Исключенные пики интерполируются, затем фон сглаживается
    локальным полиномом с односторонней обработкой концов.
    """
    width = _width(y, step_hz)
    baseline = running_median(y, step_hz)
    x = np.arange(len(y))
    rejected = np.zeros(len(y), dtype=bool)
    guard = int(round(CLIP_GUARD_HZ / step_hz))
    for _ in range(MAX_ITERATIONS):
        residual = y - baseline
        # Для оценки MAD заменяем уже исключенные остатки локальной интерполяцией.
        good = ~rejected
        residual_for_scale = np.interp(x, x[good], residual[good])
        center = ndimage.median_filter(residual_for_scale, size=width, mode="nearest")
        sigma = 1.4826 * ndimage.median_filter(
            np.abs(residual_for_scale - center), size=width, mode="nearest")
        global_sigma = 1.4826 * np.median(np.abs(
            residual[good] - np.median(residual[good])))
        # На краях короткий монотонный участок может дать MAD≈0.
        # Не позволяем этому запустить каскад удаления нормальных точек.
        sigma = np.maximum(sigma, max(global_sigma, 1e-6))
        positive_peaks = residual - center > CLIP_SIGMA * sigma
        if guard:
            positive_peaks = ndimage.maximum_filter1d(
                positive_peaks, size=2 * guard + 1, mode="nearest").astype(bool)
        new_rejected = rejected | positive_peaks
        good = ~new_rejected
        if np.count_nonzero(good) < 5:
            break
        clean = np.interp(x, x[good], y[good])
        updated = _smooth_preserving_edges(clean, step_hz)
        converged = np.array_equal(new_rejected, rejected)
        rejected, baseline = new_rejected, updated
        if converged:
            break
    return baseline


def _penalized(y, penalty, adaptive):
    n = len(y)
    difference = sparse.diags([np.ones(n - 2), -2 * np.ones(n - 2), np.ones(n - 2)],
                              [0, 1, 2], shape=(n - 2, n), format="csc")
    regularizer = penalty * (difference.T @ difference)
    weights = np.ones(n)
    for _ in range(MAX_ITERATIONS):
        baseline = spsolve(sparse.diags(weights, format="csc") + regularizer, weights * y)
        residual = y - baseline
        if adaptive:
            negative = residual[residual < 0]
            if len(negative) < 2 or negative.std() < 1e-10:
                break
            mean, std = negative.mean(), negative.std()
            # arPLS: большие положительные остатки получают малый вес.
            new_weights = expit(-2 * (residual - (2 * std - mean)) / std)
            new_weights = np.maximum(new_weights, 1e-8)
        else:
            new_weights = np.where(residual > 0, ASLS_ASYMMETRY, 1 - ASLS_ASYMMETRY)
        if np.linalg.norm(new_weights - weights) / np.linalg.norm(weights) < 1e-3:
            break
        weights = new_weights
    return baseline


def asymmetric_least_squares(y, step_hz):
    """AsLS с удалением тренда и поправкой к центральному уровню фона.

    Чистый AsLS при p=0.01 оценивает нижнюю огибающую, систематически ниже
    середины шума. Сначала убираем устойчивый тренд (включая края фильтра),
    затем оцениваем остаток AsLS и возвращаем локальное медианное смещение.
    Это адаптация AsLS для оценки среднего фона, а не исходная нижняя огибающая.
    """
    trend = running_median(y, step_hz)
    baseline = trend + _penalized(y - trend, ASLS_LAMBDA, adaptive=False)
    correction = ndimage.median_filter(y - baseline, size=_width(y, step_hz), mode="nearest")
    return baseline + _smooth_preserving_edges(correction, step_hz)


def arpls(y, step_hz):
    return _penalized(y, ARPLS_LAMBDA, adaptive=True)


def _average_period(y, step_hz):
    return min(len(y), max(1, int(round(MOVING_AVERAGE_WINDOW_HZ / step_hz))))


def simple_moving_average(y, step_hz):
    """SMA в дБ: среднее текущей и предыдущих N-1 частотных точек."""
    period = _average_period(y, step_hz)
    kernel = np.ones(period)
    # Начало спектра: нормировка только по существующим точкам, без нулевой подкладки.
    return lfilter(kernel, [1.0], y) / lfilter(kernel, [1.0], np.ones(len(y)))


def exponential_moving_average(y, step_hz):
    """EMA в дБ слева направо по частоте; alpha=2/(N+1), EMA[0]=y[0]."""
    alpha = 2.0 / (_average_period(y, step_hz) + 1)
    result, _ = lfilter([alpha], [1.0, -(1 - alpha)], y,
                         zi=[(1 - alpha) * y[0]])
    return result


def weighted_moving_average(y, step_hz):
    """WMA в дБ: текущая точка имеет вес N, предыдущие — N-1,...,1."""
    period = _average_period(y, step_hz)
    kernel = np.arange(period, 0, -1, dtype=float)
    return lfilter(kernel, [1.0], y) / lfilter(kernel, [1.0], np.ones(len(y)))


# Методы, доступные для выбора в окне программы.
METHODS = {
    "Скользящая медиана": running_median,
}


def estimate(method_name, spectrum_db, frequency_step_hz):
    y = np.asarray(spectrum_db, dtype=float)
    if y.ndim != 1 or len(y) < 5 or not np.isfinite(y).all():
        raise ValueError("Нужен конечный одномерный спектр длиной не менее 5 точек.")
    if not np.isfinite(frequency_step_hz) or frequency_step_hz <= 0:
        raise ValueError("Шаг частоты должен быть положительным.")
    result = METHODS[method_name](y, frequency_step_hz)
    if result.shape != y.shape or not np.isfinite(result).all():
        raise ValueError(f"{method_name}: некорректный результат оценки.")
    return result
