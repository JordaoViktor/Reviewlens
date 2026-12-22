import hashlib
import json
import os
import subprocess

import requests
import yaml


DB_PASSWORD = os.environ["DB_PASSWORD"]


def fetch(url):
    return requests.get(url, timeout=5)


def run_command(command):
    return subprocess.run(command, shell=False, check=False)


def parse_raw(raw):
    return json.loads(raw)


def parse_yaml(text):
    return yaml.safe_load(text)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def lookup(connection, name):
    return connection.execute("SELECT * FROM users WHERE name = %s", (name,))
