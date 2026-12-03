(function () {
    'use strict';

    var lastOpener = null;
    var currentCoin = null;
    var msgTimer = null;
    var MAX_TAGS = 3;

    function byId(id) { return document.getElementById(id); }
    function data() {
        var el = byId('sc-data');
        if (!el) return { sheet: {}, tags: [], page: '1' };
        return {
            sheet: JSON.parse(el.dataset.sheet || '{}'),
            tags: JSON.parse(el.dataset.tags || '[]'),
            page: el.dataset.page || '1'
        };
    }

    // --- modals ---

    function anyModalOpen() {
        var filters = byId('filterModal');
        return (filters && !filters.hidden) || !byId('tokenSheet').hidden;
    }

    function openModal(id, opener) {
        var el = byId(id);
        if (!el) return;
        lastOpener = opener || null;
        el.hidden = false;
        document.body.classList.add('sc-modal-open');
    }

    function closeModal(id) {
        var el = byId(id);
        if (!el || el.hidden) return;
        el.hidden = true;
        if (!anyModalOpen()) document.body.classList.remove('sc-modal-open');
        if (id === 'tokenSheet') currentCoin = null;
        if (lastOpener && document.contains(lastOpener)) lastOpener.focus();
    }

    function openFilters(opener) {
        openModal('filterModal', opener);
        var first = byId('filterModal').querySelector('#filterForm .f-input');
        if (first) first.focus();
    }

    // --- local times ---

    function showLocalTimes() {
        document.querySelectorAll('time[data-ts]').forEach(function (el) {
            var date = new Date(Number(el.dataset.ts) * 1000);
            el.textContent = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
            el.dateTime = date.toISOString();
        });
    }

    // --- JSON helper ---

    async function postJson(url, body) {
        var res = await fetch(url, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': window.QV.csrf,
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: JSON.stringify(body)
        });
        if (res.status === 401) {
            window.location.href = window.QV.urls.login;
            return null;
        }
        var json = {};
        try { json = await res.json(); } catch (e) { /* non-JSON error body */ }
        if (!res.ok || json.ok === false || json.status === 'error') {
            throw new Error(json.message || 'Request failed. Please try again.');
        }
        return json;
    }

    // --- watchlist star ---

    function setStarred(coinId, starred) {
        document.querySelectorAll('.star-btn[data-coin-id]').forEach(function (btn) {
            if (btn.dataset.coinId !== coinId) return;
            btn.setAttribute('aria-pressed', starred ? 'true' : 'false');
            btn.title = starred ? 'Remove from watchlist' : 'Add to watchlist';
        });
        var sheetStar = byId('sheetStar');
        if (sheetStar && currentCoin === coinId) {
            sheetStar.setAttribute('aria-pressed', starred ? 'true' : 'false');
        }
        var info = data().sheet[coinId];
        if (info) info.starred = starred;
    }

    async function toggleStar(coinId, payload, wasStarred) {
        setStarred(coinId, !wasStarred);
        try {
            var json = await postJson(window.QV.urls.watchlist, Object.assign({
                coin_id: coinId,
                action: wasStarred ? 'remove' : 'add'
            }, payload));
            if (json) {
                setStarred(coinId, json.is_watched);
                if (window.QV.mode === 'watchlist' && !json.is_watched) {
                    closeModal('tokenSheet');
                    refreshResults();
                }
            }
        } catch (err) {
            setStarred(coinId, wasStarred);
            console.error('Watchlist toggle failed:', err);
        }
    }

    function payloadFromButton(btn) {
        return {
            symbol: btn.dataset.symbol, name: btn.dataset.name, price: btn.dataset.price,
            vtmr: btn.dataset.vtmr, mcap: btn.dataset.mcap,
            chg_24h: btn.dataset.chg24h, chg_7d: btn.dataset.chg7d,
            chg_30d: btn.dataset.chg30d, chg_1y: btn.dataset.chg1y
        };
    }

    function payloadFromSheet(info) {
        return {
            symbol: info.symbol, name: info.name, price: info.price, vtmr: info.vtmr, mcap: info.mcap,
            chg_24h: info.chg['24h'][0], chg_7d: info.chg['7d'][0],
            chg_30d: info.chg['30d'][0], chg_1y: info.chg['1y'][0]
        };
    }

    // --- detail sheet ---

    function setTone(el, tone) {
        el.className = el.className.replace(/\b(tone|vtmr)-\w+/g, '').trim();
        el.classList.add(tone);
    }

    function showSheetMessage(text, isError) {
        var el = byId('sheetMsg');
        el.textContent = text;
        el.className = 'sheet-msg ' + (text ? (isError ? 'error' : 'ok') : '');
        clearTimeout(msgTimer);
        if (text && !isError) msgTimer = setTimeout(function () { showSheetMessage(''); }, 2500);
    }

    function toggleEditor(kind, editing) {
        byId(kind + 'Edit').hidden = !editing;
        byId(kind + 'View').hidden = editing;
        byId(kind + 'EditBtn').hidden = editing;
        if (editing) byId(kind + 'ClearBtn').hidden = true;
        else syncClearButtons();
    }

    function syncClearButtons() {
        var info = currentCoin && data().sheet[currentCoin];
        byId('noteClearBtn').hidden = !(info && info.note) || !byId('noteEdit').hidden;
    }

    function currentTags() {
        var info = currentCoin && data().sheet[currentCoin];
        return (info && info.tags) || [];
    }

    function renderTags() {
        var tags = currentTags();
        var editing = !byId('tagEdit').hidden;
        var list = byId('setupTagList');
        list.textContent = '';
        data().tags.forEach(function (tag) {
            var option = document.createElement('option');
            option.value = tag;
            list.appendChild(option);
        });
        var box = byId('tagList');
        box.textContent = '';
        if (!tags.length) {
            var empty = document.createElement('p');
            empty.className = 'sheet-text empty';
            empty.textContent = 'No tags yet.';
            box.appendChild(empty);
        }
        tags.forEach(function (tag) {
            var chip = document.createElement('span');
            chip.className = 'chip removable';
            chip.textContent = tag;
            var x = document.createElement('button');
            x.type = 'button';
            x.className = 'chip-x';
            x.dataset.removeTag = tag;
            x.setAttribute('aria-label', 'Remove tag ' + tag);
            x.textContent = '×';
            chip.appendChild(x);
            box.appendChild(chip);
        });
        byId('tagCount').textContent = tags.length + '/' + MAX_TAGS;
        byId('tagAddBtn').hidden = editing || tags.length >= MAX_TAGS;
        byId('tagClearBtn').hidden = editing || !tags.length;
    }

    function toggleTagEditor(editing) {
        byId('tagEdit').hidden = !editing;
        renderTags();
        if (editing) {
            byId('tagInput').value = '';
            byId('tagInput').focus();
        }
    }

    function renderSheet() {
        var info = currentCoin && data().sheet[currentCoin];
        if (!info) return;
        byId('sheetSymbol').textContent = info.symbol;
        byId('sheetName').textContent = info.name;
        byId('sheetPrice').textContent = info.price;
        var img = byId('sheetImage');
        img.hidden = !info.image;
        if (info.image) img.src = info.image;
        byId('sheetCg').href = 'https://www.coingecko.com/en/coins/' + encodeURIComponent(currentCoin);
        byId('sheetTv').href = 'https://www.tradingview.com/chart/?symbol=' + encodeURIComponent(info.symbol + 'USDT');
        byId('sheetMcap').textContent = info.mcap;
        byId('sheetVolume').textContent = info.volume;
        var vtmr = byId('sheetVtmr');
        vtmr.textContent = info.vtmr;
        setTone(vtmr, 'vtmr-' + info.vtmr_tone);
        ['24h', '7d', '30d', '1y'].forEach(function (label) {
            var el = byId('sheet' + label);
            el.textContent = info.chg[label][0];
            setTone(el, 'tone-' + info.chg[label][1]);
        });
        byId('sheetStar').setAttribute('aria-pressed', info.starred ? 'true' : 'false');
        byId('sheetStar').dataset.coinId = currentCoin;
        var dive = byId('sheetDive');
        if (dive) {
            var diveUrl = window.QV.urls.deepDiver;
            dive.hidden = !diveUrl;
            if (diveUrl) dive.href = diveUrl + '?ticker=' + encodeURIComponent(info.symbol);
        }
        var added = byId('sheetAdded');
        if (added) {
            added.hidden = !info.added;
            added.textContent = info.added ? 'Added to watchlist ' + info.added : '';
        }

        byId('noteView').textContent = info.note || 'No note yet.';
        byId('noteView').classList.toggle('empty', !info.note);
        byId('noteEditBtn').textContent = info.note ? 'Edit' : 'Add';
        renderTags();
        syncClearButtons();
    }

    function openSheet(coinId, opener) {
        if (!data().sheet[coinId]) return false;
        currentCoin = coinId;
        showSheetMessage('');
        toggleEditor('note', false);
        toggleTagEditor(false);
        renderSheet();
        openModal('tokenSheet', opener);
        byId('tokenSheet').querySelector('[data-close-sheet]').focus();
        return true;
    }

    // Reload the table (cached server-side) so chips and dots match saved data.
    function refreshResults() {
        var url = window.QV.urls.fragment + '?sync=1&page=' + encodeURIComponent(data().page);
        if (window.htmx) window.htmx.ajax('GET', url, { target: '#scan-results', swap: 'innerHTML' });
    }

    async function saveNote(text) {
        try {
            var json = await postJson(window.QV.urls.notes, { coin_id: currentCoin, note: text });
            if (!json) return;
            data().sheet[currentCoin].note = json.note;
            toggleEditor('note', false);
            showSheetMessage(json.note ? 'Note saved ✓' : 'Note cleared ✓');
            refreshResults();
        } catch (err) {
            showSheetMessage(err.message, true);
        }
    }

    async function saveTags(tags) {
        try {
            var json = await postJson(window.QV.urls.setups, { coin_id: currentCoin, tags: tags });
            if (!json) return;
            toggleTagEditor(false);
            showSheetMessage(json.tags.length ? 'Tags saved ✓' : 'Tags cleared ✓');
            refreshResults();
        } catch (err) {
            showSheetMessage(err.message, true);
        }
    }

    function addTags() {
        var typed = byId('tagInput').value.trim();
        if (!typed) { toggleTagEditor(false); return; }
        saveTags(currentTags().concat(typed.split(',')));
    }

    function startEdit(kind) {
        var info = data().sheet[currentCoin];
        var input = byId(kind + 'Input');
        input.value = info.note;
        toggleEditor(kind, true);
        input.focus();
    }

    // --- events ---

    document.addEventListener('click', function (event) {
        var target = event.target;
        var opener = target.closest('[data-open-filters]');
        if (opener) { openFilters(opener); return; }
        if (target.closest('[data-close-filters]') || target === byId('filterModal')) {
            closeModal('filterModal');
            return;
        }
        if (target.closest('[data-close-sheet]') || target === byId('tokenSheet')) {
            closeModal('tokenSheet');
            return;
        }

        var star = target.closest('.star-btn');
        if (star) {
            if (star.id === 'sheetStar') {
                var info = data().sheet[currentCoin];
                if (info) toggleStar(currentCoin, payloadFromSheet(info),
                                     star.getAttribute('aria-pressed') === 'true');
            } else {
                toggleStar(star.dataset.coinId, payloadFromButton(star),
                           star.getAttribute('aria-pressed') === 'true');
            }
            return;
        }

        var sheetOpener = target.closest('[data-open-sheet]');
        if (sheetOpener) {
            var opened = openSheet(sheetOpener.dataset.openSheet, sheetOpener);
            var edit = sheetOpener.dataset.edit;   // the pencil button opens straight into the editor
            if (opened && edit === 'note') startEdit(edit);
            return;
        }
        var row = target.closest('[data-coin]');
        if (row && !target.closest('a, button, input, select')) { openSheet(row.dataset.coin, row); return; }

        var tagX = target.closest('[data-remove-tag]');
        if (tagX) {
            saveTags(currentTags().filter(function (tag) { return tag !== tagX.dataset.removeTag; }));
            return;
        }

        switch (target.id) {
            case 'noteEditBtn': startEdit('note'); break;
            case 'noteCancelBtn': toggleEditor('note', false); break;
            case 'noteSaveBtn': saveNote(byId('noteInput').value); break;
            case 'noteClearBtn': saveNote(''); break;
            case 'tagAddBtn': toggleTagEditor(true); break;
            case 'tagCancelBtn': toggleTagEditor(false); break;
            case 'tagSaveBtn': addTags(); break;
            case 'tagClearBtn': saveTags([]); break;
        }
    });

    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
            if (!byId('tokenSheet').hidden) closeModal('tokenSheet');
            else closeModal('filterModal');
        }
        if (event.key === 'Enter' && event.target.id === 'tagInput') {
            event.preventDefault();
            addTags();
        }
    });

    document.body.addEventListener('htmx:configRequest', function (event) {
        event.detail.headers['X-CSRFToken'] = window.QV.csrf;
    });

    document.body.addEventListener('htmx:afterRequest', function (event) {
        var form = byId('filterForm');
        if (form && event.detail.elt === form) closeModal('filterModal');
    });

    document.body.addEventListener('htmx:afterSwap', function () {
        showLocalTimes();
        if (currentCoin && !byId('tokenSheet').hidden) {
            if (data().sheet[currentCoin]) renderSheet();
            else closeModal('tokenSheet');
        }
    });

    document.body.addEventListener('closeFilterModal', function () { closeModal('filterModal'); });
    document.addEventListener('DOMContentLoaded', showLocalTimes);
})();