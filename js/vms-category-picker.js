class ActivityFieldDialog {
  constructor(dialog) {
    this.dialog = dialog;
    this.title = dialog.querySelector('h2');
    this.menu = dialog.querySelector('#activityFieldOptions');
    this.closeButton = dialog.querySelector('#activityFieldClose');
    this.mobile = window.matchMedia('(max-width: 1024px)');
    this.trigger = null;
    this.closeButton.addEventListener('click', () => this.close(true));
    dialog.addEventListener('cancel', event => {
      event.preventDefault();
      this.close(true);
    });
    dialog.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        this.close(true);
      }
    });
    document.addEventListener('click', event => {
      const path = event.composedPath();
      if (!this.trigger || path.includes(this.trigger)) return;
      if (event.target === dialog) {
        const bounds = dialog.getBoundingClientRect();
        if (event.clientX >= bounds.left && event.clientX <= bounds.right
            && event.clientY >= bounds.top && event.clientY <= bounds.bottom) return;
      } else if (path.includes(dialog)) {
        return;
      }
      this.close(this.mobile.matches);
    });
    dialog.addEventListener('focusout', event => {
      if (!this.mobile.matches && event.relatedTarget
          && !dialog.contains(event.relatedTarget) && event.relatedTarget !== this.trigger) {
        this.close();
      }
    });
    this.mobile.addEventListener('change', () => this.close(true));
    const reposition = event => {
      if (event.target instanceof Node && dialog.contains(event.target)) return;
      if (!this.trigger || this.mobile.matches || this.positionFrame) return;
      this.positionFrame = requestAnimationFrame(() => {
        this.positionFrame = null;
        this.position();
      });
    };
    window.addEventListener('resize', reposition);
    window.addEventListener('scroll', reposition, { capture: true, passive: true });
    window.visualViewport?.addEventListener('resize', reposition);
    window.visualViewport?.addEventListener('scroll', reposition);
  }

  open(trigger, title, render) {
    if (this.trigger === trigger) {
      this.close(true);
      return;
    }
    this.close();
    this.trigger = trigger;
    this.title.textContent = title;
    this.clearOptions();
    render();
    trigger.setAttribute('aria-expanded', 'true');
    if (this.mobile.matches) {
      this.dialog.showModal();
    } else {
      this.dialog.show();
      this.position();
    }
    this.closeButton.focus({ preventScroll: true });
  }

  close(returnFocus = false) {
    if (!this.trigger) return;
    const trigger = this.trigger;
    this.trigger = null;
    trigger.setAttribute('aria-expanded', 'false');
    this.dialog.close();
    this.dialog.removeAttribute('style');
    if (returnFocus) trigger.focus({ preventScroll: true });
  }

  position() {
    if (!this.trigger || !this.dialog.open || this.mobile.matches) return;
    const anchor = this.trigger.getBoundingClientRect();
    const viewport = window.visualViewport;
    const gutter = 12;
    const gap = 8;
    const leftEdge = (viewport?.offsetLeft ?? 0) + gutter;
    const rightEdge = leftEdge + (viewport?.width ?? document.documentElement.clientWidth) - gutter * 2;
    const topEdge = (viewport?.offsetTop ?? 0) + gutter;
    const bottomEdge = topEdge + (viewport?.height ?? document.documentElement.clientHeight) - gutter * 2;
    if (anchor.bottom <= topEdge || anchor.top >= bottomEdge || !anchor.width) {
      this.close();
      return;
    }
    const rightSpace = rightEdge - anchor.right - gap;
    const aboveSpace = anchor.top - topEdge - gap;
    const belowSpace = bottomEdge - anchor.bottom - gap;
    const side = rightSpace >= 224;
    const above = !side && (aboveSpace >= 200 || aboveSpace >= belowSpace);
    const maxHeight = Math.min(400, side ? bottomEdge - topEdge : above ? aboveSpace : belowSpace);
    const width = Math.min(304, side ? rightSpace : rightEdge - leftEdge);
    const left = side ? anchor.right + gap : Math.max(leftEdge, Math.min(anchor.left, rightEdge - width));
    this.dialog.style.width = `${width}px`;
    this.dialog.style.maxHeight = `${maxHeight}px`;
    this.dialog.style.left = `${left}px`;
    const height = this.dialog.offsetHeight;
    const top = side
      ? (anchor.top + height <= bottomEdge ? anchor.top : Math.min(anchor.bottom, bottomEdge) - height)
      : above ? anchor.top - gap - height : anchor.bottom + gap;
    this.dialog.style.top = `${Math.max(topEdge, top)}px`;
  }

  clearOptions() {
    this.menu.replaceChildren();
    this.menu.scrollTop = 0;
  }

  addOption(label, action, { current = false, next = false } = {}) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'activity-field-option';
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
}

class VmsCategoryPicker {
  constructor(trigger, dialog, onChange) {
    this.trigger = trigger;
    this.caption = trigger.querySelector('.activity-field-caption');
    this.dialog = dialog;
    this.onChange = onChange;
    this.groupNames = new Map();
    this.candidatesBySubcategory = {};
    this.options = new Map();
    this.restore('', '');

    this.trigger.addEventListener('click', () => {
      this.dialog.open(this.trigger, document.getElementById('vmsCategoryLabel').textContent, () => this.render());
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
    if (this.dialog.trigger === this.trigger) this.render();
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

  select(majorCode = '', subcategory = '') {
    this.restore(majorCode, subcategory);
    this.dialog.close(true);
    this.onChange();
  }

  render(majorCode = '', focusCode = '') {
    this.dialog.clearOptions();
    if (!majorCode) {
      this.dialog.addOption('전체 분야', () => this.select(), { current: !this.active });
      for (const [code, name] of this.groupNames) {
        if (!this.options.has(code)) continue;
        const button = this.dialog.addOption(name, () => this.render(code), {
          current: this.displayMajorCode === code, next: true,
        });
        if (focusCode === code) button.focus({ preventScroll: true });
      }
      this.dialog.position();
      return;
    }
    const major = this.groupNames.get(majorCode);
    const back = this.dialog.addOption('‹ 분야 목록', () => this.render('', majorCode));
    back.classList.add('activity-field-back');
    this.dialog.addOption(`${major} 전체`, () => this.select(majorCode), {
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
      this.dialog.addOption(labelCounts.get(label) === 1 ? label : sub, () => this.select(majorCode, sub), {
        current: this.displayMajorCode === majorCode && this.subcategory === sub,
      });
    }
    this.dialog.position();
    back.focus({ preventScroll: true });
  }
}
