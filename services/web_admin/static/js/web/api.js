// ======================================================================
// Web Парсинг — API-хелперы (fetch + guard от гонки запросов, F3-5)
// ======================================================================

let _requestInFlight = false; // guard: не даём накликать гонку validate/test

async function fetchJson(method, url, body) {
    const opts = { method };
    if (body !== undefined) {
        opts.headers = { 'Content-Type': 'application/json' };
        opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    return res.json();
}

/**
 * Guard-обёртка: если уже есть в-flight запрос — возвращает false (вызов проигнорирован).
 * Используется для кнопок validate/test.
 */
function beginRequest() {
    if (_requestInFlight) return false;
    _requestInFlight = true;
    return true;
}
function endRequest() { _requestInFlight = false; }
