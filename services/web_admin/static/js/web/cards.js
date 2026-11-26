// ======================================================================
// Web Парсинг — превью-карточки + zone-states
// ======================================================================

let previewCardData = [];
let selectedCardIndex = -1;

/** Авто-рендер превью по best candidate (вызывается после analyzePage). */
async function renderAutoPreviewCards(candidates) {
    if (!candidates || !candidates.container || !candidates.container.length) {
        renderEmptyCards('Контейнеры новостей не обнаружены');
        return;
    }

    const url = document.getElementById('page-url')?.value?.trim();
    const best = candidates.container[0];
    const selectors = { article: best.selector };
    if (candidates.title?.length) selectors.title = candidates.title[0].selector;
    if (candidates.link?.length) selectors.link = candidates.link[0].selector;
    else if (best.selector.startsWith('a')) selectors.link = '::attr(href)';
    if (candidates.description?.length) selectors.description = candidates.description[0].selector;
    if (candidates.date?.length) selectors.date = candidates.date[0].selector;
    if (candidates.image?.length) selectors.image = candidates.image[0].selector;

    // Pre-fill пустых полей
    for (const [field, sel] of Object.entries(selectors)) {
        const input = document.getElementById(`sel-${field}`);
        if (input && !input.value) { input.value = sel; markSelectorChanged(field); }
    }

    const area = document.getElementById('preview-cards-area');
    setZoneLoading(area, 'Проверяю селекторы…');

    try {
        const data = await fetchJson('POST', '/web/api/validate-selectors', { url, selectors });
        if (data?.success && data?.preview?.length) {
            renderPreviewCards(data.preview);
        } else {
            const msg = data?.error || (data?.preview?.length === 0 ? 'Элементы найдены, но данные полей не извлечены' : 'Не удалось извлечь данные');
            setZoneEmpty(area, 'fa-search', msg);
        }
    } catch (e) {
        setZoneError(area, 'Ошибка валидации: ' + e.message, 'renderAutoPreviewCards(window.pageData?.candidates)');
    }
}

function renderPreviewCards(items) {
    if (!items || !items.length) {
        renderEmptyCards('Новости не найдены — проверьте селекторы');
        return;
    }
    previewCardData = items;
    selectedCardIndex = -1;
    const area = document.getElementById('preview-cards-area');
    area.innerHTML = `<div class="grid grid-cols-1 md:grid-cols-2 gap-3 cards-scroll">
        ${items.map((item, i) => buildCardHtml(item, i)).join('')}</div>`;
    // Обновляем card-picker для шага 2 (связь карточка → статья)
    if (typeof populateArticleCardPicker === 'function') populateArticleCardPicker();
}

function buildCardHtml(item, index) {
    const dateVal = item.date || item.published_at || null;
    const imageVal = item.image || item.image_url || item.article_image || null;
    const linkVal = item.link || item.url || null;
    const contentVal = item.content || item.article_content || null;
    const authorVal = item.author || item.article_author || null;

    const rawTitle = String(item.title || 'Без заголовка');
    const titleText = rawTitle.replace(/<[^>]+>/g, '').trim() || 'Без заголовка';
    const rawDesc = String(item.description || '');
    const descText = rawDesc.replace(/<[^>]+>/g, '').trim();
    const contentText = contentVal ? String(contentVal).replace(/<[^>]+>/g, '').trim() : '';

    const fields = [
        { key: 'title', val: item.title }, { key: 'description', val: item.description },
        { key: 'content', val: contentVal }, { key: 'date', val: dateVal },
        { key: 'author', val: authorVal }, { key: 'image', val: imageVal }, { key: 'link', val: linkVal },
    ];
    const coverage = fields.filter(f => fieldHasValue(f.val)).length;
    const pct = Math.round((coverage / fields.length) * 100);
    const dateStr = getDateDisplay(dateVal);
    const fieldLabels = { title: 'Title', description: 'Desc', content: 'Content', date: 'Date', author: 'Author', image: 'Image', link: 'Link' };

    const contentPreview = contentText
        ? `<div class="text-[10px] text-gray-400 mb-1 leading-tight" style="display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden">${escHtml(contentText.substring(0, 200))}…</div>` : '';

    // F3-7: safeUrl для src/href
    const safeImage = safeUrl(imageVal);
    const safeLink = safeUrl(linkVal);

    return `
    <div class="preview-card bg-white border border-gray-200 rounded-lg p-3 cursor-pointer" data-index="${index}" onclick="selectCard(${index})">
        <div class="flex gap-3">
            ${imageVal ? `<div class="w-16 h-12 rounded overflow-hidden flex-shrink-0 bg-gray-100"><img src="${safeImage}" class="w-full h-full object-cover" loading="lazy" onerror="imgThumbFallback(this)"></div>` : '<div class="w-16 h-12 bg-gray-100 rounded flex-shrink-0 flex items-center justify-center"><i class="fas fa-image text-gray-400"></i></div>'}
            <div class="flex-1 min-w-0">
                <div class="card-title text-sm text-gray-800 mb-0.5">${escHtml(titleText)}</div>
                ${descText ? `<div class="card-desc text-xs text-gray-500 mb-1">${escHtml(descText)}</div>` : ''}
                ${contentPreview}
                ${linkVal ? `<a href="${safeLink}" target="_blank" rel="noopener" class="text-xs text-blue-500 hover:text-blue-700 hover:underline truncate block mb-1" onclick="event.stopPropagation()"><i class="fas fa-external-link-alt mr-0.5"></i>${escHtml(linkVal.replace(/^https?:\/\/(www\.)?/, '').substring(0, 50))}</a>` : ''}
                <div class="flex items-center gap-2 flex-wrap">
                    ${dateStr ? `<span class="card-meta"><i class="fas fa-calendar mr-0.5"></i>${escHtml(dateStr)}</span>` : ''}
                    ${authorVal ? `<span class="card-meta"><i class="fas fa-user mr-0.5"></i>${escHtml(authorVal)}</span>` : ''}
                    <span class="card-meta ml-auto">${pct}%</span>
                </div>
            </div>
        </div>
        <div class="flex gap-1 mt-2">
            ${fields.map(f => `<span class="card-badge ${fieldHasValue(f.val) ? 'has-value' : 'missing'}">${fieldLabels[f.key]}</span>`).join('')}
        </div>
    </div>`;
}

function fieldHasValue(v) {
    if (v === null || v === undefined || v === '') return false;
    if (typeof v === 'object') return v.raw || v.parsed || false;
    return true;
}

function getDateDisplay(val) {
    if (!val) return '';
    if (typeof val === 'object') return val.parsed ? formatDate(val.parsed) : (val.raw || '');
    return typeof val === 'string' ? formatDate(val) : '';
}

function selectCard(index) {
    selectedCardIndex = index;
    document.querySelectorAll('.preview-card').forEach((el, i) => el.classList.toggle('selected', i === index));
}

function renderEmptyCards(message) {
    previewCardData = [];
    selectedCardIndex = -1;
    setZoneEmpty(document.getElementById('preview-cards-area'), 'fa-info-circle', message);
}
