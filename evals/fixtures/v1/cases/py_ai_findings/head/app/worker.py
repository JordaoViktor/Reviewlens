import requests


def fetch_all(urls):
    results = []
    for url in urls:
        results.append(requests.get(url, timeout=5))
    return results


def parse_safely(raw):
    try:
        return int(raw)
    except Exception:
        pass
