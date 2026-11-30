const form = document.getElementById('ngo-filters');
const query = document.getElementById('ngo-query');
const resultStatus = document.getElementById('ngo-status');
const results = document.getElementById('ngo-results');
const card = document.getElementById('ngo-card');
const sort = document.getElementById('ngo-sort');
const pageSizeControl = document.getElementById('ngo-page-size');
const detail = document.getElementById('ngo-detail');
const detailTitle = document.getElementById('ngo-detail-title');
const resultsTitle = document.getElementById('ngo-results-title');
const pager = document.querySelector('.ngo-pagination');
const pageNumbers = document.getElementById('ngo-page-numbers');
const pageSummary = document.getElementById('ngo-page-summary');
const previous = document.getElementById('ngo-previous');
const next = document.getElementById('ngo-next');
const filterToggle = document.querySelector('.ngo-filter-toggle');
const filterLabel = document.getElementById('ngo-filter-label');
const filterState = document.getElementById('ngo-filter-state');
const collator = new Intl.Collator('ko');
const missing = '정보 미확인';
const regionGroups = [
  ['아시아', ['동아시아', '동남아시아', '남아시아', '서남아시아', '중앙아시아']],
  ['아프리카', ['북아프리카', '중아프리카', '남아프리카']],
  ['유럽', ['동유럽', '서유럽', '북유럽', '남유럽']],
  ['아메리카', ['북아메리카', '중앙아메리카', '남아메리카']],
  ['오세아니아', ['오세아니아']]
];

function setFiltersExpanded(expanded) {
  document.body.classList.toggle('ngo-filters-collapsed', !expanded);
  filterToggle.setAttribute('aria-expanded', String(expanded));
  filterState.textContent = expanded ? '접기' : '펼치기';
}

setFiltersExpanded(false);
filterToggle.hidden = false;
filterToggle.addEventListener('click', () => {
  setFiltersExpanded(filterToggle.getAttribute('aria-expanded') === 'false');
});

function addOptions(entries, key, id) {
  const options = document.querySelector('#' + id + ' .ngo-options');
  const values = [...new Set(entries.flatMap(entry => entry[key]).filter(Boolean))].sort(collator.compare);
  appendOptions(options, key, values);
}

function appendOptions(options, key, values) {
  for (const value of values) {
    const label = document.createElement('label');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.name = key;
    checkbox.value = value;
    label.append(checkbox, value);
    options.append(label);
  }
}

function addRegionGroups(entries) {
  const container = document.querySelector('.ngo-region-groups');
  const available = new Set(entries.flatMap(entry => entry.regions).filter(Boolean));
  const expandByDefault = !window.matchMedia('(max-width: 1024px)').matches;

  function appendGroup(name, regions) {
    if (!regions.length) return;
    const group = document.createElement('details');
    group.open = expandByDefault;
    const summary = document.createElement('summary');
    summary.append(name, document.createElement('span'));
    const options = document.createElement('div');
    options.className = 'ngo-options';
    appendOptions(options, 'regions', regions);
    group.append(summary, options);
    container.append(group);
  }

  for (const [name, regions] of regionGroups) {
    appendGroup(name, regions.filter(region => available.delete(region)));
  }
  appendGroup('기타 권역', [...available].sort(collator.compare));
}

function setLinks(container, entry) {
  for (const link of container.querySelectorAll('[data-link]')) {
    const url = entry[link.dataset.link];
    link.hidden = !url || !/^https?:\/\//i.test(url);
    if (link.hidden) link.removeAttribute('href');
    else link.href = url;
  }
}

function showDetail(entry, opener) {
  detailTitle.textContent = entry.name;
  for (const field of detail.querySelectorAll('[data-detail]')) {
    const key = field.dataset.detail;
    const value = entry[key];
    const fallback = key === 'address' ? '등록 주소 미확인' : missing;
    field.textContent = (Array.isArray(value) ? value.join(', ') : value) || fallback;
  }
  setLinks(detail, entry);
  opener.focus({ preventScroll: true });
  detail.showModal();
  detail.scrollTop = 0;
}

function renderCard(entry) {
  const item = card.content.cloneNode(true);
  item.querySelector('h3').textContent = entry.name;
  for (const field of item.querySelectorAll('[data-field]')) {
    const value = entry[field.dataset.field];
    field.textContent = (Array.isArray(value) ? value.join(', ') : value) || missing;
  }
  const opener = item.querySelector('.ngo-detail-button');
  opener.setAttribute('aria-label', entry.name + ' 상세보기');
  opener.addEventListener('click', () => showDetail(entry, opener));
  setLinks(item, entry);
  return item;
}

async function loadDirectory() {
  const response = await fetch('../data/ngo/directory.json');
  if (!response.ok) throw new Error('NGO directory request failed');
  const entries = await response.json();
  addOptions(entries, 'fields', 'ngo-fields');
  addRegionGroups(entries);
  addOptions(entries, 'office', 'ngo-offices');
  let page = 1;

  function renderResults() {
    const filters = new FormData(form);
    const name = query.value.trim().normalize('NFC').toLocaleLowerCase('ko');
    const fields = filters.getAll('fields');
    const regions = filters.getAll('regions');
    const offices = filters.getAll('office');
    const matches = entries.filter(entry =>
      entry.name.normalize('NFC').toLocaleLowerCase('ko').includes(name) &&
      (!fields.length || fields.some(field => entry.fields.includes(field))) &&
      (!regions.length || regions.some(region => entry.regions.includes(region))) &&
      (!offices.length || offices.includes(entry.office)));
    const direction = sort.value === 'desc' ? -1 : 1;
    matches.sort((a, b) => direction * collator.compare(a.name, b.name));

    const pageSize = Number(pageSizeControl.value);
    const totalPages = Math.max(1, Math.ceil(matches.length / pageSize));
    page = Math.min(page, totalPages);
    const start = (page - 1) * pageSize;
    const end = Math.min(start + pageSize, matches.length);
    results.replaceChildren(...matches.slice(start, end).map(renderCard));
    resultStatus.textContent = matches.length
      ? `총 ${matches.length}개 단체 · ${start + 1}–${end}번째`
      : '조건에 맞는 단체가 없습니다.';

    const appliedCount = fields.length + regions.length + offices.length + Number(Boolean(name));
    filterLabel.textContent = appliedCount ? `필터 설정 (${appliedCount})` : '필터 설정';
    for (const group of form.querySelectorAll('.ngo-region-groups details')) {
      const count = group.querySelectorAll('input:checked').length;
      group.querySelector('summary span').textContent = count ? ` (${count})` : '';
    }
    pager.hidden = totalPages === 1;
    previous.disabled = page === 1;
    next.disabled = page === totalPages;
    pageSummary.textContent = `${page} / ${totalPages} 페이지`;
    pageNumbers.replaceChildren();
    if (totalPages > 1) {
      for (let number = 1; number <= totalPages; number++) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn-detail';
        button.textContent = number;
        button.setAttribute('aria-label', `${number}페이지`);
        if (number === page) button.setAttribute('aria-current', 'page');
        button.addEventListener('click', () => moveToPage(number));
        pageNumbers.append(button);
      }
    }
  }

  function resetPage() {
    page = 1;
    renderResults();
  }

  function moveToPage(target) {
    if (target === page) return;
    page = target;
    renderResults();
    resultsTitle.focus();
  }

  form.addEventListener('input', resetPage);
  form.addEventListener('reset', () => requestAnimationFrame(resetPage));
  sort.addEventListener('change', resetPage);
  pageSizeControl.addEventListener('change', resetPage);
  previous.addEventListener('click', () => moveToPage(page - 1));
  next.addEventListener('click', () => moveToPage(page + 1));
  renderResults();
}

form.addEventListener('submit', event => event.preventDefault());
loadDirectory().catch(() => {
  resultStatus.textContent = '단체 정보를 불러오지 못했습니다. 페이지를 새로고침해 주세요.';
});
