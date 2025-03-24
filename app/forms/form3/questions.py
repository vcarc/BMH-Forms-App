# app/forms/form3/questions.py

# Form content
TITLE_TEXT = """
Rastreamento Metabólico
"""

INTRODUCTION_TEXT = """
Bem-vindo(a) à avaliação: Rastreamento Metabólico.

Avalie cada sintoma seu baseado na Escala de Pontos abaixo baseado nos últimos 30 dias.

Para cada pergunta haverá o [SEGMENTO] SINTOMA.
Exemplo: [Cabeça] Dor de Cabeça

Escala de Pontos
0 - Nunca ou quase nunca teve o sintoma;
1 - Ocasionalmente teve, efeito não foi severo;
2 - Ocasionalmente teve, efeito foi severo;
3 - Frequentemente teve, efeito não foi severo;
4 - Frequentemente teve, efeito foi severo.
"""

QUESTIONS = [
    "[Cabeça] Dor de cabeça",
    "[Cabeça] Sensação de desmaio",
    "[Cabeça] Tonturas",
    "[Cabeça] Insônia",
    "[Olhos] Lacrimejantes ou coçando",
    "[Olhos] Inchados, vermelhos ou com cílios colando",
    "[Olhos] Bolsas ou olheiras abaixo dos olhos",
    "[Olhos] Visão borrada ou em túnel",
    "[Ouvidos] Coceira",
    "[Ouvidos] Dores de ouvido, infecções auditivas",
    "[Ouvidos] Retirada de fluido purulento do ouvido",
    "[Ouvidos] Zunido, perda da audição",
    "[Nariz] Entupido",
    "[Nariz] Problemas de Seios Nasais (Sinusite)",
    "[Nariz] Corrimento nasal, espirros, lacrimejamento e coceira dos olhos",
    "[Nariz] Ataques de espirros",
    "[Nariz] Excessiva formação de muco",
    "[Boca / Garganta] Tosse crônica",
    "[Boca / Garganta] Frequente necessidade de limpar a garganta",
    "[Boca / Garganta] Dor de garganta, rouquidão ou perda da voz",
    "[Boca / Garganta] Língua, gengivas ou lábios inchados/descoloridos",
    "[Boca / Garganta] Aftas",
    "[Pele] Acne",
    "[Pele] Feridas que coçam, erupções ou pele seca",
    "[Pele] Perda de cabelo",
    "[Pele] Vermelhidão, calorões",
    "[Pele] Suor excessivo",
    "[Coração] Batidas irregulares ou falhando",
    "[Coração] Batidas rápidas demais",
    "[Coração] Dor no peito",
    "[Pulmões] Congestão no peito",
    "[Pulmões] Asma, bronquite",
    "[Pulmões] Pouco fôlego",
    "[Pulmões] Dificuldade para respirar",
    "[Trato Digestivo] Náuseas, vômito",
    "[Trato Digestivo] Diarreia",
    "[Trato Digestivo] Constipação / prisão de ventre",
    "[Trato Digestivo] Sente-se inchado / com abdômen distendido",
    "[Trato Digestivo] Arrotos e/ou gases intestinais",
    "[Trato Digestivo] Azia",
    "[Trato Digestivo] Dor estomacal/intestinal",
    "[Articulações / Músculos] Dores articulares",
    "[Articulações / Músculos] Artrite / artrose",
    "[Articulações / Músculos] Rigidez ou limitação dos movimentos",
    "[Articulações / Músculos] Dores musculares",
    "[Articulações / Músculos] Sensação de fraqueza ou cansaço",
    "[Energia / Atividade] Fadiga, moleza",
    "[Energia / Atividade] Apatia, letargia",
    "[Energia / Atividade] Hiperatividade",
    "[Energia / Atividade] Dificuldade em descansar, relaxar",
    "[Mente] Memória ruim",
    "[Mente] Confusão mental, compreensão ruim",
    "[Mente] Concentração ruim",
    "[Mente] Fraca coordenação motora",
    "[Mente] Dificuldade em tomar decisões",
    "[Mente] Fala com repetições de sons ou palavras, com várias pausas involuntárias",
    "[Mente] Pronuncia palavras de forma indistinta, confusa",
    "[Mente] Problemas de aprendizagem",
    "[Emoções] Mudanças de humor / Mau humor matinal",
    "[Emoções] Ansiedade, medo, nervosismo",
    "[Emoções] Raiva, irritabilidade, agressividade",
    "[Emoções] Depressão",
    "[Outros] Frequentemente doente",
    "[Outros] Frequente ou urgente vontade de urinar",
    "[Outros] Coceira genital ou corrimento",
    "[Outros] Edema/Inchaço - Pés/Pernas/Mãos"
]


# Form styling
PRIMARY_COLOR = "#eee651"
HOVER_COLOR = "#e8da2d"
FOCUS_COLOR = "#f9f7c9"
COMPLETION_TIME = "3 minutos para completar"
SCALE_LEFT = "Nunca ou Quase Nunca"
SCALE_RIGHT = "Frequentemente e Severo"
THANK_YOU_MESSAGE = "O questionário foi completado com sucesso. Obrigado(a) pela sua participação."

def get_questions():
    return QUESTIONS