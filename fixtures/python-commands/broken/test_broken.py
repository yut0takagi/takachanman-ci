# 既定の pytest（全体）だと拾われて失敗する。引数のコマンドは tests/ だけを回す
def test_broken():
    assert False
