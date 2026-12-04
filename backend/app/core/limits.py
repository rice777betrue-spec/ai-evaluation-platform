import os


def limit(key, default, minimum, maximum):
    n = int(os.environ.get('AI_EVAL_' + key, default))
    if not minimum <= n <= maximum:
        raise ValueError(f'AI_EVAL_{key} outside [{minimum},{maximum}]')
    return n


MAX_CASES = limit('MAX_CASES', 500, 1, 5000)
MAX_TIMEOUT = limit('MAX_TIMEOUT_MS', 120000, 1000, 86400000)
QUEUE_LIMIT = limit('QUEUE_LIMIT', 64, 1, 512)
