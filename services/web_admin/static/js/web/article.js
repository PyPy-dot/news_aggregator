// ======================================================================
// Web Парсинг — шаг 2: парсинг страниц статей
// ======================================================================

function toggleArticleParsing() {
    const enabled = document.getElementById('fetch-article-toggle').checked;
    setArticleEnabled(enabled);
    updateStepperStatus();
}

function setArticleEnabled(enabled) {
    const toggle = document.getElementById('fetch-article-toggle');
    if (toggle) toggle.checked = enabled;
    const body = document.getElementById('article-step-body');
    const off = document.getElementById('article-step-off');
    if (body) body.classList.toggle('hidden', !enabled);
    if (off) off.classList.toggle('hidden', enabled);
    updateStepperStatus();
}

// Заполнить card-picker из previewCardData (связь карточка → статья, #4)
function populateArticleCardPicker() {
    const picker = document.getElementById('article-card-picker');
    if (!picker) return;
    const prev = picker.value;
    picker.innerHTML = '<option value="">— выбрать карточку из шага 1 —</option>';
    (previewCardData || []).slice(0, 10).forEach((item, i) => {
        const link = item.link || item.url;
        if (!link) return;
        const title = String(item.title || 'Без заголовка').replace(/<[^>]+>/g, '').substring(0, 40);
        const opt = document.createElement('option');
        opt.value = link;
        opt.textContent = `${i + 1}. ${title}`;
        picker.appendChild(opt);
    });
    if (prev) picker.value = prev;
}

function getArticleUrl() {
    const picker = document.getElementById('article-card-picker');
    if (picker && picker.value) return picker.value;
    const manual = document.getElementById('article-url-manual')?.value?.trim();
    if (manual) return manual;
    // fallback: выбранная карточка
    if (selectedCardIndex >= 0 && previewCardData[selectedCardIndex]) {
        const item = previewCardData[selectedCardIndex];
        const link = item.link || item.url;
        if (link) return link;
    }
    return null;
}

async function analyzeArticlePage() {
    const url = getArticleUrl();
    if (!url) { showToast('Выберите карточку или введите URL статьи', 'warning'); return; }

    const btn = document.getElementById('analyze-article-btn');
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin mr-1"></i>Анализ...';

    try {
        const data = await fetchJson('POST', '/web/api/analyze-article', { url, timeout: 15 });
        if (!data.success) { showToast('Ошибка: ' + data.error, 'error'); return; }

        articlePageData = data;
        articleHtml = data.html || null; // F3-2

        if (data.dom_tree) {
            const articleTree = document.getElementById('a-dom-tree');
            if (articleTree) {
                articleTree.innerHTML = '';
                renderDomTree(data.dom_tree, articleTree);
                const count = articleTree.querySelectorAll('.dom-tree-node').length;
                const tc = document.getElementById('article-tree-toggle-count');
                if (tc) tc.textContent = `(${count} узлов)`;
            }
            // Открыть раскрывашку дерева статьи
            document.getElementById('article-tree-panel')?.classList.remove('hidden');
            setEditorArea('editor-article');
            setTimeout(() => highlightTreeNodes(), 100);
            articleAnalyzed = true;
        }

        fillArticleCandidateHints(data.candidates);
        showArticlePreview(data);
        updateStepperStatus();
        const foundFields = Object.values(data.candidates || {}).filter(v => v && v.length).length;
        showToast(`Статья проанализирована (${foundFields} типов полей найдено)`, 'success');
    } catch (e) {
        showToast('Ошибка: ' + e.message, 'error');
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fas fa-file-alt mr-1"></i>Анализ статьи';
    }
}

function fillArticleCandidateHints(candidates) {
    if (!candidates) return;
    const fieldMap = {
        container: 'article_container', title: 'article_title', content: 'article_content',
        date: 'article_date', author: 'article_author', image: 'article_image',
    };
    for (const [key, list] of Object.entries(candidates)) {
        const field = fieldMap[key];
        if (!field || !list || !list.length) continue;
        const input = document.getElementById(`sel-${field}`);
        const fieldEl = input?.closest('.selector-field');
        const hintEl = fieldEl?.querySelector('.field-hint');
        if (input && !input.value) {
            input.placeholder = list[0].selector + (list[0].sample_text || list[0].sample ? ` — "${(list[0].sample_text || list[0].sample).substring(0, 30)}..."` : '');
            input.value = list[0].selector;
            markSelectorChanged(field);
        }
        if (hintEl) {
            hintEl.classList.remove('hidden');
            const reason = list[0].reason || list[0].strategy || '';
            hintEl.innerHTML = `<i class="fas fa-lightbulb text-yellow-400 mr-1"></i>Авто: ${escHtml(list[0].selector)}` +
                (list[0].confidence ? ` (${list[0].confidence})` : '') + (reason ? ` · ${escHtml(reason)}` : '');
            hintEl.style.cursor = 'pointer';
            hintEl.title = 'Нажмите, чтобы применить';
            hintEl.onclick = () => {
                input.value = list[0].selector;
                markSelectorChanged(field);
                highlightTreeNodes();
                showToast(`${field} → ${list[0].selector}`, 'success');
            };
        }
    }
}

function showArticlePreview(data) {
    const area = document.getElementById('article-preview-area');
    const content = document.getElementById('article-preview-content');
    const status = document.getElementById('article-preview-status');
    if (!area || !content) return;
    area.classList.remove('hidden');

    const cands = data.candidates || {};
    const titleSel = String(cands.title?.[0]?.sample || '').replace(/<[^>]+>/g, '').trim();
    const contentSel = String(cands.content?.[0]?.sample || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
    const dateSel = String(cands.date?.[0]?.sample || '').replace(/<[^>]+>/g, '').trim();
    // date может быть объектом {raw, parsed}
    const dateStr = dateSel && dateSel.startsWith('{') ? '' : dateSel;

    if (titleSel || contentSel) {
        let html = '';
        if (titleSel) html += `<div class="font-semibold text-gray-800 mb-1">${escHtml(titleSel)}</div>`;
        if (dateStr) html += `<div class="text-[10px] text-gray-400 mb-1.5"><i class="fas fa-calendar mr-1"></i>${escHtml(dateStr)}</div>`;
        if (contentSel) html += `<div class="text-gray-600 leading-relaxed">${escHtml(contentSel.substring(0, 500))}${contentSel.length > 500 ? '…' : ''}</div>`;
        content.innerHTML = html;
    } else {
        content.innerHTML = '<span class="text-gray-400">Контент не обнаружен</span>';
    }
    if (status) {
        const found = cands.content?.length;
        status.textContent = found ? 'Контент найден' : 'Контент не обнаружен';
        status.className = `text-[9px] ${found ? 'text-green-600' : 'text-amber-600'}`;
    }
}

async function testParseWithArticle() {
    const url = document.getElementById('page-url').value.trim();
    const category = document.getElementById('save-category')?.value?.trim() || 'Общее';
    const selectors = getSelectors();
    const articleSelectors = getArticleSelectors();
    const fetchArticle = document.getElementById('fetch-article-toggle')?.checked || false;

    if (!url || !selectors.article || !selectors.title || !selectors.link) {
        showToast('Обязательные селекторы ленты: article, title, link', 'warning'); return;
    }
    if (fetchArticle && !articleSelectors.container) {
        showToast('Для парсинга статей укажите Container', 'warning'); return;
    }
    // F3-5: guard
    if (!beginRequest()) return;
    setActionOutput('<i class="fas fa-spinner fa-spin mr-1"></i>Парсинг со статьями...');

    try {
        const body = { url, category, selectors, pagination: null, headers: null, post_processing: null };
        if (fetchArticle) { body.article_selectors = articleSelectors; body.fetch_article = true; }
        const data = await fetchJson('POST', '/web/api/test-parse', body);
        lastTestOk = data.total > 0;
        lastTestResult = data;
        setActionOutput('');

        if (data.errors?.length) {
            showResult('warning', `<span class="font-medium">Ошибки:</span> ${escHtml(data.errors[0])}`);
        }
        const hasContent = data.items?.some(i => i.content);
        if (data.total > 0) {
            showResult('success', `<span class="font-medium">Тест успешен.</span> Новостей: ${data.total} | Страниц: ${data.pages_parsed || 1}${hasContent ? ` | Со статьёй: ${data.items.filter(i => i.content).length}` : ''}`);
        } else {
            showResult('error', `<span class="font-medium">Новости не извлечены.</span>`);
        }

        if (data.items?.length) renderPreviewCards(data.items);
        else renderEmptyCards('Новости не найдены');
        updateStepperStatus();
        if (data.total > 0) showToast(`Тест успешен! ${data.total} новостей${hasContent ? ', со статьёй: ' + data.items.filter(i => i.content).length : ''}`, 'success');
    } catch (e) {
        showResult('error', `<span class="font-medium">Ошибка сети:</span> ${escHtml(e.message)}`);
        setActionOutput('');
        renderEmptyCards('Ошибка сети');
    } finally {
        endRequest();
    }
}
