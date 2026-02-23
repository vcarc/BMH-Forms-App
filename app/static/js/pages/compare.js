/**
 * Compare page JavaScript (comparativo – selection screen).
 * Same pattern as dashboard.js, cacheManager.js. Uses Dropdown.js only.
 * Wires: form type / patient change → fetch API → repopulate dates dropdown;
 * dates selection → sync hidden form_ids and Compare button; clear dates on form/patient change.
 * Config: data-compare-select, data-api-url, data-max-forms, data-initial-*.
 */
(function() {
    'use strict';

    const SELECTOR_ROOT = '[data-compare-select]';
    const ATTR_API_URL = 'data-api-url';
    const ATTR_MAX_FORMS = 'data-max-forms';
    const ATTR_INITIAL_FORM_NAME = 'data-initial-form-name';
    const ATTR_INITIAL_PATIENT_ID = 'data-initial-patient-id';
    const ATTR_INITIAL_IS_SELF_EVAL = 'data-initial-is-self-eval';

    function getRoot() {
        return document.querySelector(SELECTOR_ROOT);
    }

    function getConfig(root) {
        const maxForms = parseInt(root.getAttribute(ATTR_MAX_FORMS), 10);
        const initialFormName = root.getAttribute(ATTR_INITIAL_FORM_NAME) || '';
        const initialPatientIdRaw = root.getAttribute(ATTR_INITIAL_PATIENT_ID) || '';
        const initialPatientId = initialPatientIdRaw ? parseInt(initialPatientIdRaw, 10) : null;
        const initialIsSelfEval = root.getAttribute(ATTR_INITIAL_IS_SELF_EVAL) === 'true';
        const apiUrl = root.getAttribute(ATTR_API_URL) || '';
        return { maxForms: isNaN(maxForms) ? 4 : maxForms, initialFormName, initialPatientId, initialIsSelfEval, apiUrl };
    }

    function setupFormHandlers(root, config, formPrefix, isSelfEval) {
        const formIdsInput = root.querySelector(`#${formPrefix}-form-ids-input`);
        const formIdsSelect = root.querySelector(`#${formPrefix}-form-ids-select`);
        const compareButton = root.querySelector(`#${formPrefix}-compare-button`);
        const formTypeSelect = root.querySelector(`#${formPrefix}-form-type-select`);
        const selectedFormTypeInput = root.querySelector(`#${formPrefix}-selected-form-type`);
        const datesDropdown = root.querySelector(`#${formPrefix}-dates-dropdown`);
        const datesDropdownOptions = root.querySelector(`#${formPrefix}-dates-dropdown-options`);

        if (!formIdsInput || !formIdsSelect || !compareButton || !formTypeSelect || !datesDropdown || !datesDropdownOptions) return;

        const maxForms = config.maxForms;
        const apiUrl = config.apiUrl;
        let currentPatientId = isSelfEval ? null : config.initialPatientId;
        let currentFormType = (isSelfEval && config.initialIsSelfEval) || (!isSelfEval && !config.initialIsSelfEval) ? (config.initialFormName || null) : null;
        let listenersSetup = false;

        function clearDatesSelection() {
            formIdsInput.value = '';
            compareButton.disabled = true;
            if (formIdsSelect) Array.from(formIdsSelect.options).forEach(opt => { opt.selected = false; });
            const inst = (datesDropdown && datesDropdown.dropdownInstance) || (datesDropdown && window.Dropdown && window.Dropdown.getInstance(datesDropdown));
            if (inst && typeof inst.clear === 'function') inst.clear();
        }

        function updateDatesDropdown() {
            if (!currentFormType) {
                datesDropdownOptions.innerHTML = '<div class="p-2 text-sm text-gray-500 h-[38px] flex items-center cursor-not-allowed">Selecione primeiro o tipo de formulário</div>';
                formIdsSelect.innerHTML = '';
                formIdsInput.value = '';
                compareButton.disabled = true;
                return;
            }
            if (!isSelfEval && !currentPatientId) {
                datesDropdownOptions.innerHTML = '<div class="p-2 text-sm text-gray-500 h-[38px] flex items-center cursor-not-allowed">Selecione primeiro o paciente</div>';
                formIdsSelect.innerHTML = '';
                formIdsInput.value = '';
                compareButton.disabled = true;
                return;
            }

            const url = new URL(apiUrl, window.location.origin);
            url.searchParams.set('form_name', currentFormType);
            if (!isSelfEval && currentPatientId) url.searchParams.set('patient_id', currentPatientId);

            datesDropdownOptions.innerHTML = '<div class="p-2 text-sm text-gray-500 h-[38px] flex items-center">Carregando...</div>';
            formIdsSelect.innerHTML = '';
            formIdsInput.value = '';
            compareButton.disabled = true;

            fetch(url)
                .then(response => response.json())
                .then(data => {
                    const forms = data.forms || [];
                    if (forms.length === 0) {
                        datesDropdownOptions.innerHTML = '<div class="p-2 text-sm text-gray-500 h-[38px] flex items-center cursor-not-allowed">Nenhum formulário encontrado para esta seleção</div>';
                        formIdsSelect.innerHTML = '';
                        formIdsInput.value = '';
                        compareButton.disabled = true;
                        return;
                    }
                    datesDropdownOptions.innerHTML = '';
                    formIdsSelect.innerHTML = '';
                    forms.forEach(f => {
                        const optionDiv = document.createElement('div');
                        optionDiv.className = 'p-2 text-sm hover:bg-gray-100 cursor-pointer h-[38px] flex items-center';
                        optionDiv.setAttribute('data-value', f.id);
                        optionDiv.textContent = f.display_date;
                        datesDropdownOptions.appendChild(optionDiv);
                        const option = document.createElement('option');
                        option.value = f.id;
                        option.textContent = f.display_date;
                        formIdsSelect.appendChild(option);
                    });

                    if (datesDropdown && window.Dropdown) {
                        if (datesDropdown.dropdownInstance) datesDropdown.dropdownInstance.destroy();
                        const container = datesDropdown.querySelector('.dropdown-container');
                        const innerFlex = container && container.querySelector('.flex');
                        const placeholder = innerFlex && innerFlex.querySelector('.text-content');
                        if (innerFlex && placeholder) {
                            innerFlex.innerHTML = '';
                            placeholder.textContent = datesDropdown.getAttribute('data-placeholder') || 'Selecione as datas';
                            placeholder.style.display = 'block';
                            placeholder.classList.add('text-gray-400');
                            placeholder.classList.remove('text-gray-900');
                            innerFlex.appendChild(placeholder);
                        }
                        if (container) container.style.height = '';
                        try {
                            const dropdownInstance = new window.Dropdown(datesDropdown);
                            datesDropdown.dropdownInstance = dropdownInstance;
                            const sel = datesDropdown.querySelector('select');
                            if (sel) sel.style.display = 'none';
                        } catch (err) {
                            console.error('compare: Error initializing dropdown', err);
                        }
                    }
                    formIdsInput.value = '';
                    compareButton.disabled = true;
                })
                .catch(err => {
                    console.error('compare: Error fetching comparable forms', err);
                    datesDropdownOptions.innerHTML = '<div class="p-2 text-sm text-red-500 h-[38px] flex items-center">Erro ao carregar formulários</div>';
                    formIdsSelect.innerHTML = '';
                    formIdsInput.value = '';
                    compareButton.disabled = true;
                });
        }

        function setupDatesDropdownListeners() {
            if (!datesDropdown || listenersSetup) return;
            if (datesDropdown._checkInterval) {
                clearInterval(datesDropdown._checkInterval);
                datesDropdown._checkInterval = null;
            }
            const selectElement = datesDropdown.querySelector('select');
            if (!selectElement) return;

            function updateFormIds(selectedIds = null) {
                let dropdownInstance = datesDropdown.dropdownInstance;
                if (!dropdownInstance && window.Dropdown) {
                    dropdownInstance = window.Dropdown.getInstance(datesDropdown);
                    if (dropdownInstance) datesDropdown.dropdownInstance = dropdownInstance;
                }
                if (!selectedIds) {
                    if (dropdownInstance && dropdownInstance.isMultiSelect()) selectedIds = dropdownInstance.getValue() || [];
                    else if (dropdownInstance) selectedIds = dropdownInstance.getValue() ? [dropdownInstance.getValue()] : [];
                    else selectedIds = Array.from(selectElement.selectedOptions).map(opt => opt.value);
                }
                if (!Array.isArray(selectedIds)) selectedIds = selectedIds ? [selectedIds] : [];
                selectedIds = selectedIds.filter(id => id && String(id).trim() !== '');
                formIdsInput.value = selectedIds.join(',');
                Array.from(formIdsSelect.options).forEach(opt => { opt.selected = selectedIds.includes(opt.value); });
                compareButton.disabled = !(selectedIds.length >= 2 && selectedIds.length <= maxForms);
            }

            selectElement.addEventListener('dropdownUpdated', function(e) {
                updateFormIds(e.detail && e.detail.selectedValues ? e.detail.selectedValues : null);
            });
            selectElement.addEventListener('change', function() {
                let dropdownInstance = datesDropdown.dropdownInstance;
                if (!dropdownInstance && window.Dropdown) {
                    dropdownInstance = window.Dropdown.getInstance(datesDropdown);
                    if (dropdownInstance) datesDropdown.dropdownInstance = dropdownInstance;
                }
                const v = dropdownInstance ? dropdownInstance.getValue() : null;
                updateFormIds(dropdownInstance && dropdownInstance.isMultiSelect() ? (Array.isArray(v) ? v : v ? [v] : []) : (v ? [v] : []));
            });

            const checkInterval = setInterval(function() {
                let dropdownInstance = datesDropdown.dropdownInstance;
                if (!dropdownInstance && window.Dropdown) dropdownInstance = window.Dropdown.getInstance(datesDropdown);
                if (dropdownInstance && dropdownInstance.isMultiSelect()) {
                    const currentValues = (dropdownInstance.getValue() || []).slice().sort().map(String);
                    const inputValues = formIdsInput.value.split(',').filter(id => id.trim()).sort();
                    if (currentValues.length !== inputValues.length || currentValues.some((val, i) => val !== inputValues[i])) {
                        updateFormIds(currentValues);
                    }
                }
            }, 500);
            datesDropdown._checkInterval = checkInterval;
            listenersSetup = true;
        }

        if (!isSelfEval) {
            const patientSelect = root.querySelector(`#${formPrefix}-patient-select`);
            const patientIdInput = root.querySelector(`#${formPrefix}-patient-id-input`);
            if (patientSelect) {
                patientSelect.addEventListener('change', function() {
                    const newPatientId = this.value ? parseInt(this.value, 10) : null;
                    if (newPatientId !== currentPatientId) {
                        currentPatientId = newPatientId;
                        if (patientIdInput) patientIdInput.value = currentPatientId || '';
                        clearDatesSelection();
                    }
                    updateDatesDropdown();
                });
            }
        }

        if (formTypeSelect) {
            selectedFormTypeInput.value = currentFormType || '';
            const formTypeDropdown = formTypeSelect.closest('[data-dropdown="single"]');
            formTypeSelect.addEventListener('change', function() {
                const newFormType = this.value || null;
                if (newFormType !== currentFormType) {
                    currentFormType = newFormType;
                    selectedFormTypeInput.value = currentFormType || '';
                    clearDatesSelection();
                }
                updateDatesDropdown();
            });
            if (formTypeDropdown) {
                const formTypeSelectElement = formTypeDropdown.querySelector('select');
                if (formTypeSelectElement) {
                    formTypeSelectElement.addEventListener('dropdownUpdated', function(e) {
                        const selectedType = (e.detail && e.detail.selectedValue) || formTypeSelect.value || null;
                        if (selectedType !== currentFormType) {
                            currentFormType = selectedType || null;
                            selectedFormTypeInput.value = currentFormType || '';
                            clearDatesSelection();
                        }
                        updateDatesDropdown();
                    });
                }
            }
        }

        setTimeout(setupDatesDropdownListeners, 0);
        if (currentFormType && (isSelfEval || currentPatientId)) updateDatesDropdown();
    }

    function onPageshow(ev) {
        const path = window.location.pathname || '';
        const isSelectionPage = path === '/comparativo' || path === '/comparativo/' || path.endsWith('/comparativo');
        let referrerPath = '';
        try {
            const ref = document.referrer || '';
            referrerPath = ref ? new URL(ref).pathname : '';
        } catch (e) {}
        const cameFromCompareView = referrerPath.indexOf('/comparativo/') === 0 && referrerPath.length > '/comparativo/'.length;
        if (isSelectionPage && (ev.persisted || cameFromCompareView)) {
            window.location.replace((path.replace(/\/?$/, '') || '/comparativo'));
        }
    }

    function init() {
        const root = getRoot();
        if (!root) return;
        const config = getConfig(root);
        if (!config.apiUrl) {
            (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn('compare: data-api-url missing');
            return;
        }
        window.addEventListener('pageshow', onPageshow);
        if (window.TabToggle) window.TabToggle.initializeAll();
        setupFormHandlers(root, config, 'self-eval', true);
        setupFormHandlers(root, config, 'patients', false);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
