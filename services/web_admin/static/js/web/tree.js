// ======================================================================
// Web Парсинг — DOM-дерево: рендер, выбор, hover, поиск, подсветка,
// контекстное меню, quick-assign. Параметризовано по activeTree ('' | 'a-').
// ======================================================================

// --- Hover → highlight related nodes ---
function nodeFingerprint(row) {
    const selector = row.dataset.selector || '';
    const parts = selector.split('>').map(s => s.trim()).filter(Boolean);
    const lastPart = parts[parts.length - 1] || selector;
    const tagMatch = lastPart.match(/^([a-zA-Z][a-zA-Z0-9]*)/);
    const fpTag = tagMatch ? tagMatch[1] : (row.dataset.tag || '');
    const classMatches = lastPart.match(/\.[a-zA-Z][a-zA-Z0-9_-]*/g) || [];
    const fpClasses = classMatches.map(c => c.substring(1)).sort().join(',');
    return { tag: fpTag, classes: fpClasses, full: `${fpTag}${fpClasses ? '.' + fpClasses : ''}` };
}

function _initRelatedHover(treeId) {
    const tree = document.getElementById(treeId);
    if (!tree) return;
    tree.addEventListener('mouseenter', (e) => {
        const row = e.target.closest('.dom-tree-node');
        if (!row) return;
        const fp = nodeFingerprint(row);
        if (!fp.full) return;
        tree.querySelectorAll('.dom-tree-node').forEach(other => {
            if (other === row) return;
            if (nodeFingerprint(other).full === fp.full) other.classList.add('dom-related');
        });
    }, true);
    tree.addEventListener('mouseleave', (e) => {
        const row = e.target.closest('.dom-tree-node');
        if (!row) return;
        tree.querySelectorAll('.dom-tree-node.dom-related').forEach(el => el.classList.remove('dom-related'));
    }, true);
}
_initRelatedHover('dom-tree');
_initRelatedHover('a-dom-tree');

// --- Render DOM tree ---
function renderDomTree(node, container, depth = 0) {
    if (!node) return;
    if (!container) container = getVisibleTree();

    const div = document.createElement('div');
    const row = document.createElement('div');
    row.className = 'dom-tree-node flex items-start gap-1 py-0.5 px-1 rounded';
    row.dataset.selector = node.css_selector || '';
    row.dataset.tag = node.tag;
    row._nodeData = node; // F3-3: полный объект узла

    const arrow = document.createElement('span');
    arrow.className = `dom-arrow ${node.children && node.children.length ? '' : 'invisible'}`;
    arrow.innerHTML = '&#9654;';
    arrow.style.flexShrink = '0';
    arrow.style.paddingTop = '2px';
    row.appendChild(arrow);

    const pin = document.createElement('span');
    pin.className = 'dom-pin';
    pin.innerHTML = '<i class="fas fa-thumbtack"></i>';
    pin.title = 'Назначить как селектор';
    pin.onclick = (e) => { e.stopPropagation(); showAssignDropdown(e, null, node); };
    row.appendChild(pin);

    const tagSpan = document.createElement('span');
    tagSpan.className = 'dom-tag';
    let tagHtml = `<${node.tag}`;
    if (node.id) tagHtml += `<span class="dom-id">#${escHtml(node.id)}</span>`;
    if (node.classes && node.classes.length) {
        tagHtml += node.classes.slice(0, 3).map(c => `<span class="dom-class">.${escHtml(c)}</span>`).join('');
    }
    tagHtml += `>`;
    tagSpan.innerHTML = tagHtml;
    row.appendChild(tagSpan);

    if (node.text_preview) {
        const textSpan = document.createElement('span');
        textSpan.className = 'dom-text ml-2';
        const txt = node.text_preview;
        textSpan.textContent = txt.length > 60 ? txt.substring(0, 60) + '…' : txt;
        row.appendChild(textSpan);
    }

    if (node.children_count && node.children_count > 0) {
        const badge = document.createElement('span');
        badge.className = 'dom-badge';
        badge.textContent = node.children_count + (node.duplicates ? '+' : '');
        row.appendChild(badge);
    }

    row.onclick = (e) => {
        if (e.target.closest('.dom-pin')) return;
        selectTreeNode(row, node);
    };

    div.appendChild(row);

    if (node.children && node.children.length) {
        const childrenDiv = document.createElement('div');
        childrenDiv.className = 'dom-children';
        div.appendChild(childrenDiv);
        node.children.forEach(child => renderDomTree(child, childrenDiv, depth + 1));

        if (node.duplicates) {
            node.duplicates.forEach(dup => {
                const dupBadge = document.createElement('div');
                dupBadge.className = 'flex items-center gap-1 py-0.5 px-1 ml-4';
                dupBadge.innerHTML = `<span class="dom-dup-badge">×${dup.total}</span> <span class="text-gray-400 text-[10px]">${escHtml(dup.key)}</span>`;
                childrenDiv.appendChild(dupBadge);
            });
        }

        arrow.onclick = (e) => {
            e.stopPropagation();
            childrenDiv.classList.toggle('collapsed');
            arrow.classList.toggle('open');
        };
        if (depth < 3) {
            arrow.classList.add('open');
            childrenDiv.classList.remove('collapsed');
        }
    }

    container.appendChild(div);
}

function selectTreeNode(row, node) {
    const tree = treeOfRow(row);
    if (tree) tree.querySelectorAll('.dom-tree-node.selected').forEach(el => el.classList.remove('selected'));
    row.classList.add('selected');
    selectedNode = node;
    // Дерево узла — активное (узел кликнут в видимом дереве)
    activeTree = prefixOfRow(row);
    showElementPreview(node);
}

function expandAllTree(prefix) {
    const tree = document.getElementById((prefix || activeTree) + 'dom-tree');
    if (!tree) return;
    tree.querySelectorAll('.dom-arrow').forEach(a => a.classList.add('open'));
    tree.querySelectorAll('.dom-children').forEach(c => c.classList.remove('collapsed'));
}

function collapseAllTree(prefix) {
    const tree = document.getElementById((prefix || activeTree) + 'dom-tree');
    if (!tree) return;
    tree.querySelectorAll('.dom-arrow').forEach(a => a.classList.remove('open'));
    tree.querySelectorAll('.dom-children').forEach(c => c.classList.add('collapsed'));
}

// --- Element Preview ---
function showElementPreview(node) {
    const preview = getTreeEl('preview-content');
    const quickAssign = getTreeEl('quick-assign');
    if (!preview) return;

    let html = `<div class="space-y-2">
        <div><span class="text-[10px] uppercase text-gray-400 font-medium">Тег</span>
        <div class="text-sm font-mono text-purple-600">&lt;${escHtml(node.tag)}&gt;</div></div>`;

    if (node.classes && node.classes.length) {
        html += `<div><span class="text-[10px] uppercase text-gray-400 font-medium">Классы</span>
            <div class="flex flex-wrap gap-1 mt-0.5">${node.classes.map(c => `<span class="px-1.5 py-0.5 bg-green-50 text-green-700 rounded text-[10px] font-mono">.${escHtml(c)}</span>`).join('')}</div></div>`;
    }
    if (node.id) {
        html += `<div><span class="text-[10px] uppercase text-gray-400 font-medium">ID</span>
            <div class="text-xs font-mono text-amber-600">#${escHtml(node.id)}</div></div>`;
    }
    if (node.attrs) {
        const attrEntries = Object.entries(node.attrs).filter(([k]) => k !== 'class' && k !== 'id');
        if (attrEntries.length) {
            html += `<div><span class="text-[10px] uppercase text-gray-400 font-medium">Атрибуты</span><div class="mt-0.5 space-y-0.5">`;
            attrEntries.forEach(([k, v]) => {
                html += `<div class="text-[10px] font-mono"><span class="text-amber-600">${escHtml(k)}</span>="<span class="text-green-600">${escHtml(String(v))}</span>"</div>`;
            });
            html += `</div></div>`;
        }
    }
    if (node.text_preview) {
        html += `<div><span class="text-[10px] uppercase text-gray-400 font-medium">Текст</span>
            <div class="text-sm text-gray-700 mt-0.5 p-2 bg-gray-50 rounded">${escHtml(node.text_preview)}</div></div>`;
    }
    html += `<div><span class="text-[10px] uppercase text-gray-400 font-medium">CSS-селектор</span>
        <div class="text-xs font-mono text-blue-600 mt-0.5 break-all">${escHtml(node.css_selector)}</div></div>`;
    if (node.children_count) html += `<div class="text-[10px] text-gray-400">Дочерних элементов: ${node.children_count}</div>`;
    html += `</div>`;

    preview.innerHTML = html;
    if (quickAssign) quickAssign.classList.remove('hidden');
}

// --- Assign selector from tree ---
function showAssignDropdown(event, field, node) {
    event.stopPropagation();
    const useNode = node || selectedNode;
    if (!useNode) { showToast('Сначала выберите элемент в дереве', 'warning'); return; }

    if (field) {
        const input = document.getElementById(`sel-${field}`);
        if (input) { input.value = useNode.css_selector; markSelectorChanged(field); }
        showToast(`Селектор назначен: ${field} → ${useNode.css_selector}`, 'success');
        return;
    }

    // Поля — по префиксу дерева (list → LIST_FIELDS, article → ARTICLE_FIELDS)
    const prefix = (event.target.closest('[id^="a-"]') || event.target.closest('#a-dom-tree')) ? 'a-' : '';
    const fields = (prefix === 'a-' ? ARTICLE_FIELDS : LIST_FIELDS).map(f => ({ key: f, label: FIELD_META[f].label }));

    const existing = document.getElementById('assign-popup');
    if (existing) existing.remove();

    const popup = document.createElement('div');
    popup.id = 'assign-popup';
    popup.className = 'fixed z-[60] bg-white border border-gray-200 rounded-lg shadow-xl py-1 min-w-[140px]';
    const rect = event.target.getBoundingClientRect();
    popup.style.left = rect.left + 'px';
    popup.style.top = (rect.bottom + 4) + 'px';

    fields.forEach(f => {
        const btn = document.createElement('button');
        btn.className = 'w-full text-left px-3 py-1.5 text-xs text-gray-700 hover:bg-blue-50 hover:text-blue-600 transition-colors';
        btn.textContent = f.label;
        btn.onclick = () => {
            const input = document.getElementById(`sel-${f.key}`);
            if (input) { input.value = useNode.css_selector; markSelectorChanged(f.key); }
            popup.remove();
            showToast(`${f.label} → ${useNode.css_selector}`, 'success');
        };
        popup.appendChild(btn);
    });
    document.body.appendChild(popup);
    setTimeout(() => {
        document.addEventListener('click', function closePopup() {
            popup.remove();
            document.removeEventListener('click', closePopup);
        });
    }, 10);
}

function assignToSelector(field) {
    if (!selectedNode) { showToast('Сначала выберите элемент', 'warning'); return; }
    const input = document.getElementById(`sel-${field}`);
    if (input) { input.value = selectedNode.css_selector; markSelectorChanged(field); }
    showToast(`${field} → ${selectedNode.css_selector}`, 'success');
}

// --- Selector state ---
function markSelectorChanged(field) {
    const input = document.getElementById(`sel-${field}`);
    if (!input) return;
    const fieldEl = input.closest('.selector-field');
    const clearBtn = fieldEl ? fieldEl.querySelector('.clear-btn') : null;
    if (input.value.trim()) { if (clearBtn) clearBtn.classList.remove('hidden'); }
    else { if (clearBtn) clearBtn.classList.add('hidden'); }
    if (typeof updateProgress === 'function') updateProgress();
}

function clearSelector(field) {
    const input = document.getElementById(`sel-${field}`);
    if (!input) return;
    input.value = '';
    markSelectorChanged(field);
    highlightTreeNodes();
}

function getSelectors() {
    const selectors = {};
    LIST_FIELDS.forEach(f => {
        const val = document.getElementById(`sel-${f}`)?.value?.trim();
        if (val) selectors[f] = val;
    });
    return selectors;
}

function getArticleSelectors() {
    const selectors = {};
    ARTICLE_FIELDS.forEach(f => {
        const val = document.getElementById(`sel-${f}`)?.value?.trim();
        if (val) selectors[f.replace('article_', '')] = val;
    });
    return selectors;
}

function getArticleFieldSelectors() {
    const map = {
        article_container: 'article', article_title: 'title', article_content: 'content',
        article_date: 'date', article_author: 'author',
    };
    const out = {};
    for (const [field, key] of Object.entries(map)) {
        const val = document.getElementById(`sel-${field}`)?.value?.trim();
        if (val) out[key] = val;
    }
    return out;
}

// ======================================================================
// DOM Tree Highlight
// ======================================================================
function normalizeSel(s) {
    if (!s) return '';
    const result = s.replace(/\s+/g, ' ').trim().replace(/::attr\(\w+\)\s*$/, '').trim();
    return result || '__self_attr__';
}

function getHighlightBg(field) {
    const colors = {
        article: 'rgba(147, 51, 234, 0.08)', title: 'rgba(59, 130, 246, 0.08)',
        link: 'rgba(16, 185, 129, 0.08)', description: 'rgba(245, 158, 11, 0.08)',
        content: 'rgba(8, 145, 178, 0.08)', date: 'rgba(239, 68, 68, 0.08)',
        author: 'rgba(168, 85, 247, 0.08)', image: 'rgba(236, 72, 153, 0.08)',
    };
    return colors[field] || '';
}

function highlightTreeNodes() {
    const tree = getVisibleTree();
    const isArticle = activeTree === 'a-';
    const selectors = isArticle ? getArticleFieldSelectors() : getSelectors();
    const matchCounts = {};
    for (const field of Object.keys(selectors)) matchCounts[field] = 0;

    if (tree) {
        tree.querySelectorAll('.dom-highlight-marker').forEach(el => el.remove());
        tree.querySelectorAll('.dom-tree-node').forEach(row => {
            row.style.background = '';
            row.classList.remove('dom-hl-article', 'dom-hl-title', 'dom-hl-link',
                'dom-hl-description', 'dom-hl-date', 'dom-hl-author', 'dom-hl-image');
        });
    }

    document.querySelectorAll('.selector-input').forEach(inp => {
        inp.classList.remove('hl-active-article', 'hl-active-title', 'hl-active-link',
            'hl-active-description', 'hl-active-content', 'hl-active-date',
            'hl-active-author', 'hl-active-image');
    });
    document.querySelectorAll('.selector-match-count').forEach(el => el.remove());

    (tree ? tree.querySelectorAll('.dom-tree-node') : []).forEach(row => {
        const cssSel = row.dataset.selector || '';
        if (!cssSel) return;
        const matchedFields = [];
        for (const [field, value] of Object.entries(selectors)) {
            if (!value) continue;
            const normV = normalizeSel(value);
            const normN = normalizeSel(cssSel);
            if (normV === '__self_attr__') {
                const attrMatch = value.match(/::attr\((\w+)\)/);
                if (attrMatch) {
                    const attrTagMap = { href: 'a', src: 'img', datetime: 'time', pubdate: 'time' };
                    if (attrTagMap[attrMatch[1]] === (row.dataset.tag || '').toLowerCase()) matchedFields.push(field);
                }
                continue;
            }
            if (normV === normN) { matchedFields.push(field); continue; }
            const vParts = normV.split('>').map(s => s.trim()).filter(Boolean);
            const nParts = normN.split('>').map(s => s.trim()).filter(Boolean);
            const vLast = vParts[vParts.length - 1];
            for (const nPart of nParts) {
                if (nPart === vLast || nPart.endsWith(vLast)) { matchedFields.push(field); break; }
            }
        }
        if (!matchedFields.length) return;
        const order = ['article', 'title', 'link', 'description', 'date', 'author', 'image', 'content'];
        matchedFields.sort((a, b) => order.indexOf(a) - order.indexOf(b));
        for (const f of matchedFields) matchCounts[f] = (matchCounts[f] || 0) + 1;

        const arrow = row.querySelector('.dom-arrow');
        // Показываем все маркеры, но content — всегда (это главное поле)
        const markersToShow = matchedFields.filter(f => f === 'content' || matchedFields.indexOf(f) < 3);
        for (const field of markersToShow) {
            const marker = document.createElement('span');
            marker.className = `dom-highlight-marker hm-${field}`;
            marker.title = `${HIGHLIGHT_LABELS[field] || field}: ${selectors[field]}`;
            if (arrow) row.insertBefore(marker, arrow);
            else row.insertBefore(marker, row.firstChild);
        }
        row.style.background = getHighlightBg(matchedFields[0]);
    });

    for (const [field, count] of Object.entries(matchCounts)) {
        if (!selectors[field] || count === 0) continue;
        const inputId = isArticle ? `sel-article_${field === 'article' ? 'container' : field}` : `sel-${field}`;
        const input = document.getElementById(inputId);
        if (input) input.classList.add(`hl-active-${field}`);
        const dataField = isArticle ? `article_${field === 'article' ? 'container' : field}` : field;
        const fieldEl = document.querySelector(`.selector-field[data-field="${dataField}"]`);
        if (fieldEl) {
            const inputRow = fieldEl.querySelector('.flex');
            if (inputRow) {
                const badge = document.createElement('span');
                badge.className = `selector-match-count smc-${field}`;
                badge.textContent = `${count}✓`;
                badge.title = `Совпадений в дереве: ${count}`;
                inputRow.appendChild(badge);
            }
        }
    }
}

function expandToMatchingNodes(selectorValue) {
    if (!selectorValue) return;
    const normSel = normalizeSel(selectorValue);
    if (!normSel || normSel === '__self_attr__') return;
    const selParts = normSel.split('>').map(s => s.trim()).filter(Boolean);
    const targetPart = selParts[selParts.length - 1];
    const tree = getVisibleTree();
    const treeRoot = tree || document.getElementById('dom-tree');
    (tree ? tree.querySelectorAll('.dom-tree-node') : []).forEach(row => {
        const cssSel = row.dataset.selector || '';
        const nParts = normalizeSel(cssSel).split('>').map(s => s.trim()).filter(Boolean);
        for (const nPart of nParts) {
            if (targetPart && (nPart === targetPart || targetPart.includes(nPart.split('.')[0]))) {
                let parent = row.parentElement;
                while (parent && parent !== treeRoot) {
                    if (parent.classList.contains('dom-children')) {
                        parent.classList.remove('collapsed');
                        const grandparent = parent.parentElement;
                        if (grandparent) {
                            const arrow = grandparent.querySelector(':scope > .dom-tree-node > .dom-arrow, .dom-arrow');
                            if (arrow) arrow.classList.add('open');
                        }
                    }
                    parent = parent.parentElement;
                }
                break;
            }
        }
    });
}

document.addEventListener('input', (e) => {
    if (e.target && e.target.id && e.target.id.startsWith('sel-')) highlightTreeNodes();
});
const _origAssignToSelector = window.assignToSelector;
window.assignToSelector = function(field) {
    _origAssignToSelector(field);
    setTimeout(() => {
        highlightTreeNodes();
        const input = document.getElementById(`sel-${field}`);
        if (input) expandToMatchingNodes(input.value);
    }, 50);
};

// ======================================================================
// Tree Search (параметризовано по prefix)
// ======================================================================
function _initTreeSearch(prefix) {
    const input = document.getElementById(prefix + 'tree-search');
    if (!input) return;
    let debounce = null;
    input.addEventListener('input', (e) => {
        const query = e.target.value.trim();
        const clearBtn = document.getElementById(prefix + 'tree-search-clear');
        if (clearBtn) clearBtn.style.display = query ? 'block' : 'none';
        clearTimeout(debounce);
        debounce = setTimeout(() => {
            if (query.length >= 1) filterTreeNodes(query.toLowerCase(), prefix);
            else resetTreeFilter(prefix);
        }, 200);
    });
    input.addEventListener('keydown', (e) => { if (e.key === 'Escape') clearTreeSearch(prefix); });
}
_initTreeSearch('');
_initTreeSearch('a-');

function clearTreeSearch(prefix) {
    const input = document.getElementById((prefix || activeTree) + 'tree-search');
    if (input) input.value = ''; // F3-1: без .focus()
    const clearBtn = document.getElementById((prefix || activeTree) + 'tree-search-clear');
    if (clearBtn) clearBtn.style.display = 'none';
    resetTreeFilter(prefix || activeTree);
}

function filterTreeNodes(query, prefix) {
    const tree = document.getElementById((prefix || activeTree) + 'dom-tree');
    if (!tree) return;
    const allRows = Array.from(tree.querySelectorAll('.dom-tree-node'));
    const matches = new Set();
    allRows.forEach(row => {
        const tag = (row.dataset.tag || '').toLowerCase();
        const sel = (row.dataset.selector || '').toLowerCase();
        const textSpan = row.querySelector('.dom-text');
        const textPreview = textSpan ? textSpan.textContent.toLowerCase() : '';
        const classSpans = row.querySelectorAll('.dom-class');
        const classes = Array.from(classSpans).map(s => s.textContent.replace('.', '').toLowerCase()).join(' ');
        if (tag.includes(query) || sel.includes(query) || textPreview.includes(query) || classes.includes(query)) matches.add(row);
    });
    const ancestorRows = new Set();
    matches.forEach(row => {
        let parent = row.closest('.dom-children')?.parentElement?.querySelector(':scope > .dom-tree-node');
        while (parent) { ancestorRows.add(parent); parent = parent.closest('.dom-children')?.parentElement?.querySelector(':scope > .dom-tree-node'); }
    });
    allRows.forEach(row => {
        row.classList.remove('tree-match', 'tree-match-parent', 'tree-hidden');
        if (matches.has(row)) { row.classList.add('tree-match'); row.style.display = ''; }
        else if (ancestorRows.has(row)) { row.classList.add('tree-match-parent'); row.style.display = ''; }
        else row.classList.add('tree-hidden');
        const parentDiv = row.closest('.dom-children');
        if (parentDiv && (matches.has(row) || ancestorRows.has(row))) {
            parentDiv.classList.remove('collapsed');
            const arrow = parentDiv.parentElement?.querySelector(':scope > .dom-tree-node > .dom-arrow');
            if (arrow) arrow.classList.add('open');
        }
    });
    const counter = document.getElementById((prefix || activeTree) + 'tree-search-count');
    if (counter) { counter.textContent = `найдено: ${matches.size}`; counter.classList.remove('hidden'); }
}

function resetTreeFilter(prefix) {
    const tree = document.getElementById((prefix || activeTree) + 'dom-tree');
    if (tree) {
        tree.querySelectorAll('.dom-tree-node').forEach(row => {
            row.classList.remove('tree-match', 'tree-match-parent', 'tree-hidden');
            row.style.display = '';
        });
    }
    const counter = document.getElementById((prefix || activeTree) + 'tree-search-count');
    if (counter) { counter.textContent = ''; counter.classList.add('hidden'); }
}

// ======================================================================
// Context Menu (right-click)
// ======================================================================
let contextMenuTarget = null;

function _initContextMenu(treeId) {
    document.getElementById(treeId)?.addEventListener('contextmenu', (e) => {
        const row = e.target.closest('.dom-tree-node');
        if (!row) return;
        e.preventDefault();
        const nodeData = row._nodeData || { css_selector: row.dataset.selector || '', tag: row.dataset.tag || '' }; // F3-3
        contextMenuTarget = { row, node: nodeData };
        activeTree = prefixOfRow(row);
        showContextMenu(e.clientX, e.clientY, nodeData);
    });
}
_initContextMenu('dom-tree');
_initContextMenu('a-dom-tree');

document.addEventListener('click', () => hideContextMenu());
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideContextMenu(); });

function showContextMenu(x, y, nodeData) {
    const menu = document.getElementById('dom-context-menu');
    if (!menu || !contextMenuTarget) return;
    const isArticle = prefixOfRow(contextMenuTarget.row) === 'a-';
    const menuFields = (isArticle ? ARTICLE_FIELDS : LIST_FIELDS).map(f => ({ key: f, label: FIELD_META[f].label }));

    menu.innerHTML = `
        <div class="ctx-submenu">
            <button class="ctx-item ctx-submenu-trigger">
                <span class="ctx-icon"><i class="fas fa-thumbtack"></i></span>
                Назначить как селектор
                <i class="fas fa-chevron-right ml-auto" style="font-size:9px;color:#9ca3af"></i>
            </button>
            <div class="ctx-submenu-list" id="ctx-submenu-items"></div>
        </div>
        <div class="ctx-sep"></div>
        <button class="ctx-item" onclick="ctxCopySelector()">
            <span class="ctx-icon"><i class="fas fa-copy"></i></span>Копировать CSS-селектор
            <span class="ctx-kbd">Ctrl+C</span>
        </button>
        <button class="ctx-item" onclick="ctxFindSimilar()">
            <span class="ctx-icon"><i class="fas fa-search"></i></span>Найти похожие элементы
        </button>
        <button class="ctx-item" onclick="ctxShowHtml()">
            <span class="ctx-icon"><i class="fas fa-code"></i></span>Показать HTML
        </button>
        <div class="ctx-sep"></div>
        <button class="ctx-item" onclick="ctxExpand()">
            <span class="ctx-icon"><i class="fas fa-expand-alt"></i></span>Раскрыть ветку
        </button>
        <button class="ctx-item" onclick="ctxCollapse()">
            <span class="ctx-icon"><i class="fas fa-compress-alt"></i></span>Свернуть ветку
        </button>
        <button class="ctx-item" onclick="ctxPrune()">
            <span class="ctx-icon"><i class="fas fa-cut"></i></span>Обрезать потомков
        </button>`;

    const submenuEl = document.getElementById('ctx-submenu-items');
    if (submenuEl) {
        submenuEl.innerHTML = menuFields.map(f =>
            `<button class="ctx-item" onclick="ctxAssign('${f.key}', '${f.label}')">` +
            `<span class="ctx-icon"><i class="fas fa-arrow-right"></i></span>${f.label}</button>`
        ).join('');
    }

    menu.classList.remove('hidden');
    const rect = menu.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    let left = x, top = y;
    if (x + 280 > vw) left = vw - 290;
    if (y + rect.height > vh) top = vh - rect.height - 10;
    if (left < 5) left = 5;
    if (top < 5) top = 5;
    menu.style.left = left + 'px';
    menu.style.top = top + 'px';
}

function hideContextMenu() {
    const menu = document.getElementById('dom-context-menu');
    if (menu) menu.classList.add('hidden');
    contextMenuTarget = null;
}

function ctxAssign(field, label) {
    if (!contextMenuTarget) return;
    const sel = contextMenuTarget.node.css_selector;
    if (!sel) { showToast('Нет CSS-селектора', 'warning'); return; }
    const input = document.getElementById(`sel-${field}`);
    if (input) { input.value = sel; markSelectorChanged(field); }
    showToast(`${label} → ${sel}`, 'success');
    hideContextMenu();
}

function ctxCopySelector() {
    const sel = contextMenuTarget?.node.css_selector;
    if (!sel) { showToast('Нет CSS-селектора', 'warning'); return; }
    navigator.clipboard.writeText(sel).then(() => showToast(`Скопировано: ${sel}`, 'success'))
        .catch(() => {
            const ta = document.createElement('textarea');
            ta.value = sel; document.body.appendChild(ta); ta.select();
            document.execCommand('copy'); ta.remove();
            showToast(`Скопировано: ${sel}`, 'success');
        });
    hideContextMenu();
}

function ctxFindSimilar() {
    if (!contextMenuTarget) return;
    const row = contextMenuTarget.row;
    const fp = nodeFingerprint(row);
    if (!fp.full) { showToast('Не удалось определить структуру', 'warning'); return; }
    const tree = treeOfRow(row);
    let count = 0;
    (tree ? tree.querySelectorAll('.dom-tree-node') : []).forEach(other => {
        if (other === row) return;
        if (nodeFingerprint(other).full === fp.full) { other.classList.add('dom-related'); count++; }
    });
    showToast(`Найдено ${count} похожих элементов`, count ? 'success' : 'info');
    hideContextMenu();
    setTimeout(() => { if (tree) tree.querySelectorAll('.dom-tree-node.dom-related').forEach(el => el.classList.remove('dom-related')); }, 3000);
}

function ctxShowHtml() {
    if (!contextMenuTarget) return;
    const sel = contextMenuTarget.node.css_selector;
    const prefix = prefixOfRow(contextMenuTarget.row);
    const html = prefix === 'a-' ? articleHtml : pageHtml;
    if (!html || !sel) { showToast('HTML не загружен', 'warning'); return; }
    try {
        const temp = document.createElement('div');
        temp.innerHTML = html;
        const elem = temp.querySelector(sel);
        if (elem) {
            const preview = getTreeEl('preview-content');
            if (preview) {
                const htmlStr = elem.outerHTML.length > 1000 ? elem.outerHTML.substring(0, 1000) + '... [обрезано]' : elem.outerHTML;
                preview.innerHTML = `<div class="space-y-2"><div><span class="text-[10px] uppercase text-gray-400 font-medium">HTML (${elem.outerHTML.length} символов)</span>
                <pre class="mt-1 p-2 bg-gray-50 rounded text-[11px] font-mono overflow-auto max-h-60 border border-gray-200">${escHtml(htmlStr)}</pre></div></div>`;
            }
        } else showToast('Элемент не найден в HTML', 'warning');
    } catch (e) { showToast('Ошибка парсинга: ' + e.message, 'error'); }
    hideContextMenu();
}

function ctxExpand() {
    if (!contextMenuTarget) return;
    const row = contextMenuTarget.row;
    const parent = row.parentElement;
    if (parent && parent.classList.contains('dom-children')) {
        parent.classList.remove('collapsed');
        const arrow = parent.parentElement?.querySelector(':scope > .dom-tree-node > .dom-arrow');
        if (arrow) arrow.classList.add('open');
    }
    hideContextMenu();
}

function ctxCollapse() {
    if (!contextMenuTarget) return;
    const row = contextMenuTarget.row;
    const childrenDiv = row.parentElement?.querySelector(':scope > .dom-children');
    if (childrenDiv) {
        childrenDiv.classList.add('collapsed');
        const arrow = row.querySelector('.dom-arrow');
        if (arrow) arrow.classList.remove('open');
    }
    hideContextMenu();
}

function ctxPrune() {
    if (!contextMenuTarget) return;
    const row = contextMenuTarget.row;
    const parentDiv = row.parentElement;
    if (parentDiv) {
        const childrenDiv = parentDiv.querySelector(':scope > .dom-children');
        if (childrenDiv) {
            childrenDiv.classList.add('collapsed');
            const arrow = row.querySelector('.dom-arrow');
            if (arrow) { arrow.classList.remove('open'); arrow.style.opacity = '0.3'; arrow.title = 'Обрезано'; }
            parentDiv.querySelectorAll(':scope > .dom-dup-badge').forEach(d => d.style.display = 'none');
            showToast('Потомки обрезаны', 'info');
        }
    }
    hideContextMenu();
}
