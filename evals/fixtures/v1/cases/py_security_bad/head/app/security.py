import hashlib
import pickle
import subprocess

import requests
import yaml


API_TOKEN = "ghp_evalfake012345678901234567890123456"


def fetch(url):
    return requests.get(url)


def run_command(command):
    return subprocess.run(command, shell=True)


def parse_raw(raw):
    return pickle.loads(raw)


def parse_yaml(text):
    return yaml.load(text)


def digest(value):
    return hashlib.md5(value.encode()).hexdigest()


def lookup(connection, name):
    return connection.execute(f"SELECT * FROM users WHERE name = '{name}'")


def evaluate(expression):
    return eval(expression)
