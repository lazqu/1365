class VmsCategoryPicker {
  constructor(root, onChange) {
    this.root = root;
    this.trigger = root.querySelector('summary');
    this.caption = root.querySelector('.vms-category-caption');
    this.menu = root.querySelector('.vms-category-menu');
    this.onChange = onChange;
    this.groupNames = new Map();
    this.candidatesBySubcategory = {};
    this.options = new Map();
    this.restore('', '');

    this.trigger.addEventListener('click', () => {
      if (!this.root.open) this.render();
    });
    this.root.addEventListener('toggle', () => {
      this.trigger.setAttribute('aria-expanded', String(this.root.open));
    });
    this.root.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || !this.root.open) return;
      event.preventDefault();
      event.stopPropagation();
      this.close(true);
    });
    document.addEventListener('click', event => {
      if (this.root.open && !event.composedPath().includes(this.root)) this.close();
    });
  }

  restore(majorCode, subcategory) {
    this.majorCode = typeof majorCode === 'string' && /^\d{2}$/.test(majorCode) ? majorCode : '';
    this.subcategory = typeof subcategory === 'string' ? subcategory : '';
    this.updateCaption();
  }

  setData(taxonomy, items) {
    this.groupNames = new Map((taxonomy?.groups || []).map(({ code, name }) => [code, name]));
    this.candidatesBySubcategory = taxonomy?.bySubcategory || {};
    this.options.clear();
    for (const item of items) {
      for (const code of this.candidatesFor(item)) {
        if (!this.options.has(code)) this.options.set(code, new Set());
        if (item.vmsCategory) this.options.get(code).add(item.vmsCategory);
      }
    }
    this.updateCaption();
    if (this.root.open) this.render();
  }

  candidatesFor(item) {
    if (this.groupNames.has(item.vmsMajorCategory)) return [item.vmsMajorCategory];
    if (!Object.hasOwn(this.candidatesBySubcategory, item.vmsCategory)) return [];
    return this.candidatesBySubcategory[item.vmsCategory];
  }

  get active() {
    return Boolean(this.majorCode || this.subcategory);
  }

  matches(item) {
    return (!this.subcategory || item.vmsCategory === this.subcategory)
      && (!this.majorCode || this.candidatesFor(item).includes(this.majorCode));
  }

  shortLabel(subcategory) {
    return subcategory.replace(/\s*\(.+\)$/, '').trim() || subcategory;
  }

  get label() {
    const major = this.groupNames.get(this.displayMajorCode);
    const sub = this.shortLabel(this.subcategory);
    if (major) return sub ? `${major} › ${sub}` : `${major} 전체`;
    if (sub && this.candidatesBySubcategory[this.subcategory]?.length > 1) return `${sub} · 모든 대분류`;
    return sub || '전체 분야';
  }

  get displayMajorCode() {
    const candidates = this.candidatesBySubcategory[this.subcategory];
    return this.majorCode || (candidates?.length === 1 ? candidates[0] : '');
  }

  itemLabel(item, full = false) {
    const sub = item.vmsCategory;
    if (!sub) return '미제공';
    const label = full ? sub : this.shortLabel(sub);
    const candidates = this.candidatesFor(item);
    if (candidates.length === 1) return `${this.groupNames.get(candidates[0])} › ${label}`;
    return `${label} · 대분류 미확인`;
  }

  updateCaption() {
    this.caption.textContent = this.label;
  }

  close(returnFocus = false) {
    this.root.open = false;
    this.trigger.setAttribute('aria-expanded', 'false');
    if (returnFocus) this.trigger.focus();
  }

  select(majorCode = '', subcategory = '') {
    this.restore(majorCode, subcategory);
    this.close(true);
    this.onChange();
  }

  addOption(label, action, { current = false, next = false } = {}) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'vms-category-option';
    button.textContent = label;
    if (current) button.setAttribute('aria-current', 'true');
    if (next) {
      const arrow = document.createElement('span');
      arrow.setAttribute('aria-hidden', 'true');
      arrow.textContent = '›';
      button.append(arrow);
    }
    button.addEventListener('click', action);
    this.menu.append(button);
    return button;
  }

  render(majorCode = '', focusCode = '') {
    this.menu.replaceChildren();
    if (!majorCode) {
      this.addOption('전체 분야', () => this.select(), { current: !this.active });
      for (const [code, name] of this.groupNames) {
        if (!this.options.has(code)) continue;
        const button = this.addOption(name, () => this.render(code), {
          current: this.displayMajorCode === code, next: true,
        });
        if (focusCode === code) button.focus();
      }
      return;
    }
    const major = this.groupNames.get(majorCode);
    const back = this.addOption('‹ 분야 목록', () => this.render('', majorCode));
    back.classList.add('vms-category-back');
    this.addOption(`${major} 전체`, () => this.select(majorCode), {
      current: this.majorCode === majorCode && !this.subcategory,
    });
    const choices = [...this.options.get(majorCode)]
      .sort((a, b) => this.shortLabel(a).localeCompare(this.shortLabel(b), 'ko'));
    const labelCounts = new Map();
    for (const sub of choices) {
      const label = this.shortLabel(sub);
      labelCounts.set(label, (labelCounts.get(label) || 0) + 1);
    }
    for (const sub of choices) {
      const label = this.shortLabel(sub);
      this.addOption(labelCounts.get(label) === 1 ? label : sub, () => this.select(majorCode, sub), {
        current: this.displayMajorCode === majorCode && this.subcategory === sub,
      });
    }
    back.focus();
  }
}
