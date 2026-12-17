# takachanman-ci

yut0takagi のリポジトリで使う CI（PR ごとの検査）を、道具ごとの再利用ワークフローにまとめたリポジトリです。各リポジトリは、短い `.github/workflows/ci.yml` からここのワークフローを呼びます。

```yaml
jobs:
  node:
    uses: yut0takagi/takachanman-ci/.github/workflows/node.yml@v1
```
