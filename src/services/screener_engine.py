import csv
import hashlib
import io
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from .utils import COINGECKO_STEALTH_HEADERS, create_session

MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets"
COINS_PER_PAGE = 250
MAX_PAGES = 8
DEFAULT_PAGES = 4
PAGE_SIZE = 60

CACHE_TTL = 180
FORCE_REFRESH_MIN_INTERVAL = 30
FAILURE_BACKOFF = 30
CACHE_MAX_ENTRIES = 50
REQUEST_TIMEOUT = 15

# Shared pooled session; retries are handled in fetch_market_page
_SESSION = create_session(retries=0, pool_maxsize=32)

DEFAULT_FILTERS = {
    "min_24h": "",
    "min_7d": "",
    "min_30d": "-25.0",
    "min_1y": "-75.0",
    "min_mcap": "",
    "min_vtmr": "",
    "max_mcap": "",
    "max_vtmr": "",
    "min_volume": "",
    "max_volume": "",
    "max_24h": "",
    "max_7d": "",
    "max_30d": "",
    "max_1y": "",
}
HUMAN_NUMBER_FIELDS = frozenset({"min_mcap", "max_mcap", "min_volume", "max_volume"})
FILTER_PAIRS = (
    ("min_mcap", "max_mcap"),
    ("min_vtmr", "max_vtmr"),
    ("min_volume", "max_volume"),
)

UNTAGGED_VALUE = "__untagged__"
MAX_FIELD_LENGTH = 40

SORT_FIELDS = {
    "vtmr": "vtmr_raw",
    "price": "current_price",
    "mcap": "market_cap",
    "volume": "total_volume",
    "p24h": "price_change_percentage_24h_in_currency",
    "p7d": "price_change_percentage_7d_in_currency",
    "p30d": "price_change_percentage_30d_in_currency",
    "p1y": "price_change_percentage_1y_in_currency",
}
DEFAULT_SORT_COL = "vtmr"
DEFAULT_SORT_DIR = "desc"

KEPT_FIELDS = (
    "id", "symbol", "name", "image", "market_cap_rank", "current_price",
    "market_cap", "total_volume",
    "price_change_percentage_24h_in_currency",
    "price_change_percentage_7d_in_currency",
    "price_change_percentage_30d_in_currency",
    "price_change_percentage_1y_in_currency",
)


class MarketDataError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


# --- Number parsing and formatting ---

def parse_human_number(val):
    """Parse '1.5m', '2B', '300k' style input into a float."""
    if not val:
        return 0.0
    text = str(val).strip()
    negative = text.startswith("-")
    text = text.lower().replace(",", "").replace("$", "").replace("x", "").replace("%", "").lstrip("-")
    mults = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000, "t": 1_000_000_000_000}
    parts = re.findall(r"(\d+\.?\d*)([kmbt]?)", text)
    total = sum(float(num) * mults.get(unit, 1) for num, unit in parts)
    return -total if negative else total


def safe_float(val):
    """Float, or None for blank/unparseable input."""
    try:
        if val is None:
            return None
        if isinstance(val, str):
            val = val.strip()
            if val == "":
                return None
            val = val.replace("%", "").lower().replace("x", "")
        return float(val)
    except (TypeError, ValueError):
        return None


HUMAN_NUMBER_RE = re.compile(r"^\$?\d[\d,]*\.?\d*\s*[kmbt]?$|^\$?\.\d+\s*[kmbt]?$", re.IGNORECASE)


def parse_threshold(key, raw_val):
    """Threshold for a filter field; None means no constraint or unreadable input."""
    if raw_val is None or str(raw_val).strip() == "":
        return None
    if key in HUMAN_NUMBER_FIELDS:
        text = str(raw_val).strip()
        return parse_human_number(text) if HUMAN_NUMBER_RE.match(text) else None
    return safe_float(raw_val)


def format_price(price):
    if price is None:
        return "N/A"
    if price >= 10_000:
        return f"${price:,.0f}"
    if price >= 1:
        return f"${price:,.2f}"
    if price >= 0.001:
        return f"${price:.4f}"
    return f"${price:.6f}"


def format_large_number(val):
    if val is None:
        return "—"
    if val >= 1e12:
        return f"${val / 1e12:.2f}T"
    if val >= 1e9:
        return f"${val / 1e9:.2f}B"
    if val >= 1e6:
        return f"${val / 1e6:.1f}M"
    if val >= 1e3:
        return f"${val / 1e3:.1f}K"
    return f"${val:,.0f}"


def format_pct(val):
    if val is None:
        return "—"
    return f"{val:+.1f}%"


def pct_tone(val):
    if val is None:
        return "none"
    if val > 0:
        return "pos"
    if val < 0:
        return "neg"
    return "flat"


def vtmr_tone(vtmr):
    if vtmr >= 1.0:
        return "hot"
    if vtmr >= 0.5:
        return "warm"
    return "cool"


def vtmr_of(raw):
    value = raw.get("vtmr_raw")
    if value is not None:
        return value
    mcap = raw.get("market_cap") or 0.0
    vol = raw.get("total_volume") or 0.0
    return (vol / mcap) if mcap > 0 else 0.0


def enrich_token(raw, *, starred=False, note="", tags=None):
    """Add display strings and tones to a raw market row."""
    token = dict(raw)
    mcap = token.get("market_cap")
    vol = token.get("total_volume")
    vtmr = vtmr_of(token)
    changes = {
        "24h": token.get("price_change_percentage_24h_in_currency"),
        "7d": token.get("price_change_percentage_7d_in_currency"),
        "30d": token.get("price_change_percentage_30d_in_currency"),
        "1y": token.get("price_change_percentage_1y_in_currency"),
    }
    token.update(
        fmt_price=format_price(token.get("current_price")),
        fmt_mcap=format_large_number(mcap),
        fmt_volume=format_large_number(vol),
        vtmr_raw=vtmr,
        vtmr_display=f"{vtmr:.3f}x",
        vtmr_tone=vtmr_tone(vtmr),
        starred=starred,
        note=note or "",
        has_note=bool(note),
        tags=tags or [],
    )
    for label, value in changes.items():
        token[f"fmt_{label}"] = format_pct(value)
        token[f"tone_{label}"] = pct_tone(value)
    return token


# --- Filtering ---

def pct_passes(p, floor):
    """Floor 0/blank is off; positive keeps gainers, negative keeps losers within the floor."""
    if floor is None or floor == 0:
        return True
    if p is None:
        return False
    if floor > 0:
        return p >= floor
    return floor <= p <= 0


def pct_passes_max(p, cap):
    """Cap blank is off; missing data passes."""
    if cap is None or p is None:
        return True
    return p <= cap


def apply_filters(raw, th, include_no_1y=True, excluded=frozenset()):
    """True if the raw market row passes every active threshold."""
    symbol = raw.get("symbol")
    if symbol and symbol.upper() in excluded:
        return False

    p24 = raw.get("price_change_percentage_24h_in_currency")
    p7d = raw.get("price_change_percentage_7d_in_currency")
    p30d = raw.get("price_change_percentage_30d_in_currency")
    p1y = raw.get("price_change_percentage_1y_in_currency")
    mcap = raw.get("market_cap") or 0.0
    vol24 = raw.get("total_volume") or 0.0
    vtmr = vtmr_of(raw)

    if not pct_passes(p24, th["min_24h"]):
        return False
    if not pct_passes(p7d, th["min_7d"]):
        return False
    if not pct_passes(p30d, th["min_30d"]):
        return False
    if not pct_passes_max(p24, th["max_24h"]):
        return False
    if not pct_passes_max(p7d, th["max_7d"]):
        return False
    if not pct_passes_max(p30d, th["max_30d"]):
        return False
    if not pct_passes_max(p1y, th["max_1y"]):
        return False
    if p1y is None and not include_no_1y:
        return False
    if p1y is not None and not pct_passes(p1y, th["min_1y"]):
        return False
    if th["min_mcap"] is not None and mcap < th["min_mcap"]:
        return False
    if th["min_vtmr"] is not None and vtmr < th["min_vtmr"]:
        return False
    if th["max_mcap"] is not None and mcap > th["max_mcap"]:
        return False
    if th["max_vtmr"] is not None and vtmr > th["max_vtmr"]:
        return False
    if th["min_volume"] is not None and vol24 < th["min_volume"]:
        return False
    if th["max_volume"] is not None and vol24 > th["max_volume"]:
        return False
    return True


def setup_passes(selected, tags):
    if not selected:
        return True
    if selected == UNTAGGED_VALUE:
        return not tags
    return selected.lower() in tags


def resolve_filter(key, active, saved):
    """Active value, else the user's saved default, else the built-in default."""
    if key in active:
        return str(active[key]).strip()
    if key in saved and saved[key] is not None:
        return str(saved[key])
    return DEFAULT_FILTERS[key]


def validate_thresholds(thresholds):
    """Message for the first min > max pair, or None."""
    for lo, hi in FILTER_PAIRS:
        if thresholds.get(lo) is not None and thresholds.get(hi) is not None \
                and thresholds[lo] > thresholds[hi]:
            return f"{lo} must not exceed {hi}"
    return None


POSITIVE_ONLY_FIELDS = frozenset({"max_mcap", "max_vtmr", "max_volume"})


def validate_filters(values):
    """Clean filter values as (dict, None), or (None, message) for the first problem."""
    clean = {}
    parsed = {}
    for key in DEFAULT_FILTERS:
        raw = str(values.get(key) or "").strip()[:MAX_FIELD_LENGTH]
        clean[key] = raw
        if not raw:
            parsed[key] = None
            continue
        parsed[key] = parse_threshold(key, raw)
        if parsed[key] is None:
            return None, f"Invalid value for {key}"
        if key in POSITIVE_ONLY_FIELDS and parsed[key] <= 0:
            return None, f"{key} must be greater than 0 (or left blank)"
    error = validate_thresholds(parsed)
    return (None, error) if error else (clean, None)


def clamp_pages(pages):
    try:
        pages = int(pages)
    except (TypeError, ValueError):
        pages = DEFAULT_PAGES
    return max(1, min(pages, MAX_PAGES))


def paginate(items, page_param, page_size=PAGE_SIZE):
    """One page of items as (items, page, total_pages); bad page numbers clamp."""
    total_pages = max(1, -(-len(items) // page_size))
    try:
        page = int(page_param)
    except (TypeError, ValueError):
        page = 1
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    return items[start:start + page_size], page, total_pages


def sort_tokens(tokens, sort_col, sort_dir, fields=None):
    """Sort by column; rows missing the value always go last."""
    fields = fields or SORT_FIELDS
    field = fields.get(sort_col) or fields[DEFAULT_SORT_COL]
    present = [t for t in tokens if t.get(field) is not None]
    missing = [t for t in tokens if t.get(field) is None]
    present.sort(key=lambda t: t[field], reverse=(sort_dir == "desc"))
    return present + missing


# --- Per-user filter state ---

def apply_params(state, args):
    """New screener state after applying query-string params."""
    state = dict(state or {})
    filters = dict(state.get("filters") or {})
    form_submitted = any(key in args for key in DEFAULT_FILTERS)

    for key in DEFAULT_FILTERS:
        if key in args:
            val = str(args[key]).strip()[:MAX_FIELD_LENGTH]
            filters[key] = val
    state["filters"] = filters

    if "setup" in args:
        state["setup"] = str(args["setup"]).strip()[:MAX_FIELD_LENGTH]
    if form_submitted:
        state.pop("preset_id", None)
        state["include_no_1y"] = "1" if "include_no_1y" in args else "0"
    if args.get("sort") in SORT_FIELDS:
        state["sort_col"] = args["sort"]
    if args.get("dir") in ("asc", "desc"):
        state["sort_dir"] = args["dir"]
    return state


def effective_snapshot(state, saved=None):
    """Filters and sort currently in effect, as stored in a preset."""
    state = state or {}
    saved = saved or {}
    sort_col = state.get("sort_col")
    sort_dir = state.get("sort_dir")
    return {
        "filters": {key: resolve_filter(key, state.get("filters") or {}, saved.get("filters") or {})
                    for key in DEFAULT_FILTERS},
        "include_no_1y": "1" if str(state.get(
            "include_no_1y", saved.get("include_no_1y", "0"))) == "1" else "0",
        "setup": str(state.get("setup") or "").strip()[:MAX_FIELD_LENGTH],
        "sort_col": sort_col if sort_col in SORT_FIELDS else DEFAULT_SORT_COL,
        "sort_dir": sort_dir if sort_dir in ("asc", "desc") else DEFAULT_SORT_DIR,
    }


def state_from_preset(preset, preset_id):
    """Session state that reproduces a saved preset exactly."""
    return {
        "filters": {key: str((preset.get("filters") or {}).get(key, "")).strip()
                    for key in DEFAULT_FILTERS},
        "include_no_1y": "1" if str(preset.get("include_no_1y", "0")) == "1" else "0",
        "setup": str(preset.get("setup") or ""),
        "sort_col": preset.get("sort_col", DEFAULT_SORT_COL),
        "sort_dir": preset.get("sort_dir", DEFAULT_SORT_DIR),
        "preset_id": preset_id,
    }


def sheet_payload(tokens):
    """Per-coin data the detail sheet reads, keyed by coin id."""
    out = {}
    for t in tokens:
        out[t["id"]] = {
            "symbol": str(t.get("symbol", "")).upper(),
            "name": t.get("name") or "",
            "image": t.get("image") or "",
            "price": t["fmt_price"],
            "mcap": t["fmt_mcap"],
            "volume": t["fmt_volume"],
            "vtmr": t["vtmr_display"],
            "vtmr_tone": t["vtmr_tone"],
            "chg": {label: [t[f"fmt_{label}"], t[f"tone_{label}"]]
                    for label in ("24h", "7d", "30d", "1y")},
            "note": t["note"],
            "tags": t["tags"],
            "starred": t["starred"],
            "added": t.get("added_at") or "",
            "stale": bool(t.get("stale")),
        }
    return out


def build_scan(raw_data, state, *, saved=None, excluded=frozenset(),
               watchlist=frozenset(), notes=None, setups=None, page_param=1):
    """Filter, enrich, sort and paginate market rows into the table context."""
    state = state or {}
    saved = saved or {}
    notes = notes or {}
    setups = setups or {}

    filters = {
        key: resolve_filter(key, state.get("filters") or {}, saved.get("filters") or {})
        for key in DEFAULT_FILTERS
    }
    thresholds = {key: parse_threshold(key, filters[key]) for key in DEFAULT_FILTERS}
    include_no_1y = str(state.get(
        "include_no_1y", saved.get("include_no_1y", "0"))) == "1"
    setup_filter = str(state.get("setup") or "").strip()

    sort_col = state.get("sort_col")
    if sort_col not in SORT_FIELDS:
        sort_col = DEFAULT_SORT_COL
    sort_dir = state.get("sort_dir")
    if sort_dir not in ("asc", "desc"):
        sort_dir = DEFAULT_SORT_DIR

    tokens = []
    for raw in raw_data:
        if not apply_filters(raw, thresholds, include_no_1y, excluded):
            continue
        coin_id = raw.get("id", "")
        if not setup_passes(setup_filter, setups.get(coin_id, [])):
            continue
        tokens.append(enrich_token(
            raw,
            starred=coin_id in watchlist,
            note=notes.get(coin_id, ""),
            tags=setups.get(coin_id, []),
        ))

    tokens = sort_tokens(tokens, sort_col, sort_dir)
    page_tokens, page, total_pages = paginate(tokens, page_param)

    return {
        "tokens": page_tokens,
        "all_filtered": tokens,
        "total": len(raw_data),
        "filtered": len(tokens),
        "filters": filters,
        "filter_error": validate_thresholds(thresholds),
        "include_no_1y": include_no_1y,
        "setup_filter": setup_filter,
        "page": page,
        "total_pages": total_pages,
        "sort_col": sort_col,
        "sort_dir": sort_dir,
    }


# --- Watchlist ---

# Sort columns for the watchlist page: the screener's plus when a token was starred.
WATCHLIST_SORT_FIELDS = {**SORT_FIELDS, "added": "added_at"}
WATCHLIST_DEFAULT_SORT_COL = "added"
WATCHLIST_DEFAULT_SORT_DIR = "desc"


def watchlist_entries(stored):
    """Valid, de-duplicated entries from the stored watchlist, in stored order."""
    entries = {}
    for item in stored or []:
        if not isinstance(item, dict):
            continue
        coin_id = str(item.get("coin_id") or "").strip()
        if coin_id and coin_id not in entries:
            entries[coin_id] = {**item, "coin_id": coin_id}
    return list(entries.values())


def _stored_text(entry, key, default="—"):
    value = entry.get(key)
    if value is None or str(value).strip() in ("", "--"):
        return default
    return str(value)


def _tone_from_text(text):
    """Tone for an already formatted percentage such as '+4.2%' or '-1.0%'."""
    if text.startswith("+"):
        return "pos"
    if text.startswith("-"):
        return "neg"
    return "none"


def snapshot_token(entry, *, note="", tags=None):
    """Display-ready row from the values saved when the coin was starred.

    Used for coins CoinGecko did not return (delisted, renamed id) or when the
    live fetch failed, so a starred coin never silently disappears.
    """
    token = {
        "id": entry["coin_id"],
        "symbol": _stored_text(entry, "symbol", "??"),
        "name": _stored_text(entry, "name", ""),
        "image": "",
        "fmt_price": _stored_text(entry, "price", "N/A"),
        "fmt_mcap": _stored_text(entry, "mcap"),
        "fmt_volume": "—",
        "vtmr_raw": None,
        "vtmr_display": _stored_text(entry, "vtmr"),
        "vtmr_tone": "none",
        "starred": True,
        "note": note or "",
        "has_note": bool(note),
        "tags": tags or [],
        "stale": True,
    }
    for label, key in (("24h", "chg_24h"), ("7d", "chg_7d"), ("30d", "chg_30d"), ("1y", "chg_1y")):
        text = _stored_text(entry, key)
        token[f"fmt_{label}"] = text
        token[f"tone_{label}"] = _tone_from_text(text)
    return token


def apply_watchlist_params(state, args):
    """New watchlist view state (setup filter and sort) after the query-string params."""
    state = dict(state or {})
    if "setup" in args:
        state["setup"] = str(args["setup"]).strip()[:MAX_FIELD_LENGTH]
    if args.get("sort") in WATCHLIST_SORT_FIELDS:
        state["sort_col"] = args["sort"]
    if args.get("dir") in ("asc", "desc"):
        state["sort_dir"] = args["dir"]
    return state


def build_watchlist(entries, live_rows, state, *, notes=None, setups=None, page_param=1):
    """Join stored entries with live rows, notes and tags into the table context.

    Excluded asset classes are deliberately not applied: the user starred these.
    """
    state = state or {}
    notes = notes or {}
    setups = setups or {}
    live = {row.get("id"): row for row in live_rows or []}
    setup_filter = str(state.get("setup") or "").strip()

    sort_col = state.get("sort_col")
    if sort_col not in WATCHLIST_SORT_FIELDS:
        sort_col = WATCHLIST_DEFAULT_SORT_COL
    sort_dir = state.get("sort_dir")
    if sort_dir not in ("asc", "desc"):
        sort_dir = WATCHLIST_DEFAULT_SORT_DIR

    tokens = []
    for entry in entries:
        coin_id = entry["coin_id"]
        tags = setups.get(coin_id, [])
        if not setup_passes(setup_filter, tags):
            continue
        note = notes.get(coin_id, "")
        raw = live.get(coin_id)
        if raw is not None:
            token = enrich_token(raw, starred=True, note=note, tags=tags)
            token["stale"] = False
        else:
            token = snapshot_token(entry, note=note, tags=tags)
        added = str(entry.get("added_at") or "")
        token["added_at"] = added
        token["fmt_added"] = added[:10] or "—"
        tokens.append(token)

    tokens = sort_tokens(tokens, sort_col, sort_dir, WATCHLIST_SORT_FIELDS)
    page_tokens, page, total_pages = paginate(tokens, page_param)
    return {
        "tokens": page_tokens,
        "all_filtered": tokens,
        "total": len(entries),
        "filtered": len(tokens),
        "stale_count": sum(1 for t in tokens if t["stale"]),
        "setup_filter": setup_filter,
        "page": page,
        "total_pages": total_pages,
        "sort_col": sort_col,
        "sort_dir": sort_dir,
    }


# --- CSV export ---

CSV_FIELDS = ("id", "symbol", "name", "price", "mcap", "volume", "vtmr",
              "24h_%", "7d_%", "30d_%", "1y_%", "tags", "note")


def _csv_text(value):
    """Text cell safe from spreadsheet formula injection."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def tokens_to_csv(tokens):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for t in tokens:
        writer.writerow({
            "id": _csv_text(t.get("id")),
            "symbol": _csv_text(str(t.get("symbol", "")).upper()),
            "name": _csv_text(t.get("name")),
            "price": t["fmt_price"],
            "mcap": t["fmt_mcap"],
            "volume": t["fmt_volume"],
            "vtmr": t["vtmr_display"],
            "24h_%": t["fmt_24h"],
            "7d_%": t["fmt_7d"],
            "30d_%": t["fmt_30d"],
            "1y_%": t["fmt_1y"],
            "tags": _csv_text(", ".join(t.get("tags") or [])),
            "note": _csv_text(t.get("note")),
        })
    return buf.getvalue()


# --- CoinGecko fetch ---

def _headers(api_key):
    headers = dict(COINGECKO_STEALTH_HEADERS)
    headers["Accept"] = "application/json"
    headers["Accept-Encoding"] = "gzip, deflate"
    headers["x-cg-demo-api-key"] = api_key
    return headers


def _trim(coin):
    row = {field: coin.get(field) for field in KEPT_FIELDS}
    image = row.get("image")
    row["image"] = image if isinstance(image, str) and image.startswith("https://") else ""
    mcap = row.get("market_cap") or 0
    vol = row.get("total_volume") or 0
    row["vtmr_raw"] = (vol / mcap) if mcap > 0 else 0.0
    return row


def fetch_market_page(api_key, page, http=None, ids=None):
    """One page of market rows (or the rows for `ids`); raises MarketDataError on any failure."""
    params = {
        "vs_currency": "usd",
        "order": "market_cap_desc",
        "per_page": COINS_PER_PAGE,
        "page": page,
        "price_change_percentage": "24h,7d,30d,1y",
        "sparkline": "false",
    }
    if ids:
        params["ids"] = ",".join(ids)
    http = http or _SESSION
    last_error = None
    for attempt in range(2):
        try:
            resp = http.get(MARKETS_URL, params=params, headers=_headers(api_key),
                            timeout=REQUEST_TIMEOUT)
        except requests.RequestException as exc:
            last_error = MarketDataError(f"CoinGecko request failed: {type(exc).__name__}")
            continue
        if resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                raise MarketDataError("CoinGecko returned an unreadable response.", 200)
            if not isinstance(data, list):
                raise MarketDataError("CoinGecko returned an unexpected response.", 200)
            return data
        if resp.status_code in (401, 403, 429):
            raise MarketDataError(
                "CoinGecko rejected the request. Check your API key or wait and retry.",
                resp.status_code)
        last_error = MarketDataError(f"CoinGecko error {resp.status_code}.", resp.status_code)
        if resp.status_code < 500:
            break
    raise last_error


def fetch_market(api_key, pages, http=None):
    """Top coins by market cap across `pages` pages, fetched in parallel."""
    pages = clamp_pages(pages)
    with ThreadPoolExecutor(max_workers=pages) as pool:
        results = list(pool.map(lambda p: fetch_market_page(api_key, p, http),
                                range(1, pages + 1)))
    return [_trim(coin) for page in results for coin in page if isinstance(coin, dict)]


def fetch_markets_by_ids(api_key, ids, http=None):
    """Market rows for specific coin ids (chunked to CoinGecko's per-request cap)."""
    ids = list(dict.fromkeys(ids))
    chunks = [ids[i:i + COINS_PER_PAGE] for i in range(0, len(ids), COINS_PER_PAGE)]
    if not chunks:
        return []
    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        results = list(pool.map(
            lambda chunk: fetch_market_page(api_key, 1, http, ids=chunk), chunks))
    return [_trim(coin) for page in results for coin in page if isinstance(coin, dict)]


# --- Cache ---

class _Entry:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = None
        self.pages = 0
        self.fetched_at = 0.0
        self.last_access = 0.0
        self.last_forced = 0.0
        self.retry_at = 0.0
        self.last_error = None


class Snapshot:
    def __init__(self, data, fetched_at, stale=False, error=None):
        self.data = data
        self.fetched_at = fetched_at
        self.stale = stale
        self.error = error


class MarketCache:
    """Per-API-key market data cache with single-flight refresh."""

    def __init__(self, fetcher=fetch_market, ttl=CACHE_TTL, max_entries=CACHE_MAX_ENTRIES,
                 force_interval=FORCE_REFRESH_MIN_INTERVAL, backoff=FAILURE_BACKOFF,
                 clock=time.time):
        self._fetcher = fetcher
        self._ttl = ttl
        self._max_entries = max_entries
        self._force_interval = force_interval
        self._backoff = backoff
        self._clock = clock
        self._entries = {}
        self._guard = threading.Lock()

    @staticmethod
    def _key(api_key):
        return hashlib.sha256(api_key.encode("utf-8")).hexdigest()

    def _entry(self, api_key):
        key = self._key(api_key)
        with self._guard:
            entry = self._entries.get(key)
            if entry is None:
                if len(self._entries) >= self._max_entries:
                    oldest = min(self._entries, key=lambda k: self._entries[k].last_access)
                    del self._entries[oldest]
                entry = self._entries[key] = _Entry()
            entry.last_access = self._clock()
            return entry

    @staticmethod
    def _after_failure(entry, pages, error):
        if entry.data is None:
            raise error
        return Snapshot(entry.data[:pages * COINS_PER_PAGE], entry.fetched_at,
                        stale=True, error=str(error))

    def get(self, api_key, pages):
        """Snapshot with at least `pages` pages; serves stale data if the refresh fails."""
        pages = clamp_pages(pages)
        entry = self._entry(api_key)
        with entry.lock:
            now = self._clock()
            fresh = (entry.data is not None and entry.pages >= pages
                     and now - entry.fetched_at < self._ttl)
            if not fresh:
                if now < entry.retry_at:
                    return self._after_failure(entry, pages, entry.last_error)
                try:
                    entry.data = self._fetcher(api_key, pages)
                    entry.pages = pages
                    entry.fetched_at = self._clock()
                    entry.retry_at = 0.0
                    entry.last_error = None
                except MarketDataError as exc:
                    entry.retry_at = self._clock() + self._backoff
                    entry.last_error = exc
                    return self._after_failure(entry, pages, exc)
            return Snapshot(entry.data[:pages * COINS_PER_PAGE], entry.fetched_at)

    def force_refresh(self, api_key):
        """Mark data stale for the next get; False if forced too recently."""
        entry = self._entry(api_key)
        with entry.lock:
            now = self._clock()
            if now - entry.last_forced < self._force_interval:
                return False
            entry.last_forced = now
            entry.fetched_at = 0.0
            entry.retry_at = 0.0
            return True


CACHE = MarketCache()


class WatchlistCache(MarketCache):
    """Per-API-key cache of live rows for the user's watchlist ids.
    """

    def __init__(self, **kwargs):
        super().__init__(fetcher=fetch_markets_by_ids, **kwargs)

    @staticmethod
    def _subset(entry, ids):
        return [row for row in entry.data if row.get("id") in ids]

    def get(self, api_key, ids):
        """Snapshot of rows for `ids`; serves stale data if the refresh fails."""
        ids = frozenset(ids)
        if not ids:
            return Snapshot([], self._clock())
        entry = self._entry(api_key)
        with entry.lock:
            now = self._clock()
            covered = getattr(entry, "ids", frozenset())
            fresh = (entry.data is not None and ids <= covered
                     and now - entry.fetched_at < self._ttl)
            if not fresh:
                if now < entry.retry_at:
                    return self._stale(entry, ids, entry.last_error)
                try:
                    entry.data = self._fetcher(api_key, sorted(ids))
                    entry.ids = ids
                    entry.fetched_at = self._clock()
                    entry.retry_at = 0.0
                    entry.last_error = None
                except MarketDataError as exc:
                    entry.retry_at = self._clock() + self._backoff
                    entry.last_error = exc
                    return self._stale(entry, ids, exc)
            return Snapshot(self._subset(entry, ids), entry.fetched_at)

    def _stale(self, entry, ids, error):
        if entry.data is None:
            raise error
        return Snapshot(self._subset(entry, ids), entry.fetched_at,
                        stale=True, error=str(error))


WATCHLIST_CACHE = WatchlistCache()