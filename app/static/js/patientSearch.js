/**
 * Patient search dropdown functionality
 * Implements a searchable dropdown for patient selection with debounce
 */

function initPatientSearchDropdown(options = {}) {
    const config = {
        searchInputId: 'patient-search',
        patientSelectId: 'patient-select',
        dropdownId: 'patient-dropdown',
        minChars: 2, // Minimum characters before showing results
        debounceTime: 300, // Debounce time in milliseconds
        ...options
    };

    const searchInput = document.getElementById(config.searchInputId);
    const patientSelect = document.getElementById(config.patientSelectId);
    const patientDropdown = document.getElementById(config.dropdownId);
    let selectedPatient = null;
    let debounceTimer = null;
    
    // Create initial dropdown options
    function populateDropdown(filter = '') {
        patientDropdown.innerHTML = '';
        let matchFound = false;
        
        // If filter is empty or less than minChars, only show the prompt
        if (filter === '' || filter.length < config.minChars) {
            const div = document.createElement('div');
            div.className = 'p-2 text-sm text-gray-500 text-center';
            if (filter === '') {
                div.textContent = 'Digite para pesquisar pacientes...';
            } else {
                div.textContent = `Digite pelo menos ${config.minChars} caracteres...`;
            }
            patientDropdown.appendChild(div);
            return;
        }
        
        // Only search for matches if we have enough characters
        Array.from(patientSelect.options).forEach(option => {
            if (option.value === '') return; // Skip the placeholder option
            
            const patientName = option.text.toLowerCase();
            const patientNameAttr = option.getAttribute('data-name') ? option.getAttribute('data-name').toLowerCase() : '';
            const patientId = option.value.toLowerCase();
            
            // Check if the patient name, data-name attribute, or ID contains the filter text
            if (patientName.includes(filter) || patientNameAttr.includes(filter) || patientId.includes(filter)) {
                matchFound = true;
                const div = document.createElement('div');
                div.className = 'p-2 text-sm hover:bg-gray-100 cursor-pointer h-[38px] flex items-center';
                div.textContent = option.text;
                div.setAttribute('data-value', option.value);
                
                div.addEventListener('click', (e) => {
                    e.stopPropagation();
                    selectPatient(option.value, option.text);
                    patientDropdown.classList.add('hidden');
                });
                
                patientDropdown.appendChild(div);
            }
        });
        
        // Show "No results found" if no matches
        if (!matchFound) {
            const div = document.createElement('div');
            div.className = 'p-2 text-sm text-gray-500 text-center';
            div.textContent = 'Nenhum paciente encontrado';
            patientDropdown.appendChild(div);
        }
    }
    
    // Select a patient
    function selectPatient(value, text) {
        patientSelect.value = value;
        searchInput.value = text;
        selectedPatient = { value, text };
        
        // Dispatch change event on select element to trigger any listeners
        const changeEvent = new Event('change', { bubbles: true });
        patientSelect.dispatchEvent(changeEvent);
    }
    
    // Debounced search function
    function debouncedSearch() {
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => {
            const filter = searchInput.value.toLowerCase();
            populateDropdown(filter);
            patientDropdown.classList.remove('hidden');
        }, config.debounceTime);
    }
    
    // Show dropdown when focusing on the search input
    searchInput.addEventListener('focus', () => {
        // Don't show dropdown on initial focus
        patientDropdown.classList.add('hidden');
    });
    
    // Filter options as user types
    searchInput.addEventListener('input', () => {
        selectedPatient = null;
        const filter = searchInput.value.toLowerCase();
        
        // Only show dropdown if there's input
        if (filter.length > 0) {
            debouncedSearch();
        } else {
            patientDropdown.classList.add('hidden');
        }
    });
    
    // Handle clicking outside to close the dropdown
    document.addEventListener('click', (e) => {
        if (e.target !== searchInput && e.target !== patientDropdown) {
            patientDropdown.classList.add('hidden');
            
            // Reset to selected value or clear if nothing selected
            if (selectedPatient) {
                searchInput.value = selectedPatient.text;
            } else if (patientSelect.value) {
                const selectedOption = patientSelect.options[patientSelect.selectedIndex];
                searchInput.value = selectedOption.text;
                selectedPatient = { value: selectedOption.value, text: selectedOption.text };
            } else {
                searchInput.value = '';
            }
        }
    });
    
    // Initialize with empty filter and hidden dropdown
    populateDropdown('');
    patientDropdown.classList.add('hidden');
    
    // If there's a pre-selected value, show it in the search input
    if (patientSelect.value) {
        const selectedOption = patientSelect.options[patientSelect.selectedIndex];
        searchInput.value = selectedOption.text;
        selectedPatient = { value: selectedOption.value, text: selectedOption.text };
    }
}