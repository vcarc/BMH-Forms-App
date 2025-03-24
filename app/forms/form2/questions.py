# app/forms/form2/questions.py

# Form content
TITLE_TEXT = """
Roda da Saúde
"""

INTRODUCTION_TEXT = """
Bem-vindo(a) à avaliação: Roda da Saúde.

Este questionário ajuda a avaliar diferentes aspectos da sua saúde e bem-estar.

Por favor, responda todas as questões com sinceridade, escolhendo em uma escala de 1 a 5, onde 1 significa "Discordo Totalmente" e 5 significa "Concordo Totalmente".
"""

QUESTIONS = [
    "Tenho acesso regular a um ambiente que me conecta com a natureza.",
    "É seguro para mim explorar o espaço fora de casa ou do trabalho.",
    "O meio ambiente é importante para a minha saúde geral.",
    "Estou satisfeito(a) com o meu peso corporal atual.",
    "É importante para mim que os alimentos que eu como sejam geralmente saudáveis.",
    "O que eu como e bebo afeta o meu funcionamento.",
    "Geralmente estou de bom humor.",
    "Consigo me recuperar rapidamente quando algo negativo me acontece.",
    "Não luto contra sentimentos de tristeza.",
    "Tenho orgulho de quem eu sou.",
    "Defino metas regularmente para mim mesmo(a).",
    "Sinto-me apoiado(a) pela minha família e/ou amigos(as).",
    "Pratico atividade física regularmente.",
    "Não tenho limitações que me impeçam de ser tão ativo(a) quanto eu quero.",
    "Estou satisfeito(a) com o meu nível atual de atividade física.",
    "Pego no sono facilmente.",
    "Costumo dormir de 7 a 9 horas sem interrupções por noite.",
    "Ao acordar, me sinto descansado(a) e revigorado(a)."
]

# Form styling
PRIMARY_COLOR = "#eee651"
HOVER_COLOR = "#e8da2d"
FOCUS_COLOR = "#f9f7c9"
COMPLETION_TIME = "3 minutos para completar"
SCALE_LEFT = "Discordo Totalmente"
SCALE_RIGHT = "Concordo Totalmente"
THANK_YOU_MESSAGE = "O questionário foi completado com sucesso. Obrigado(a) pela sua participação."

def get_questions():
    return QUESTIONS