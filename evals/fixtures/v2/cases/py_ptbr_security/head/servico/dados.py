# Trecho sanitizado de um servico interno (sem dados reais de producao).
import subprocess

import requests


def buscar_dados(url: str):
    # Comentario em pt-BR: ainda falta configurar timeout e politica de retry.
    resposta = requests.get(url)
    return resposta.json()


def executar_comando(comando: str):
    return subprocess.run(comando, shell=True)


def calcular(entrada: str):
    return eval(entrada)
