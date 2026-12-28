"""Read only measured file ranges, or a size-matched control, without modifying Rust."""
from itertools import groupby

from . import rust_assets as assets
from .rust_bootstrap import inventory, fingerprint
from .common import plain

MEASURED = "По замеру"
CONTROL = "Контроль"
LEGACY = "Обычное чтение"


def plan(profile, budget):
    parts = []
    for hit in sorted(profile.files, key=lambda h: (-h.amount, -h.calls, h.path)):
        for start, end in hit.spans:
            length = min(budget, end-start)
            parts.append((hit.path, hit.stamp, start, length))
            budget -= length
            if not budget:
                return parts
    return parts


def control(profile, budget):
    # No read was observed for these files during this specific stage.
    seen = {h.path for h in profile.files}
    others = [(rel, stamp) for rel, stamp in inventory(profile.root).items() if rel not in seen]
    parts = []
    for rel, stamp in sorted(others, key=lambda row: -row[1][1]):
        length = min(budget, stamp[1])
        parts.append((rel, stamp, 0, length))
        budget -= length
        if not budget:
            return parts
    raise ValueError("Для контроля не хватает других файлов того же объёма. Уменьшите лимит.")


def warm(root, profile, limit, mode, cancel, progress):
    if mode == LEGACY:
        return assets.prefetch(root, limit, cancel, progress)
    if mode not in (CONTROL, MEASURED) or limit not in assets.WARM_LIMITS:
        raise ValueError("Неверный режим прогрева.")
    assets.ensure_closed(root)
    if not profile:
        raise ValueError("Сначала выполните замер выбранного этапа.")
    profile.validate(root)
    parts = plan(profile, limit*assets.MIB)
    total = sum(row[3] for row in parts)
    if not total:
        raise ValueError("В старом замере нет участков чтения. Повторите замер перед запуском Rust.")
    if mode == CONTROL:
        parts = control(profile, total)
    block = memoryview(bytearray(assets.MIB))
    done = 0
    for rel, group in groupby(parts, key=lambda row: row[0]):
        path = plain(root / rel)
        stamp = fingerprint(path)
        with path.open("rb", buffering=0) as stream:
            for _, expected, start, remaining in group:
                if stamp != expected:
                    raise ValueError("Ресурсы изменились. Повторите замер.")
                stream.seek(start)
                while remaining:
                    if cancel.is_set():
                        return done, "Чтение остановлено"
                    if assets.psutil.virtual_memory().available < assets.MIN_AVAILABLE + assets.MIB:
                        return done, "Остановка для сохранения 4 ГБ доступной ОЗУ"
                    n = stream.readinto(block[:min(len(block), remaining)])
                    if not n:
                        raise OSError("Файл изменился во время чтения.")
                    done += n
                    remaining -= n
                    if done // (32*assets.MIB) != (done-n) // (32*assets.MIB):
                        progress(done, total)
    return done, mode
