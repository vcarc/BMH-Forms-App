# app/forms/form4/questions.py

# Form content

TITLE_TEXT = """
DASS-21
"""

INTRODUCTION_TEXT = """
Bem-vindo(a) à avaliação: Escala de Depressão, Ansiedade e Estresse (DASS-21).

Por favor, leia cuidadosamente cada uma das afirmações abaixo e circule o número apropriado 0,1,2 ou 3 que indique o quanto ela se aplicou a você durante a última semana, conforme a indicação a seguir:
• O Não se aplicou de maneira alguma
• 1 Aplicou-sg em algum grau, ou por pouco de tempo
• 2 Aplicou-se em um grau considerável, ou por uma boa parte do tempo
• 3 Aplicou-se muito, ou na maioria do tempo.
"""

QUESTIONS = [
    "Achei difícil me acalmar",
    "Senti minha boca seca",
    "Não consegui vivenciar nenhum sentimento positivo",
    "Tive dificuldade em respirar em alguns momentos (ex. respiração ofegante, falta de ar, sem ter feito nenhum esforço físico)",
    "Achei difícil ter iniciativa para fazer as coisas",
    "Tive a tendência de reagir de forma exagerada às situações",
    "Senti tremores (ex. nas mãos)",
    "Senti que estava sempre nervoso",
    "Preocupei-me com situações em que eu pudesse entrar em pânico e parecesse ridículo(a)",
    "Senti que não tinha nada a desejar",
    "Senti-me agitado",
    "Achei difícil relaxar",
    "Senti-me depressivo(a) e sem ânimo",
    "Fui intolerante com as coisas que me impediam de continuar o que eu estava fazendo",
    "Senti que ia entrar em pânico",
    "Não consegui me entusiasmar com nada",
    "Senti que não tinha valor como pessoa",
    "Senti que estava um pouco emotivo/sensível demais",
    "Sabia que meu coração estava alterado mesmo não tendo feito nenhum esforço físico (ex. aumento da frequência cardíaca, disritmia cardíaca)",
    "Senti medo sem motivo",
    "Senti que a vida não tinha sentido"
]


# Form styling
PRIMARY_COLOR = "#eee651"
HOVER_COLOR = "#e8da2d"
FOCUS_COLOR = "#f9f7c9"
COMPLETION_TIME = "3 minutos para completar"
SCALE_LEFT = "Não se aplicou de maneira alguma"
SCALE_RIGHT = "Aplicou-se muito, na maioria do tempo"
THANK_YOU_MESSAGE = "O questionário foi completado com sucesso. Obrigado(a) pela sua participação."

def get_questions():
    return QUESTIONS