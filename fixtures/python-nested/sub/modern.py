# Python 3.14 から書ける except の形（ルートの 3.12 では構文の誤りになる）
def parse(text):
    try:
        return int(text)
    except ValueError, TypeError:
        return None
