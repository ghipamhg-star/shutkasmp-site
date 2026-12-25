import json
import os
import uuid
import tempfile
import threading
import time

MARKET_FILE = "market_items.json"
DEMAND_FILE = "market_demand.json"
DEMAND_WINDOW_SECONDS = 30 * 24 * 60 * 60
MIN_PRICE_FACTOR = 0.70
MAX_PRICE_FACTOR = 1.50

_LOCK = threading.RLock()


def _load():
    with _LOCK:
        if not os.path.exists(MARKET_FILE):
            return {}
        try:
            with open(MARKET_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("Неверный формат файла рынка")
            return data
        except (json.JSONDecodeError, OSError, ValueError) as e:
            raise RuntimeError(
                f"Ошибка чтения {MARKET_FILE}: {e}. Файл не был перезаписан."
            ) from e


def _save(data):
    temp_file = None
    with _LOCK:
        try:
            fd, temp_file = tempfile.mkstemp(
                dir=os.path.dirname(MARKET_FILE) or ".", suffix=".tmp"
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_file, MARKET_FILE)
        finally:
            if temp_file and os.path.exists(temp_file):
                os.remove(temp_file)


def _normalize_name(name):
    return " ".join(str(name or "").strip().casefold().split())


def _load_demand():
    if not os.path.exists(DEMAND_FILE):
        # Первичная миграция: учитываем объявления, которые уже были в старом рынке.
        migrated = {}
        if os.path.exists(MARKET_FILE):
            try:
                with open(MARKET_FILE, "r", encoding="utf-8") as f:
                    old_items = json.load(f)
                if isinstance(old_items, dict):
                    for item in old_items.values():
                        if isinstance(item, dict) and item.get("item_name"):
                            key = _normalize_name(item["item_name"])
                            stats = migrated.setdefault(key, {"listings": 0, "sales_events": [], "first_listed_at": time.time()})
                            stats["listings"] += 1
            except (json.JSONDecodeError, OSError, ValueError):
                # Не трогаем исходный рынок при проблеме чтения.
                return {}
        return migrated
    try:
        with open(DEMAND_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("Неверный формат статистики спроса")
        # Совместимость с первой версией market_demand.json.
        for key, stats in data.items():
            if not isinstance(stats, dict):
                data[key] = {"listings": 0, "sales_events": []}
                continue
            stats.setdefault("listings", 0)
            stats.setdefault("sales_events", [])
            stats.setdefault("first_listed_at", time.time())
            if not isinstance(stats["sales_events"], list):
                stats["sales_events"] = []
            if "sales" in stats and not stats["sales_events"]:
                old_sales = max(0, int(stats.get("sales", 0) or 0))
                if old_sales:
                    # Старые покупки сохраняются как исторический спрос на момент миграции.
                    stats["sales_events"].append({"timestamp": time.time(), "quantity": old_sales})
                stats.pop("sales", None)
        return data
    except (json.JSONDecodeError, OSError, ValueError, TypeError) as e:
        raise RuntimeError(f"Ошибка чтения {DEMAND_FILE}: {e}") from e


def _ensure_demand_initialized():
    if not os.path.exists(DEMAND_FILE):
        # Фиксируем миграцию до изменения списка объявлений, чтобы новое
        # объявление не посчиталось дважды при первичном создании файла.
        _save_demand(_load_demand())


def _save_demand(data):
    temp = DEMAND_FILE + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, DEMAND_FILE)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def _stats_for(demand, item_name):
    key = _normalize_name(item_name)
    return demand.setdefault(key, {"listings": 0, "sales_events": []})


def _change_listing_count(item_name, amount):
    if not item_name:
        return
    demand = _load_demand()
    stats = _stats_for(demand, item_name)
    old_count = max(0, int(stats.get("listings", 0)))
    stats["listings"] = max(0, old_count + int(amount))
    if amount > 0 and old_count == 0:
        stats["first_listed_at"] = time.time()
    _save_demand(demand)


def _recent_sales(stats, now=None):
    now = time.time() if now is None else float(now)
    cutoff = now - DEMAND_WINDOW_SECONDS
    kept = []
    total = 0
    for event in stats.get("sales_events", []):
        try:
            stamp = float(event["timestamp"])
            quantity = max(0, int(event.get("quantity", 0)))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if stamp >= cutoff:
            kept.append({"timestamp": stamp, "quantity": quantity})
            total += quantity
    stats["sales_events"] = kept
    return total


def _price_factor(item_name, demand=None):
    demand = demand if demand is not None else _load_demand()
    stats = demand.get(_normalize_name(item_name), {})
    sales_30d = _recent_sales(stats)
    listings = max(1, int(stats.get("listings", 0) or 0))
    first_listed_at = float(stats.get("first_listed_at", time.time()) or time.time())
    # Не снижаем цену мгновенно: даём объявлению 7 дней собрать спрос.
    if sales_30d == 0 and time.time() - first_listed_at < 7 * 24 * 60 * 60:
        return 1.0
    # 1 продажа на активное объявление за 30 дней = базовая цена.
    ratio = sales_30d / listings
    factor = 0.70 + ratio * 0.30
    return max(MIN_PRICE_FACTOR, min(MAX_PRICE_FACTOR, factor))


def _apply_prices(items):
    _ensure_demand_initialized()
    demand = _load_demand()
    changed = False
    for item in items.values():
        if not isinstance(item, dict):
            continue
        try:
            base = int(item.get("base_price", item.get("price", 0)))
            if base <= 0:
                continue
            if "base_price" not in item:
                item["base_price"] = base
                changed = True
            price = max(1, round(base * _price_factor(item.get("item_name", ""), demand)))
            if item.get("price") != price:
                item["price"] = price
                changed = True
        except (TypeError, ValueError):
            continue
    return items, changed


def add_item(seller_id, item_name, price_per_pack, total_packs):
    if seller_id is None:
        return None
    item_name = str(item_name).strip()
    if not item_name or len(item_name) > 100:
        return None
    try:
        price_per_pack = int(price_per_pack)
        total_packs = int(total_packs)
    except (ValueError, TypeError):
        return None
    if price_per_pack <= 0 or total_packs <= 0:
        return None

    with _LOCK:
        _ensure_demand_initialized()
        data = _load()
        item_id = str(uuid.uuid4())[:8]
        while item_id in data:
            item_id = str(uuid.uuid4())[:8]
        data[item_id] = {
            "seller_id": str(seller_id), "item_name": item_name,
            "base_price": price_per_pack, "price": price_per_pack,
            "packs_left": total_packs,
        }
        _save(data)
        _change_listing_count(item_name, 1)
        return item_id


def get_all_items():
    items = _load()
    items, changed = _apply_prices(items)
    if changed:
        _save(items)
    return items


def get_item(item_id):
    data = _load()
    item = data.get(str(item_id))
    if not isinstance(item, dict):
        return None
    result = item.copy()
    try:
        base = int(result.get("base_price", result.get("price", 0)))
        result["base_price"] = base
        result["price"] = max(1, round(base * _price_factor(result.get("item_name", ""))))
    except (TypeError, ValueError):
        pass
    return result


def record_sale(item_id, quantity=1, item_name=None):
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        return False
    if quantity <= 0:
        return False
    with _LOCK:
        items = _load()
        item = items.get(str(item_id))
        if isinstance(item, dict):
            item_name = item.get("item_name", item_name)
        if not item_name:
            return False
        demand = _load_demand()
        stats = _stats_for(demand, item_name)
        stats.setdefault("sales_events", []).append({
            "timestamp": time.time(), "quantity": quantity,
        })
        _recent_sales(stats)
        _save_demand(demand)
        items, _ = _apply_prices(items)
        _save(items)
    return True


def remove_packs(item_id, quantity):
    """Атомарно уменьшает остаток на указанное число пачек.

    Возвращает снимок объявления до изменения или None, если товара/остатка
    недостаточно. Частичного списания не происходит.
    """
    item_id = str(item_id)
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        return None
    if quantity <= 0:
        return None
    with _LOCK:
        data = _load()
        item = data.get(item_id)
        if not isinstance(item, dict):
            return None
        try:
            stock = int(item.get("packs_left", 0))
        except (TypeError, ValueError):
            return None
        if stock < quantity:
            return None
        snapshot = item.copy()
        remaining = stock - quantity
        if remaining == 0:
            data.pop(item_id)
        else:
            item["packs_left"] = remaining
        _save(data)
        if remaining == 0:
            _change_listing_count(snapshot.get("item_name", ""), -1)
        return snapshot


def restore_packs(item_id, snapshot, quantity):
    """Восстанавливает остаток при откате неудачной покупки."""
    item_id = str(item_id)
    if not isinstance(snapshot, dict):
        return False
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        return False
    if quantity <= 0:
        return False
    with _LOCK:
        data = _load()
        current = data.get(item_id)
        if isinstance(current, dict):
            current["packs_left"] = int(current.get("packs_left", 0)) + quantity
        else:
            restored = snapshot.copy()
            restored["packs_left"] = quantity
            data[item_id] = restored
        _save(data)
        if not isinstance(current, dict):
            _change_listing_count(snapshot.get("item_name", ""), 1)
    return True


def remove_pack(item_id):
    item_id = str(item_id)
    with _LOCK:
        data = _load()
        if item_id not in data:
            return False
        item = data[item_id]
        try:
            packs_left = int(item.get("packs_left", 0))
        except (ValueError, TypeError, AttributeError):
            return False
        if packs_left <= 0:
            removed = data.pop(item_id)
            _save(data)
            _change_listing_count(removed.get("item_name", ""), -1)
            return False
        packs_left -= 1
        removed_listing = packs_left <= 0
        if removed_listing:
            removed = data.pop(item_id)
        else:
            item["packs_left"] = packs_left
            removed = None
        _save(data)
        if removed_listing and isinstance(removed, dict):
            _change_listing_count(removed.get("item_name", ""), -1)
    return True


def remove_item(item_id):
    item_id = str(item_id)
    with _LOCK:
        data = _load()
        if item_id not in data:
            return False
        removed = data.pop(item_id)
        _save(data)
        if isinstance(removed, dict):
            _change_listing_count(removed.get("item_name", ""), -1)
    return True
