// CategoryBarChart Component for Form2
// Accepts rootElement (DOM node that contains #category-chart) or containerId (string) for backward compat
class CategoryBarChart {
    constructor(containerOrRoot, categoryData, config = null, isPrintMode = false) {
        this.categoryData = categoryData; // Object with category scores
        this.config = config; // Backend configuration
        this.maxScore = config?.max_score || 15; // Maximum score per category (3 questions * 5 points)
        this.animationTriggered = false; // Track if animation has been triggered
        this.isPrintMode = isPrintMode; // Whether we're in print mode (PDF generation)
        this._resolveRoot(containerOrRoot);
        if (!this.container) return;
        this.init();
    }

    _resolveRoot(containerOrRoot) {
        if (typeof containerOrRoot === 'string') {
            const el = document.getElementById(containerOrRoot);
            if (!el) {
                console.error('Container not found:', containerOrRoot);
                this.container = null;
                return;
            }
            this.container = el;
        } else {
            this.container = containerOrRoot.querySelector('[id^="category-chart-"]') || containerOrRoot.querySelector('#category-chart') || (containerOrRoot.id && containerOrRoot.id.startsWith('category-chart') ? containerOrRoot : null) || containerOrRoot;
        }
    }

    init() {
        this.container.innerHTML = this.generateHTML();
        
        if (this.isPrintMode) {
            // In print mode (PDF generation), animate immediately
            this.animationTriggered = true;
            this.animateBars();
        } else {
            // Normal web mode, use intersection observer
            this.setupIntersectionObserver();
        }
        
        this.makeResponsive();
    }

    generateHTML() {
        // Use backend configuration if available, otherwise fallback to hardcoded values
        let categories;
        if (this.config && this.config.categories) {
            categories = Object.entries(this.config.categories).map(([key, config]) => ({
                key: key,
                name: config.label,
                color: config.color,
                description: config.description
            }));
            
            // Order categories according to backend configuration
            if (this.config.data_order) {
                const orderedCategories = [];
                this.config.data_order.forEach(key => {
                    const category = categories.find(cat => cat.key === key);
                    if (category) {
                        orderedCategories.push(category);
                    }
                });
                categories = orderedCategories;
            }
        } else {
            // Fallback to hardcoded values
            categories = [
                { key: 'ambiente_fisico', name: 'Ambiente Físico', color: '#ef4444', description: 'Segurança, organização e contato com a natureza' },
                { key: 'nutricao_estilo_vida', name: 'Nutrição e Estilo de Vida', color: '#f59e0b', description: 'Alimentação equilibrada, peso saudável e energia no dia a dia' },
                { key: 'bem_estar_mental_emocional', name: 'Bem-Estar Mental e Emocional', color: '#eab308', description: 'Humor, equilíbrio e como você lida com o estresse' },
                { key: 'realizacao_proposito', name: 'Realização e Propósito', color: '#3b82f6', description: 'Sentido de vida, metas claras e apoio das pessoas próximas' },
                { key: 'atividade_fisica_fitness', name: 'Atividade Física e Fitness', color: '#10b981', description: 'Exercício, disposição e satisfação com o corpo' },
                { key: 'sono_repouso', name: 'Sono e Repouso', color: '#8b5cf6', description: 'Dormir bem, descansar e recuperar as energias' }
            ];
        }

        return `
            <div class="category-bar-chart-container">
                <div class="category-bars">
                    ${categories.map(category => {
                        const score = this.categoryData[category.key] || 0;
                        const percentage = (score / this.maxScore) * 100;
                        return `
                            <div class="category-bar-item">
                                <div class="category-label">
                                    <span class="category-name">${category.name}</span>
                                    <span class="category-score">${score}/${this.maxScore}</span>
                                </div>
                                <div class="category-description">${category.description}</div>
                                <div class="bar-container">
                                    <div class="bar-background"></div>
                                    <div class="bar-fill" 
                                         style="width: ${this.isPrintMode ? percentage : 0}%; background-color: ${category.color}; transition: none;"
                                         data-target-width="${percentage}%">
                                    </div>
                                </div>
                            </div>
                        `;
                    }).join('')}
                </div>
            </div>
        `;
    }

    setupIntersectionObserver() {
        if (!this.container) return;

        const observer = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) {
                    // Chart is now visible, trigger animation
                    this.animationTriggered = true;
                    this.animateBars();
                    // Stop observing once animation is triggered
                    observer.unobserve(entry.target);
                }
            });
        }, {
            threshold: 0.3, // Trigger when 30% of the chart is visible
            rootMargin: '0px 0px -50px 0px' // Start animation slightly before fully visible
        });

        observer.observe(this.container);
    }

    animateBars() {
        // Animate each bar fill (scoped to container)
        const barFills = this.container.querySelectorAll('.bar-fill');
        barFills.forEach((bar, index) => {
            const targetWidth = bar.dataset.targetWidth;
            setTimeout(() => {
                bar.style.transition = 'width 1.2s ease-out';
                bar.style.width = targetWidth;
            }, index * 150); // Staggered animation
        });
    }

    makeResponsive() {
        // Add responsive behavior (scoped to container)
        const chartContainer = this.container.querySelector('.category-bar-chart-container') || this.container;
        if (!chartContainer) return;

        const resizeObserver = new ResizeObserver(() => {
            // Only recalculate if animation has already been triggered
            if (this.animationTriggered) {
                this.animateBars();
            }
        });
        
        resizeObserver.observe(chartContainer);
    }
}

// Export for local use in form2 results
export default CategoryBarChart;
