// ======================================================================
// Web Парсинг — общие хелперы
// ======================================================================

function escHtml(str) {
    if (!str) return '';
    const d = document.createElement('div');
    d.textContent = String(str);
    return d.innerHTML;
}

/**
 * Безопасный URL для href/src (F3-7 — блокировка javascript:/data:).
 * Допускает http(s)://, протокол-относительные (//), абсолютные (/…),
 * относительные (./…, ../…). Всё остальное → '#'.
 */
function safeUrl(v) {
    if (!v) return '#';
    // trim + убрать \n\t\r (часто встречаются из HTML-парсинга)
    const s = String(v).replace(/[\n\r\t]/g, '').trim();
    if (!s) return '#';
    if (/^https?:\/\//i.test(s)) return s;
    if (/^\/\//.test(s)) return s;            // protocol-relative //host/…
    if (/^\/[^\\]/.test(s)) return s;         // absolute path /… (не \\)
    if (/^\.\.?\//.test(s)) return s;         // relative ./… ../…
    if (/^[a-zA-Z][a-zA-Z0-9+.\-]*:/.test(s)) return '#'; // scheme: — только http(s) допущен выше
    if (s.startsWith('#')) return s;          // anchor
    return '#';
}

function imgThumbFallback(img) {
    const parent = img.parentElement;
    if (parent) {
        parent.innerHTML = '<i class="fas fa-image text-gray-400"></i>';
        parent.classList.add('flex', 'items-center', 'justify-center');
    }
}

function showToast(message, type = 'info') {
    const colors = { success: 'bg-green-500', error: 'bg-red-500', warning: 'bg-amber-500', info: 'bg-blue-500' };
    const icons = { success: 'fa-check-circle', error: 'fa-times-circle', warning: 'fa-exclamation-triangle', info: 'fa-info-circle' };
    const toast = document.createElement('div');
    toast.className = `fixed top-4 right-4 z-[100] ${colors[type]} text-white px-4 py-3 rounded-lg shadow-lg flex items-center gap-2 text-sm font-medium max-w-md`;
    toast.innerHTML = `<i class="fas ${icons[type]}"></i><span>${message}</span>`;
    document.body.appendChild(toast);
    setTimeout(() => { toast.style.transition = 'opacity 0.3s'; toast.style.opacity = '0'; setTimeout(() => toast.remove(), 300); }, 3500);
}

function formatDate(isoStr) {
    if (!isoStr) return '';
    try {
        const d = new Date(isoStr);
        return d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' });
    } catch { return isoStr.substring(0, 10); }
}

// ======================================================================
// Zone-states (наблюдение #3) — единый паттерн пустое/загрузка/ошибка
// ======================================================================
function setZoneLoading(el, label) {
    if (!el) return;
    el.innerHTML = `
        <div class="text-center text-gray-400 py-8">
            <div class="inline-block animate-spin text-blue-500 mb-2"><i class="fas fa-spinner text-xl"></i></div>
            <p class="text-xs">${escHtml(label || 'Загрузка…')}</p>
        </div>`;
}

function setZoneError(el, msg, retryFn) {
    if (!el) return;
    const retryBtn = retryFn
        ? `<button onclick="${retryFn}" class="mt-2 px-3 py-1 bg-blue-500 text-white text-xs rounded hover:bg-blue-600"><i class="fas fa-redo mr-1"></i>Повторить</button>`
        : '';
    el.innerHTML = `
        <div class="text-center py-8">
            <i class="fas fa-exclamation-circle text-red-400 text-2xl mb-2 block"></i>
            <p class="text-sm text-red-600">${escHtml(msg || 'Ошибка')}</p>
            ${retryBtn}
        </div>`;
}

function setZoneEmpty(el, icon, msg) {
    if (!el) return;
    el.innerHTML = `
        <div class="text-center text-gray-400 py-10">
            <i class="fas ${icon || 'fa-info-circle'} text-2xl mb-2 block"></i>
            <p class="text-sm">${escHtml(msg || 'Нет данных')}</p>
        </div>`;
}
