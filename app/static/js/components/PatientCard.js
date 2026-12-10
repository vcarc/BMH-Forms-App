/**
 * PatientCard Component
 * Renders patient card HTML with responsive mobile/desktop layouts
 */

class PatientCard {
    /**
     * Text made safe to write into HTML, in element text and in a quoted attribute.
     * @param {*} value - Patient data (names and emails come from imports and may contain any character)
     * @returns {string}
     */
    static escape(value) {
        return String(value ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
    }

    /**
     * Generate complete patient card HTML
     * @param {Object} patient - Patient data object
     * @returns {string} HTML string for patient card
     */
    static render(patient) {
        const statusBadge = this.getStatusBadge(patient.progress);
        const lastFormSentText = this.getLastFormSentText(patient.last_form_sent);
        
        return `
            <div class="bg-white rounded-xl border border-gray-200 shadow-lg overflow-hidden">
                <div class="bg-gray-50 px-4 sm:px-6 py-4 border-b border-gray-200">
                    ${this.renderMobileLayout(patient, statusBadge, lastFormSentText)}
                    ${this.renderDesktopLayout(patient, statusBadge, lastFormSentText)}
                </div>
                <div class="p-4 sm:p-6">
                    ${this.renderFormResults(patient.form_results)}
                </div>
            </div>
        `;
    }

    /**
     * Render mobile layout for patient card
     */
    static renderMobileLayout(patient, statusBadge, lastFormSentText) {
        return `
            <!-- Mobile Layout -->
            <div class="sm:hidden">
                <div class="flex justify-between items-start">
                    <div class="flex-1 min-w-0 pr-3">
                        <h3 class="text-lg font-medium text-gray-900 truncate">${PatientCard.escape(patient.name)}</h3>
                        <p class="text-sm text-gray-600 truncate">${PatientCard.escape(patient.email)}</p>
                        ${lastFormSentText ? `<p class="text-xs text-gray-500 mt-1">${lastFormSentText}</p>` : ''}
                        <div class="mt-2">
                            <div class="text-sm font-medium text-gray-900">${patient.progress.current}/${patient.progress.total} formulários</div>
                            <div class="text-xs text-gray-500">${statusBadge}</div>
                        </div>
                    </div>
                    <div class="flex-shrink-0">
                        <button data-action="delete-patient" 
                                data-patient-id="${patient.id}" 
                                data-patient-name="${PatientCard.escape(patient.name)}"
                                class="inline-flex items-center px-3 py-1.5 text-xs font-medium text-white bg-red-600 hover:bg-red-700 rounded-md transition-colors duration-200 whitespace-nowrap">
                            Excluir
                        </button>
                    </div>
                </div>
            </div>
        `;
    }

    /**
     * Render desktop layout for patient card
     */
    static renderDesktopLayout(patient, statusBadge, lastFormSentText) {
        return `
            <!-- Desktop Layout -->
            <div class="hidden sm:flex sm:justify-between sm:items-center">
                <div class="flex-1 min-w-0">
                    <h3 class="text-lg font-medium text-gray-900 truncate">${PatientCard.escape(patient.name)}</h3>
                    <p class="text-sm text-gray-600 truncate">${PatientCard.escape(patient.email)}</p>
                    ${lastFormSentText ? `<p class="text-xs text-gray-500 mt-1">${lastFormSentText}</p>` : ''}
                </div>
                <div class="flex items-center sibling-space-x-4 flex-shrink-0">
                    <div class="text-right">
                        <div class="text-sm font-medium text-gray-900">${patient.progress.completed}/${patient.progress.total} formulários</div>
                        <div class="text-xs text-gray-500">${statusBadge}</div>
                    </div>
                    <button data-action="delete-patient" 
                            data-patient-id="${patient.id}" 
                            data-patient-name="${PatientCard.escape(patient.name)}"
                            class="inline-flex items-center px-3 py-1 text-xs font-medium text-white bg-red-600 hover:bg-red-700 rounded-md transition-colors duration-200 h-[26px] whitespace-nowrap">
                        Excluir
                    </button>
                </div>
            </div>
        `;
    }

    /**
     * Generate status badge HTML
     */
    static getStatusBadge(progress) {
        if (progress.is_complete) {
            return '<span class="text-green-600">✓ Completo</span>';
        } else if (progress.current > 0) {
            return '<span class="text-yellow-600">Em andamento</span>';
        } else {
            return '<span class="text-gray-500">Pendente</span>';
        }
    }

    /**
     * Generate last form sent text
     */
    static getLastFormSentText(lastFormSent) {
        return lastFormSent 
            ? `Último envio: <span class="timestamp-local" data-utc="${lastFormSent}" data-format="datetime">${lastFormSent}</span>`
            : '';
    }

    /**
     * Render form results - temporarily using existing HTML until we extract FormResultsList
     */
    static renderFormResults(formResults) {
        // For now, we'll use the generated HTML passed from databaseManager
        // This will be extracted to FormResultsList component in the next step
        if (typeof formResults === 'string') {
            return formResults; // Already generated HTML
        }
        
        // Fallback if direct formResults array is passed
        if (!formResults || formResults.length === 0) {
            return '<p class="text-sm text-gray-500 text-center py-4">Nenhum formulário enviado ainda</p>';
        }
        
        return `<!-- Form results array passed - needs FormResultsList component -->`;
    }
}

// Export for global access
if (typeof window !== 'undefined') {
    window.PatientCard = PatientCard;
}

// Also support module.exports for potential future module use
if (typeof module !== 'undefined' && module.exports) {
    module.exports = PatientCard;
} 