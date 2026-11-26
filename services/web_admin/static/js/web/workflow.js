// ======================================================================
// Web Парсинг — workflow: степпер, шаги, sticky-стек, result-блок,
// analyzePage, validate, test, candidate hints, progress
// ======================================================================

let currentStep = 1;
let pageLoaded = false;

// ======================================================================
// Переключение полей → дерево (для 📌 кнопки рядом с полем)
// ======================================================================
function switchTabAndAssign(field) {
    const isArticle = field.startsWith('article_');
    // Открываем нужную раскрывашку дерева
    if (isArticle) {
        const panel = document.getElementById('article-tree-panel');
        if (panel) panel.classList.remove('hidden');
    } else {
        const panel = document.getElementById('tree-panel');
        if (panel) panel.classList.remove('hidden');
    }
    setEditorArea(isArticle ? 'editor-article' : 'editor-list');
    showToast('Выберите узел в дереве — клик назначит его как ' + (FIELD_META[field]?.label || field), 'info');
    // Если узел уже выбран — назначаем сразу
    if (selectedNode) { assignToSelector(field); }
}

// ======================================================================
// Степпер
// ======================================================================
function switchStep(n) {
    // Шаг 2 недоступен, если статья выключена — переводим в off-режим
    currentStep = n;
    document.querySelectorAll('.editor-step').forEach(p => p.classList.add('hidden'));
    const stepId = `step-${['list', 'article', 'publish'][n - 1]}`;
    const target = document.getElementById(stepId);
    if (target) target.classList.remove('hidden');
    // quick-assign/подсветка должны смотреть в дерево активного шага
    setEditorArea(`editor-${['list', 'article', 'publish'][n - 1]}`);

    // Sticky-стек: какие кнопки видны на этом шаге
    const btnBack = document.getElementById('btn-back');
    const btnValidate = document.getElementById('btn-validate');
    const btnTest = document.getElementById('btn-test');
    const btnNext = document.getElementById('btn-next');
    const btnSave = document.getElementById('btn-save');

    if (btnBack) btnBack.classList.toggle('hidden', n === 1);
    if (btnValidate) btnValidate.classList.toggle('hidden', n === 3);
    if (btnTest) btnTest.classList.toggle('hidden', n === 3);
    if (btnSave) btnSave.classList.add('hidden'); // на шагах 1-2 сохраняем через модалку
    if (btnNext) {
        if (n === 3) {
            // На шаге 3 вместо «Далее» — сохранить (форма на самом шаге)
            btnSave.classList.remove('hidden');
            btnNext.classList.add('hidden');
        } else {
            btnNext.classList.remove('hidden');
            btnNext.innerHTML = '<i class="fas fa-arrow-right mr-1"></i>Далее';
        }
    }

    updateStepperStatus();
    if (n === 3) renderPublishSummary();
}

function stepNext() {
    if (currentStep === 1) {
        // Переход на 2 возможен только если статья включена, иначе сразу 3
        const articleOn = document.getElementById('fetch-article-toggle')?.checked;
        switchStep(articleOn ? 2 : 3);
    } else if (currentStep === 2) {
        switchStep(3);
    }
}

function stepBack() {
    if (currentStep === 3) {
        const articleOn = document.getElementById('fetch-article-toggle')?.checked;
        switchStep(articleOn ? 2 : 1);
    } else if (currentStep === 2) {
        switchStep(1);
    }
}

function setStepStatus(n, status, text) {
    const step = document.getElementById(`ws-step-${n}`);
    if (!step) return;
    const dot = step.querySelector('.ws-dot');
    const statusEl = step.querySelector('.ws-step-status');
    step.dataset.status = status;
    step.style.cursor = n === currentStep ? 'default' : 'pointer';

    const styles = {
        idle:   { dot: 'bg-gray-100 text-gray-400', line: '' },
        active: { dot: 'bg-blue-500 text-white ring-4 ring-blue-100', line: '' },
        done:   { dot: 'bg-green-500 text-white', line: '' },
        error:  { dot: 'bg-red-500 text-white', line: '' },
        skip:   { dot: 'bg-gray-200 text-gray-400', line: '' },
    };
    if (styles[status] && dot) {
        dot.className = `flex items-center justify-center w-8 h-8 rounded-full flex-shrink-0 transition-colors ${styles[status].dot}`;
        // Иконка галочки для done
        dot.innerHTML = (status === 'done') ? '<i class="fas fa-check text-sm"></i>' : n;
    }
    if (statusEl && text) statusEl.textContent = text;
}

function updateStepperStatus() {
    // Шаг 1
    const sel = getSelectors();
    const reqFilled = REQUIRED_LIST_FIELDS.filter(f => sel[f]).length;
    if (!pageLoaded) {
        setStepStatus(1, currentStep === 1 ? 'active' : 'idle', 'Загрузите страницу');
    } else {
        let s = 'active', t = `Обязат. ${reqFilled}/3`;
        if (reqFilled >= 3 && lastValidateOk) { s = 'done'; t = 'Готово'; }
        else if (reqFilled >= 3) { t = `Обязат. 3/3 — нажмите Проверить`; }
        else if (lastValidateOk === false && lastTestOk === false) { s = 'error'; t = 'Селекторы не сработали'; }
        setStepStatus(1, currentStep === 1 ? (s === 'idle' ? 'active' : s) : s, t);
    }

    // Шаг 2
    const articleOn = document.getElementById('fetch-article-toggle')?.checked;
    if (!articleOn) {
        setStepStatus(2, 'skip', 'Выключено');
    } else {
        const aSel = getArticleSelectors();
        const aReq = REQUIRED_ARTICLE_FIELDS.filter(f => aSel[f.replace('article_', '')]).length;
        let s = 'active', t = `${aReq}/2 обяз.`;
        if (aReq >= 2 && articleAnalyzed) { s = 'done'; t = 'Готово'; }
        else if (aReq >= 2) { t = `${aReq}/2 — нажмите Анализ статьи`; }
        setStepStatus(2, currentStep === 2 ? (s === 'idle' ? 'active' : s) : s, t);
    }

    // Шаг 3
    let s3 = 'active', t3 = 'Сохранить источник';
    if (sourceSaved) { s3 = 'done'; t3 = 'Сохранено'; }
    setStepStatus(3, currentStep === 3 ? (s3 === 'idle' ? 'active' : s3) : s3, t3);
}

// ======================================================================
// Result-блок (плашка)
// ======================================================================
let lastValidateOk = null;
let lastTestOk = null;
let articleAnalyzed = false;
let sourceSaved = false;
let lastTestResult = null;

function showResult(type, html) {
    const block = document.getElementById('result-block');
    if (!block) return;
    const styles = {
        success: 'bg-green-50 border border-green-200 text-green-800',
        error: 'bg-red-50 border border-red-200 text-red-800',
        warning: 'bg-amber-50 border border-amber-200 text-amber-800',
        info: 'bg-blue-50 border border-blue-200 text-blue-800',
    };
    const icons = { success: 'fa-check-circle', error: 'fa-times-circle', warning: 'fa-exclamation-triangle', info: 'fa-info-circle' };
    const style = styles[type] || styles.info;
    const icon = icons[type] || icons.info;
    block.className = `${style} rounded-xl px-4 py-2.5 mb-3 text-sm flex items-start gap-2`;
    block.innerHTML = `<i class="fas ${icon} mt-0.5"></i><div class="flex-1">${html}</div>`;
    block.classList.remove('hidden');
}

function hideResult() {
    const block = document.getElementById('result-block');
    if (block) block.classList.add('hidden');
}

function setActionOutput(html) {
    const el = document.getElementById('action-output');
    if (el) el.innerHTML = html;
}

// ======================================================================
// Progress: обязательные / опциональные (#6)
// ======================================================================
function updateProgress() {
    const sel = getSelectors();
    const reqFilled = REQUIRED_LIST_FIELDS.filter(f => sel[f]).length;
    const optAll = LIST_FIELDS.filter(f => !REQUIRED_LIST_FIELDS.includes(f));
    const optFilled = optAll.filter(f => sel[f]).length;

    const progressEl = document.getElementById('parser-progress');
    if (progressEl) {
        const allReq = reqFilled === REQUIRED_LIST_FIELDS.length;
        const color = allReq ? 'text-green-600' : (reqFilled > 0 ? 'text-blue-600' : 'text-gray-500');
        progressEl.classList.remove('text-green-600', 'text-blue-600', 'text-gray-500');
        progressEl.classList.add('text-xs', 'font-medium', color);
        progressEl.innerHTML = `<i class="fas fa-tasks mr-1"></i>Обязат. ${reqFilled}/${REQUIRED_LIST_FIELDS.length} · Опц. ${optFilled}/${optAll.length}`;
    }
    updateStepperStatus();
}

// ======================================================================
// Analyze page
// ======================================================================
async function analyzePage() {
    const url = document.getElementById('page-url').value.trim();
    if (!url) { showToast('Введите URL', 'warning'); return; }

    const btn = document.getElementById('analyze-btn');
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin mr-1"></i>Анализ...';

    try {
        // Один запрос — html приходит в ответе (F3-2)
        const res = await fetchJson('POST', '/web/api/analyze-page', { url, timeout: 15 });
        pageData = res;
        if (!pageData.success) { showToast('Ошибка: ' + pageData.error, 'error'); return; }
        pageHtml = pageData.html || null; // F3-2

        pageLoaded = true;
        hideResult(); // новый URL — прежние результаты проверки/теста неактуальны
        lastValidateOk = null;
        lastTestOk = null;
        sourceSaved = false;
        document.getElementById('editor-area').classList.remove('hidden');
        document.getElementById('empty-state').classList.add('hidden');
        switchStep(1);

        const listTree = document.getElementById('dom-tree');
        if (listTree) {
            listTree.innerHTML = '';
            renderDomTree(pageData.dom_tree, listTree);
            // Счётчик узлов
            const count = listTree.querySelectorAll('.dom-tree-node').length;
            const tc = document.getElementById('tree-toggle-count');
            if (tc) tc.textContent = `(${count} узлов)`;
        }

        fillCandidateHints(pageData.candidates);
        try {
            await renderAutoPreviewCards(pageData.candidates);
        } catch (e) {
            console.error('renderAutoPreviewCards error:', e);
            setZoneError(document.getElementById('preview-cards-area'), 'Ошибка: ' + e.message, 'analyzePage()');
        }
        clearTreeSearch('');
        updateStepperStatus();
        showToast(`Страница загружена (${pageData.page_info.size_kb} KB)`, 'success');
    } catch (e) {
        showToast('Ошибка: ' + e.message, 'error');
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fas fa-search-plus mr-1"></i>Загрузить';
    }
}

// ======================================================================
// Candidate hints (F4: reason из бэкенда)
// ======================================================================
function fillCandidateHints(candidates) {
    if (!candidates) return;
    const fieldMap = { container: 'article', title: 'title', link: 'link', description: 'description', date: 'date', image: 'image', author: 'author' };
    for (const [key, list] of Object.entries(candidates)) {
        const field = fieldMap[key];
        if (!field || !list || !list.length) continue;
        const input = document.getElementById(`sel-${field}`);
        if (!input) continue;
        const fieldEl = input.closest('.selector-field');
        const hintEl = fieldEl ? fieldEl.querySelector('.field-hint') : null;
        if (!input.value) {
            input.placeholder = list[0].selector + (list[0].sample ? ` — "${list[0].sample.substring(0, 30)}..."` : '');
        }
        if (hintEl) {
            hintEl.classList.remove('hidden');
            const reason = list[0].reason || list[0].strategy || '';
            const countPart = list[0].count ? ` (${list[0].count} найдено)` : '';
            const confPart = list[0].confidence ? `, ${list[0].confidence}` : '';
            hintEl.innerHTML = `<i class="fas fa-lightbulb text-yellow-400 mr-1"></i>Авто: ${escHtml(list[0].selector)}${countPart}${confPart}${reason ? ` · ${escHtml(reason)}` : ''}`;
            // F4: клик по hint — применить + подсветить узел
            hintEl.style.cursor = 'pointer';
            hintEl.title = 'Нажмите, чтобы применить';
            hintEl.onclick = () => {
                input.value = list[0].selector;
                markSelectorChanged(field);
                highlightTreeNodes();
                expandToMatchingNodes(list[0].selector);
                showToast(`${field} → ${list[0].selector}`, 'success');
            };
        }
    }
}

// ======================================================================
// Validate selectors
// ======================================================================
async function validateCurrentSelectors() {
    const url = document.getElementById('page-url').value.trim();
    const selectors = getSelectors();
    if (!url || !selectors.article) { showToast('Укажите URL и селекторы', 'warning'); return; }
    // F3-5: guard от гонки
    if (!beginRequest()) return;
    setActionOutput('<i class="fas fa-spinner fa-spin mr-1"></i>Проверка...');

    const fetchArticle = document.getElementById('fetch-article-toggle')?.checked || false;
    const articleSelectors = fetchArticle ? getArticleSelectors() : {};
    const articleUrl = Object.keys(articleSelectors).length ? getArticleUrl() : '';

    try {
        const body = { url, selectors };
        if (articleUrl && Object.keys(articleSelectors).length) {
            body.article_url = articleUrl;
            body.article_selectors = articleSelectors;
        }
        const data = await fetchJson('POST', '/web/api/validate-selectors', body);

        if (!data.success) {
            lastValidateOk = false;
            showResult('error', `<span class="font-medium">Ошибка:</span> ${escHtml(data.error)}`);
            setActionOutput('');
            renderEmptyCards(data.error || 'Ошибка валидации');
            updateStepperStatus();
            return;
        }

        lastValidateOk = data.total_matches > 0;
        if (data.total_matches > 0) {
            showResult('success', `<span class="font-medium">Селекторы работают.</span> Лента: ${data.total_matches} совпадений.`);
            showToast(`Селекторы работают! (${data.total_matches} совпадений)`, 'success');
        } else {
            showResult('warning', `<span class="font-medium">Элементы не найдены.</span> Проверьте селектор article/title/link.`);
            showToast('Селекторы не нашли элементы', 'warning');
        }
        setActionOutput('');

        if (data.preview && data.preview.length) renderPreviewCards(data.preview);
        else if (data.total_matches > 0) renderEmptyCards('Селекторы работают, но данные полей не извлечены');
        else renderEmptyCards('Элементы не найдены');

        updateStepperStatus();
    } catch (e) {
        showResult('error', `<span class="font-medium">Ошибка сети:</span> ${escHtml(e.message)}`);
        setActionOutput('');
        renderEmptyCards('Ошибка сети');
    } finally {
        endRequest();
    }
}

// ======================================================================
// Test parse
// ======================================================================
async function runTestParse() {
    const url = document.getElementById('page-url').value.trim();
    const category = document.getElementById('save-category')?.value?.trim() || 'Общее';
    const selectors = getSelectors();
    if (!url || !selectors.article || !selectors.title || !selectors.link) {
        showToast('Обязательные селекторы: article, title, link', 'warning'); return;
    }
    // F3-5: guard
    if (!beginRequest()) return;
    setActionOutput('<i class="fas fa-spinner fa-spin mr-1"></i>Парсинг...');

    // Формируем body с опциями (F1: pagination/post_processing/headers если заданы)
    const body = { url, category, selectors };
    const pagination = collectPagination();
    if (pagination) body.pagination = pagination;
    const postProcessing = collectPostProcessing();
    if (postProcessing) body.post_processing = postProcessing;
    const headers = collectHeaders();
    if (headers) body.headers = headers;
    // Статья — если включена и на шаге 2/3
    const fetchArticle = document.getElementById('fetch-article-toggle')?.checked || false;
    if (fetchArticle) {
        const articleSelectors = getArticleSelectors();
        if (Object.keys(articleSelectors).length) { body.article_selectors = articleSelectors; body.fetch_article = true; }
    }

    try {
        const data = await fetchJson('POST', '/web/api/test-parse', body);
        lastTestOk = data.total > 0;
        lastTestResult = data;
        setActionOutput('');

        const errHtml = (data.errors && data.errors.length)
            ? `<br><span class="text-xs">Ошибки: ${data.errors.map(e => escHtml(e)).join(' · ')}</span>` : '';
        if (data.total > 0) {
            showResult(data.errors?.length ? 'warning' : 'success',
                `<span class="font-medium">Тест: ${data.total} новостей</span> | Страниц: ${data.pages_parsed || 1}${errHtml}`);
            if (data.errors?.length) showToast(`Тест с ошибками: ${data.total} новостей`, 'warning');
            else showToast(`Тест успешен! ${data.total} новостей`, 'success');
        } else {
            showResult('error', `<span class="font-medium">Новости не извлечены.</span> Проверьте селекторы.${errHtml}`);
            showToast('Новости не найдены', 'warning');
        }

        if (data.items && data.items.length) renderPreviewCards(data.items);
        else renderEmptyCards('Новости не извлечены');
        updateStepperStatus();
        if (currentStep === 3) renderPublishSummary();
    } catch (e) {
        showResult('error', `<span class="font-medium">Ошибка сети:</span> ${escHtml(e.message)}`);
        setActionOutput('');
        renderEmptyCards('Ошибка сети');
    } finally {
        endRequest();
    }
}

// ======================================================================
// Опции (F1): pagination / post_processing / headers — собираем из полей шага 3
// ======================================================================
function collectPagination() {
    const type = document.getElementById('pp-type')?.value;
    if (!type) return null;
    const p = { type, max_pages: parseInt(document.getElementById('pp-max-pages')?.value) || 5 };
    const delay = parseInt(document.getElementById('pp-delay')?.value) || 0;
    if (delay) p.delay_between_pages = delay;
    if (type === 'next_button') {
        const ns = document.getElementById('pp-next-selector')?.value?.trim();
        if (ns) p.next_selector = ns;
    } else if (type === 'url_pattern') {
        const up = document.getElementById('pp-url-pattern')?.value?.trim();
        if (up) p.url_pattern = up;
    } else if (type === 'offset') {
        const op = document.getElementById('pp-offset-param')?.value?.trim();
        if (op) p.offset_param = op;
        const os = parseInt(document.getElementById('pp-offset-step')?.value);
        if (os) p.offset_step = os;
    }
    return p;
}

function collectPostProcessing() {
    const clean = document.getElementById('pp-clean-html')?.checked;
    const minTitle = parseInt(document.getElementById('pp-min-title')?.value) || 0;
    const excludeRaw = document.getElementById('pp-exclude')?.value?.trim();
    if (!clean && !minTitle && !excludeRaw) return null;
    const pp = {};
    if (clean) pp.clean_html = true;
    if (minTitle) pp.min_title_length = minTitle;
    if (excludeRaw) pp.exclude_patterns = excludeRaw.split(',').map(s => s.trim()).filter(Boolean);
    return pp;
}

function collectHeaders() {
    const raw = document.getElementById('pp-headers')?.value?.trim();
    if (!raw) return null;
    const headers = {};
    raw.split('\n').forEach(line => {
        const idx = line.indexOf(':');
        if (idx > 0) headers[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
    });
    return Object.keys(headers).length ? headers : null;
}

// ======================================================================
// Accordion (шаг 3)
// ======================================================================
function toggleAccordion(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.toggle('hidden');
    const arrow = el.closest('.acc-item')?.querySelector('.acc-arrow');
    if (arrow) arrow.classList.toggle('rotate-180');
}

// ======================================================================
// Help popups: легенда цветов + справка ::attr() (#2, #5)
// ======================================================================
function toggleHelp(id) {
    const el = document.getElementById(id);
    if (!el) return;
    // закрываем остальные
    ['help-legend', 'help-attr'].forEach(hid => { if (hid !== id) document.getElementById(hid)?.classList.add('hidden'); });
    const opening = el.classList.contains('hidden');
    el.classList.toggle('hidden');
    if (opening) el.innerHTML = (id === 'help-legend') ? buildLegendPopup() : buildAttrHelpPopup();
}

document.addEventListener('click', (e) => {
    ['help-legend', 'help-attr'].forEach(id => {
        const el = document.getElementById(id);
        if (!el || el.classList.contains('hidden')) return;
        if (el.contains(e.target)) return;
        if (e.target.closest(`[onclick*="${id}"]`)) return;
        el.classList.add('hidden');
    });
});

function buildLegendPopup() {
    const items = [
        ['article', 'Container'], ['title', 'Title'], ['link', 'Link'], ['description', 'Description'],
        ['date', 'Date'], ['author', 'Author'], ['image', 'Image'], ['content', 'Content'],
    ];
    return `<div class="bg-white border border-gray-200 rounded-xl shadow-xl p-4 min-w-[220px] z-[60]">
        <p class="text-[10px] font-semibold text-gray-500 mb-2">Цвет = подсветка в дереве</p>
        <div class="space-y-1">
            ${items.map(([key, label]) => `<div class="flex items-center gap-2 text-xs text-gray-700">
                <span class="w-3 h-3 rounded-sm" style="background:${HL_COLOR_HEX[key]}"></span>${label}</div>`).join('')}
        </div>
        <p class="text-[9px] text-gray-400 mt-2">В дереве узел подсвечивается цветом активного селектора.</p>
    </div>`;
}

function buildAttrHelpPopup() {
    return `<div class="bg-white border border-gray-200 rounded-xl shadow-xl p-4 min-w-[280px] z-[60]">
        <p class="text-[10px] font-semibold text-gray-500 mb-2">Синтаксис CSS-селекторов</p>
        <div class="space-y-1.5 text-xs">
            <div><span class="font-mono text-purple-600">h2 a</span> — текст элемента</div>
            <div><span class="font-mono text-purple-600">a::attr(href)</span> — значение атрибута</div>
            <div><span class="font-mono text-purple-600">::attr(href)</span> — атрибут самого контейнера (когда карточка — <span class="font-mono">&lt;a&gt;</span>)</div>
            <div class="pt-1 border-t border-gray-100 mt-2 text-gray-500">Пример: <span class="font-mono text-purple-600">div.preview img::attr(src)</span></div>
        </div>
    </div>`;
}

function onPaginationTypeChange() {
    const type = document.getElementById('pp-type')?.value;
    document.getElementById('pp-next-selector-wrap')?.classList.toggle('hidden', type !== 'next_button');
    document.getElementById('pp-url-pattern-wrap')?.classList.toggle('hidden', type !== 'url_pattern');
    document.getElementById('pp-offset-wrap')?.classList.toggle('hidden', type !== 'offset');
    const badge = document.getElementById('acc-pagination-badge');
    if (badge) badge.textContent = type ? 'задано' : '';
}

// ======================================================================
// Дерево — раскрывашка (шаг 1) и шаг 2
// ======================================================================
function toggleTreePanel() {
    const panel = document.getElementById('tree-panel');
    const arrow = document.getElementById('tree-toggle-arrow');
    if (!panel) return;
    panel.classList.toggle('hidden');
    if (arrow) arrow.classList.toggle('rotate-180');
}

function toggleArticleTreePanel() {
    const panel = document.getElementById('article-tree-panel');
    const arrow = document.getElementById('article-tree-toggle-arrow');
    if (!panel) return;
    panel.classList.toggle('hidden');
    if (arrow) arrow.classList.toggle('rotate-180');
}

// ======================================================================
// Сводка шага 3
// ======================================================================
function renderPublishSummary() {
    const el = document.getElementById('publish-summary-content');
    if (!el) return;
    const sel = getSelectors();
    const filled = LIST_FIELDS.filter(f => sel[f]).length;
    const reqFilled = REQUIRED_LIST_FIELDS.filter(f => sel[f]).length;
    const articleOn = document.getElementById('fetch-article-toggle')?.checked;
    const aSel = getArticleSelectors();
    const aFilled = Object.keys(aSel).length;

    let html = `<div>Лента: ${filled}/7 полей (обязат. ${reqFilled}/3)</div>`;
    if (articleOn) html += `<div>Статья: ${aFilled} полей${aSel.content ? ', контент' : ''}</div>`;
    else html += `<div>Статья: выключена</div>`;

    if (lastTestResult) {
        const ok = lastTestResult.total > 0;
        html += `<div class="${ok ? 'text-green-600' : 'text-red-600'}">Тест: ${lastTestResult.total} новостей, ${lastTestResult.pages_parsed || 1} стр.</div>`;
    } else {
        html += `<div class="text-amber-600"><i class="fas fa-exclamation-triangle mr-1"></i>Тест не пройден — сохранённый источник может не работать</div>`;
    }
    el.innerHTML = html;
}
