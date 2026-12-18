# takachanman-ci

yut0takagi のリポジトリで使う CI（PR ごとの検査）を、道具ごとの再利用ワークフローにまとめたリポジトリです。各リポジトリは短い `.github/workflows/ci.yml` を置き、ここのワークフローを呼びます。

公開リポジトリです。Secret もリポジトリ固有の情報も置きません。

## 呼び出し側の ci.yml

`scripts/add_ci.py` と `scripts/new_repo.py` が、次の形の `ci.yml` を書きます。

```yaml
name: ci

on:
  pull_request:
  push:
    branches: ["main"]
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: ci-${{ github.event_name == 'pull_request' && github.ref || github.sha }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  node:
    uses: yut0takagi/takachanman-ci/.github/workflows/node.yml@v1
    with:
      working-directory: "web"

  python:
    uses: yut0takagi/takachanman-ci/.github/workflows/python.yml@v1
    with:
      working-directory: "api"
      python-version: "3.12"
```

- ジョブ名は、道具が 1 フォルダなら `node`、2〜3 フォルダなら `node-web` のようにフォルダ名を付けます。フォルダ名が英数字にならないとき（日本語など）は `node-2` のような連番です
- 同じ道具のフォルダが 4 つ以上あれば、`strategy.matrix.include` の 1 ジョブにまとめます
- ルールセットの必須の検査には `<ジョブ名> / check` を入れます（例 `node / check`）。matrix のジョブは検査名が決まらないので、必須にはできません

## ワークフロー

どのワークフローも、引数 `working-directory`（既定 `.`）を持ち、ジョブ名は `check` です。権限は `contents: read` だけです。確かめたことは、実行結果の要約（Summary）に書きます。

| ワークフロー | 引数（既定） | 依存の入れ方 | 確かめること |
| --- | --- | --- | --- |
| `node.yml` | `node-version`（空なら `.node-version`・`.nvmrc`、無ければ 24）、`build-command`・`test-command`（空なら `package.json` のスクリプト） | `package-lock.json` なら `npm ci`、`pnpm-lock.yaml` なら `pnpm install --frozen-lockfile`（pnpm の版は `packageManager`） | `package.json` に `build`・`lint`・`test` があれば回す |
| `python.yml` | `python-version`（空なら `.python-version`、無ければ失敗）、`test-command`（空なら pytest） | `uv.lock` なら `uv sync --locked`、`Pipfile.lock` なら `pipenv install --deploy`、無ければ `requirements.txt`（と `requirements-dev.txt`）を pip で | 全 `.py` の構文（`compileall`）。pytest を回す。pytest が依存に無ければ足す |
| `ruby.yml` | `ruby-version`（空なら `.ruby-version`・`.tool-versions`、無ければ失敗） | setup-ruby の bundler-cache（`Gemfile.lock` どおり） | `bin/rails` があれば `db:prepare` と `bin/rails test`。無ければ Rakefile の `rake test` |
| `go.yml` | なし（`go.mod` の版） | `go mod download` | `go build`・`go vet`・`go test` |
| `swift.yml` | `runs-on`（`macos-15`） | SwiftPM（`Package.resolved` があればその版どおり） | `swift build`。`Tests/` があれば `swift test` |
| `docker.yml` | `dockerfile`（`Dockerfile`） | なし | 作業フォルダを起点に build する。push はしない |
| `terraform.yml` | `terraform-version`（`1.9.8`） | `terraform init -backend=false`（`.terraform.lock.hcl` があればその版どおり） | `fmt -check -recursive`・`validate` |

`build-command`・`test-command` を渡すと、既定の回し方の代わりにそのコマンドを作業フォルダで走らせます（`bash -euo pipefail -c`）。終了コードが 0 以外なら失敗です。テストを外すために `true` のような何も確かめないコマンドを渡すことはしません。

lock と宣言がずれているとき（`package.json` と合わない `package-lock.json`、古い `Pipfile.lock` など）は、ずれている旨のエラーで失敗します。

古い言語の版は、runner に入れられるものなら入って動きます（Python 3.8、Node 14 など）。依存やテストがその版で動くかは、リポジトリしだいです。入れられない版（ubuntu-24.04 用が無い Python 3.7 以前など）は、setup 系の Action がその版名を含むエラーで止まります。

### 「テストなし」の意味

テストが無いリポジトリは、依存の入れ方と build（Python は構文）だけを確かめて通します。そのとき要約に「test: テストなし」と書きます。緑でも、テストまで走ったとは限りません。

- node: `test` が無い、または npm init の既定（`no test specified`）
- python: pytest の終了コードが 5（テストが 0 件）
- ruby: `bin/rails` も Rakefile の `test` も無い
- go: `*_test.go` が無い
- swift: `Tests/` が無い

## 既存のリポジトリに入れる（add_ci.py）

リポジトリの作業コピーを見て道具を見分け、`.github/workflows/ci.yml` と `.github/dependabot.yml` を書きます。Python 3.11 以上の標準ライブラリだけで動きます。

```sh
python3 scripts/add_ci.py ~/Develop/some-repo --dry-run        # 書かずに出す
python3 scripts/add_ci.py ~/Develop/some-repo                  # 書く
python3 scripts/add_ci.py ~/Develop/some-repo --only dependabot  # dependabot.yml だけ
```

| 引数 | 意味 |
| --- | --- |
| `--default-branch BR` | push で検査するブランチ。無ければ `origin/HEAD` から読む |
| `--exclude DIR` | 見ないフォルダ（何度でも）。`node_modules`・`.venv`・`vendor`・`dist`・`build` などは最初から見ない |
| `--python-version VER` | ファイルから版が決まらない Python のフォルダに使う版 |
| `--node-version VER` | すべての Node のフォルダに渡す版 |
| `--only dependabot` | `dependabot.yml` だけを書く（CI が既にあるリポジトリ向け） |
| `--dry-run` | 書かずに標準出力へ出す。ファイルの区切りは `# ==> <パス>` の行 |

見分け方は次のとおりです。決まらないフォルダがあれば、推測で埋めずに止まります。

- Node: `package.json` のあるフォルダ。lock が無い、または `yarn.lock` だけなら止まる
- Python: `uv.lock` → `Pipfile.lock` → `requirements.txt` の順。`Pipfile` だけ、`pyproject.toml` だけなら止まる。版は `.python-version` が無ければ、`Pipfile` の `python_version`、`pyproject.toml` の `requires-python` の下限、`runtime.txt` の順に読む
- Ruby: `Gemfile.lock` のあるフォルダ。版は `.ruby-version`・`.tool-versions` か、`Gemfile` の `ruby "x.y.z"`
- Go は `go.mod`、Swift は `Package.swift`、Docker は `Dockerfile`、Terraform は `*.tf` のあるフォルダ

| 終了コード | 意味 |
| --- | --- |
| 0 | 書いた（`--dry-run` なら出した）。見分けた道具・フォルダ・版を標準エラーに 1 行ずつ出す |
| 1 | 道具や版が決まらないフォルダがある（フォルダと理由を 1 行ずつ出す）か、道具が 1 つも無い |
| 2 | `ci.yml` か `dependabot.yml` が既にある、既定のブランチが分からない、引数の誤り |

## 新しいリポジトリを作る（new_repo.py）

`gh` で GitHub にログインしてから使います。

```sh
python3 scripts/new_repo.py my-app --private --tool node:web --tool python:api --python-version 3.12 --dry-run
```

次の順に実行します。

1. `gh repo create`（README だけのリポジトリ）
2. 一時フォルダに clone し、`ci.yml` と `dependabot.yml` を書いて commit・push
3. Dependabot alerts をオンにする
4. ルールセット `protect-main` を付ける（既定のブランチの削除と force push を禁止、PR 必須、`<ジョブ名> / check` を必須の検査に）

`--tool` は `node`・`node:web`・`python:api` の形です。Node は npm、Python は uv で始めます。Python を使うときは `--python-version` が要ります。

作った直後のリポジトリにはまだ中身が無いので、最初の push の CI は赤になります（lock が無いなど）。中身を入れた最初の PR で緑になります。

| 終了コード | 意味 |
| --- | --- |
| 0 | すべての手順が済んだ（`--dry-run` なら手順を出した） |
| 1 | 手順の途中で失敗した。どの手順で止まったかを出す。それより前の手順は戻さないので、GitHub の状態を確かめて続きを手で行う |
| 2 | 引数の誤り（公開・非公開の指定が無い、Python の版が無い、同じ道具が 4 フォルダ以上で必須の検査が決まらない） |

## 警告を直す版を選ぶ（alert_versions.py）

Dependabot の警告を手で直すときに、上げる先の版を選び、上げたあとの lock を確かめます。決まりは次のとおりです。

- 警告の修正版以上で、締め日（作業日の 7 日前）までに公開された版。修正版と同じメジャーの中で最新を選ぶ
- 修正版そのものが締め日より新しいときは、修正版を使う
- 公開日は日本時間の日付で比べる。プレリリース・yank 済みの版は選ばない
- 修正版がプレリリースのときは、同じ数字の安定版から上を選ぶ（`3.0.0-rc.1` なら `3.0.0` 以上）。メジャーもその数字で見る

```sh
gh api --paginate "repos/OWNER/REPO/dependabot/alerts?state=open&per_page=100" > alerts.json
python3 scripts/alert_versions.py plan --alerts alerts.json --repo-dir ~/Develop/some-repo --cutoff 2026-12-11
# 依存を上げたあと（commit の前）
python3 scripts/alert_versions.py check --alerts alerts.json --repo-dir ~/Develop/some-repo --base <上げる前の commit> --cutoff 2026-12-11
```

`plan` は TSV を出します。警告は入っている版ごとに分かれるので、依存と入っている版の組ごとに 1 行です。同じ依存が `3.1.2` と `9.0.5` で入っていれば、それぞれの版に当たる警告だけで上げる先を選びます。当たる範囲が分からない警告は、入っている版すべてと 1 行にします。`--alerts` に警告でない値（`gh api` のエラー本文など）があれば止まります。`reason` 列の意味は次のとおりです。

| reason | 意味 |
| --- | --- |
| `same-major` | 修正版と同じメジャーの中で、締め日までに公開された最新を選んだ |
| `patched-too-new` | 締め日までに公開された版が無いので、修正版そのものを選んだ |
| `major-bump` | 入っている版よりメジャーが上の版でしか直らない。書き換えの大きさを見て決める |
| `no-patch` | 修正版が無い |
| `unknown` | 修正版がレジストリに見つからない |
| `unsupported` | 公開日を読めないエコシステム（swift など） |

`check` は、上げる前の commit から変わった lock と、まだ add していない lock（package-lock.json・uv.lock・Pipfile.lock・名前に requirements を含む .txt と requirements/ の下の .txt・Gemfile.lock・go.mod）を読み、新しく入った版を確かめます。次のものを出し、終了コード 1 で終わります。何も無ければ 0、引数の誤りは 2 です。

| reason | 意味 |
| --- | --- |
| `too-new` | 締め日より新しい版（修正版を除く） |
| `unknown` | レジストリで確かめられない版 |
| `unpinned` | requirements に増えた、`==` で固定していない行。版が決まらないので確かめられない |
| `unsupported` | 読めない lock が変わった（pnpm-lock.yaml・yarn.lock・Package.resolved・npm-shrinkwrap.json・poetry.lock・pdm.lock・bun.lock・bun.lockb）。手で確かめる |

## 依存の更新（dependabot.yml）

`add_ci.py` と `new_repo.py` が書く `dependabot.yml` は、次の決まりです。

- 月 1 回、エコシステムごとに 1 本の PR にまとめる
- `cooldown: default-days: 7`（公開から 7 日たった版だけを出す）
- github-actions はいつも入れる（`ci.yml` の `@v1` などもこれで上がる）
- エコシステムは npm（npm・pnpm）・uv・pip（Pipenv・pip）・bundler・gomod・swift・terraform。Docker は入れない

## ワークフローが入れる道具の版

上流の新しい版で、呼び出している全リポジトリの CI が一斉に赤くならないよう、ワークフローが入れる道具の版を決めています。pipenv と pytest は上限で、古い Python ではその Python で入る範囲の最新が入ります（pytest 9.2.0 は Python 3.10 以上、pipenv 2026.12.6 は 3.11 以上なので、3.9 なら pytest 8.4 系、3.10 なら pipenv 2026.10.4 が入る）。

| 道具 | 版 | 書いてある場所 |
| --- | --- | --- |
| pipenv | 2026.12.6 まで | `python.yml` の `PIPENV_VERSION` |
| pytest（依存に無いときに足すもの） | 9.2.0 まで | `python.yml` の `PYTEST_VERSION` |
| uv | 0.13.14 | `python.yml` の setup-uv の `version` |
| pnpm（`packageManager` が無いとき） | 12.29.0 | `node.yml` の「pnpm を入れる」 |

Dependabot はここを上げません。年に数回、作業日の 7 日前までに公開された最新の版へ手で上げ、self-test が通ることを確かめてから新しい版として出します。

## 版の出し方

- 変更は PR で `main` に入れ、`vX.Y.Z` のタグを打ちます
- そのうえで `v1` のタグを最新の 1 系に動かします（`git tag -f v1 && git push -f origin v1`）
- 呼び出す側を壊す変更（引数をなくす、確かめることを厳しくして今まで通っていたものを落とす、など）は `v2` にします

## 対応していないもの

- yarn と poetry（使っているリポジトリが無いため）
- Docker イメージの push、Terraform の plan・apply、デプロイ（各リポジトリのワークフローで行う）
- lint の設定が無いリポジトリへの lint の追加（Node は `lint` スクリプトがあれば回す）

## このリポジトリの検査

- `self-test.yml`: actionlint、`tests/` の unittest、`fixtures/` の見本に各ワークフローを当てる検査、`add_ci.py` が出した `ci.yml` を actionlint にかける検査（`generated-callers`）
- `remote-smoke.yml`: 手動実行だけ。外から呼ぶのと同じ `@v1` の形で `node.yml` を呼び、タグが正しく動いているかを確かめる

```sh
python3 -m unittest discover -s tests -v
```
