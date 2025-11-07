# app/forms/form4/questions.py

# Form content

TITLE_TEXT = "DASS-21"

INTRODUCTION_TEXT = """
<p class="mb-2 text-justify">Bem-vindo(a) à avaliação: Escala de Depressão, Ansiedade e Estresse (DASS-21).</p>

<p class="mb-2 text-justify">Por favor, leia cuidadosamente cada uma das afirmações abaixo e selecione a opção que indique o quanto ela se aplicou a você durante a última semana, conforme a indicação a seguir:</p>

<div class="mt-4 mb-4 p-4 bg-white/60 backdrop-blur-sm rounded-xl border border-gray-200 shadow-sm">
    <p class="text-base font-medium text-[#333333] mb-3">Pontuação:</p>
    <div class="text-sm text-[#333333] space-y-2">
        <p>0 - Não se aplicou de maneira alguma</p>
        <p>1 - Aplicou-se em algum grau, ou por pouco de tempo</p>
        <p>2 - Aplicou-se em um grau considerável, ou por uma boa parte do tempo</p>
        <p>3 - Aplicou-se muito, ou na maioria do tempo.</p>
    </div>
</div>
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

# Answer validation range (0-3 scale)
MIN_ANSWER = 0
MAX_ANSWER = 3

def get_questions():
    return QUESTIONS