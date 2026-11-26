// ======================================================================
// Web Парсинг — панель источников + сохранение
// ======================================================================

async function loadSources() {
    const container = document.getElementById('sources-list');
    try {
        const data = await fetchJson('GET', '/web/api/');
        allSources = data.web_sources || [];
        renderSources();
    } catch (e) {
        container.innerHTML = '<p class="text-red-400 text-sm text-center">Ошибка загрузки</p>';
    }
}

function renderSources(filtered) {
    const list = filtered || allSources;
    const container = document.getElementById('sources-list');
    if (!list.length) {
        container.innerHTML = '<p class="text-gray-400 text-sm text-center py-3">Источники не добавлены</p>';
        return;
    }
    container.innerHTML = `<div class="space-y-1">
        ${list.map(s => `
            <div class="group flex items-center gap-2 px-2 py-1.5 rounded hover:bg-gray-50 text-sm">
                <span class="w-2 h-2 rounded-full ${s.is_active ? 'bg-green-400' : 'bg-gray-300'} flex-shrink-0"></span>
                <div class="min-w-0 flex-1">
                    <div class="flex items-center gap-1.5">
                        <span class="font-medium text-gray-700 truncate">${escHtml(s.name)}</span>
                        ${s.has_article ? '<i class="fas fa-file-alt text-purple-400 text-[10px]" title="Парсинг статей"></i>' : ''}
                        ${s.has_pagination ? '<i class="fas fa-infinity text-blue-400 text-[10px]" title="Пагинация"></i>' : ''}
                        ${s.draft ? '<span class="text-[9px] px-1 py-0.5 bg-amber-100 text-amber-700 rounded" title="Черновик — селекторы не настроены">черновик</span>' : ''}
                    </div>
                    <div class="flex items-center gap-2 text-[11px] text-gray-400">
                        <span class="font-mono truncate max-w-[240px]">${escHtml(s.url)}</span>
                        <span title="Всего / необработано">${s.total_news || 0}/${s.unprocessed || 0}</span>
                        ${s.last_news_at ? `<span title="Последняя новость">${formatDate(s.last_news_at)}</span>` : ''}
                    </div>
                </div>
                <div class="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity flex-shrink-0">
                    <button onclick="loadSourceToEditor(${s.id})" title="Открыть в редакторе" class="p-1 text-blue-400 hover:text-blue-600"><i class="fas fa-edit text-xs"></i></button>
                    <button onclick="toggleSource(${s.id}, this)" title="${s.is_active ? 'Приостановить' : 'Включить'}" class="p-1 ${s.is_active ? 'text-amber-400 hover:text-amber-600' : 'text-gray-300 hover:text-green-500'}"><i class="fas ${s.is_active ? 'fa-pause' : 'fa-play'} text-xs"></i></button>
                    <button onclick="deleteSource(${s.id}, ${JSON.stringify(s.name).replace(/"/g, '&quot;')})" title="Удалить" class="p-1 text-gray-300 hover:text-red-500"><i class="fas fa-trash text-xs"></i></button>
                </div>
            </div>`).join('')}
    </div>`;
}

function filterSources() {
    const q = document.getElementById('search-sources').value.toLowerCase();
    const filtered = allSources.filter(s => s.name.toLowerCase().includes(q) || s.url.toLowerCase().includes(q));
    renderSources(filtered);
}

function toggleSourcesPanel() {
    const panel = document.getElementById('sources-panel');
    sourcesVisible = !sourcesVisible;
    panel.classList.toggle('hidden', !sourcesVisible);
    if (sourcesVisible && !allSources.length) loadSources();
}

async function loadSourceToEditor(id) {
    try {
        const data = await fetchJson('GET', `/web/api/sources/${id}`);
        document.getElementById('page-url').value = data.url || '';
        document.getElementById('save-name').value = data.name || '';
        document.getElementById('save-category').value = data.category || '';
        document.getElementById('save-interval').value = data.check_interval_minutes || 60;

        if (data.parser_config && data.parser_config.selectors) {
            const s = data.parser_config.selectors;
            ['article', 'title', 'link', 'description', 'date', 'author', 'image'].forEach(f => {
                if (s[f]) { document.getElementById(`sel-${f}`).value = s[f]; markSelectorChanged(f); }
            });
        }

        // Article selectors (Step 2)
        if (data.parser_config && data.parser_config.article_selectors) {
            const as = data.parser_config.article_selectors;
            const toggle = document.getElementById('fetch-article-toggle');
            if (toggle) { toggle.checked = true; toggleArticleParsing(); }
            if (as.container) { document.getElementById('sel-article_container').value = as.container; markSelectorChanged('article_container'); }
            if (as.title) { document.getElementById('sel-article_title').value = as.title; markSelectorChanged('article_title'); }
            if (as.content) { document.getElementById('sel-article_content').value = as.content; markSelectorChanged('article_content'); }
            if (as.date) { document.getElementById('sel-article_date').value = as.date; markSelectorChanged('article_date'); }
            if (as.author) { document.getElementById('sel-article_author').value = as.author; markSelectorChanged('article_author'); }
        }

        // Опции (F1): pagination / post_processing / headers
        const cfg = data.parser_config || {};
        const pp = cfg.pagination || null;
        if (pp) {
            document.getElementById('pp-type').value = pp.type || '';
            onPaginationTypeChange();
            if (pp.next_selector) document.getElementById('pp-next-selector').value = pp.next_selector;
            if (pp.url_pattern) document.getElementById('pp-url-pattern').value = pp.url_pattern;
            if (pp.offset_param) document.getElementById('pp-offset-param').value = pp.offset_param;
            if (pp.offset_step) document.getElementById('pp-offset-step').value = pp.offset_step;
            if (pp.max_pages) document.getElementById('pp-max-pages').value = pp.max_pages;
            if (pp.delay_between_pages) document.getElementById('pp-delay').value = pp.delay_between_pages;
        }
        const post = cfg.post_processing || null;
        if (post) {
            if (post.clean_html) document.getElementById('pp-clean-html').checked = true;
            if (post.min_title_length) document.getElementById('pp-min-title').value = post.min_title_length;
            if (post.exclude_patterns) document.getElementById('pp-exclude').value = (post.exclude_patterns || []).join(', ');
        }
        const hdrs = cfg.headers || null;
        if (hdrs && typeof hdrs === 'object') {
            document.getElementById('pp-headers').value = Object.entries(hdrs).map(([k, v]) => `${k}: ${v}`).join('\n');
        }

        document.getElementById('editor-area').classList.remove('hidden');
        document.getElementById('empty-state').classList.add('hidden');
        switchStep(1);
        if (data.parser_config && data.parser_config.article_selectors) {
            // источник с парсингом статей — сразу на шаг 2
            setTimeout(() => switchStep(2), 200);
        }
        analyzePage();
    } catch (e) {
        showToast('Ошибка: ' + e.message, 'error');
    }
}


// Сохранение из верхней панели: если редактор открыт — форма шага 3, иначе модалка
function saveFromUrlBar() {
    const url = document.getElementById('page-url').value.trim();
    const editorVisible = !document.getElementById('editor-area').classList.contains('hidden');
    if (editorVisible && url && (pageLoaded || getSelectors().article)) {
        switchStep(3);
        document.getElementById('publish-form')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        const nameInput = document.getElementById('save-name');
        if (nameInput) nameInput.focus();
        showToast('Заполните название в шаге 3 — сохранение там же', 'info');
        return;
    }
    openQuickSaveModal();
}

// --- Быстрая модалка (URL без открытого редактора) ---
function openQuickSaveModal() {
    const url = document.getElementById('page-url').value.trim();
    if (!url) { showToast('Сначала введите URL страницы', 'warning'); return; }
    document.getElementById('qsave-url').value = url;
    document.getElementById('qsave-output').innerHTML = '';
    document.getElementById('qsave-modal').classList.remove('hidden');
}

function closeQuickSaveModal() {
    document.getElementById('qsave-modal').classList.add('hidden');
}

async function doQuickSave() {
    const name = document.getElementById('qsave-name').value.trim();
    const url = document.getElementById('qsave-url').value.trim();
    const output = document.getElementById('qsave-output');
    if (!name || !url) { output.innerHTML = '<p class="text-red-500 text-sm">Название и URL обязательны</p>'; return; }
    const btn = document.getElementById('qsave-save-btn');
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin mr-1"></i>Сохранение...';
    try {
        // Черновой источник: при первом открытии в редакторе заполните селекторы
        const data = await fetchJson('POST', '/web/api/sources', {
            name, url, category: '', check_interval_minutes: 60,
            parser_config: { mode: 'static', draft: true },
        });
        if (data.id || data.success) {
            output.innerHTML = '<p class="text-green-500 text-sm"><i class="fas fa-check mr-1"></i>Черновик сохранён — откройте его в редакторе и заполните селекторы</p>';
            showToast('Черновик источника создан', 'success');
            setTimeout(closeQuickSaveModal, 1500);
        } else {
            output.innerHTML = `<p class="text-red-500 text-sm">${escHtml(data.error || 'Ошибка')}</p>`;
        }
    } catch (e) {
        output.innerHTML = `<p class="text-red-500 text-sm">${escHtml(e.message)}</p>`;
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fas fa-save mr-1"></i>Сохранить черновик';
    }
}

// --- Управление источниками (F2) ---
async function toggleSource(id, btn) {
    btn.disabled = true;
    try {
        await fetchJson('POST', `/web/api/sources/${id}/toggle`);
        loadSources();
    } catch (e) {
        showToast('Ошибка: ' + e.message, 'error');
        btn.disabled = false;
    }
}

async function deleteSource(id, name) {
    if (!confirm(`Удалить источник «${name}»?`)) return;
    try {
        await fetchJson('DELETE', `/web/api/sources/${id}`);
        showToast('Источник удалён', 'success');
        loadSources();
    } catch (e) {
        showToast('Ошибка: ' + e.message, 'error');
    }
}

async function doSaveSource() {
    const name = document.getElementById('save-name').value.trim();
    const url = (document.getElementById('save-url').value || '').trim() || document.getElementById('page-url').value.trim();
    const category = document.getElementById('save-category').value.trim();
    const interval = parseInt(document.getElementById('save-interval').value) || 60;
    const selectors = getSelectors();
    const btn = document.getElementById('btn-save');

    if (!name) { showResult('error', 'Укажите <span class="font-medium">название</span> источника'); return; }
    if (!url) { showResult('error', 'Укажите URL — загрузите страницу в шаге 1'); return; }
    if (!selectors.article || !selectors.title || !selectors.link) {
        showResult('error', 'Обязательные селекторы ленты: <span class="font-mono">article, title, link</span> — заполните шаг 1'); return;
    }

    // Полный parser_config: то, что видно на шаге 3, то и сохраняется
    const parserConfig = { mode: 'static', selectors };
    const pagination = collectPagination();
    if (pagination) parserConfig.pagination = pagination;
    const postProcessing = collectPostProcessing();
    if (postProcessing) parserConfig.post_processing = postProcessing;
    const headers = collectHeaders();
    if (headers) parserConfig.headers = headers;
    if (document.getElementById('fetch-article-toggle')?.checked) {
        const articleSelectors = getArticleSelectors();
        if (Object.keys(articleSelectors).length > 0) {
            parserConfig.article_selectors = articleSelectors;
            parserConfig.fetch_article = true;
        }
    }

    const body = { name, url, category, check_interval_minutes: interval, parser_config: parserConfig };
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin mr-1"></i>Сохранение...';

    try {
        const data = await fetchJson('POST', '/web/api/sources', body);
        if (data.id || data.success) {
            sourceSaved = true;
            showResult('success', `Источник <span class="font-medium">${escHtml(name)}</span> сохранён — через ${interval} мин начнёт приносить новости`);
            setStepStatus(3, 'done', 'Сохранено');
            showToast('Источник сохранён', 'success');
            loadSources();
            renderPublishSummary();
        } else {
            showResult('error', escHtml(data.error || 'Ошибка сохранения'));
        }
    } catch (e) {
        showResult('error', escHtml(e.message));
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fas fa-save mr-1"></i>Сохранить';
    }
}

// Новости сохранённого источника (живое подтверждение на шаге 3)
async function loadSourceNews(sourceId) {
    const list = document.getElementById('source-news-list');
    if (!list) return;
    let id = sourceId;
    if (!id) id = allSources.find(s => (s.url || '').trim() === document.getElementById('save-url')?.value?.trim())?.id;
    if (!id) {
        list.innerHTML = '<p class="text-[11px] text-gray-400 py-2">Сохраните источник — здесь появятся его новости</p>';
        return;
    }
    setZoneLoading(list, 'Загружаю новости…');
    try {
        const data = await fetchJson('GET', `/web/api/news?source_id=${id}&processed=false&limit=10`);
        const items = data.web_news || [];
        if (!items.length) {
            setZoneEmpty(list, 'fa-inbox', 'Новостей пока нет — источник ещё не парсил(ся)');
            return;
        }
        list.innerHTML = items.map(n => `
            <div class="flex items-center gap-2 px-2 py-1.5 rounded bg-gray-50 text-xs">
                <i class="fas fa-file-alt text-blue-400 text-[10px] flex-shrink-0"></i>
                <a href="${safeUrl(n.link)}" target="_blank" rel="noopener" class="flex-1 text-gray-700 hover:text-blue-600 truncate">${escHtml(n.title)}</a>
                <span class="text-gray-400 text-[10px] flex-shrink-0">${formatDate(n.created_at)}</span>
            </div>`).join('');
    } catch (e) {
        setZoneError(list, 'Ошибка: ' + e.message);
    }
}
