# app/forms/form1/questions.py

# Form content
TITLE_TEXT = "Escala de Estágios de Mudança"

INTRODUCTION_TEXT = """
<p class="mb-2">Bem-vindo(a) à avaliação: Escala de Estágios de Mudança.</p>

<p class="mb-2">Para cada afirmação, avalie o quanto você concorda ou discorda baseando-se em como se sente agora sobre iniciar algo novo, como a terapia ou enfrentar desafios na vida.</p>

<p class="mb-2">Quando ler "problema", entenda como o motivo que o levou a buscar ajuda profissional. "Aqui" e "este lugar" referem-se à sua relação com o processo.</p>

<p class="mb-2">Por favor, responda todas as questões com sinceridade, utilizando a escala de 1 a 5 descrita abaixo.</p>

<div class="mt-4 mb-4 p-4 bg-white/60 backdrop-blur-sm rounded-xl border border-gray-200 shadow-sm">
    <p class="text-base font-medium text-[#333333] mb-3">Pontuação:</p>
    <div class="text-sm text-[#333333]">
        <p>1 - Discordo Totalmente<br>2 - Discordo<br>3 - Neutro<br>4 - Concordo<br>5 - Concordo Totalmente</p>
    </div>
</div>
"""

QUESTIONS = [
    "No que me diz respeito, não tenho problemas que precisam ser mudados.",
    "Acho que talvez esteja pronto para algum tipo de auto-aperfeiçoamento.",
    "Estou fazendo alguma coisa a respeito dos problemas que vêm-me incomodando.",
    "Talvez valha a pena trabalhar no meu problema.",
    "Não sou o problema. Não faz sentido para mim estar aqui.",
    "Me preocupa talvez poder voltar a um problema que já mudei; então estou aqui para procurar ajuda.",
    "Finalmente estou trabalhando nos meus problemas.",
    "Venho pensando que talvez queira mudar alguma coisa a respeito de mim mesmo.",
    "Tenho tido êxito em trabalhar no meu problema, mas não estou certo de poder manter meus esforços.",
    "Às vezes, meu problema é difícil, mas eu estou trabalhando nele.",
    "Estar aqui é uma perda de tempo para mim, porque o problema não tem nada a ver comigo.",
    "Espero que este lugar me ajude a me compreender melhor.",
    "Acho que tenho defeitos, mas nenhum que eu realmente precise mudar.",
    "Realmente, estou trabalhando duro para mudar.",
    "Tenho um problema e acho realmente que deveria trabalhar nele.",
    "Não estou prosseguindo com o que já havia mudado tão bem quanto esperava, mas estou aqui para evitar uma recaída do problema.",
    "Mesmo que nem sempre tenha conseguido mudar, estou pelo menos trabalhando no problema.",
    "Achei que tão logo tivesse resolvido o problema, estaria livre dele, mas às vezes ainda me pego lutando com ele.",
    "Gostaria de ter mais ideias sobre como resolver meu problema.",
    "Comecei a trabalhar nos meus problemas, mas gostaria de receber ajuda.",
    "Talvez esse lugar possa me ajudar.",
    "Talvez neste instante precise de um incentivo para me ajudar a manter as mudanças que já fiz.",
    "Posso ser parte do problema, embora não ache realmente que o seja.",
    "Espero que alguém aqui tenha algum bom conselho para mim.",
    "Qualquer um pode falar sobre mudanças, mas eu estou realmente fazendo alguma.",
    "Toda essa conversa sobre psicologia é chata. Por que é que as pessoas simplesmente não conseguem esquecer seus problemas?",
    "Estou aqui para ver se consigo evitar uma recaída no meu problema.",
    "É frustrante, mas acho que estou recaindo num problema que pensava já ter resolvido.",
    "Tenho preocupações como todo mundo. Por que gastar tempo pensando nelas?",
    "Estou trabalhando ativamente no meu problema.",
    "Prefiro conviver com meus defeitos a tentar mudá-los.",
    "Depois de tudo que fiz para tentar mudar meu problema, de vez em quando ele volta para me assombrar."
]


# Form styling
PRIMARY_COLOR = "#eee651"
HOVER_COLOR = "#e8da2d"
FOCUS_COLOR = "#f9f7c9"
COMPLETION_TIME = "5 minutos para completar"
SCALE_LEFT = "Discordo Totalmente"
SCALE_RIGHT = "Concordo Totalmente"
THANK_YOU_MESSAGE = "O formulário foi completado com sucesso. Obrigado(a) pela sua participação."

# Answer validation range (1-5 scale)
MIN_ANSWER = 1
MAX_ANSWER = 5

def get_questions():
    return QUESTIONS