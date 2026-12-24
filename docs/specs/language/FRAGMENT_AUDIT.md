# 旧仕様文書 `shape` コード片21件 分類監査（FRAGMENT_AUDIT）

- 実施: 2026-12-23（v4-foundation、コミット a001848 の実装で判定）
- 対象: `core-language-spec.md`、`type-system-spec.md`、`operator-spec.md` にある `shape` を含むコード片 全21件（SHAPE_NOTES §4 の一覧と抽出範囲・行番号が全件一致することを再確認済み）
- 固定テスト: `tests/test_fragment_audit.py`（本監査の判定・分類・欠陥切り分けをそのまま検証する）

## 判定方法

各コード片を現行実装（`Lexer` → `Parser.parse_program()` → `SemanticAnalyzer`）で判定した。判定は2形で行った。

1. **そのまま**: 文書に書かれた形のまま
2. **包装**: 先頭が `shape` の断片を `space AuditWrap { ... }` で包んだ形

失敗した場合は、失敗した段階（字句／構文／意味）とエラー内容を記録した。結果として、**21件全ての失敗は構文段階**で起き、構文を通過した断片は意味段階でも全て通過した。

## 分類の定義

| 分類 | 意味 |
|---|---|
| A | v4 核の外の拡張構文。その構文が v3 時代の仕様文書のどこかで定義・提示されていたもの |
| B | 単純な文法エラー。v3 の文法でも v4 の文法でも正しくない書き方（予約語の誤用、必須要素の欠如など）で、どちらの文法でも定義されていないもの |
| C | その他（理由を件ごとに明記） |

根拠として引用する文法文書:

- **v3 凍結文法**: `grammar-spec.md` v3 系（main ブランチ）。L31-33 に keyword／reserved 定義、L57 に `program ::= space_definition*`、L67 に `mapping_definition`、§6（L256-260）に「`shape` 定義は予約語のみ・構文未実装」「予約語 `transform` 等を使う構文は核の外」という拡張分離の明記がある
- **v4 文法**: `grammar-spec.md` v4.0。§2.1（L126-128、プログラムは `space` の列のみ）、§2.2（L132、`shape` 構文にジェネリック宣言なし）、§2.4（L147、`mapping` 構文）

## 集計

| 結果 | 件数 |
|---|---|
| そのまま通過 | 10 |
| C（配置規則: 単独では拒否、space 包装で通過） | 6 |
| A（v3 時代の文書が提示した拡張構文） | 4 |
| B（単純な文法エラー） | 1 |
| 合計 | 21 |

**検証機のエラーと実際の欠陥の一致: 21 / 21 件。** 誤った理由で落ちていた件は0件。ただし多重欠陥のある件では、検証機は最初の欠陥で止まるため、残りの欠陥は修正後に順に現れる。その切り分けは件ごとに実験で確認した（該当件に明記）。

## コード片別結果

| # | 出典 | 先頭行 | そのまま | 包装 | 分類 | 根拠 |
|---|---|---|---|---|---|---|
| 1 | `core-language-spec.md` #1 (L33) | `space CoreElements {` | 通過 | — | — | 全段階通過 |
| 2 | `core-language-spec.md` #3 (L79) | `shape ExampleShape {` | 拒否（構文） | 拒否（構文） | **B** | 欠陥2件（下記） |
| 3 | `type-system-spec.md` #1 (L9) | `space CoreTypes {` | 通過 | — | — | 全段階通過 |
| 4 | `type-system-spec.md` #2 (L52) | `space TypeConstruction {` | 拒否（構文） | — | **A** | `mapping construct<T, U> {`（下記） |
| 5 | `type-system-spec.md` #3 (L74) | `shape Generic<T> {` | 拒否（構文） | 拒否（構文） | **A** | `shape` のジェネリック宣言（下記） |
| 6 | `type-system-spec.md` #4 (L84) | `shape TypeIntersection<T, U> {` | 拒否（構文） | 拒否（構文） | **A** | 同上 |
| 7 | `type-system-spec.md` #5 (L96) | `space TypeVerification {` | 通過 | — | — | 全段階通過 |
| 8 | `type-system-spec.md` #6 (L117) | `space TypeInference {` | 通過 | — | — | 全段階通過 |
| 9 | `type-system-spec.md` #7 (L156) | `space ConstraintValidation {` | 通過 | — | — | 全段階通過 |
| 10 | `type-system-spec.md` #8 (L174) | `space TypeExtension {` | 通過 | — | — | 全段階通過 |
| 11 | `type-system-spec.md` #9 (L196) | `shape CustomType<T> {` | 拒否（構文） | 拒否（構文） | **A** | `shape` のジェネリック宣言（下記） |
| 12 | `type-system-spec.md` #11 (L256) | `space TypeSafety {` | 通過 | — | — | 全段階通過 |
| 13 | `type-system-spec.md` #12 (L285) | `shape ErrorHandler {` | 拒否（構文） | 通過 | **C** | 配置規則（下記） |
| 14 | `operator-spec.md` #1 (L9) | `space PathOperators {` | 通過 | — | — | 全段階通過 |
| 15 | `operator-spec.md` #3 (L52) | `shape OperatorPrecedence {` | 拒否（構文） | 通過 | **C** | 配置規則 |
| 16 | `operator-spec.md` #4 (L70) | `shape OperatorComposition {` | 拒否（構文） | 通過 | **C** | 配置規則 |
| 17 | `operator-spec.md` #5 (L91) | `space ParserIntegration {` | 通過 | — | — | 全段階通過 |
| 18 | `operator-spec.md` #6 (L107) | `space OperatorTypeChecking {` | 通過 | — | — | 全段階通過 |
| 19 | `operator-spec.md` #7 (L125) | `shape TopologicalProperties {` | 拒否（構文） | 通過 | **C** | 配置規則 |
| 20 | `operator-spec.md` #8 (L144) | `shape QuantumProperties {` | 拒否（構文） | 通過 | **C** | 配置規則 |
| 21 | `operator-spec.md` #9 (L189) | `shape CustomOperator {` | 拒否（構文） | 通過 | **C** | 配置規則 |

### 分類 C（6件: #13, #15, #16, #19, #20, #21）の理由

断片自体は v4 の `shape` 構文として正しく書かれている。単独で拒否される理由は配置だけであり、検証機のエラーも `Expected "space", got "shape"` と配置を正しく指す。v4 文法 §2.1（L128）は「プログラムは `space_definition` の列のみから成る。トップレベルに `shape` は置けない」と定め、v3 凍結文法 L57 も `program ::= space_definition*` で同じである。`space` で包めば6件全てが全段階を通過する。書き方の誤りではないため B ではなく、拡張構文でもないため A でもなく、C とする。

### 分類 A（4件: #4, #5, #6, #11）の根拠

ジェネリック宣言（`shape Name<T>`、`mapping name<T, U>` と `()` の省略）は、`type-system-spec.md` 自身が提示した形である。

- #5 `shape Generic<T>`: 同文書 §2.2「1. Generic Types」（L72-73）が機能として掲げた例そのもの
- #6 `shape TypeIntersection<T, U>`: 同 §2.2「2. Type Intersections」（L83）の提示形
- #11 `shape CustomType<T>`: 同 §2.2 の Generic Types の系譜の提示形
- #4 `mapping construct<T, U> {`: 同文書 §2.1「Type Construction」（L51）が Type Construction の形として提示したコードそのもの

一方で、凍結された v3 文法にはジェネリック宣言は無い（L67 の `mapping_definition` は識別子の後に `(` を必須とし、型パラメータ宣言の規定はない。パラメータ付き型 `Name<T>` が規定されているのは型の使用側だけである）。v4 文法 §2.2・§2.4 にも無い。つまり「v3 時代の設計文書が提示したが、凍結文法には一度も入らず、v4 の核にも入らなかった構文」であり、A に分類する。

検証機との一致: 4件とも検証機のエラーは `<` の位置で発生し、実際の欠陥（ジェネリック宣言）を指している。切り分け実験として、ジェネリック部分を取り除く（#4 は `mapping construct() {` に直す）と4件全てが全段階を通過することを確認した。欠陥はジェネリック宣言の1点だけである。

### 分類 B（1件: #2）の根拠

`core-language-spec.md` #3 `shape ExampleShape` には、独立した欠陥が2件ある。どちらも v3・v4 両方の文法で定義されていない書き方である。

1. **予約語の誤用**: `mapping transform() { ... }` と、予約語 `transform` を mapping 名に使っている。v3 凍結文法 L33 は `reserved ::= 'shape' | 'quantum' | 'topology' | 'transform' | 'verify'` と定め、§6 は予約語を使う構文を核の外としている。mapping 名は識別子でなければならず、予約語は識別子ではない（現行字句解析でも `transform` は KEYWORD として読まれる）。同文書 L92 の散文「Mappings define transformations:」は変換の説明であり、`transform` という名前の mapping を定義したものではない。
2. **必須要素の欠如**: mapping の本体に `path` ブロックが無い（コメントのみ）。v3 凍結文法 L67 の `mapping_definition` は `path_block` を必須とし、v4 文法 §2.4 でも必須である。

検証機との一致: 包装形での検証機エラーは `Expected TokenType.IDENTIFIER, got TokenType.KEYWORD` で、欠陥1を正しく指す。切り分け実験: `transform` を別名に変えただけでは今度は `path` 欠如で構文エラーになり、両方を直すと全段階を通過した。検証機が最初の欠陥で止まるため欠陥2は初回のエラーには現れないが、欠陥自体は実在し、検証機の判定が誤っているわけではない。なお単独形では配置の問題（分類 C の要素）も重なるが、包装しても失敗する主因はこの B の2件である。

## 結論

- 旧文書のコード片が落ちる理由は、3種類に確定した。標準仕様として書かれた場所に拡張構文が紛れ込んでいたもの（A、4件）、単純な文法エラー（B、1件・欠陥2点）、配置規則によるもの（C、6件）である
- 検証機は21件全てについて、実在の欠陥と一致する理由で判定した。違う理由で落ちていた件はない
- この判定は `tests/test_fragment_audit.py` で固定した。今後検証機か文書のどちらかが変われば、このテストが差分を検出する

---

## 補足（2026-12-24 追記）: 段3（unknown）による意味段階の前提変更

- **追記の根拠**: 本補足の追記は、2026-12-24 の Captain 裁定（裁定シート項目11）により実施した。差分の原記録は `UNKNOWN_NOTES.md` §4.3。
- **変わった前提**: 本監査は段2（コミット `a001848`）時点の記録であり、判定方法の節にある「構文を通過した断片は意味段階でも全て通過した」は、当時の「未定義ステップ名・未定義型名は意味解析を素通りする」挙動を前提としていた。段3（unknown、615d533）で規則4（未宣言未定義名の全面静的エラー化、第8公理・細部の決定7）が施行され、この前提は変わった。
- **不変の部分**: 構文段階の分類（A=4 / B=1 / C=6 / そのまま構文通過=10）は **21/21 件すべて不変**である。本監査の分類と欠陥切り分けはそのまま有効である。
- **変わった部分（意味段階の結果）**: 段3施行後の再切り分けでは、意味段階の結果は次の通りになった（詳細は `UNKNOWN_NOTES.md` §4.3 の表）。
  - 意味通過（段2と不変）: 3件
  - 未宣言の擬似ステップ名を含むため意味拒否（`Undeclared undefined name`、規則4による正当な拒否）: 13件
  - v3／拡張の未定義型名を含むため意味拒否（`Unknown type`、規則4による正当な拒否）: 5件
- **テスト側の追随**: `tests/test_fragment_audit.py` は、構文段階の分類検証をそのまま維持しつつ、意味段階の期待値を「上記18件は規則4で拒否され、それ以外の隠れた意味欠陥は存在しない」形へ更新済みである。本書を読む際は、意味段階に関する記述を本補足で読み替えること。
