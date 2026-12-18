// build と test の既定のスクリプトは必ず失敗する。引数で渡したコマンドだけが走れば緑になる
import { test } from "node:test";
import assert from "node:assert/strict";

test("足し算", () => {
  assert.equal(1 + 1, 2);
});
