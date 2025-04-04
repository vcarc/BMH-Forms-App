class EmailSender {
    constructor(options) {
        this.sendBtn = document.getElementById(options.sendBtnId);
        this.modal = document.getElementById(options.modalId);
        this.closeBtn = document.getElementById(options.closeBtnId);
        this.sendEmailBtn = document.getElementById(options.sendEmailBtnId);
        this.emailInput = document.getElementById(options.emailInputId);
        this.statusEl = document.getElementById(options.statusId);
        this.emailNotice = document.getElementById(options.emailNoticeId);
        this.resultId = this.sendBtn?.getAttribute('data-result-id');
        
        this.countdownInterval = null;
        this.remainingSeconds = 0;
        
        this.initializeEventListeners();
    }
    
    updateEmailNotice() {
        if (!this.emailInput.value) {
            this.emailNotice.textContent = 'Nenhum email registrado para este paciente. Por favor, insira um email.';
            this.emailNotice.classList.add('text-amber-600');
        } else {
            this.emailNotice.textContent = '';
        }
    }
    
    showStatus(message, type) {
        this.statusEl.textContent = message;
        this.statusEl.classList.remove('hidden');
        this.statusEl.className = `mb-4 p-4 rounded-lg ${type === 'error' ? 'bg-red-100 text-red-800' : 'bg-green-100 text-green-800'}`;
    }
    
    updateCountdown() {
        if (this.remainingSeconds <= 0) {
            clearInterval(this.countdownInterval);
            this.countdownInterval = null;
            this.sendEmailBtn.disabled = false;
            this.sendEmailBtn.textContent = 'Enviar';
            return;
        }
        
        const minutes = Math.floor(this.remainingSeconds / 60);
        const seconds = this.remainingSeconds % 60;
        this.sendEmailBtn.textContent = `Enviar novamente em ${minutes}:${seconds < 10 ? '0' : ''}${seconds}`;
        this.remainingSeconds--;
    }
    
    startCountdown(seconds) {
        this.remainingSeconds = seconds;
        this.sendEmailBtn.disabled = true;
        
        if (this.countdownInterval) {
            clearInterval(this.countdownInterval);
        }
        
        this.updateCountdown();
        this.countdownInterval = setInterval(() => this.updateCountdown(), 1000);
    }
    
    resetModal() {
        this.modal.classList.add('hidden');
        this.statusEl.classList.add('hidden');
        this.statusEl.textContent = '';
        this.statusEl.className = 'mb-4 hidden';
    }
    
    async sendEmail() {
        const email = this.emailInput.value.trim();
        const attachPdf = document.getElementById('attachPdfCheckbox').checked;
        
        if (!email) {
            this.showStatus('Por favor, insira um email válido.', 'error');
            return;
        }
        
        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
        if (!emailRegex.test(email)) {
            this.showStatus('Por favor, insira um email válido.', 'error');
            return;
        }
        
        this.sendEmailBtn.disabled = true;
        this.sendEmailBtn.textContent = 'Enviando...';
        
        try {
            const response = await fetch('/send-result-email', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    result_id: this.resultId,
                    email: email,
                    message: '',
                    attach_pdf: attachPdf
                })
            });
            
            const data = await response.json();
            
            if (data.success) {
                this.showStatus('Email enviado com sucesso!', 'success');
                if (data.cooldown) {
                    this.startCountdown(data.cooldown);
                }
            } else if (data.confirm_resend) {
                window.location.href = data.confirm_url;
            } else {
                this.showStatus(data.error || 'Erro ao enviar email.', 'error');
                this.sendEmailBtn.disabled = false;
                this.sendEmailBtn.textContent = 'Enviar';
            }
        } catch (error) {
            this.showStatus('Erro ao enviar email. Por favor, tente novamente.', 'error');
            this.sendEmailBtn.disabled = false;
            this.sendEmailBtn.textContent = 'Enviar';
        }
    }
    
    initializeEventListeners() {
        this.sendBtn?.addEventListener('click', () => {
            this.modal.classList.remove('hidden');
            this.updateEmailNotice();
        });
        
        this.closeBtn?.addEventListener('click', () => this.resetModal());
        
        this.modal?.addEventListener('click', (e) => {
            if (e.target === this.modal) {
                this.resetModal();
            }
        });
        
        this.sendEmailBtn?.addEventListener('click', () => this.sendEmail());
    }
}

// Export for use in other files
window.EmailSender = EmailSender; 