from flask import (
    Blueprint, Response, flash, jsonify, redirect, render_template, request, session, url_for,
)

from ..services import screener_engine as engine
from ..services.screener_store import STORE, StoreError, StoreRejected
from .auth_route import login_required
from .screener_route import get_state, load_store_data, preset_rows, render_scan, set_state

screener_data_bp = Blueprint('screener_data', __name__)

MESSAGES = {
    "invalid_coin_id": "That token id is not valid.",
    "missing_name": "Enter a name first.",
    "invalid_pages": "Pages must be a whole number from 1 to 8.",
    "not_found": "That preset no longer exists.",
    "note_limit_reached": "Note limit reached (500). Clear an old note first.",
    "tag_limit_reached": "Tag limit reached (20). Remove a tag from other tokens first.",
    "too_many_tags": "A token can have up to 3 tags.",
    "setup_limit_reached": "Too many tagged tokens. Clear some tags first.",
    "preset_limit_reached": "Preset limit reached (15). Delete one first.",
}
STATUS = {"not_found": 404, "invalid_coin_id": 400, "missing_name": 400, "invalid_pages": 400}
UNAVAILABLE = "Could not reach storage. Please try again."


def _reject_message(exc):
    return MESSAGES.get(exc.code, "Request refused.")


def _json_error(code, message, status):
    return jsonify({"error": code, "message": message}), status


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _json_call(action):
    """Run a store action for a JSON endpoint and wrap the outcome."""
    try:
        return jsonify({"ok": True, **action()})
    except StoreRejected as exc:
        return _json_error(exc.code, _reject_message(exc), STATUS.get(exc.code, 409))
    except StoreError:
        return _json_error("store_unavailable", UNAVAILABLE, 503)


# --- notes and setup tags (JSON, called from the detail sheet) ---

@screener_data_bp.route("/screener/notes", methods=["POST"])
@login_required
def save_note():
    uid = session['user_id']
    body = _json_body()
    coin_id = str(body.get("coin_id") or "").strip()
    return _json_call(lambda: {
        "coin_id": coin_id,
        "note": STORE.set_note(uid, coin_id, body.get("note")),
    })


@screener_data_bp.route("/screener/setups", methods=["POST"])
@login_required
def save_setup():
    uid = session['user_id']
    body = _json_body()
    coin_id = str(body.get("coin_id") or "").strip()

    def action():
        tags, vocabulary = STORE.set_setup(uid, coin_id, body.get("tags"))
        return {"coin_id": coin_id, "tags": tags, "setup_tags": vocabulary}

    return _json_call(action)


# --- presets and defaults (HTMX, from the filter modal) ---

def _bar(message="", tone="", status=200, headers=None):
    uid = session['user_id']
    data, _ = load_store_data(uid)
    html = render_template(
        "screener/_preset_bar.html",
        presets=preset_rows(data["presets"]),
        preset_id=get_state().get("preset_id", ""),
        preset_msg=message,
        preset_msg_tone=tone,
    )
    return Response(html, status=status, headers=headers)


def _inline_message(message, tone):
    return Response(render_template("screener/_msg.html", message=message, tone=tone))


@screener_data_bp.route("/screener/presets/save", methods=["POST"])
@login_required
def preset_save():
    uid = session['user_id']
    clean, error = engine.validate_filters(request.form)
    if error:
        return _bar(error.replace("_", " "), "error")

    data, store_error = load_store_data(uid)
    if store_error:
        return _bar(UNAVAILABLE, "error")
    saved = {k: data["defaults"][k] for k in ("filters", "include_no_1y") if k in data["defaults"]}
    state = engine.apply_params(get_state(), request.form)
    snapshot = engine.effective_snapshot(state, saved)
    name = request.form.get("name", "")
    try:
        STORE.save_preset(uid, name, snapshot)
    except StoreRejected as exc:
        return _bar(_reject_message(exc), "error")
    except StoreError:
        return _bar(UNAVAILABLE, "error")
    return _bar(f"Saved \u201c{name.strip()[:40]}\u201d \u2713", "ok")


@screener_data_bp.route("/screener/presets/apply", methods=["POST"])
@login_required
def preset_apply():
    uid = session['user_id']
    preset_id = request.form.get("preset_id", "").strip()
    data, store_error = load_store_data(uid)
    preset = data["presets"].get(preset_id)
    if preset is None:
        message = UNAVAILABLE if store_error else MESSAGES["not_found"]
        return _bar(message, "error", headers={"HX-Retarget": "#preset-bar", "HX-Reswap": "innerHTML"})
    set_state(engine.state_from_preset(preset, preset_id))
    if request.headers.get("HX-Request") != "true":
        return redirect(url_for('screener.page'))
    return render_scan("screener/_results_sync.html", update_state=False,
                       headers={"HX-Trigger": "closeFilterModal"})


@screener_data_bp.route("/screener/presets/delete", methods=["POST"])
@login_required
def preset_delete():
    uid = session['user_id']
    preset_id = request.form.get("preset_id", "").strip()
    try:
        STORE.delete_preset(uid, preset_id)
    except StoreError:
        return _bar(UNAVAILABLE, "error")
    state = get_state()
    if state.get("preset_id") == preset_id:
        state.pop("preset_id", None)
        set_state(state)
    return _bar("Preset deleted.", "ok")


@screener_data_bp.route("/screener/defaults/save", methods=["POST"])
@login_required
def defaults_save():
    uid = session['user_id']
    clean, error = engine.validate_filters(request.form)
    if error:
        return _inline_message(error.replace("_", " "), "error")
    try:
        STORE.save_default_filters(uid, clean, "1" if "include_no_1y" in request.form else "0")
    except StoreError:
        return _inline_message(UNAVAILABLE, "error")
    return _inline_message("Saved as your defaults \u2713", "ok")


# --- settings page actions (plain forms) ---

def _back_to_settings(action, success):
    try:
        action()
        flash(success, "success")
    except StoreRejected as exc:
        flash(_reject_message(exc), "error")
    except StoreError:
        flash(UNAVAILABLE, "error")
    return redirect(url_for('main.settings'))


@screener_data_bp.route("/screener/settings/pages", methods=["POST"])
@login_required
def settings_pages():
    uid = session['user_id']
    return _back_to_settings(lambda: STORE.set_pages(uid, request.form.get("pages")),
                             "Screener pages updated.")


@screener_data_bp.route("/screener/settings/defaults/clear", methods=["POST"])
@login_required
def settings_clear_defaults():
    uid = session['user_id']
    return _back_to_settings(lambda: STORE.clear_default_filters(uid),
                             "Saved filter defaults cleared.")


@screener_data_bp.route("/screener/settings/presets/rename", methods=["POST"])
@login_required
def settings_rename_preset():
    uid = session['user_id']
    return _back_to_settings(
        lambda: STORE.rename_preset(uid, request.form.get("preset_id", ""), request.form.get("name")),
        "Preset renamed.")


@screener_data_bp.route("/screener/settings/presets/delete", methods=["POST"])
@login_required
def settings_delete_preset():
    uid = session['user_id']
    return _back_to_settings(lambda: STORE.delete_preset(uid, request.form.get("preset_id", "")),
                             "Preset deleted.")