// ======================================================================
// Web Парсинг — state + метаданные полей
// ОДИН источник правды по полям (ранее 4 копии массивов в web.html)
// ======================================================================

// Состояние
let pageData = null;          // result of analyze-page (list)
let pageHtml = null;          // raw HTML (из analyze-page.html, F3-2)
let articlePageData = null;   // result of analyze-article
let articleHtml = null;       // raw HTML статьи
let selectedNode = null;      // currently selected DOM tree node
let allSources = [];
let sourcesVisible = false;

// Активное дерево: '' = дерево шага 1 (лента), 'a-' = дерево шага 2 (статья)
let activeTree = '';
const TREE_SOURCE_MAP = { '': 'list', 'a-': 'article' };

// id активного шага (editor-area): 'editor-list' | 'editor-article' | 'editor-publish'
let editorAreaId = 'editor-list';

/** Видимое дерево .dom-tree-node (с учётом editorAreaId — два дерева не пересекаются) */
function getVisibleTree() {
    return document.getElementById((editorAreaId === 'editor-article' ? 'a-' : '') + 'dom-tree');
}

/** Все .dom-tree-node в активном дереве */
function getVisibleTreeNodes() {
    const tree = getVisibleTree();
    return tree ? Array.from(tree.querySelectorAll('.dom-tree-node')) : [];
}

/** Дерево, к которому принадлежит узел (по id префиксу) */
function treeOfRow(row) {
    return row ? row.closest('[id="dom-tree"], [id="a-dom-tree"]') : null;
}

/** Префикс дерева узла ('' или 'a-') */
function prefixOfRow(row) {
    const tree = treeOfRow(row);
    if (!tree) return '';
    return tree.id.startsWith('a-') ? 'a-' : '';
}

/** Переключить активный шаг-редактор (шаги 1-3 взаимоисключающи — двойной quick-assign невозможен) */
function setEditorArea(id) {
    editorAreaId = id;
    activeTree = id === 'editor-article' ? 'a-' : '';
}

// Метаданные полей — единый источник
const FIELD_META = {
    // Поля шага 1 (лента)
    article:     { label: 'Container',   icon: 'fa-layer-group', color: 'purple',  hl: 'article',     required: true },
    title:       { label: 'Title',       icon: 'fa-heading',     color: 'blue',    hl: 'title',       required: true },
    link:        { label: 'Link',        icon: 'fa-link',        color: 'emerald', hl: 'link',        required: true },
    description: { label: 'Description', icon: 'fa-align-left',  color: 'amber',   hl: 'description', required: false },
    date:        { label: 'Date',        icon: 'fa-calendar',    color: 'red',     hl: 'date',        required: false },
    author:      { label: 'Author',      icon: 'fa-user',        color: 'gray',    hl: 'author',      required: false },
    image:       { label: 'Image',       icon: 'fa-image',       color: 'pink',    hl: 'image',       required: false },
    // Поля шага 2 (статья)
    article_container: { label: 'Container', icon: 'fa-layer-group', color: 'purple',  hl: 'article',     required: true },
    article_title:     { label: 'Title',     icon: 'fa-heading',     color: 'blue',    hl: 'title',       required: false },
    article_content:   { label: 'Content',   icon: 'fa-align-left',  color: 'cyan',    hl: 'content',     required: true },
    article_date:      { label: 'Date',      icon: 'fa-calendar',    color: 'red',     hl: 'date',        required: false },
    article_author:    { label: 'Author',    icon: 'fa-user',        color: 'gray',    hl: 'author',      required: false },
};

const LIST_FIELDS = ['article', 'title', 'link', 'description', 'date', 'author', 'image'];
const ARTICLE_FIELDS = ['article_container', 'article_title', 'article_content', 'article_date', 'article_author'];
const REQUIRED_LIST_FIELDS = LIST_FIELDS.filter(f => FIELD_META[f].required);
const REQUIRED_ARTICLE_FIELDS = ARTICLE_FIELDS.filter(f => FIELD_META[f].required);

const HIGHLIGHT_LABELS = {
    article: 'Container', title: 'Title', link: 'Link', description: 'Desc',
    content: 'Content', date: 'Date', author: 'Author', image: 'Image',
};

const HL_COLOR_HEX = {
    article: '#9333ea', title: '#3b82f6', link: '#10b981', description: '#f59e0b',
    content: '#0891b2', date: '#ef4444', author: '#a855f7', image: '#ec4899',
};

// ======================================================================
// Доступ к активному дереву (параметризовано по activeTree)
// ======================================================================
function getTreeEl(idSuffix) {
    return document.getElementById(`${activeTree}${idSuffix}`);
}
