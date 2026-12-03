/* Commercial inline formsets: deletes persist on Save, not before. */
(function () {
  function init() {
    const container = document.getElementById('lines-rows');
    if (!container || container.dataset.initialized === 'yes') return;
    container.dataset.initialized = 'yes';
    document.querySelectorAll('[data-add-formset]').forEach(button => {
      button.addEventListener('click', () => {
        const prefix = button.dataset.addFormset;
        const total = document.querySelector(`[name="${prefix}-TOTAL_FORMS"]`);
        const template = document.getElementById(`${prefix}-empty`);
        if (!total || !template) return;
        const index = Number(total.value);
        if (!Number.isSafeInteger(index) || index >= 100) { alert('Maximum 100 lines.'); return; }
        const fragment = template.content.cloneNode(true);
        fragment.querySelectorAll('[name], [id], [for]').forEach(el => {
          for (const attr of ['name', 'id', 'for']) {
            if (el.hasAttribute(attr)) el.setAttribute(attr, el.getAttribute(attr).replaceAll('__prefix__', String(index)));
          }
        });
        container.appendChild(fragment);
        total.value = String(index + 1);
        container.lastElementChild?.querySelector('input:not([type="hidden"]),select,textarea')?.focus();
      });
    });
    container.addEventListener('click', event => {
      const button = event.target.closest('[data-remove-line]');
      if (!button) return;
      const row = button.closest('[data-line-row]');
      if (!row) return;
      const deleteField = [...row.querySelectorAll('input')].find(el => el.name.endsWith('-DELETE'));
      if (!deleteField) { console.error('DELETE field missing from formset row'); return; }
      deleteField.checked = true;
      row.hidden = true;
      row.setAttribute('aria-hidden', 'true');
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
