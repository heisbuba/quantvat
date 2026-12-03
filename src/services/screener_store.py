import copy
import re
import secrets
import threading
import time

from .screener_engine import (
    DEFAULT_FILTERS, DEFAULT_SORT_COL, DEFAULT_SORT_DIR, MAX_PAGES, SORT_FIELDS, clamp_pages,
)

MAX_NOTE_LENGTH = 500
MAX_NOTES = 500
MAX_SETUP_TAG_LENGTH = 24
MAX_SETUP_TAGS = 20
MAX_TAGS_PER_TOKEN = 3
MAX_SETUPS = 1000
MAX_PRESETS = 15
MAX_PRESET_NAME = 40
MAX_FILTER_VALUE = 40

CACHE_TTL = 300
COIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
PRESET_ID_RE = re.compile(r"^[a-f0-9]{8}$")


class StoreError(Exception):
    """The backing store could not be read or written."""


class StoreRejected(Exception):
    """The request was refused; `code` says why."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def split_tags(value):
    """Lowercase, de-duplicated tags from a comma string or a list."""
    parts = value.split(",") if isinstance(value, str) else value if isinstance(value, (list, tuple)) else []
    tags = []
    for part in parts:
        tag = str(part).strip().lower()[:MAX_SETUP_TAG_LENGTH]
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def tag_vocabulary(setups):
    """Every tag still in use, sorted."""
    return sorted({tag for tags in setups.values() for tag in tags})


def _empty():
    return {"notes": {}, "setups": {}, "setup_tags": [], "presets": {}, "defaults": {}}


def _clean_filters(raw):
    if not isinstance(raw, dict):
        return {}
    return {key: str(raw[key]).strip()[:MAX_FILTER_VALUE]
            for key in DEFAULT_FILTERS if raw.get(key) is not None}


def _clean_preset(raw):
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()[:MAX_PRESET_NAME]
    if not name:
        return None
    return {
        "name": name,
        "filters": _clean_filters(raw.get("filters")),
        "include_no_1y": "1" if str(raw.get("include_no_1y", "0")) == "1" else "0",
        "setup": str(raw.get("setup") or "").strip().lower()[:MAX_SETUP_TAG_LENGTH],
        "sort_col": raw.get("sort_col") if raw.get("sort_col") in SORT_FIELDS else DEFAULT_SORT_COL,
        "sort_dir": raw.get("sort_dir") if raw.get("sort_dir") in ("asc", "desc") else DEFAULT_SORT_DIR,
        "created_at": raw.get("created_at") if isinstance(raw.get("created_at"), (int, float)) else 0,
    }


def _normalize(raw):
    """Drop anything malformed from a stored document."""
    data = _empty()
    if not isinstance(raw, dict):
        return data

    notes = raw.get("notes")
    if isinstance(notes, dict):
        for coin_id, text in notes.items():
            text = str(text or "").strip()[:MAX_NOTE_LENGTH]
            if COIN_ID_RE.match(str(coin_id)) and text:
                data["notes"][coin_id] = text

    setups = raw.get("setups")
    if isinstance(setups, dict):
        for coin_id, value in setups.items():
            tags = split_tags(value)[:MAX_TAGS_PER_TOKEN]
            if COIN_ID_RE.match(str(coin_id)) and tags:
                data["setups"][coin_id] = tags
    data["setup_tags"] = tag_vocabulary(data["setups"])

    presets = raw.get("presets")
    if isinstance(presets, dict):
        for preset_id, preset in presets.items():
            cleaned = _clean_preset(preset)
            if PRESET_ID_RE.match(str(preset_id)) and cleaned and len(data["presets"]) < MAX_PRESETS:
                data["presets"][preset_id] = cleaned

    defaults = raw.get("defaults")
    if isinstance(defaults, dict):
        if isinstance(defaults.get("filters"), dict):
            data["defaults"]["filters"] = _clean_filters(defaults["filters"])
        if "include_no_1y" in defaults:
            data["defaults"]["include_no_1y"] = "1" if str(defaults["include_no_1y"]) == "1" else "0"
        if "pages" in defaults:
            data["defaults"]["pages"] = clamp_pages(defaults["pages"])
    return data


class ScreenerStore:
    """Per-user notes, setup tags, presets and defaults in one document."""

    def __init__(self, ref_factory, ttl=CACHE_TTL, clock=time.time):
        self._ref = ref_factory
        self._ttl = ttl
        self._clock = clock
        self._cache = {}
        self._locks = {}
        self._guard = threading.Lock()

    def _lock(self, uid):
        with self._guard:
            return self._locks.setdefault(uid, threading.Lock())

    def _load(self, uid):
        cached = self._cache.get(uid)
        if cached and self._clock() - cached[0] < self._ttl:
            return copy.deepcopy(cached[1])
        try:
            snap = self._ref(uid).get()
            data = _normalize(snap.to_dict() if snap.exists else None)
        except Exception as exc:
            raise StoreError(f"read failed: {type(exc).__name__}") from exc
        self._cache[uid] = (self._clock(), copy.deepcopy(data))
        return data

    def _save(self, uid, data):
        try:
            self._ref(uid).set({key: value for key, value in data.items() if key != "setup_tags"})
        except Exception as exc:
            self._cache.pop(uid, None)
            raise StoreError(f"write failed: {type(exc).__name__}") from exc
        self._cache[uid] = (self._clock(), copy.deepcopy(data))

    def _mutate(self, uid, change):
        with self._lock(uid):
            data = self._load(uid)
            result = change(data)
            self._save(uid, data)
            return result

    def get(self, uid):
        with self._lock(uid):
            return self._load(uid)

    # --- notes ---

    def set_note(self, uid, coin_id, text):
        """Save a note; empty text clears it. Returns the stored text."""
        if not COIN_ID_RE.match(str(coin_id)):
            raise StoreRejected("invalid_coin_id")
        text = str(text or "").strip()[:MAX_NOTE_LENGTH]

        def change(data):
            if text:
                if coin_id not in data["notes"] and len(data["notes"]) >= MAX_NOTES:
                    raise StoreRejected("note_limit_reached")
                data["notes"][coin_id] = text
            else:
                data["notes"].pop(coin_id, None)
            return text

        return self._mutate(uid, change)

    # --- setup tags ---

    def set_setup(self, uid, coin_id, value):
        """Replace a token's tags (comma string or list; empty clears). Returns (tags, vocabulary)."""
        if not COIN_ID_RE.match(str(coin_id)):
            raise StoreRejected("invalid_coin_id")
        tags = split_tags(value)
        if len(tags) > MAX_TAGS_PER_TOKEN:
            raise StoreRejected("too_many_tags")

        def change(data):
            if tags:
                if coin_id not in data["setups"] and len(data["setups"]) >= MAX_SETUPS:
                    raise StoreRejected("setup_limit_reached")
                data["setups"][coin_id] = tags
            else:
                data["setups"].pop(coin_id, None)
            vocabulary = tag_vocabulary(data["setups"])
            if len(vocabulary) > MAX_SETUP_TAGS and len(vocabulary) > len(data["setup_tags"]):
                raise StoreRejected("tag_limit_reached")
            data["setup_tags"] = vocabulary
            return tags, vocabulary

        return self._mutate(uid, change)

    # --- presets ---

    def save_preset(self, uid, name, snapshot):
        """Store a new preset and return its id."""
        name = str(name or "").strip()[:MAX_PRESET_NAME]
        if not name:
            raise StoreRejected("missing_name")
        preset = _clean_preset({**snapshot, "name": name, "created_at": time.time()})

        def change(data):
            if len(data["presets"]) >= MAX_PRESETS:
                raise StoreRejected("preset_limit_reached")
            preset_id = secrets.token_hex(4)
            while preset_id in data["presets"]:
                preset_id = secrets.token_hex(4)
            data["presets"][preset_id] = preset
            return preset_id

        return self._mutate(uid, change)

    def rename_preset(self, uid, preset_id, name):
        name = str(name or "").strip()[:MAX_PRESET_NAME]
        if not name:
            raise StoreRejected("missing_name")

        def change(data):
            if preset_id not in data["presets"]:
                raise StoreRejected("not_found")
            data["presets"][preset_id]["name"] = name
            return name

        return self._mutate(uid, change)

    def delete_preset(self, uid, preset_id):
        def change(data):
            return data["presets"].pop(preset_id, None) is not None

        return self._mutate(uid, change)

    # --- defaults ---

    def save_default_filters(self, uid, filters, include_no_1y):
        def change(data):
            data["defaults"]["filters"] = _clean_filters(filters)
            data["defaults"]["include_no_1y"] = "1" if str(include_no_1y) == "1" else "0"

        self._mutate(uid, change)

    def clear_default_filters(self, uid):
        def change(data):
            data["defaults"].pop("filters", None)
            data["defaults"].pop("include_no_1y", None)

        self._mutate(uid, change)

    def set_pages(self, uid, pages):
        try:
            pages = int(pages)
        except (TypeError, ValueError):
            raise StoreRejected("invalid_pages")
        if not 1 <= pages <= MAX_PAGES:
            raise StoreRejected("invalid_pages")

        def change(data):
            data["defaults"]["pages"] = pages
            return pages

        return self._mutate(uid, change)

    # --- account ---

    def delete_all(self, uid):
        with self._lock(uid):
            try:
                self._ref(uid).delete()
            except Exception as exc:
                raise StoreError(f"delete failed: {type(exc).__name__}") from exc
            self._cache.pop(uid, None)


def _firestore_ref(uid):
    from .. import config
    if config.db is None:
        raise RuntimeError("database unavailable")
    return (config.db.collection('users').document(uid)
            .collection('screener').document('data'))


STORE = ScreenerStore(_firestore_ref)