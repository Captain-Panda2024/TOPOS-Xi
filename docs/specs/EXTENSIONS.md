# TOPOS-Ξ 仕様文書・拡張分類一覧

- **作成日**: 2026-12-22（v4段「基礎の再建」）
- **最上位根拠**: `docs/specs/language/axioms.md`（公理8条・核の決定4点・細部の決定7項目）
- **目的**: `docs/` 配下に存在する全ての `.md` ファイルを漏れなく列挙し、「言語標準／拡張／デザインパターン」の分類と現在状態を明記する。本段では**ファイルの移動は行わず**、配置を保ったまま分類と状態のみを固定する。

## 4層構造と分類の対応

`docs/specs/language/axioms.md` が定める4層構造（公理／言語標準／拡張／デザインパターン）に対し、本一覧の「分類」列は次の通り対応付ける。

- **言語標準**（計15本）: 第1層「公理」（最上位正本 `axioms.md` 1本）および第2層「言語標準」（規範文書・目次・開発記録・管理文書 14本）。規範として効力を持つのは v4 規範文書5本（`axioms.md`、`grammar-spec.md`、`core-freeze.md`、`EXTENSIONS.md`、`v4-gap-inventory.md`）であり、旧 v3 文書や目次は改訂待ち・参考扱いとする。
- **拡張**（計21本）: 第3層「拡張」。核の凍結範囲外。核の決定4・細部の決定5により**量子関連はすべて拡張**、細部の決定6により **Observable は拡張**に分類する。動的生成拡張（`DYNAMIC_NOTES.md`）、未実装の stdlib 仕様群および旧 v3 設計メモ群も拡張に分類する。
- **デザインパターン**（計4本＋v4第1集5本）: 第4層「デザインパターン」。旧 v3 パターンは `docs/patterns/` 配下。v4 パターン第1集（README＋4パターン）は `docs/specs/patterns-v4/` 配下にあり、こちらが現行のパターン集である。パターンが公理に反する場合はパターンを捨てる（`axioms.md`）。

### 分類サマリー

| 分類 | 4層構造の内訳 | 本数 |
|---|---|---:|
| 言語標準 | 第1層：公理（最上位正本） | 1 |
| 言語標準 | 第2層：言語標準（v4 規範・管理正本） | 4 |
| 言語標準 | 第2層：言語標準（旧 v3 文書・目次・記録・スタブ） | 10 |
| **言語標準 小計** | | **15** |
| **拡張** | 第3層：拡張（動的生成拡張・量子・Observable・旧 v3 拡張設計メモ・未実装 stdlib） | **21** |
| **デザインパターン** | 第4層：デザインパターン（旧 `docs/patterns/` 4本＋v4第1集 `docs/specs/patterns-v4/` 5本） | **9** |
| **総計** | | **45** |

---

## `docs/` 配下 全 `.md` ファイル分類一覧（全39本）

| # | ファイルパス | 4層構造の層 | 分類 | 状態・備考 |
|---:|---|---|---|---|
| 1 | `docs/README.md` | 言語標準 | 言語標準 | 旧 v3 文書体系目次（要 v4 構成更新・非規範） |
| 2 | `docs/api/README.md` | 拡張 | 拡張 | 標準ライブラリ API 文書群目次（量子演算 API 等を含む未実装目次） |
| 3 | `docs/dev_log.md` | 言語標準 | 言語標準 | 開発ログ（プロトタイピング経緯の履歴記録・非規範） |
| 4 | `docs/patterns/invariant-patterns.md` | デザインパターン | デザインパターン | 1行スタブ（未執筆） |
| 5 | `docs/patterns/structural-patterns.md` | デザインパターン | デザインパターン | v3.0 パターン集（公理と照合し反するものは破棄対象） |
| 6 | `docs/patterns/transform-patterns.md` | デザインパターン | デザインパターン | 1行スタブ（未執筆） |
| 7 | `docs/patterns/transformation-patterns.md` | デザインパターン | デザインパターン | v3.0 変換パターン集（公理と照合し反するものは破棄対象） |
| 8 | `docs/specs/EXTENSIONS.md` | 言語標準 | 言語標準 | **v4 規範（本書・新設）**：全文書の分類・状態管理の正本 |
| 9 | `docs/specs/core-spec.md` | 言語標準 | 言語標準 | 1行スタブ（旧配置。規範は `grammar-spec.md` v4.0 に統合） |
| 10 | `docs/specs/core/error-handling-spec.md` | 拡張 | 拡張 | v3.0 Draft 設計メモ（未実装の `hierarchy` 構文等を含む） |
| 11 | `docs/specs/core/execution-model-spec.md` | 拡張 | 拡張 | v3.0 Draft 設計メモ（未実装の `context` 構文等を含む） |
| 12 | `docs/specs/implementation/README.md` | 言語標準 | 言語標準 | 旧 v3 実装ガイダンス目次（非規範・要 v4 更新） |
| 13 | `docs/specs/implementation/requirements-spec.md` | 拡張 | 拡張 | v3.0 旧要件仕様（量子・高度機能を含む設計メモ、核の規範外） |
| 14 | `docs/specs/language-architecture.md` | 言語標準 | 言語標準 | 旧 v3.0 言語体系アーキテクチャ（量子統合前提の旧記述あり。要 v4 改訂、`axioms.md` 優先） |
| 15 | `docs/specs/language/README.md` | 言語標準 | 言語標準 | 旧 v3 言語設計文書群目次（非規範・要 v4 更新） |
| 16 | `docs/specs/language/axioms.md` | **公理（最上位）** | 言語標準 | **v4 最上位規範正本（新設）**：公理8条・核の決定4点・細部の決定7項目 |
| 17 | `docs/specs/language/core-freeze.md` | 言語標準 | 言語標準 | **v4 規範正本（改訂）**：第1段・第5段・v4 の凍結範囲と差分記録 |
| 18 | `docs/specs/language/core-language-spec.md` | 拡張 | 拡張 | 旧 v3.0 設計メモ（量子・Observable・依存型等を含む。`core-freeze.md` §2 で拡張扱い） |
| 19 | `docs/specs/language/grammar-spec.md` | 言語標準 | 言語標準 | **v4.0 規範正本（全面改訂）**：公理準拠の核文法・型・意味論 |
| 20 | `docs/specs/language/memory-model-spec.md` | 拡張 | 拡張 | 旧 v3.0 Draft 設計メモ（`core-freeze.md` §2 で拡張扱い） |
| 21 | `docs/specs/language/namespace-spec.md` | 拡張 | 拡張 | 旧 v3.0 設計メモ（完全名規則は `grammar-spec.md` v4.0 が規範） |
| 22 | `docs/specs/language/operator-spec.md` | 拡張 | 拡張 | 旧 v3.0 設計メモ（中置演算子等は核外。`core-freeze.md` §2） |
| 23 | `docs/specs/language/type-system-spec.md` | 拡張 | 拡張 | 旧 v3.0 設計メモ（量子型・依存型等を含む。核の型は `grammar-spec.md` v4.0 が規範） |
| 24 | `docs/specs/language/v4-gap-inventory.md` | 言語標準 | 言語標準 | **v4 管理正本（新設）**：公理8条・決定7項目と実コードの差分棚卸し |
| 25 | `docs/specs/observable-spec.md` | 拡張 | 拡張 | 1行スタブ。**細部の決定6により拡張固定**（実プログラム実績が出るまで標準昇格しない） |
| 26 | `docs/specs/project/README.md` | 言語標準 | 言語標準 | プロジェクト管理文書群目次（非規範） |
| 27 | `docs/specs/project/repository-structure.md` | 言語標準 | 言語標準 | リポジトリ構造定義 v1.0（旧構成・非規範） |
| 28 | `docs/specs/quality/README.md` | 言語標準 | 言語標準 | 品質保証文書群目次（量子検証項目を含む旧目次・要 v4 更新） |
| 29 | `docs/specs/quantum-spec.md` | 拡張 | 拡張 | 1行スタブ。**核の決定4・細部の決定5により量子仕様はすべて拡張へ移管** |
| 30 | `docs/specs/stdlib/collections-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 31 | `docs/specs/stdlib/concurrency-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 32 | `docs/specs/stdlib/database-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 33 | `docs/specs/stdlib/event-system-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 34 | `docs/specs/stdlib/io-system-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 35 | `docs/specs/stdlib/math-functions-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 36 | `docs/specs/stdlib/network-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 37 | `docs/specs/stdlib/security-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様・量子暗号記述を含む） |
| 38 | `docs/specs/stdlib/string-processing-spec.md` | 拡張 | 拡張 | v3.0 Draft（未実装 stdlib 拡張仕様） |
| 39 | `docs/tutorials/README.md` | 言語標準 | 言語標準 | ユーザードキュメント群目次（非規範） |
| 40 | `docs/specs/language/DYNAMIC_NOTES.md` | **拡張** | **拡張** | **動的生成拡張（実装済み・Python 解釈系；段4初形＋段5a最小拡張2件）**：`dynamic shape`（種）・`Ref<Species>`・`List<Ref<Species>>`・`spawn(Species, prop = val, ...)`・`despawn`・`count_of`・`instances_of`・`for_each`・`<ref>.<mapping>` の設計・発行名規則・解釈・未決事項。C 変換は対象外（明示拒否）。検証: `tests/test_dynamic_ext.py`・`tests/test_dynamic2_ext.py`、実績: `programs/aquarium_dynamic/` |

---

## 補足：量子関連資産（`docs/` 外）の位置づけ

細部の決定5（「量子を使う既存の例は『拡張の例』と注記して残す」）に関連し、本段では `examples/`・`src/` には一切触れず、位置づけのみここに記録する。

- **量子拡張データ（`src/stdlib/quantum.htf`）**: `Qubit`・`Superposition`・`Entanglement`・`Measurement` を定義。v4 では拡張扱いとし、実装分離は次段以降で行う。
- **量子を使用する既存例（拡張の例）**:
  - `examples/01_quantum_basic.topology`
  - `examples/03_recursion.topology`
  - `examples/04_scoping.topology`
  - `examples/05_lambda.topology`
  - `examples/06_match.topology`
  これらは次段以降の整理にて「拡張の例」と注記して保持する。
