# TOPOS-Ξ 文法仕様（言語核凍結版）

Version: 3.2
Status: **Frozen Core**（第5段改訂: `invariant` 導入、2026-12-22）
Last Updated: 2026-12-22
正本実装: `src/compiler.py`（SemanticAnalyzer / Interpreter）、`src/lexer.py` / `src/parser.py` / `src/ast_nodes.py`、`src/ir.py`、`src/verify.py`、`src/codegen.py` ＋ `topos.py` CLI
凍結宣言と判断記録: `core-freeze.md`（同ディレクトリ）

本書は実装と examples 17本から逆算して改訂した（v3.1）。第5段（2026-12-22）にて、工程表で予定されていた保存性質の宣言構文 `invariant`（最小形）と言語検証層（`verify`）を導入する改訂を行い v3.2 とした。旧版（v3.0 Draft、2024-12-27）に
なかった match・lambda・積型・引数付き mapping・properties 内の関数呼び出し等を載せ、
実装にない主張（shape 定義、依存型、Observable 等）は「拡張」として核から分離した。
本書と実装が食い違う箇所の裁定は `core-freeze.md` §3、第5段改訂の記録は `core-freeze.md` §6 に記録する。

## 0. 言語核（凍結対象）

核は3点に収束する。これ以外は拡張であり、核の凍結を壊さずに後から足す。

1. **space ＝ 状態の器**。プログラムは space の列であり、space が状態と遷移を束ねる。
2. **properties ＝ 型付き状態**。space と mapping が持つ、型と初期値を持つ状態宣言。
3. **mapping ＋ path ＝ 遷移連鎖**。mapping は名前付き遷移、path は現在の値（cv）を
   左から右へ渡すステップの連鎖である。

分岐は match、匿名遷移は lambda が担い、核に含める（examples 05/06 で実使用）。
型は Boolean / Number / String / Qubit 等の具体型に、`Topology<T>` / `Quantum<T>`
等のパラメータ付き型と積型 `A * B` を加えたもの。
保存性質の宣言構文（`invariant`）は第5段改訂で最小形（predicate 形2種および比較形）を導入済みである。

## 1. 字句文法

```bnf
keyword        ::= 'space' | 'mapping' | 'path' | 'properties' | 'match'
                 | 'invariant' | 'Boolean' | 'Number' | 'String'
reserved       ::= 'shape' | 'quantum' | 'topology' | 'transform' | 'verify'
identifier     ::= (letter | '_') (letter | digit | '_')*
number_literal ::= digit+ ('.' digit*)?
string_literal ::= '"' (改行と '"' 以外の任意の文字)* '"'
operator       ::= '->' | '=' | '<' | '>' | '*' | '+' | '-' | '/'
delimiter      ::= '{' | '}' | '(' | ')' | '[' | ']' | ',' | ';' | ':'
comment        ::= '//' 行末まで
whitespace     ::= ' ' | '\t' | '\n'
```

- キーワードは上記9語（第5段で `invariant` を追加）。`Boolean` / `Number` / `String` は型名であると同時にキーワード。
- `reserved` の5語は予約語だが、核の構文では使わない（拡張用。§6）。
  大文字始まりの `Topology` / `Quantum` はキーワードではなく識別子である。
- 数値リテラルに負号・指数表記はない。意味論上は浮動小数（Number）。
- 文字列にエスケープ処理はない。`"\n"` はバックスラッシュと n の2文字であり、
  改行文字ではない（examples 15 の `char_nl` はこの2文字。`advance_pos` が
  この文字列を改行として特別扱いする。§5.4）。
- 演算子 `+` `-` `/` と区切り子 `[` `]` `;` は字句として存在するが、核の構文では
  使わない。中置式はない。
- 識別子に使えるのは ASCII 英字・数字・アンダースコアのみ。

## 2. 構文文法

```bnf
program            ::= space_definition*

space_definition   ::= 'space' identifier '{' properties_block? mapping_definition* '}'

properties_block   ::= 'properties' '{' (property_definition | invariant_decl)* '}'
property_definition::= identifier ':' type_expression ('=' value_or_call)?
invariant_decl     ::= 'invariant' (predicate_call | comparison)
predicate_call     ::= identifier '(' (value_or_call (',' value_or_call)*)? ')'
comparison         ::= value_or_call ('<' | '>' | '=') value_or_call

mapping_definition ::= 'mapping' identifier '(' parameter_list? ')'
                       ( ':' type_expression '->' type_expression
                       | '->' type_expression )?
                       '{' properties_block? path_block '}'

parameter_list     ::= parameter (',' parameter)*
parameter          ::= identifier ':' type_expression

type_expression    ::= type_atom ('*' type_expression)?
type_atom          ::= '(' type_expression ')'
                     | type_name ('<' type_expression (',' type_expression)* '>')?
type_name          ::= identifier | 'Boolean' | 'Number' | 'String'

path_block         ::= 'path' '{' path_step ('->' path_step)* '}'
path_step          ::= lambda_mapping | match_expression | value_or_call

lambda_mapping     ::= '(' parameter_list? ')' '{' path_block '}'

match_expression   ::= 'match' '(' identifier ')' '{' match_case* '}'
match_case         ::= match_value '->' '{' path_block '}'
match_value        ::= string_literal | number_literal | identifier

value_or_call      ::= identifier ('(' (value_or_call (',' value_or_call)*)? ')')?
                     | number_literal
                     | string_literal
```

構文上の注意（実装の現状を含む）:

- プログラムは space の列のみ。トップレベルに mapping や式は置けない。
  空プログラムも構文上は許される。
- properties_block は space / mapping の先頭に最大1つ。区切り記号はなく、
  改行にも意味はない。初期値は value_or_call のみで、中置式・負数は書けない。
  `true` / `false` は識別子として読まれる（Boolean の初期値として意味論が解釈）。
- mapping の型注釈は2形: `: Source -> Target`（始点と終点）と `-> Target`（終点のみ）。
  関数型 `A -> B` は一般の型式としては存在しない。`->` が現れるのは mapping の
  型注釈と path の連鎖、match の case のみである（棚卸し時の「関数型」はこの注釈を指す）。
- 積型 `A * B` は右結合。括弧で明示できる（examples 13 の `(SourceStream * Position) * LexedToken`）。
- パラメータ付き型 `Name<T, ...>` は任意の型名に使える。`Topology<T>` / `Quantum<T>`
  もこの一般形の一例であり、構文上の特別扱いはない。
- path のステップ間では `->` を省略でき、末尾の `->` も許される（実装の寛容さ。
  正書法は `->` で繋ぐ形）。空の path は構文上読めるが意味論でエラー（§4）。
- match の対象は識別子1つ。case の値は文字列・数値・識別子のいずれか1トークン。
  ワイルドカードは識別子 `_`。
- lambda は path のステップとしてのみ現れる。値として保持・受け渡しはできない。
- 呼び出しの引数は value_or_call のみ（入れ子呼び出し可）。名前付き引数はない。
- `invariant` は space または mapping の `properties` ブロック内で property 定義と混在できる。
  判別規則: `invariant` の直後が識別子かつその次が `(` なら predicate 形（引数0でも `()` 必須）、
  それ以外は comparison 形として `value_or_call`・比較演算子（`<` / `>` / `=`）・`value_or_call` の順に読む。
  既知の制限として、comparison の左辺に裸の呼び出し（例: `fst(p) > 0`）を書くと predicate 形として読まれる。

## 3. 型

| 分類 | 型 | 備考 |
|---|---|---|
| 組み込み | `Boolean` | 初期値は `true` / `false` |
| 組み込み | `Number` | 浮動小数 |
| 組み込み | `String` | |
| 組み込み（stdlib＋実行時特別扱い） | `Qubit` | 初期値 `"0"` / `"1"` / その他（重ね合わせ） |
| パラメータ付き | `Topology<T>`、`Quantum<T>`、任意の `Name<T, ...>` | 構文は一般形。意味論上の特別扱いは代入検証の免除のみ |
| 積型 | `A * B` | 値は Pair。射影は `fst` / `snd`、構成は `pair(a, b)` |
| 名前付き型 | space 名、stdlib の ENTITY 名（Sphere、Torus、Position、LexerState 等） | 型名として使える |

型等価は構文的である。名前が一致し、パラメータが再帰的に等価なとき等価。
別名・部分型・型推論はない。引数名を型の位置に書くと、その引数の宣言型に解決される。

## 4. 静的意味論（SemanticAnalyzer）

検証は次の範囲に限る。これ以外（未定義ステップ名等）は検証されない（§7 の残件）。

1. **代入検証**: properties の初期値がある場合のみ。
   - `Boolean`: `true` / `false` 以外はエラー。
   - `Number`: 数値として読めなければエラー。
   - `String`、積型、`Topology<T>`、`Quantum<T>`: 検証なし。
   - 名前付き型: シンボル表（space 名または stdlib ENTITY）に存在すれば可、
     なければ `Unknown Type` エラー。初期値のない property は型の存在を検証しない。
2. **path の型連鎖**: 宣言された始点型をカーソルとし、ステップごとに照合する。
   - 名前付き mapping / stdlib の遷移（INPUT/OUTPUT 付き）: カーソルと始点型が
     等価でなければ合成エラー。カーソルは終点型に進む。
   - 型名そのものがステップの場合（状態列）: 遷移先の状態として扱う。
     Euler 特性が両方既知で異なる場合は Topological Violation
     （Sphere χ=2 → Torus χ=0 は弾かれる）。向き付け可能性の変化は許す
     （Torus → KleinBottle は正しい例。2026-12-21 Captain 裁定）。
   - `fst` / `snd`: カーソルが積型でなければ射影エラー。カーソルは成分型に進む。
   - `pair(a, b)`: 引数2つ必須。カーソルは引数から推論した積型になる。
   - `init`: 宣言された始点型と終点型の間で、Euler 特性・向き付け可能性・
     基本群の保存を検証する（いずれも両方既知の場合）。カーソルは終点型になる。
   - lambda / match: 内部の path を検証する。match の各 case は現在のカーソルから
     検証する。lambda / match の後のカーソルは不定（None）となり、
     後続ステップの合成検証は行われない。
   - 未定義のステップ名（`end` 等）: 検証なしで通過する。
3. **終点検証**: 宣言された終点型があり、カーソルが確定していて、`init` を
   含まない path では、最終カーソルと終点型の等価を要求する。
4. **積型の性質**: 次元は和、Euler 特性は積、向き付け可能性は論理積、
   基本群は直積（自明群 `0` は単位元）。
5. **警告**: 波動関数の崩壊（EFFECT: Collapse_Wavefunction、すなわち Measurement）を
   含む path では警告を出す。エラーにはならない。
6. 空の path はエラー。
7. **`invariant` の整形性検証（SemanticAnalyzer）**:
   - predicate 形は組み込み2種のみ許可する（未知 predicate は `SemanticError`）:
     - `preserves_euler_characteristic()`: 引数ゼロ必須（静的検証専用）。
     - `monotonic(<name>)` / `monotonic(<name>, <field>)`: 引数1〜2個。第1引数は裸の識別子、第2引数は Position フィールド名（`line` / `column` / `offset` のいずれか）。
   - comparison 形は静的には追加検証しない（被演算子の名前解決は実行時）。
8. **IR 上の静的検証（`src/verify.py` / `topos.py verify`）**:
   - AST → IR 変換後の `IRProgram` と stdlib シンボル表から独立して動作する静的検証層。
   - `SemanticAnalyzer.analyze_path` の鏡像規則（型連鎖・射影・`pair`・型名ステップの Euler 特性保存・`init` の χ/向き付け可能性/基本群保存・空 path・終点検証）を IR 上で実行し、遷移ごとの問題を列挙する。
   - 宣言された `preserves_euler_characteristic()` について、space 宣言時はその space の全名前付き遷移、mapping 宣言時はその遷移の `input_type` と `output_type` の Euler 特性（χ）を比較し、両方判明し異なれば違反を報告する（片方でも不明ならスキップ）。

## 5. 動的意味論（Interpreter）

### 5.1 実行の入口と状態

- 全 space の properties を宣言順に初期化し、mapping を登録する。
- 入口は `main` という名前の mapping。なければ何も実行されない
  （examples 03 は入口名が `main_flow` のため実質未実行）。
- mapping のローカル properties は呼び出しのたびに宣言順で初期化される（先行評価）。
  後続の初期値は先行するローカル値を参照できる（examples 16/17 の lexer）。
- 変数解決は、内側のスコープ（引数＋ローカル properties）から外側へ、
  最後に全 space の properties を探す。
- 再帰は mapping 呼び出しによる。深さ上限は10で、超えると実行時エラー。
  末尾再帰最適化はない。

### 5.2 現在の値（cv）の流れ

path は現在の値 cv を左から右へ渡す。mapping 呼び出し時、cv の初期値は
第1引数の値（引数がなければ None）。

ステップの解釈は次の優先順:

1. 変数名（呼び出しでない識別子で、変数として解決できるもの）: cv はその値になる。
2. `fst` / `snd`: cv が Pair なら成分を取り出す。Pair でなければ cv は変わらない。
3. `pair(a, b)`: 引数を評価して Pair を作り cv とする。
4. `Measurement`: cv が量子状態なら測定して結果（`"0"` / `"1"`）を cv とする。
   cv が量子状態でなければ、space の properties 中の量子状態を測定するが
   cv は変わらない（examples 05/06 で出力が None になるのはこのため。
   04 は引数で渡された Qubit が cv のため測定結果が返る）。
5. 定義済み mapping 名: 明示引数があればそれを、なければ cv を単一引数として呼ぶ。
   戻り値が cv になる。
6. stdlib の外部遷移名: §5.4 の通り評価し、結果が cv になる。
7. それ以外（`init`、`end`、未定義名、型名）: cv は変わらない。

lambda ステップは新しいスコープで内部 path を実行し、結果を cv とする。
lambda のパラメータには値は束縛されない（宣言のみ）。

### 5.3 match

- 対象識別子を変数として解決する。解決できず、対象が `fst` / `snd` の場合は
  cv（Pair）の成分を使う（examples 14 の `match(snd)`）。
- 対象値を文字列化し、case の値と文字列として比較する。最初に一致した case の
  path を実行し、結果を cv とする。`_` は任意の値に一致する（書かれた位置で評価）。
- 一致する case がなければ cv は変わらない。網羅性は要求されない（§7 の残件）。

### 5.4 stdlib と外部遷移

- `src/stdlib/*.htf` は言語の構文ではなく、ENTITY 宣言のデータ形式である。
  ENTITY 名・CLASS・INPUT/OUTPUT・PROPERTIES（Euler 特性・次元・向き付け可能性・
  基本群）・EFFECT・FUNCTION 名がシンボル表に登録される。
- 実行時に実体を持つ外部関数は次の4つ。引数は評価済みの値で渡る。
  - `token(x)` / `token(kind, value)`: トークン文字列を作る。
  - `init_pos(line, column, offset)`: Position（辞書）を作る。
  - `read_char(stream)`: `Pair(残りの文字列, 先頭1文字)`。空文字列では `Pair("", "")`。
  - `advance_pos(pair(pos, char))`: offset を1進め、char が `"\n"`（2文字）または
    改行文字なら行を進めて列を0に、そうでなければ列を1進める。
- 上記以外の外部遷移は、第1引数の値（なければ名前そのもの）を返す。
- `Qubit` の初期化: `"0"` は |0>、`"1"` は |1>、それ以外は等振幅の重ね合わせ。
  Measurement は振幅の2乗の確率で崩壊する（乱数。結果は非決定的）。

### 5.5 呼び出し引数の評価

- `pair` / `fst` / `snd` は引数位置でも使える（`fst(state)` 等）。
- 定義済み mapping の呼び出しは引数を評価して渡す。
- 外部遷移の呼び出しは §5.4。
- 未定義名の呼び出しは名前そのものを返す。未定義の識別子は名前そのものが値になる。

### 5.6 実行時アサーション（`invariant`）

実行時検査の対象は comparison 形と `monotonic` である（`preserves_euler_characteristic` は静的専用で実行時は何もしない）。Interpreter と生成 C99（`src/codegen.py` + `src/runtime/topos_runtime.h`）の双方で同一規則を適用する。

- **検査点**:
  - space の invariant: (a) その space の properties 初期化完了直後。(b) 任意の mapping 実行完了直後（ローカルスコープの pop 後、初期化済み全 space 分を再評価）。
  - mapping の invariant: (c) その mapping のローカル properties 初期化直後。(d) その mapping の path 実行完了直後（scope pop の前）。ただし、再帰呼び出しの巻き戻し時に古いフレームのローカル値を比較してしまうのを避けるため、mapping 自身のローカル束縛（引数・ローカル property）を対象とする `monotonic` は (c) のみで評価する。
  - 成功時は何も出力しない（既存トレースを不変に保つ）。
- **評価規則**:
  - comparison: 左右を §5.5 と同じ規則で評価する。両辺が数値強制可能（数値または数値文字列、`Boolean` 除く）なら数値として `<` / `>` / `=` を比較する。数値強制できない場合、`=` は評価値同士の等価（`QuantumState` は文字列表現で比較）、`<` / `>` は評価エラー＝違反扱い（fail-closed）とする。
  - `monotonic(name)` / `monotonic(name, field)`: 変数を解決し（第2引数がある場合は Position の該当フィールドを取り出し）数値化する（未解決・非辞書・フィールド欠如・非数値は評価エラー＝違反扱い）。宣言ノードごとに前回値を保持し、初回評価は基準値の確立のみで違反にならず、2回目以降に `現在値 < 前回値` なら違反とする（前回値は評価ごとに更新）。
- **違反時の挙動**:
  - `[Invariant] Violation: <正規形> at <line>:<column>` で始まるメッセージを出し、Interpreter は `RuntimeError` 送出（`topos.py run` 終了コード 1）、生成 C は `stderr` へ出力して終了コード 1 で終了する。

## 6. 拡張（核の外）

次は核に含まれない。仕様書に記述があっても、凍結された核の保証対象ではない。

- `shape` 定義（予約語のみ。構文・意味論とも未実装）
- 予約語 `quantum` / `topology` / `transform` / `verify` を使う構文
- `Observable<T>`、`Collection<T>`、依存型、型推論、部分型
- 保存性質の一般体系（`invariant` の最小形——`preserves_euler_characteristic()`・`monotonic`・comparison——は第5段で導入済み。それ以外の性質体系・任意述語・量化子等は拡張のまま）
- 量子ゲート・ユニタリ変換の体系（核にあるのは Qubit と Measurement のみ）
- 圏論の高度な構成（Functor、自然変換等は stdlib の名前としてのみ存在）
- 自己ホスティング（Phase 8）、TQFT（Phase 9）
- stdlib 仕様のうち対応する `.htf` 実装がないもの
  （database / network / security / concurrency 等）
- 名前空間、メモリモデル、演算子体系の各仕様書（`namespace-spec.md` 等）は
  拡張の設計メモであり、核の規範ではない

## 7. 既知の未確定事項（凍結に含めない）

意味を変えるため Captain 裁量級とし、本段では変更せず一覧化する。
詳細と理由は `core-freeze.md` §4。

- match の網羅性（不一致時にエラーとするか、現状の素通りを正とするか）
- 未定義ステップ名・未定義呼び出しの素通り（`end` を核の語彙とするか）
- space 内の未知トークンを黙って読み飛ばすパーサの寛容さ
- lambda パラメータへの値束縛
- Measurement が cv を更新しない場合の扱い
- 再帰深さ上限10の位置づけ
- 入口名 `main` の固定
