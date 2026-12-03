from flask import Blueprint, Response, flash, redirect, render_template, request, session, url_for

from ..catalogs.asset_classes import excluded_classes, excluded_symbols
from ..config import get_user_keys
from ..services import screener_engine as engine
from ..services.screener_engine import MarketDataError
from ..services.screener_store import STORE, StoreError
from .auth_route import login_required

screener_bp = Blueprint('screener', __name__)

SESSION_KEY = "screener"
WATCHLIST_SESSION_KEY = "watchlist_view"


class NoApiKey(Exception):
    pass


def _api_key(user_keys):
    key = (user_keys or {}).get("COINGECKO_API_KEY")
    if not key or key == "CONFIG_REQUIRED_CG":
        raise NoApiKey()
    return key


def preset_rows(presets):
    """Presets as (id, name) rows, oldest first."""
    ordered = sorted(presets.items(), key=lambda item: item[1].get("created_at", 0))
    return [{"id": pid, "name": preset["name"]} for pid, preset in ordered]


def load_store_data(uid):
    """The user's stored screener data and whether the store was reachable."""
    try:
        return STORE.get(uid), False
    except StoreError:
        return {"notes": {}, "setups": {}, "setup_tags": [], "presets": {}, "defaults": {}}, True


def _load_user_state(uid, user_keys):
    """Watchlist ids plus the user's stored notes, tags, presets and defaults."""
    watchlist = user_keys.get("watchlist") or []
    data, store_error = load_store_data(uid)
    defaults = data["defaults"]
    saved = {key: defaults[key] for key in ("filters", "include_no_1y") if key in defaults}
    return {
        "watchlist": {item.get("coin_id") for item in watchlist if isinstance(item, dict)},
        "notes": data["notes"],
        "setups": data["setups"],
        "saved": saved,
        "setup_tags": data["setup_tags"],
        "presets": preset_rows(data["presets"]),
        "pages": defaults.get("pages", engine.DEFAULT_PAGES),
        "store_error": store_error,
    }


def get_state():
    return dict(session.get(SESSION_KEY) or {})


def set_state(state):
    session[SESSION_KEY] = state
    session.permanent = True


def _scan(update_state):
    """Run the scan for the current user; returns (context, snapshot)."""
    uid = session['user_id']
    user_keys = get_user_keys(uid) or {}
    api_key = _api_key(user_keys)

    state = get_state()
    if update_state:
        state = engine.apply_params(state, request.args)
        set_state(state)

    user = _load_user_state(uid, user_keys)
    snapshot = engine.CACHE.get(api_key, user["pages"])
    excluded = excluded_symbols(excluded_classes(user_keys))

    context = engine.build_scan(
        snapshot.data, state,
        saved=user["saved"], excluded=excluded, watchlist=user["watchlist"],
        notes=user["notes"], setups=user["setups"],
        page_param=request.args.get("page", "1"),
    )
    context.update(
        pages=user["pages"],
        setup_tags=user["setup_tags"],
        presets=user["presets"],
        store_error=user["store_error"],
        sheet=engine.sheet_payload(context["tokens"]),
        page_size=engine.PAGE_SIZE,
        fetched_at=snapshot.fetched_at,
        data_stale=snapshot.stale,
        data_error=snapshot.error,
        preset_id=state.get("preset_id", ""),
    )
    return context


def _empty_context(error):
    """Context for a scan that could not load any market data."""
    uid = session['user_id']
    user = _load_user_state(uid, get_user_keys(uid) or {})
    context = engine.build_scan([], get_state(), saved=user["saved"])
    context.update(
        pages=user["pages"],
        setup_tags=user["setup_tags"],
        presets=user["presets"],
        store_error=user["store_error"],
        sheet={},
        page_size=engine.PAGE_SIZE,
        fetched_at=None,
        data_stale=False,
        data_error=error,
        preset_id="",
    )
    return context


def _no_key_response():
    if _is_htmx():
        return Response(status=204, headers={"HX-Redirect": url_for('main.setup')})
    flash("Add your CoinGecko API key to use the screener.", "error")
    return redirect(url_for('main.setup'))


def render_scan(template, update_state, headers=None):
    try:
        context = _scan(update_state)
    except NoApiKey:
        return _no_key_response()
    except MarketDataError as exc:
        context = _empty_context(str(exc))
    response = Response(render_template(template, **context))
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response


def _is_htmx():
    return request.headers.get("HX-Request") == "true"


@screener_bp.route("/screener")
@login_required
def page():
    return render_scan("screener/screener.html", update_state=True)


@screener_bp.route("/screener/fragment")
@login_required
def fragment():
    template = "screener/_results_sync.html" if request.args.get("sync") else "screener/_results.html"
    return render_scan(template, update_state=True)


@screener_bp.route("/screener/refresh")
@login_required
def refresh():
    user_keys = get_user_keys(session['user_id']) or {}
    try:
        engine.CACHE.force_refresh(_api_key(user_keys))
    except NoApiKey:
        return _no_key_response()
    if not _is_htmx():
        return redirect(url_for('screener.page'))
    return render_scan("screener/_results.html", update_state=False)


@screener_bp.route("/screener/reset")
@login_required
def reset():
    session.pop(SESSION_KEY, None)
    if not _is_htmx():
        return redirect(url_for('screener.page'))
    return render_scan("screener/_results_sync.html", update_state=False,
                   headers={"HX-Trigger": "closeFilterModal"})


@screener_bp.route("/screener/export.csv")
@login_required
def export_csv():
    try:
        context = _scan(update_state=False)
    except NoApiKey:
        return _no_key_response()
    except MarketDataError as exc:
        return Response(str(exc), status=502, mimetype="text/plain")
    body = engine.tokens_to_csv(context["all_filtered"])
    return Response(
        body,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=quantvat_screener.csv"},
    )


# --- Watchlist ---
# Same detail sheet, notes and setup tags as the screener, over the user's starred coins.
# The stored list (user doc "watchlist") stays the single source of truth; its saved
# values are only a fallback for coins the live fetch does not return.

def _watchlist_scan(update_state):
    """Run the watchlist view for the current user; returns the template context."""
    uid = session['user_id']
    user_keys = get_user_keys(uid) or {}
    api_key = _api_key(user_keys)

    state = dict(session.get(WATCHLIST_SESSION_KEY) or {})
    if update_state:
        state = engine.apply_watchlist_params(state, request.args)
        session[WATCHLIST_SESSION_KEY] = state
        session.permanent = True

    entries = engine.watchlist_entries(user_keys.get("watchlist"))
    store_data, store_error = load_store_data(uid)

    live, fetched_at, stale, error = [], None, False, None
    try:
        snapshot = engine.WATCHLIST_CACHE.get(api_key, [e["coin_id"] for e in entries])
        live, fetched_at, stale, error = (
            snapshot.data, snapshot.fetched_at, snapshot.stale, snapshot.error)
    except MarketDataError as exc:
        error, stale = str(exc), True   # no live data at all: every row falls back to saved values

    context = engine.build_watchlist(
        entries, live, state,
        notes=store_data["notes"], setups=store_data["setups"],
        page_param=request.args.get("page", "1"),
    )
    context.update(
        setup_tags=store_data["setup_tags"],
        store_error=store_error,
        sheet=engine.sheet_payload(context["tokens"]),
        page_size=engine.PAGE_SIZE,
        fetched_at=fetched_at,
        data_stale=stale,
        data_error=error,
        page_endpoint="screener.watchlist_page",
        fragment_endpoint="screener.watchlist_fragment",
        show_added=True,
    )
    return context


def render_watchlist(template, update_state):
    try:
        context = _watchlist_scan(update_state)
    except NoApiKey:
        return _no_key_response()
    return Response(render_template(template, **context))


@screener_bp.route("/watchlist")
@login_required
def watchlist_page():
    return render_watchlist("screener/watchlist.html", update_state=True)


@screener_bp.route("/watchlist/fragment")
@login_required
def watchlist_fragment():
    return render_watchlist("screener/_watchlist_results.html", update_state=True)


@screener_bp.route("/watchlist/refresh")
@login_required
def watchlist_refresh():
    user_keys = get_user_keys(session['user_id']) or {}
    try:
        engine.WATCHLIST_CACHE.force_refresh(_api_key(user_keys))
    except NoApiKey:
        return _no_key_response()
    if not _is_htmx():
        return redirect(url_for('screener.watchlist_page'))
    return render_watchlist("screener/_watchlist_results.html", update_state=False)
