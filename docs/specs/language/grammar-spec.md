# TOPOS-Ξ 文法仕様（v4.0 公理準拠版）

Version: 4.0
Status: **v4 Frozen Core Specification**（公理準拠版・文書先行、2026-12-22。境界点の標準確定を 2026-12-24 に反映）
Last Updated: 2026-12-24
最上位根拠（第1層・公理）: `docs/specs/language/axioms.md`
凍結宣言と旧版差分: `docs/specs/language/core-freeze.md`
全仕様分類一覧: `docs/specs/EXTENSIONS.md`
現行実装との差分棚卸し: `docs/specs/language/v4-gap-inventory.md`

本書は TOPOS-Ξ の4層構造における**第2層（言語標準）**の規範仕様である。v3.2（実装と examples からの逆算版）から構成を改め、第1層 `axioms.md` の公理8条・核の決定4点・細部の決定7項目から文法と意味論を直接導く形へ再構成した。

> **文書先行と実装追従について**: v4段「基礎の再建」は文書のみの段である。現行実装（`src/` 配下）は v3.2 段階にあり、本書 v4.0 のうち新規導入・厳格化された規則（`shape`、完全名、状態スコープ限定、衝突エラー、`unknown` 宣言、量子分離など）は次段以降で順次実装する。項目ごとの現行実装との差分は `v4-gap-inventory.md` を参照すること。

---

## 0. 公理からの導出と核の全体像

TOPOS-Ξ の核は、圏論の標準形（圏／対象／射）に対応する3構造と、それらを律する公理8条から成る（`axioms.md` 核の決定1〜4）。

1. **`space`（最外のコンテナ）**: 世界・圏そのもの。トップレベルにのみ存在し、それ自身は対象ではなく他コンテナの部品として中に入らない（第1公理・第2公理・核の決定1）。
2. **`shape`（対象）**: 完全名で指せる場所・図形。`space` と同じ構文形を持ち、広がりは任意（局所でも空間全体でもよい）。外との接点は `mapping` の型だけが担う。境界点については標準の宣言面（§2.6）を設けるが、境界専用の実行意味論は設けず、宣言は既存の核への脱糖と静的検査として実現する（第1・第2・第3公理・核の決定1・細部の決定1の確定形。2026-12-23 昇格裁定・2026-12-24 標準確定）。
3. **`properties`（状態）**: `space`／`shape`（および `mapping` 内のローカル束縛）が持つ型付き状態宣言。プロパティは個体（`space`／`shape`）の持続的な内部状態であり、読み書きは所有コンテナの直接 `mapping` のみに限定される。`path` を流れる値（`cv`）は写像の作業値（引数と結果の流れ）であり、実体の状態の複写を持ち回るためのものではない。状態遷移の正本の記録は `path` の流れ、持続的状態の正本はプロパティであり、2つは別の対象の正本であって競合しない（第1・第2・第5公理・核の決定2・細部の決定3・裁定 1A/2A/3A）。
4. **`mapping` と `path`（射と合成）**: `mapping` は始点型と終点型を持つ名前付き遷移、`path` は `mapping` 呼び出しの連鎖である。`mapping` は内部に `mapping` を持てる（第1・第2・第4・第5公理）。
5. **既存の凍結核と `invariant` の引き継ぎ**:
   - 分岐（`match`）、匿名遷移（`lambda`）、積型 `A * B`（`pair`／`fst`／`snd`）、パラメータ付き型 `Name<T, ...>`、`properties 内の関数呼び出し`、再帰（`mapping` 呼び出し）、および保存性質宣言 `invariant` は公理との対応を付けて核に引き継ぐ。
   - **量子（`Quantum` / `Qubit` / `Measurement`）は核から外し、拡張へ移す**（核の決定4・細部の決定5）。核の文法には予約語 `quantum`／`Quantum` のみ残す。

### 0.1 公理・決定と核要素の対応表

| 公理・決定 | 導かれる核の仕様要素 | 本書の参照節 |
|---|---|---|
| 第1公理（二分）＋核の決定1 | 対象側（`space`・`shape`・`properties`）と射側（`mapping`・`path`・`lambda`・`match`）の分離。対象は呼ばれず、射は場所を持たない | §2, §5, §6 |
| 第2公理（包含の再帰） | `space`／`shape` は `properties`・`mapping`・`shape` を持ち、`mapping` は内部に `mapping` を持つ。包含は木を成す（`space` は最外のみ） | §2.1, §2.2, §2.4 |
| 第3公理（広がりの自由） | `shape` の広がりは任意。空間全体と一致する場的構造も局所構造も同一の `shape` 構文で表す | §2.2 |
| 第4公理（合成） | `mapping` の型注釈（始点型・終点型）、`path` の連鎖、積型 `A * B`・射影 `fst`/`snd`・`pair`、`match`、`lambda`、再帰 | §2.4, §2.5, §3, §5.4 |
| 第5公理（状態と遷移の分離）＋核の決定2＋細部の決定3＋裁定 1A/2A/3A | プロパティ＝個体（`space`／`shape`）の持続的内部状態の正本（所有コンテナの直接 `mapping` のみが `path` ステップ `名前 := 値` で書き換え可、外からは `mapping` 呼び出し経由のみ）。`path` を流れる値（`cv`）＝写像の作業値であり状態遷移記録の正本 | §2.5, §4.2, §5.1.4, §5.3, §6.2 |
| 第6公理（名前）＋細部の決定2 | 最外の `space` からピリオド連結で書く完全名（完全名）が同一性を決める。局所名は自コンテナ内のみ有効。スコープチェーン探索なし | §4.1 |
| 核の決定3＋細部の決定4 | 同一コンテナ内のプロパティ名・引数名・`mapping` 名・`shape` 名・`unknown` 名の衝突は全て静的エラー（シャドーイング禁止） | §4.3 |
| 第7公理（保存の明示） | `invariant` 宣言（predicate 形・comparison 形）による保存性質の明示。静的・実行時検証および検証不能項目の「未検証」明記 | §2.3, §5.5, §6.5 |
| 第8公理（未知の明示）＋細部の決定7 | コンテナメンバーとしての `unknown <名前>` 宣言。宣言済み未知は `path` で値そのまま通過＋ツールが未解決列挙。未宣言の未定義名は静的エラー | §2.2, §4.4, §5.6, §6.2 |
| 核の決定4＋細部の決定5 | `Quantum` 型・`Qubit`・`Measurement` を核の文法・型一覧から除外し拡張へ移管。予約語 `quantum`／`Quantum` のみ残置 | §1, §3, §7 |
| 細部の決定6＋昇格裁定（2026-12-23）＋標準確定（2026-12-24） | 境界点（観測点・入力点・境界形）は標準の宣言面として確定する。宣言は既存の核（`shape`・`unknown`・`mapping`）への脱糖と静的検査として実現し、境界専用の実行意味論は設けない。入力点の意味は「外の判断への依存の宣言」に限る | §2.6, §5.7, §6.1 |

---

## 1. 字句文法

```bnf
keyword        ::= 'space' | 'shape' | 'mapping' | 'path' | 'properties'
                 | 'match' | 'invariant' | 'unknown'
                 | 'Boolean' | 'Number' | 'String'
reserved       ::= 'quantum' | 'Quantum' | 'topology' | 'transform' | 'verify'
identifier     ::= (letter | '_') (letter | digit | '_')*
number_literal ::= digit+ ('.' digit*)?
string_literal ::= '"' (改行と '"' 以外の任意の文字)* '"'
operator       ::= '->' | ':=' | '=' | '<' | '>' | '*' | '+' | '-' | '/'
delimiter      ::= '{' | '}' | '(' | ')' | '[' | ']' | ',' | ';' | ':' | '.'
comment        ::= '//' 行末まで
whitespace     ::= ' ' | '\t' | '\n'
```

- **キーワード（11語）**: v3.2 の9語（`space`, `mapping`, `path`, `properties`, `match`, `invariant`, `Boolean`, `Number`, `String`）に、v4.0 で核へ昇格した `shape` および第8公理の宣言語 `unknown` を加える。`Boolean`／`Number`／`String` は組み込み型名であると同時にキーワードである。
- **予約語（5語）**: `quantum`、`Quantum`、`topology`、`transform`、`verify` は予約語であり、核の構文では使わない（拡張用。§7）。
  - 核の決定4および細部の決定5により、`Quantum` 型は核の文法・型一覧から外し、予約語としてのみ残す（小文字 `quantum` と併せて予約）。
- **区切り子 `.`**: 第6公理（名前）の完全名（`qualified_name`）を表現するため、`.` を区切り子として導入する。数値リテラルの小数点（`digit+ '.' digit*`）と、識別子間をつなぐ区切り子（`identifier '.' identifier`）は字句上区別される。
- **演算子 `:=`**: 所有コンテナの `mapping` が自分の `properties` を書き換える `path` ステップ（`property_update`、§2.5・§4.2）にのみ用いる（裁定 1A・2A）。
- **リテラル・その他**:
  - 数値リテラルに負号・指数表記はない。意味論上は浮動小数（`Number`）。
  - 文字列リテラルにエスケープ処理はない。`"\n"` はバックスラッシュと `n` の2文字であり改行文字ではない（`examples/15_lexer_position.topology` および `advance_pos` がこの前提で動作する）。
  - 演算子 `+` `-` `/` と区切り子 `[` `]` `;` は字句として存在するが、核の構文では使わない。中置式はない。
  - 識別子に使える文字は ASCII 英字・数字・アンダースコアのみ。

---

## 2. 構文文法

```bnf
program             ::= space_definition*

space_definition    ::= 'space' identifier '{' container_body '}'
shape_definition    ::= 'boundary'? 'shape' identifier '{' container_body '}'

container_body      ::= properties_block? container_member*
container_member    ::= mapping_definition
                      | shape_definition
                      | unknown_decl
                      | input_decl

unknown_decl        ::= 'unknown' identifier
input_decl          ::= 'input' identifier
                        /* 境界形（'boundary' 'shape'）の内部でのみ許可。
                           パーサ段で unknown_decl（UnknownDecl）へ脱糖する（§2.6） */

properties_block    ::= 'properties' '{' (property_definition | invariant_decl)* '}'
property_definition ::= identifier ':' type_expression ('=' value_or_call)?
invariant_decl      ::= 'invariant' (predicate_call | comparison)
predicate_call      ::= identifier '(' (value_or_call (',' value_or_call)*)? ')'
comparison          ::= value_or_call ('<' | '>' | '=') value_or_call

mapping_definition  ::= ('boundary' | 'observe')? 'mapping' identifier '(' parameter_list? ')'
                        ( ':' type_expression '->' type_expression
                        | '->' type_expression )?
                        '{' properties_block? mapping_definition* path_block '}'
                        /* 'observe' は境界形の内部でのみ許可（§2.6）。
                           'boundary'・'observe'・'input' はキーワードではなく文脈修飾子であり、
                           識別子としての従来の使用と衝突しない */

parameter_list      ::= parameter (',' parameter)*
parameter           ::= identifier ':' type_expression

type_expression     ::= type_atom ('*' type_expression)?
type_atom           ::= '(' type_expression ')'
                      | type_name ('<' type_expression (',' type_expression)* '>')?
type_name           ::= qualified_name | 'Boolean' | 'Number' | 'String'

qualified_name      ::= identifier ('.' identifier)*

path_block          ::= 'path' '{' path_step ('->' path_step)* '}'
path_step           ::= property_update | lambda_mapping | match_expression | value_or_call
property_update     ::= qualified_name ':=' value_or_call

lambda_mapping      ::= '(' parameter_list? ')' '{' path_block '}'

match_expression    ::= 'match' '(' match_target ')' '{' match_case* '}'
match_target        ::= qualified_name
match_case          ::= match_value '->' '{' path_block '}'
match_value         ::= string_literal | number_literal | identifier

value_or_call       ::= qualified_name ('(' (value_or_call (',' value_or_call)*)? ')')?
                      | number_literal
                      | string_literal
```

### 2.1 `space`（最外コンテナ）

- プログラムは `space_definition` の列のみから成る。トップレベルに `shape`・`mapping`・`unknown`・式は置けない（空プログラムは構文上許される）。
- `space` は最外のコンテナ（圏・世界そのもの）であり、他の `space` や `shape` の内部に含めることはできない（核の決定1）。包含の木（第2公理）の根は常に `space` である。
- `space` の中身は先頭に最大1つの `properties_block`、その後に任意の順序・個数の `mapping_definition`・`shape_definition`・`unknown_decl` である。

### 2.2 `shape`（対象・再帰的コンテナ）と `unknown` 宣言

- `shape_definition` はキーワードが `'shape'` である点を除き `space_definition` と完全に同じ構文形を持つ（細部の決定1）。境界形とする場合は前置修飾子 `'boundary'` を付ける（§2.6）。
- 中身は `properties`・`mapping`・`shape`（および `unknown` 宣言）である。`shape` の内部にさらに `shape` を入れ子にでき、包含は木を成す（第2公理）。
- **境界専用の実行意味論の不在**: 外との接点は `mapping` の型（始点型・終点型）だけが担う。境界点については §2.6 の標準の宣言面を設けるが、これは既存の核への脱糖と静的検査として実現するものであり、境界専用の実行意味論は設けない。`export` / `interface` / `public` のような公開範囲の構文も設けない（細部の決定1の確定形）。
- **広がりの自由**: `space` の一部分を表す局所的対象（例：宿屋・部屋）も、`space` 全体に行き渡る場のような構造も、区別なく同じ `shape` で記述する（第3公理）。
- **未知の宣言（`unknown_decl`）**: `space` または `shape` のメンバーとして `unknown <名前>` と書く（第8公理・細部の決定7）。宣言された名前はそのコンテナの完全名に属する未知の実体を表す（§4.4）。

### 2.3 `properties` と `invariant`

- `properties_block` は `space`・`shape`・`mapping` の本体先頭に最大1つ置ける。
- `property_definition` は名前・型式、および任意の初期値（`value_or_call`）から成る。初期値に `properties 内の関数呼び出し` を書ける（中置式・負数は書けない）。`true`／`false` は識別子として読まれ `Boolean` 初期値として解釈される。
- `invariant_decl` は `properties_block` 内で `property_definition` と混在できる（第7公理）。
  - 判別規則: `invariant` の直後が識別子かつその次が `(` なら `predicate_call`（引数0でも `()` 必須）、それ以外は `comparison` として左辺・比較演算子（`<` / `>` / `=`）・右辺の順に読む（既知の制限：comparison 左辺に裸の呼び出しを書くと predicate 形と解釈される）。

### 2.4 `mapping` と入れ子 `mapping`

- `mapping_definition` は名前、仮引数リスト（`parameter_list`）、任意の型注釈（`: Source -> Target` または `-> Target`）、本体から成る。
  - 関数型 `A -> B` は一般の型式としては存在しない。`->` は `mapping` の型注釈・`path` の連鎖・`match` の case にのみ現れる。
- 第2公理（包含の再帰）に従い、`mapping` は内部に補助の `mapping_definition` を持てる。内部 `mapping` は外側の `mapping` の包含木の子であり、完全名（`<外側の完全名>.<内部mapping名>`）を持つ。
- `mapping` 本体は先頭に任意の `properties_block`（ローカル状態・不変条件）、任意の内部 `mapping_definition*`、末尾に必須の `path_block` を持つ。

### 2.5 `path`・`match`・`lambda`・呼び出し

- `path_block` は1つ以上の `path_step` を `->` で繋いだ連鎖である（空の `path` は静的エラー）。正書法は全ステップ間を `->` で繋ぐ形とする。
- `property_update`（`qualified_name ':=' value_or_call`）は、所有コンテナの直接 `mapping` が自分の `properties` を書き換えるための `path` ステップである（裁定 1A・2A）。`path_step` の位置にのみ現れ、`properties` 宣言・呼び出し引数など他の位置には置けない。
- `lambda_mapping` は `path` のステップとしてのみ現れる匿名遷移であり、値として変数に保持・受け渡しはできない。
- `match_expression` は `match_target` に対する分岐遷移である。各 case の値は文字列・数値・識別子のいずれか1トークンとし、ワイルドカードは識別子 `_` を用いる。
- 呼び出しの引数は `value_or_call` であり、入れ子呼び出しが可能（名前付き引数はない）。

### 2.6 境界点の宣言（標準、2026-12-24 確定）

世界と外が接する点は**境界点**であり、読み取りの点である**観測点**と、値の入口である**入力点**の2種だけがある。観測点と入力点を併せ持つ `shape` が**境界形**である。境界点は、2026-12-23 の昇格裁定（入力点の意味は「外の判断への依存の宣言」に限る）を受け、確定条件2つ（静的強制の実装と、第2の独立プログラムによる慣用）が揃った 2026-12-24 に標準として確定した。宣言面は次の4形であり、いずれも境界専用の実行意味論を持たず、既存の核への脱糖と静的検査（§5.7）および入口面の規則（§6.1）として実現する。

1. **境界形の指定**: `'boundary' 'shape' <名前> { ... }`。この `shape` が境界形であることを宣言する。印は静的検査の錨となるメタデータであり、実行意味は通常の `shape` と同一である。
2. **観測点の指定**: 境界形の内部でのみ、`'observe' 'mapping' <名前> ...` と書く。指定された `mapping` が観測点であり、その観測の純粋性は §5.7 の静的検査1で保証される。境界形の外で `'observe'` を付けた場合は構文エラーとする。
3. **入力点の宣言**: 境界形の内部でのみ、`'input' <名前>` と書く。パーサ段で既存の `unknown_decl`（`UnknownDecl`）へ直接脱糖する。したがって入力点は宣言済み未知そのものであり、第8公理の可視性（未解決としての列挙、§4.4・§5.6）は無変更で保たれる。入力点の意味は「介入が外の判断に依存することの宣言」に限る。型付きの外部値を受け取るチャネルではない（そのような力を足す変更は本確定に含めない）。
4. **呼び出し制限の宣言**: `'boundary' 'mapping' <名前> ...` と書かれた `mapping` は、境界形の内部からのみ呼び出せる（§5.7 の静的検査3）。

- `'boundary'`・`'observe'`・`'input'` はキーワードではなく文脈修飾子であり、識別子としての従来の使用（プロパティ名 `input`、写像名 `observe` 等）と衝突しない。
- 境界宣言は任意である。境界形を宣言しないプログラムには、§5.7 の検査と §6.1 の入口面の規則は適用されない。
- 実装注記: `docs/specs/language/BOUNDARY_NOTES.md`。実績: `programs/aquarium/`（境界形の模型による実証）、`programs/aquarium_dynamic/`（宣言構文を用いた第2の独立プログラム＝慣用）。

---

## 3. 型

核の型体系は次の通りである。**`Quantum`（および `Quantum<T>`・`Qubit`）は核の決定4・細部の決定5に従い核の型一覧から除外し、拡張へ移す。**

| 分類 | 型 | 備考 |
|---|---|---|
| 組み込み基本型 | `Boolean` | 初期値は `true`／`false` |
| 組み込み基本型 | `Number` | 浮動小数 |
| 組み込み基本型 | `String` | 文字列 |
| パラメータ付き型 | `Name<T, ...>`（例：`Topology<T>`） | 構文は一般形。型名に任意個の型引数を取る |
| 積型 | `A * B` | 右結合。括弧で結合を明示可（例：`(SourceStream * Position) * LexedToken`）。構成は `pair(a, b)`、射影は `fst`／`snd` |
| 名前付き型 | `space` 名、`shape` 名（完全名含む）、核 stdlib の ENTITY 名（`Sphere`、`Torus`、`KleinBottle`、`Position`、`SourceStream`、`LexedToken`、`LexerState` 等） | 対象・データ型として型位置に書ける |

- 型等価は構文的（および完全名正規化後の一致）で判定する。名前（完全名）が一致し、型パラメータが再帰的に等価なとき等価。
- 型別名・部分型・型推論は核に含めない。引数名を型の位置に書くと、その引数の宣言型に解決される（v3.2 からの引き継ぎ）。
- 積型の位相的性質（第4・第7公理の検証用）：次元は和、Euler 特性は積、向き付け可能性は論理積、基本群は直積（自明群 `0` が単位元）。

---

## 4. 名前・状態アクセス・衝突・未知の規則（v4 の中核意味論）

### 4.1 完全名と名前解決（第6公理・細部の決定2）

1. **包含の木と完全名（完全名）**:
   - 全ての要素（`space`、`shape`、`properties` 内の各 property、`mapping`、`unknown`）は包含の木（第2公理）の節点を成す。
   - ある要素の**完全名（完全名）**は、最も外側の `space` から包含を辿る経路を、大きい方から小さい方へピリオド `.` で連結して書く。
     - 例: `World`（最外 space）、`World.Town`（shape）、`World.Town.Inn`（入れ子 shape）、`World.Town.Inn.rest`（mapping）、`World.Town.Inn.rooms`（property）、`World.Town.MistCreature`（unknown）。
   - **完全名が要素の同一性を決める**。完全名が異なる同名の要素は別個の実体である。
2. **局所名の有効範囲（自コンテナ内限定）**:
   - ピリオドを含まない非修飾名（局所名）は、**自分のコンテナの中だけ**で有効である。
     - `space`／`shape` 内の `mapping` の本体では、自 `mapping` 自身の仮引数・ローカル `properties`・内部 `mapping`、および自 `mapping` を直接所有するコンテナ（その `space`／`shape`）の直接メンバー（`properties`・`mapping`・`shape`・`unknown`）が局所名として見える。
   - **スコープチェーン探索の禁止**: 親コンテナ・祖先コンテナ・兄弟コンテナ・他の `space` を遡って探索する方式は持たない。
3. **外部参照（完全名のみ）**:
   - 自コンテナ外の要素（他の `space`、親や子や兄弟の `shape`、他コンテナの `mapping` や `unknown`）を指す時は、**完全名のみ**を用いる。
   - 組み込み語彙（`Boolean`、`Number`、`String`、`pair`、`fst`、`snd`、核 stdlib エンティティ）はコンテナに属さない大域既定語彙として解決される。

### 4.2 状態アクセス規則（第5公理・核の決定2・細部の決定3・裁定 1A/2A/3A）

1. **役割分担と2つの正本（裁定 3A）**:
   - **プロパティ（`properties`）**: 個体（`space`／`shape`）の持続的な内部状態であり、持続的状態の正本である。読み書きは所有コンテナの直接 `mapping` のみに限定される。
   - **`path` を流れる値（`cv`）**: 写像の作業値（引数と結果の流れ）であり、実体の状態の複写を持ち回るためのものではない。状態遷移の正本の記録は `path` の流れが担う。
   - 持続的状態の正本（プロパティ）と状態遷移記録の正本（`path` の流れ）は別の対象の正本であって競合しない。
2. **`properties` の所有と読み書き限定（裁定 1A・2A）**:
   - ある `space` または `shape` が持つ `properties` を読み書きできるのは、**その所有コンテナに直接属する `mapping` だけ**である。
   - 書き換えは、所有コンテナに直接属する `mapping` の `path` ステップとして `名前 := 値`（`property_update`、左辺は局所名または自己所有の完全名）で記述する。
   - 外部（他の `space`、親・子・兄弟の別 `shape` に属する `mapping`、および独立所有コンテナを持たない入れ子 `mapping` を含む）から他コンテナの `properties` を完全名・非修飾名で直接参照・書き換えすることは静的エラーとする。
   - 外部とのやり取りは、必ず所有コンテナの `mapping` を呼び出し、引数および戻り値（`path` を流れる作業値）を経由して行う。
3. **mapping ローカルの `properties`**:
   - `mapping` が持つローカル `properties` は、その `mapping` 呼び出しの内部計算に閉じた一時束縛であり、外へ漏らさない。書き換え（`:=`）の対象外であり、ローカル `properties` や仮引数への書き換えは静的エラーとする。

### 4.3 名前衝突規則（核の決定3・細部の決定4）

- **同一コンテナ内の全衝突を静的エラーとする**。名前解決の優先順序に意味を委ねず、衝突そのものを構文後の静的解析で拒否する。
- 具体的には、以下をすべて静的エラーとする。
  1. 同一 `space`／`shape` 内でのメンバー名（`property` 名、`mapping` 名、`shape` 名、`unknown` 名）の重複・衝突。
  2. 同一 `mapping` 内での仮引数名・ローカル `property` 名・内部 `mapping` 名の重複・衝突。
  3. `mapping` の仮引数名・ローカル `property` 名が、所有コンテナの `property` 名・`mapping` 名・`shape` 名・`unknown` 名と衝突すること（**変数による `mapping` 名等の覆い隠し＝シャドーイングの全面禁止**）。
- 異なるコンテナ（完全名が異なる要素）同士で同じ局所名を持つことは、完全名が異なるため衝突しない。

### 4.4 未知の宣言と未定義名の扱い（第8公理・細部の決定7）

1. **宣言形**:
   - 意図した未知の実体（定まらないモンスター、外部意識体、未確定の遷移先など）は、コンテナのメンバーとして `unknown <名前>` と明示宣言する。
   - 宣言された未知はコンテナに属する完全名（例：`World.Forest.UnknownEntity`）を持つ。
2. **使用と通過の意味論**:
   - 宣言された未知は `path` のステップとして使える（自コンテナ内では局所名 `<名前>`、外部からは完全名 `<完全名>.<名前>`）。
   - 実行時、宣言済み未知ステップに到達した値は**そのまま通過する**（`cv` は変化しない）。
   - 型検査上も、宣言済み未知ステップは現在の型カーソルを保存して通過する（ただし静的検証・IR 出力において未知であることが隠蔽されてはならない）。
3. **未知の可視性（ツール要件）**:
   - コンパイラ・IR 生成器・静的検証器などのツールは、宣言された未知（およびその `path` 上での使用箇所）を常に「未解決（unresolved）」として列挙・可視化しなければならない。
4. **未宣言の未定義名**:
   - `unknown` 宣言がなく、かつ自コンテナ内定義・完全名定義・組み込み語彙のいずれにも解決できない名前への言及（ステップ名・識別子・呼び出し名・型名）は、打ち間違いと意図した未知を区別するため**静的エラー**とする。

---

## 5. 静的意味論

静的解析（AST 上の `SemanticAnalyzer` および IR 上の独立検証層 `verify`）は、次の規則を検査する。

### 5.1 構造・名前・アクセス検証（v4 追加規則）

1. **包含構造の検証**: `space` は最外のみ。`shape` は `space` または `shape` の内部のみ。
2. **衝突検証（§4.3）**: 同一コンテナ内のプロパティ名・引数名・`mapping` 名・`shape` 名・`unknown` 名の衝突、および変数による覆い隠しを静的エラーとして報告する。
3. **完全名・未定義名検証（§4.1・§4.4）**:
   - 局所名は自コンテナ内＋組み込み語彙のみで解決する（スコープチェーン探索なし）。
   - 完全名は最外 `space` から包含木を辿って解決する。
   - 解決できず、`unknown` 宣言にも該当しない名前は静的エラー。
4. **状態アクセス検証（§4.2）**:
   - 読み取り・書き換えの対象が `property` であるとき、参照元／書き換え元 `mapping` の所有コンテナと当該 `property` の所有コンテナが一致しなければ静的エラー。
   - `property_update`（`target := value_or_call`）の左辺 `target` は所有コンテナの直接 `property`（局所名または自己所有の完全名）に限る。他コンテナの `property`、`mapping` ローカルの `property`、仮引数、`mapping`・`shape`・`space`・`unknown`・組み込み語彙・未宣言名への書き換えは全て静的エラーとし、右辺 `value_or_call` の名前解決および型整合を検証する。
5. **二分検証（第1公理）**:
   - 対象（`space`、`shape`、`property`）を呼び出し構文 `name(...)` で呼ぶことは静的エラー。

### 5.2 代入検証（`properties` 初期値）

初期値が与えられた `property` に対して以下を検証する。

- `Boolean`: `true`／`false` 以外はエラー。
- `Number`: 数値として解釈できなければエラー。
- `String`、積型 `A * B`、パラメータ付き型（`Topology<T>` 等）: 型構造の整合を確認する（v3.2 では免除されていた範囲の厳格化可否は §8 未確定事項）。
- 名前付き型: 解決可能な型名（`space` 名、`shape` 名、核 stdlib ENTITY 名）でなければ `Unknown Type` エラー。

### 5.3 状態の分離検証

- 持続的状態の正本は所有コンテナの `properties`、作業値および状態遷移記録の正本は `path` の流れであり（裁定 3A）、`mapping` 外の他コンテナ状態を暗黙に参照・直接書き換えする記述は §5.1.4 により静的エラーとなる。

### 5.4 `path` の型連鎖と合成検証（第4公理）

空の `path` は静的エラーとする。宣言された始点型をカーソルとし、ステップごとに隣り合う終点と始点の一致を検証する。

- **名前付き `mapping`／核 stdlib 遷移（始点・終点付き）**: カーソルと始点型が等価でなければ合成エラー。カーソルは終点型に進む。
- **`fst`／`snd`**: カーソルが積型 `A * B` でなければ射影エラー。カーソルは成分型（`A` または `B`）に進む。
- **`pair(a, b)`**: 引数2つ必須。カーソルは引数から推論した積型 `Ta * Tb` になる。
- **`property_update` ステップ（`target := value_or_call`）**: §5.1.4 の所有権・対象種別・右辺型整合を検証し、現在の型カーソルを変更せずそのまま保存して通過する。
- **宣言済み `unknown` ステップ**: エラーにせずカーソルをそのまま通過させ、未解決一覧へ記録する（§4.4）。
- **型名ステップ（状態列）・`init`（v3.2 からの引き継ぎ）**:
  - 現行核の位相検証例との互換として、型名そのものがステップに現れる場合、Euler 特性が両方既知で異なれば Topological Violation（例：`Sphere` χ=2 → `Torus` χ=0 はエラー、向き付け可能性の変化 `Torus` → `KleinBottle` は許容）。
  - `init` ステップは始点型・終点型間で Euler 特性・向き付け可能性・基本群の保存（両方既知の場合）を検証し、カーソルを終点型へ進める。
- **`lambda`／`match`**: 内部の `path` を検証する。`match` の各 case は現在のカーソルから検証する。`lambda`／`match` の後のカーソルは不定（和型未導入のため）とする。
- **終点検証**: 宣言された終点型があり、カーソルが確定していて `init` を含まない `path` では、最終カーソルと終点型の等価を要求する。

### 5.5 `invariant` の検証と「未検証」の明記（第7公理）

1. **整形性検証**:
   - predicate 形は核の組み込み2種を定義する（未知 predicate は静的エラー）：
     - `preserves_euler_characteristic()`: 引数0必須（静的検証対象）。
     - `monotonic(<name>)`／`monotonic(<name>, <field>)`: 引数1〜2個。第1引数は識別子、第2引数は `Position` フィールド名（`line`／`column`／`offset`）。
   - comparison 形: `value_or_call ('<' | '>' | '=') value_or_call`（実行時検証対象）。
2. **IR 上の独立静的検証（`verify`）**:
   - §5.4 の鏡像規則に加え、宣言された `preserves_euler_characteristic()` について、コンテナ宣言時はそのコンテナの全名前付き `mapping`、単独 `mapping` 宣言時はその `mapping` の始点型と終点型の Euler 特性（χ）を比較し、両方判明し異なれば違反を報告する。
3. **「未検証」の明記義務（第7公理）**:
   - 宣言された `invariant` が、型情報不足・位相不変量（χ等）の未定義・あるいは静的検証対象外の述語／比較式であるために静的に検証できない場合、検証器は黙って成功とせず、当該 `invariant` を**「未検証（unverified）」として理由とともに明記・列挙**しなければならない。

### 5.6 未知の列挙（第8公理）

- IR 生成および静的検証の出力には、宣言された `unknown` の一覧および `path` 内での使用箇所（完全名・行・列）を「未解決（unresolved）」として必ず含める。

### 5.7 境界の静的検査（標準、2026-12-24 確定）

§2.6 の境界宣言に対する静的検査は次の3件であり、静的解析（`SemanticAnalyzer`）と IR 上の独立検証層（`verify`）の双方で同一規則を検査する（二重化）。

1. **観測の純粋性**: 観測点として指定された `mapping` から辿れる呼び出しの推移閉包（`path` ステップとローカル `properties` 初期化子の双方を含む）に、プロパティ書き換え（`property_update`）が1つも無いこと。違反は静的エラーとする。
2. **介入の入力点通過**: 境界形の写像のうち、観測点ではなく状態を変えうるもの（介入写像）は、その `path` の中で当該境界形自身の入力点（宣言済み未知）を必ず通ること。違反は静的エラーとする。
3. **迂回の禁止**: `'boundary' 'mapping'` として宣言された `mapping` への呼び出しは、呼び出し側の直接の所有コンテナが境界形である場合のみ許可する。それ以外からの呼び出しは静的エラーとする。判定は状態アクセス規則（§4.2）と同じく、呼び出し側の所属で行う。

プログラムの入口を境界形の写像だけに限る規則は静的検査ではなく実行環境側の規則であり、§6.1 に置く。

---

## 6. 動的意味論

### 6.1 プログラムの初期化と実行入口

- プログラム内の全 `space` および包含される `shape` ツリーを宣言順に初期化し、それぞれの `properties` を所有コンテナに紐づけて初期化する。
- 入口は `main`（現行互換；完全名指定や複数 `space` 時の入口指定は §8 未確定事項）。
- **入口面の規則（実行環境側、標準）**: プログラムが境界形（§2.6）を宣言している場合、解釈系／CLI の入口として呼べるのは境界形に直接属する `mapping` のみであり、それ以外の `mapping` を入口として呼ぶことはエラーとする。境界形を宣言しないプログラムには適用されない。これは静的検査（§5.7）ではなく実行環境側の規則であり、実行時の権限トークン等の機構は用いない。
- `mapping` のローカル `properties` は呼び出しのたびに宣言順で先行評価・初期化される。後続の初期値は先行するローカル値を参照できる。
- 再帰は `mapping` 呼び出しによる（現行実装の深さ上限は10、末尾再帰最適化なし）。

### 6.2 現在の値（`cv`）の流れとステップ実行

`path` は写像の作業値である現在の値 `cv` を左から右へ渡し、状態遷移の正本の記録を担う（核の決定2・裁定 3A）。`mapping` 呼び出し時、`cv` の初期値は第1引数の値（引数がなければ `None`）。

v4.0 では同一コンテナ内の名前衝突が静的エラーとして排除されているため（§4.3）、ステップの解決は衝突による順序依存を持たない。ステップは種別に応じて一意に解釈される：

1. **所有コンテナの `property` 書き換え（`target := value_or_call`）**: 右辺を評価し、所有コンテナの該当 `property` の持続状態を更新する（型に応じた強制を初期化と同一規則で適用）。実行トレースに更新対象（完全名）と変更前後の値を記録する。`path` を流れる作業値 `cv` は変化せず、そのまま次ステップへ通過する（裁定 1A・2A・3A）。
2. **変数参照（引数・ローカル `property`・所有コンテナの `property`）**: `cv` はその値になる。
3. **`fst`／`snd`**: `cv` が `Pair` なら成分を取り出す。`Pair` でなければ `cv` は変わらない。
4. **`pair(a, b)`**: 引数を評価して `Pair` を作り `cv` とする。
5. **定義済み `mapping`（局所名または完全名）**: 明示引数があればそれを、なければ `cv` を単一引数として呼び出し、戻り値が `cv` になる。
6. **核 stdlib の外部遷移**: §6.4 に従い評価し、結果が `cv` になる。
7. **宣言済み `unknown`（局所名または完全名）**: 値はそのまま通過し、`cv` は変わらない（第8公理）。
8. **従来語彙（`init`・型名ステップ）**: `cv` は変わらない（`end` の扱いは §8 参照）。

`lambda` ステップは新しいローカルフレームで内部 `path` を実行し、結果を `cv` とする。

### 6.3 `match`

- 対象（`match_target`）を変数（§4.1・§4.2 の規則に従う）として解決する。解決できず、対象が `fst`／`snd` の場合は `cv`（`Pair`）の成分を使う。
- 対象値を文字列化し、case の値と文字列として比較する。最初に一致した case の `path` を実行し、結果を `cv` とする。ワイルドカード `_` は任意の値に一致する（書かれた位置で評価）。
- 一致する case がない場合の挙動（素通りかエラーか）は §8 未確定事項。

### 6.4 核 stdlib と外部遷移

- `src/stdlib/*.htf` は言語の構文ではなく、ENTITY 宣言のデータ形式である（なお `quantum.htf` は拡張扱い）。
- 核で実行時に実体を持つ外部関数は次の4つ（引数は評価済みで渡る）：
  - `token(x)`／`token(kind, value)`: トークン文字列を生成。
  - `init_pos(line, column, offset)`: `Position`（辞書）を生成。
  - `read_char(stream)`: `Pair(残りの文字列, 先頭1文字)`。空文字列では `Pair("", "")`。
  - `advance_pos(pair(pos, char))`: `offset` を1進め、`char` が `"\n"`（2文字）または改行文字なら `line` を進めて `column` を0に、そうでなければ `column` を1進める。
- 上記以外の核 stdlib 外部遷移は第1引数の値（なければ名前そのもの）を返す。

### 6.5 実行時アサーション（`invariant`）

実行時検査の対象は comparison 形と `monotonic` である（`preserves_euler_characteristic` は静的検証対象）。Interpreter と生成 C99 の双方で同一規則を適用する。

- **検査点**:
  - `space`／`shape` の `invariant`: (a) そのコンテナの `properties` 初期化完了直後。(b) 所有コンテナの `mapping` 実行完了直後（ローカルフレーム終了後；`property_update` による書き換えを含む場合も更新後の値で再検査される）。
  - `mapping` の `invariant`: (c) ローカル `properties` 初期化直後。(d) `path` 実行完了直後（フレーム終了前。ただし再帰巻き戻しでの誤検出を避けるため、ローカル束縛を対象とする `monotonic` は (c) のみ評価）。
  - 成功時は出力を出さない。
- **評価規則**:
  - comparison: 両辺が数値強制可能（数値・数値文字列、`Boolean` 除く）なら数値として `<`／`>`／`=` を比較。数値強制不可の場合、`=` は値等価、`<`／`>` は評価エラー＝違反扱い（fail-closed）。
  - `monotonic(name)`／`monotonic(name, field)`: 対象を解決し数値化（未解決・フィールド欠如・非数値は違反扱い）。宣言ノードごとに前回値を保持し、2回目以降に `現在値 < 前回値` なら違反。
- **違反時の挙動**:
  - `[Invariant] Violation: <正規形> at <line>:<column>` で始まるエラーを出し、実行を終了コード 1 で中断する。

---

## 7. 拡張（核の外）

以下は核（第2層）に含まれない。全仕様文書の詳細な分類は `docs/specs/EXTENSIONS.md` を正本とする。

- **量子拡張（核の決定4・細部の決定5）**: `Quantum` 型・`Quantum<T>`・`Qubit`・`Measurement`・量子ゲート・ユニタリ変換・重ね合わせ／エンタングルメント。核には予約語 `quantum`／`Quantum` のみ残し、現在の測定挙動は現状凍結・予約とする。量子を使用する既存例（`examples/01, 03, 04, 05, 06`）は「拡張の例」として位置づける。
- **境界点は標準として確定済み（2026-12-24）**: 観測点・入力点・境界形は拡張ではなく標準である（宣言面 §2.6、静的検査 §5.7、入口面の規則 §6.1）。なお本確定は宣言面と静的検査によるものであり、`Observable<T>` という型構文を標準に含めるものではない（§3 の型一覧に観測用の型は無い）。
- **予約語拡張**: `topology`／`transform`／`verify` を使う構文。
- **型・性質体系の拡張**: `Collection<T>`、依存型、和型、型推論、部分型、型別名、任意述語・量化子を含む一般の保存性質体系。
- **圏論の高度構成・自己ホスティング・TQFT・未実装 stdlib 群**（database / network / security / concurrency / event / io 等）。
- **旧 v3 設計メモ群**: `core-language-spec.md`、`type-system-spec.md`、`operator-spec.md`、`namespace-spec.md`、`memory-model-spec.md` 等は拡張・設計メモ扱いとし、核と重なる部分では `axioms.md` および本書 v4.0 が優先する。

---

## 8. 既知の未確定事項（Captain 裁定待ち）

意味を変える判断が要るため、v4段（基礎の再建）では勝手に決めず一覧化する。

1. **所有コンテナ内での `properties` 書き換え構文** — **解消（裁定 1A・2A・3A、2026-12-23）**: 所有コンテナの直接 `mapping` のみが自分の `properties` を `path` ステップ `名前 := 値`（`property_update`）で書き換えられる構文を導入し、役割分担（プロパティ＝持続的内部状態の正本、`path` の値＝写像の作業値かつ状態遷移記録の正本）を §0・§2.5・§4.2・§5.1.4・§5.3・§5.4・§6.2・§6.5 に明記した。他コンテナおよび `mapping` ローカル `properties` への書き換えは静的エラーとする（実装詳細: `docs/specs/language/STATE_NOTES.md`）。
2. **`mapping` 内部のローカル `properties` の位置づけ**: 第1公理「射は場所を持たない」・核の決定2「`properties` は `space`／`shape` の内部状態」に対し、現行 v3.2（`examples/04, 15, 16, 17`）では `mapping` 内にローカル `properties` を書いている。本書では一時ローカル束縛として引き継いだが、将来的に `let` 等の別構文へ分離するか維持するか。
3. **入れ子 `mapping` からの親 `mapping` ローカル束縛・所有コンテナ `properties` へのアクセス範囲**: 細部の決定2「親や兄弟を探し回る方式は無し」と第2公理「`mapping` は内部に `mapping` を持てる」の交点で、内部 `mapping` が外側 `mapping` の引数や所有 `space`／`shape` の `properties` を局所名で見えるか、完全名／引数渡しのみとするか。
4. **`init` と `end` の核語彙としての位置づけ**: 既存 `examples` 17本に頻出する `init` と `end` を、v4 の第8公理（未宣言未定義名は静的エラー）導入時に核の組み込み語彙として正式定義するか、各例で `unknown end` 等と宣言させるか。
5. **`match` の網羅性**: 不一致時にエラーとするか、現状の素通り（`cv` 不変）を正とするか。
6. **`lambda` パラメータへの値束縛**: 現状は宣言のみで値が渡らない。`cv` を束縛するか。
7. **再帰深さ上限10の位置づけ**: 言語仕様とするか、実装制限として外すか。
8. **入口名 `main` の固定と複数 `space` 時の入口指定**: 完全名体系導入後、入口を `<Space名>.main` として解決するか、CLI 引数で完全名指定可能にするか。
9. **初期値のない `property` の型検証と `String`/積型/`Topology<T>` の代入検証**: 未知型名や型不一致を厳格にエラーとするか。
10. **`path` の `->` 省略・末尾 `->` の厳格化**: 正書法（`->` 必須）のみを許すか。
11. **`path` 内の型名ステップ（状態列）と第1公理の整合**: `examples/02, 09` のような `Sphere -> Torus` 形式を第1公理（対象は呼ばれない）との関係で特別構文として維持するか改めるか。
