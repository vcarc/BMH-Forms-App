# app/forms/form3/questions.py

# Form content
TITLE_TEXT = "Rastreamento Metabólico"

INTRODUCTION_TEXT = """
<p class="mb-2 text-justify">Bem-vindo(a) à avaliação: Rastreamento Metabólico.</p>

<p class="mb-2 text-justify">Avalie cada sintoma seu baseado na Escala de Pontos abaixo, considerando os últimos 30 dias.</p>

<p class="mb-2 text-justify">Para cada pergunta, observe a categoria do sintoma indicada acima da questão e selecione a opção que melhor descreve a frequência e intensidade do sintoma.</p>

<div class="mt-4 mb-4 p-4 bg-white/60 backdrop-blur-sm rounded-xl border border-gray-200 shadow-sm">
    <p class="text-base font-medium text-[#333333] mb-3">Escala de Pontos:</p>
    <div class="text-sm text-[#333333] space-y-2">
        <p>0 - Nunca ou quase nunca teve o sintoma;</p>
        <p>1 - Ocasionalmente teve, efeito não foi severo;</p>
        <p>2 - Ocasionalmente teve, efeito foi severo;</p>
        <p>3 - Frequentemente teve, efeito não foi severo;</p>
        <p>4 - Frequentemente teve, efeito foi severo.</p>
    </div>
</div>
"""

# Category definitions with their colors and scoring weights
CATEGORIES = {
    "Cabeça": {
        "color": "rgb(120, 150, 160)",  # Brighter blue grey
        "background": "#e0e7f0",  # Light blue grey background
        "weight": 1.0,
        "description": "Sintomas relacionados à cabeça"
    },
    "Olhos": {
        "color": "rgb(95, 160, 200)",  # Brighter blue
        "background": "#d1e7ff",  # Light blue background
        "weight": 1.0,
        "description": "Sintomas relacionados aos olhos"
    },
    "Ouvidos": {
        "color": "rgb(220, 130, 45)",  # Brighter orange
        "background": "#ffe4d1",  # Light orange background
        "weight": 1.0,
        "description": "Sintomas relacionados aos ouvidos"
    },
    "Nariz": {
        "color": "rgb(180, 120, 220)",  # Brighter purple
        "background": "#f0e6ff",  # Light purple background
        "weight": 1.0,
        "description": "Sintomas relacionados ao nariz"
    },
    "Boca / Garganta": {
        "color": "rgb(200, 140, 160)",  # Brighter pink
        "background": "#ffe0e6",  # Light pink background
        "weight": 1.0,
        "description": "Sintomas relacionados à boca e garganta"
    },
    "Pele": {
        "color": "rgb(190, 140, 120)",  # Brighter beige
        "background": "#f5e6d9",  # Light beige background
        "weight": 1.0,
        "description": "Sintomas relacionados à pele"
    },
    "Coração": {
        "color": "rgb(200, 45, 45)",  # Brighter red
        "background": "#ffd1d1",  # Light red background
        "weight": 1.2,
        "description": "Sintomas relacionados ao coração"
    },
    "Pulmões": {
        "color": "rgb(105, 180, 180)",  # Brighter teal
        "background": "#d1f0f0",  # Light teal background
        "weight": 1.2,
        "description": "Sintomas relacionados aos pulmões"
    },
    "Trato Digestivo": {
        "color": "rgb(125, 170, 100)",  # Brighter green (same)
        "background": "#e0f0d1",  # Light green background
        "weight": 1.2,
        "description": "Sintomas relacionados ao trato digestivo"
    },
    "Articulações / Músculos": {
        "color": "rgb(150, 105, 230)",  # Brighter purple
        "background": "#e6d1ff",  # Light purple background
        "weight": 1.0,
        "description": "Sintomas relacionados a articulações e músculos"
    },
    "Energia / Atividade": {
        "color": "rgb(220, 175, 45)",  # Brighter yellow
        "background": "#fff4d1",  # Light yellow background
        "weight": 1.1,
        "description": "Sintomas relacionados à energia e atividade"
    },
    "Mente": {
        "color": "rgb(105, 155, 210)",  # Brighter blue
        "background": "#d1e7ff",  # Light blue background
        "weight": 1.3,
        "description": "Sintomas relacionados à mente"
    },
    "Emoções": {
        "color": "rgb(205, 105, 150)",  # Brighter pink
        "background": "#ffd1e6",  # Light pink background
        "weight": 1.3,
        "description": "Sintomas relacionados às emoções"
    },
    "Outros": {
        "color": "rgb(175, 155, 135)",  # Brighter brown (same)
        "background": "#f0e6d1",  # Light brown background
        "weight": 1.0,
        "description": "Outros sintomas"
    }
}

# Questions with their categories
QUESTIONS = [
    {"category": "Cabeça", "text": "Dor de cabeça"},
    {"category": "Cabeça", "text": "Sensação de desmaio"},
    {"category": "Cabeça", "text": "Tonturas"},
    {"category": "Cabeça", "text": "Insônia"},
    {"category": "Olhos", "text": "Lacrimejantes ou coçando"},
    {"category": "Olhos", "text": "Inchados, vermelhos ou com cílios colando"},
    {"category": "Olhos", "text": "Bolsas ou olheiras abaixo dos olhos"},
    {"category": "Olhos", "text": "Visão borrada ou em túnel"},
    {"category": "Ouvidos", "text": "Coceira"},
    {"category": "Ouvidos", "text": "Dores de ouvido, infecções auditivas"},
    {"category": "Ouvidos", "text": "Retirada de fluido purulento do ouvido"},
    {"category": "Ouvidos", "text": "Zunido, perda da audição"},
    {"category": "Nariz", "text": "Entupido"},
    {"category": "Nariz", "text": "Problemas de Seios Nasais (Sinusite)"},
    {"category": "Nariz", "text": "Corrimento nasal, espirros, lacrimejamento e coceira dos olhos (todos juntos)"},
    {"category": "Nariz", "text": "Ataques de espirros"},
    {"category": "Nariz", "text": "Excessiva formação de muco"},
    {"category": "Boca / Garganta", "text": "Tosse crônica"},
    {"category": "Boca / Garganta", "text": "Frequente necessidade de limpar a garganta"},
    {"category": "Boca / Garganta", "text": "Dor de garganta, rouquidão ou perda da voz"},
    {"category": "Boca / Garganta", "text": "Língua, gengivas ou lábios inchados/descoloridos"},
    {"category": "Boca / Garganta", "text": "Aftas"},
    {"category": "Pele", "text": "Acne"},
    {"category": "Pele", "text": "Feridas que coçam, erupções ou pele seca"},
    {"category": "Pele", "text": "Perda de cabelo"},
    {"category": "Pele", "text": "Vermelhidão, calorões"},
    {"category": "Pele", "text": "Suor excessivo"},
    {"category": "Coração", "text": "Batidas irregulares ou falhando"},
    {"category": "Coração", "text": "Batidas rápidas demais"},
    {"category": "Coração", "text": "Dor no peito"},
    {"category": "Pulmões", "text": "Congestão no peito"},
    {"category": "Pulmões", "text": "Asma, bronquite"},
    {"category": "Pulmões", "text": "Pouco fôlego"},
    {"category": "Pulmões", "text": "Dificuldade para respirar"},
    {"category": "Trato Digestivo", "text": "Náuseas, vômito"},
    {"category": "Trato Digestivo", "text": "Diarreia"},
    {"category": "Trato Digestivo", "text": "Constipação / prisão de ventre"},
    {"category": "Trato Digestivo", "text": "Sente-se inchado / com abdômen distendido"},
    {"category": "Trato Digestivo", "text": "Arrotos e/ou gases intestinais"},
    {"category": "Trato Digestivo", "text": "Azia"},
    {"category": "Trato Digestivo", "text": "Dor estomacal/intestinal"},
    {"category": "Articulações / Músculos", "text": "Dores articulares"},
    {"category": "Articulações / Músculos", "text": "Artrite / artrose"},
    {"category": "Articulações / Músculos", "text": "Rigidez ou limitação dos movimentos"},
    {"category": "Articulações / Músculos", "text": "Dores musculares"},
    {"category": "Articulações / Músculos", "text": "Sensação de fraqueza ou cansaço"},
    {"category": "Energia / Atividade", "text": "Fadiga, moleza"},
    {"category": "Energia / Atividade", "text": "Apatia, letargia"},
    {"category": "Energia / Atividade", "text": "Hiperatividade"},
    {"category": "Energia / Atividade", "text": "Dificuldade em descansar, relaxar"},
    {"category": "Mente", "text": "Memória ruim"},
    {"category": "Mente", "text": "Confusão mental, compreensão ruim"},
    {"category": "Mente", "text": "Concentração ruim"},
    {"category": "Mente", "text": "Fraca coordenação motora"},
    {"category": "Mente", "text": "Dificuldade em tomar decisões"},
    {"category": "Mente", "text": "Fala com repetições de sons ou palavras, com várias pausas involuntárias"},
    {"category": "Mente", "text": "Pronuncia palavras de forma indistinta, confusa"},
    {"category": "Mente", "text": "Problemas de aprendizagem"},
    {"category": "Emoções", "text": "Mudanças de humor / Mau humor matinal"},
    {"category": "Emoções", "text": "Ansiedade, medo, nervosismo"},
    {"category": "Emoções", "text": "Raiva, irritabilidade, agressividade"},
    {"category": "Emoções", "text": "Depressão"},
    {"category": "Outros", "text": "Frequentemente doente"},
    {"category": "Outros", "text": "Frequente ou urgente vontade de urinar"},
    {"category": "Outros", "text": "Coceira genital ou corrimento"},
    {"category": "Outros", "text": "Edema/Inchaço - Pés/Pernas/Mãos"}
]

# Form styling
PRIMARY_COLOR = "#eee651"
HOVER_COLOR = "#e8da2d"
FOCUS_COLOR = "#f9f7c9"
COMPLETION_TIME = "3 minutos para completar"
SCALE_LEFT = "Nunca ou Quase Nunca"
SCALE_RIGHT = "Frequentemente e Severo"
THANK_YOU_MESSAGE = "O questionário foi completado com sucesso. Obrigado(a) pela sua participação."

# Answer validation range (0-4 scale)
MIN_ANSWER = 0
MAX_ANSWER = 4

def get_questions():
    return QUESTIONS

def get_categories():
    return CATEGORIES