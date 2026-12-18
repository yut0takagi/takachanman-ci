# sub/ の依存（six）を使う。ルートの .venv には入っていない
import six


def test_six():
    assert six.PY3
