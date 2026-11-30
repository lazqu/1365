const form = document.getElementById('ngo-filters');
const query = document.getElementById('ngo-query');
const resultStatus = document.getElementById('ngo-status');
const results = document.getElementById('ngo-results');
const card = document.getElementById('ngo-card');
const collator = new Intl.Collator('ko');
const missing = '정보 미확인';

function addOptions(entries, key, id) {
  const options = document.querySelector('#' + id + ' .ngo-options');
  const values = [...new Set(entries.flatMap(entry => entry[key]))].sort(collator.compare);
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

function renderCard(entry) {
  const item = card.content.cloneNode(true);
  item.querySelector('h3').textContent = entry.name;
  for (const key of ['fields', 'regions', 'office']) {
    const value = entry[key];
    item.querySelector('[data-field="' + key + '"]').textContent =
      (Array.isArray(value) ? value.join(', ') : value) || missing;
  }
  const details = item.querySelector('details');
  if (entry.introduction) {
    details.hidden = false;
    details.querySelector('p').textContent = entry.introduction;
  }
  for (const link of item.querySelectorAll('[data-link]')) {
    const url = entry[link.dataset.link];
    if (url && /^https?:\/\//i.test(url)) {
      link.href = url;
      link.hidden = false;
    }
  }
  return item;
}

async function loadDirectory() {
  const response = await fetch('../data/ngo/directory.json');
  if (!response.ok) throw new Error('NGO directory request failed');
  const entries = await response.json();
  entries.sort((a, b) => collator.compare(a.name, b.name));
  addOptions(entries, 'fields', 'ngo-fields');
  addOptions(entries, 'regions', 'ngo-regions');

  function renderResults() {
    const filters = new FormData(form);
    const name = query.value.trim().normalize('NFC').toLocaleLowerCase('ko');
    const fields = filters.getAll('fields');
    const regions = filters.getAll('regions');
    const matches = entries.filter(entry =>
      entry.name.normalize('NFC').toLocaleLowerCase('ko').includes(name) &&
      (!fields.length || fields.some(field => entry.fields.includes(field))) &&
      (!regions.length || regions.some(region => entry.regions.includes(region))));
    results.replaceChildren(...matches.map(renderCard));
    resultStatus.textContent = matches.length ? `총 ${matches.length}개 단체` : '조건에 맞는 단체가 없습니다.';
  }

  form.addEventListener('input', renderResults);
  form.addEventListener('reset', () => requestAnimationFrame(renderResults));
  renderResults();
}

form.addEventListener('submit', event => event.preventDefault());
loadDirectory().catch(() => {
  resultStatus.textContent = '단체 정보를 불러오지 못했습니다. 페이지를 새로고침해 주세요.';
});
