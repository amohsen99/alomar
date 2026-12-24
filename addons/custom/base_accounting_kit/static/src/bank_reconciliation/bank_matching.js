/** @odoo-module **/

// Enterprise-style per-row Expand / Collapse handler for Bank Matching Kanban cards.
// Keeps every bank transaction collapsed to a sleek 1-line row by default, and
// expands/collapses its reconciliation counterpart line when clicking the chevron.
function onBankMatchingToggleClick(ev) {
    const toggleBtn = ev.target.closest(".o_kit_bm_toggle_btn");
    if (!toggleBtn) {
        return;
    }
    ev.preventDefault();
    ev.stopPropagation();

    const record = toggleBtn.closest(".o_kanban_record");
    if (!record) {
        return;
    }
    const expanded = record.classList.toggle("o_kit_bm_expanded");
    toggleBtn.setAttribute("aria-expanded", expanded ? "true" : "false");

    const icon = toggleBtn.querySelector("i");
    if (icon) {
        icon.setAttribute("data-icon", expanded ? "keyboard_arrow_up" : "keyboard_arrow_down");
    }
}

document.addEventListener("click", onBankMatchingToggleClick, true);
