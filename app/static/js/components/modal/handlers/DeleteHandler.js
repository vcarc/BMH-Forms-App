// DeleteHandler.js - Business logic for delete operations

// Delete handler - business logic wrapper
export function handleDelete(action, data, modal) {
    const {
        deleteId,
        patientName,
        formName,
        formIds,
        isSelfEvaluation,
        title,
        description,
        onConfirm: customOnConfirm
    } = data;
    
    // Business logic: Build description if not provided
    let finalDescription = description;
    if (!finalDescription) {
        if (action === 'delete-batch') {
            const date = formName?.replace('Avaliações canceladas de ', '').replace('Formulários cancelados de ', '') || '';
            finalDescription = `Excluir os formulários cancelados de ${patientName || ''} do dia ${date}?`;
        } else {
            finalDescription = `Excluir os resultados de ${patientName || ''}`;
            if (formName) {
                finalDescription += ` referentes ao formulário ${formName}`;
            }
            finalDescription += '?';
        }
    }
    
    // Business logic: Determine URL for form submission
    let deleteUrl = null;
    if (isSelfEvaluation === 'true') {
        deleteUrl = window.selfEvalDeleteUrl || '/paciente-zero/delete';
    } else if (window.deleteResultUrl) {
        deleteUrl = window.deleteResultUrl.replace('SHORT_ID_PLACEHOLDER', deleteId || '');
    }
    
    // Business logic: Build form submission handler
    const onSubmit = (!customOnConfirm && deleteUrl) ? () => {
        const form = document.createElement('form');
        form.method = 'POST';
        form.action = deleteUrl;

        const csrfInput = document.createElement('input');
        csrfInput.type = 'hidden';
        csrfInput.name = 'csrf_token';
        csrfInput.value = document.querySelector('meta[name="csrf-token"]').content;
        form.appendChild(csrfInput);
        
        if (isSelfEvaluation === 'true' && deleteId) {
            const shortIdInput = document.createElement('input');
            shortIdInput.type = 'hidden';
            shortIdInput.name = 'short_id';
            shortIdInput.value = deleteId;
            form.appendChild(shortIdInput);
        }
        
        if (formIds) {
            const formIdsInput = document.createElement('input');
            formIdsInput.type = 'hidden';
            formIdsInput.name = 'formIds';
            formIdsInput.value = formIds;
            form.appendChild(formIdsInput);
        }
        
        document.body.appendChild(form);
        form.submit();
    } : customOnConfirm;
    
    // Call modal.show() directly with delete-specific configuration
    modal.show({
        title: title || 'Excluir Resultado',
        description: finalDescription,
        confirmText: 'Confirmar Exclusão',
        confirmClass: 'px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-lg text-sm',
        iconType: 'warning',
        iconColor: 'red',
        warningText: `
            <p class="text-yellow-800 font-medium">Esta operação não pode ser desfeita.</p>
            <p class="text-yellow-800 mt-1">Uma vez excluídos, esses resultados não poderão ser recuperados.</p>
        `,
        warningColor: 'red',
        showInput: true,
        inputText: 'CONFIRMAR',
        inputId: 'delete-confirmation-input',
        onConfirm: onSubmit
    });
}

// Backward compatibility exports
export async function showDeleteModal(config = {}) {
    const { modal } = await import('../Modal.js');
    handleDelete('delete', {
        title: config.title,
        description: config.description,
        onConfirm: config.onConfirm
    }, modal);
}



