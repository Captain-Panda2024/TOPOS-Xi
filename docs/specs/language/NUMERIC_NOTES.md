# TOPOS-Ξ 実装段「数値演算（電卓程度）」実装注記（NUMERIC_NOTES）

- **作成日**: 2026-12-24
- **位置づけ**: **第2層「言語核（標準）」の意味論変更（力を増やす変更。裁定済み）**。土台はブランチ `v4-foundation`（HEAD `246cea8`）。
- **規範根拠**:
  - 言語構築における演算導入範囲の指針（形式言語の設計論）: **演算の範囲は、守る静的検査（名前の静的解決、観測純粋性の静的判定、入力点通過の判定、評価の終了性）から逆算して決め、必要を満たす最も弱い力を選ぶ。**
  - Captain 裁定（2026-12-24）: **計算は電卓程度**。
  - 更新済み規範仕様: `docs/specs/language/grammar-spec.md`（§0, §1, §2, §2.3, §2.5, §3, §5.4, §5.5, §5.7, §6.2）。
  - 参照注記: `NAMES_NOTES.md`、`SHAPE_NOTES.md`、`UNKNOWN_NOTES.md`、`STATE_NOTES.md`、`BOUNDARY_NOTES.md`、`DYNAMIC_NOTES.md`、`programs/logistics/LOGISTICS_NOTES.md`。

---

## 1. 導入した範囲と入れなかったもの

### 1.1 導入した範囲（電卓程度）

1. **四則演算と括弧**:
   - 数（`Number`）に対する中置演算 `+` `-` `*` `/`、単項負号 `-`、および括弧 `(` `)` による結合。
   - 優先順位は通常の算術規則（`*` `/` が `+` `-` より強く、いずれも左結合）。被演算子は値・呼び出し・演算結果から成る有限の木。
2. **書ける場所（値が書ける全ての場所）**:
   - `properties` 初期値（コンテナ `properties` および `mapping` ローカル `properties`）
   - プロパティ書き換え（`:=`）の右辺
   - 写像・組み込み・外部関数の引数
   - 動的生成拡張 `spawn(Species, prop = expr, ...)` の初期引数
   - `invariant` 比較式（`<` `>` `=`）の両辺
   - `path` の値の位置（ステップとして評価し結果を `cv` に渡す）
3. **数の意味論と電卓式表示**:
   - 電卓の数（倍精度浮動小数相当）として小数を普通に許す。
   - 表示は電卓式とし、整数値のときは小数点以下を出さない（例：`3.0` → `"3"`、`6 / 2` → `"3"`、`10 / 4` → `"2.5"`、`-0.0` → `"0"`、`0.1 + 0.2` → `"0.3"`、`1 / 3` → `"0.333333333333333"`）。
   - 有効桁 15 桁の一般形式（`%.15g`、`-0.0` → `0.0` 正規化）を Python 解釈系と C99 ランタイムで完全に統一し、実行トレースのバイト一致を保証する。
   - これにより `LOGISTICS_NOTES.md` §2.2 (B) #5 で実測されていた「`live_n: Number = count_of(Parcel)` が `3.0` になって `match(live_n)` の `"3"` と照合しない」傷を解消した。
4. **ゼロ除算の明示検出**:
   - 除数が `0` のとき黙って `inf` や `nan` を返さず、Python 側・C 側の双方で即座に実行時エラー（`Division by zero`、終了コード 1）として検出・中断する。
5. **比較**:
   - `invariant` の `<` `>` `=` は数（および両辺の数値演算式）に対して通常の数値比較として評価する。さらに `invariant` のパーサ判別規則を改善し、`invariant count_of(Parcel) < capacity + 1` や `invariant f(x) + 1 > 0` のように呼び出しを含む比較式も曖昧なく記述可能とした。

### 1.2 入れなかったもの（電卓の範囲を超えるもの）

- 数学関数・累乗（`**` / `^`）・剰余（`%`）・整数除算（`//`）など科学電卓・一般計算機の機能。
- 式の中での書き込み（`:=`）・生成（`spawn`）・消滅（`despawn`）・反復（`for_each`）。式は純粋に値を計算するだけであり、副作用は `path` ステップ側に限定する。
- 無制限の計算（ループ構文や無制限再帰を式の中に持ち込まない。既存の再帰深さ上限 10 を式内呼び出しにも適用する）。
- 文字列連結としての `+`（`+` は `Number` 専用とし、`String` 被演算子は静的 `Type Mismatch` とする）。

---

## 2. 実装概要（変更したモジュール）

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | **変更なし**（`+` `-` `*` `/`・`(` `)`・小数リテラルはいずれも既存字句規則で生成済み。新規予約語・新規トークンは 0 件）。 |
| `src/ast_nodes.py` | `BinaryExpr(op, left, right)`・`UnaryExpr(op, operand)` を追加（いずれも `ASTNode` 継承で `line`/`column` 保持、JSON 化対応）。演算を使わない既存プログラム（`examples/` 17本）の AST ノード数（278）は完全不変。 |
| `src/parser.py` | `parse_expr` / `_parse_add_tail` / `_parse_mul_expr` / `_parse_mul_tail` / `_parse_unary_expr` / `_parse_primary_expr` を追加し、`properties` 初期値・`invariant` 両辺・呼び出し引数（`spawn` 初期引数含む）・`:=` 右辺・`path` 値位置のすべてを `expr` 化。`path` 内の `(` は LL(3) 先読み `_is_lambda_start()` で `lambda_mapping`（`()` または `(id: ...)`）と括弧付き式を一意判別。`parse_invariant()` を「先に `expr` を読み、直後が `<`/`>`/`=` なら比較、そうでなく先頭が非修飾呼び出しなら述語」に改め、呼び出しを含む比較式を解禁。 |
| `src/ir.py` | `IRBinaryExpr`・`IRUnaryExpr` を追加し、`_convert_expr`・`_convert_steps`・`normalize_ast_path`・`_reconstruct_ir_steps` を対応させて AST↔IR ラウンドトリップを維持。`collect_unresolved()` が式内部の宣言済み `unknown` 使用および未宣言名を再帰列挙するよう拡張。`examples/` 17本の IR ノード数（222）は完全不変。 |
| `src/compiler.py` | `SemanticAnalyzer` に数値式の静的検証（名前解決・所有権・`Number` 型整合・式内 `spawn`/`despawn`/`for_each` の `in_path=False` 拒否・`path` ステップ時の `cursor_type = Number`・`_collect_expr_callees` / `_collect_path_effects` への式内呼び出し辺追加による純粋性/境界検査の完全連動）を実装。`Interpreter` に電卓正規化 `_normalize_number`・統一フォーマッタ `_format_number` / `_format_value`・四則演算とゼロ除算検出・式内呼び出しの再帰深さ上限（`depth + 1`）を実装。 |
| `src/verify.py` | `verify_ir()` に `SemanticAnalyzer` と同一規則（`check_numeric_operand`、`validate_expr`、`infer_type`、`verify_steps`、`StateDecl.default` 型整合、`collect_expr_callees` / `collect_body_effects` の純粋性・入力点通過・迂回禁止）を IR 上で独立に二重実装。 |
| `src/codegen.py` | `IRBinaryExpr` / `IRUnaryExpr` / `NumberLitStr` / 識別子初期値の C99 コード生成（`topos_num_binop` / `topos_num_neg` / `topos_number`）、`path` ステップ表示名 `_format_ir_expr`、式内呼び出しの `depth + 1` 伝播、および `_detect_dynamic_extension` の式内部走査を実装。 |
| `src/runtime/topos_runtime.h` | `topos_format_double` を電卓式（`-0.0` 正規化・`%.15g`・`.0` 付加廃止）に更新し、Python とバイト一致化。`topos_num_operand`・`topos_num_binop`（ゼロ除算で `stderr` 出力＋`exit(1)`）・`topos_num_neg` を追加。 |

---

## 3. 採用した保守的解釈（判断が必要だった点）

1. **単項負号 `-` の扱い**:
   - 構文規則 `unary_expr ::= '-' primary_expr | primary_expr` として単項 `-` のみ許可した（単項 `+` および連続 `--x` は不許可）。意味論上 `0 - x` と等価であり計算の力を一切増やさず、`invariant x > -1` や `-(a + b) * 2` を自然に書ける。字句リテラル自体は従来通り非負のままとし、`Lexer` は無変更とした。
2. **電卓式表示の統一規則（Python / C バイト一致）**:
   - 両系とも IEEE-754 倍精度浮動小数で四則を計算し、`-0.0` を `0` に正規化した上で `%.15g` 形式で表示する（Python 側では `|x| < 1e15` の整数値を `int` に正規化しつつ、`float` も `_format_number` で `%.15g` 出力）。これにより `0.1 + 0.2` → `"0.3"`、`1 / 3` → `"0.333333333333333"`、`6 / 2` → `"3"`、`10 / 4` → `"2.5"` が Python と C で 1 バイトの差もなく一致する。
   - `match(v)` の照合は従来通り対象値の文字列化との完全一致（`grammar-spec.md` §6.3）を保ち、数値に対する暗黙の曖昧照合（例：`"01"` と `1` の同一視）は導入しない。電卓式表示により `live_n: Number = count_of(Parcel)` が `"3"` として照合できるようになる。
3. **被演算子の静的型検査と未注釈写像の扱い**:
   - `String`・`Boolean`・`Ref<...>`・`List<...>`・積型・`space`/`shape` 名等の非 `Number` 被演算子は `check` / `verify` / `c` すべてで静的 `Type Mismatch` として拒否する（文字列連結 `+` や暗黙 `Boolean` 数値化を許さない）。
   - 戻り値型注釈を省略した既存流儀の `mapping`（推論型 `Unknown`）については既存の代入検査と揃えて静的には通過させ、実行時に数値でなければ Python・C 双方で明示的実行時エラー（`[Numeric] Evaluation Error: non-numeric operand`）として停止する（fail-closed）。
4. **式内での副作用演算の禁止**:
   - `BinaryExpr` / `UnaryExpr` の被演算子検証に `in_path=False` を渡すことで、`spawn(...)`・`despawn(...)`・`for_each(...)` を算術式の中に書く記述（例：`spawn(Item) + 1`）を構文・静的検査段階で確実に拒否する。`:=` はそもそも `path_step` 専用構文のため式内部では `SyntaxError` となる。純粋読み取り演算子 `count_of(Species)` は算術式内で許可する。
5. **式内呼び出しと境界・純粋性・再帰上限の連動**:
   - `SemanticAnalyzer` と `verify_ir` の双方で、算術式内のすべての写像呼び出し（`path` ステップ・`:=` 右辺・ローカル `properties` 初期値・`invariant` 比較式・呼び出し引数内を含む）を純粋性および入力点通過の呼び出しグラフ辺に含めた。これにより、式の中に書き換え写像を隠して `observe mapping` の純粋性検査や `input` 通過検査をすり抜ける抜け穴を完全に塞いだ。
   - 式内の `mapping` 呼び出しには `depth + 1` を渡し、`mapping loop(n: Number) -> Number { path { 1 + loop(n + 1) } }` のような算術再帰でも既存の再帰深さ上限（10）が Python・C 双方で確実に作動するようにした（非算術の既存引数呼び出しの `depth` 挙動は既存資産保護のため不変）。
6. **`path` 内の `(` および `invariant` の無曖昧判別**:
   - `path` 内の `(` は `()` または `(IDENT : ...)` のみ `LambdaMapping`、それ以外は括弧付き数値式と判別する（LL(3) で完全無曖昧）。
   - `invariant` は先に `expr` を読み、後続が `<` `>` `=` なら比較式、そうでなく先頭が非修飾の `MappingCall` なら述語形式とする。既存の `preserves_euler_characteristic()`・`monotonic(...)`・未知述語エラーの挙動を 100% 保ったまま、`invariant count_of(Parcel) < capacity + 1` 等の式比較を解禁した。

---

## 4. 既存プログラム書き換え実証（`programs/logistics_numeric/`）

元の `programs/logistics/logistics.topology`・`driver.py`・`expected_runs.txt` を **1 バイトも変更せず**、新規ディレクトリに `programs/logistics_numeric/logistics_numeric.topology` を作成して実測した。

- **除去した離散ルックアップ表**: `inc_count`（21 枝）、`dec_small`（6 枝）、`num_to_stock_str`（7 枝）、`calc_free_slots`（6 枝）の計 4 写像・40 枝を全廃し、`day := day + 1`、`ttl := ttl - 1`、`stock_count := live_n`、`free_n: Number = capacity - live_n` 等へ置換。
- **追加した数値不変条件**: `invariant stock_count + free_slots = capacity`、`invariant count_of(Parcel) < capacity + 1`。
- **規模の変化**:
  - 元 `programs/logistics/logistics.topology`: 590 行 / 20,213 バイト / 517 AST ノード
  - 書換 `programs/logistics_numeric/logistics_numeric.topology`: **500 行（-90 行, -15.3%） / 15,996 バイト（-20.9%） / 424 AST ノード（-93 ノード, -18.0%）**
- **運行一致の実測**:
  - `topos.py check`: PASS（終了コード 0）
  - `topos.py verify`: `[Verify] OK`（終了コード 0）
  - `topos.py ir`: `undeclared = 0`、`declared unknown = 7`（元の `logistics.topology` と同数）
  - 無変更の `programs/logistics/driver.py`（`run_logistics(program_path=...)`）で 10 日間運行した結果が、`programs/logistics/expected_runs.txt` と **バイト単位で完全一致**（`observe_pure = 21/21`、`inspect_pure = 61/61`、`inventory_consistent = 21/21`）。

---

## 5. 既存テスト 21 本への影響（重要記録：旧 `.0` 表示期待値との衝突）

仕様項目 3「表示は電卓式（整数値のときは小数点以下を出さない。例: 3.0 は "3" と表示）。これにより logistics の『count_of の結果が 3.0 になって照合と合わない』傷を解消する」を忠実に実装した上で、既存テスト 21 本を**一切変更せず**に実行した実測結果は以下の通りである。

- **無変更で通過**: **15 / 21 本**
  - `test_aquarium.py`, `test_aquarium_state.py`, `test_biosim.py`, `test_c_stage4.py`, `test_examples.py`, `test_fragment_audit.py`, `test_grammar_coverage.py`, `test_invariant_stage5.py`, `test_ir_stage3.py`, `test_logistics.py`, `test_observer_growth.py`, `test_parser_stage2.py`, `test_token_block.py`, `test_unknown_v4.py`, `test_v4_samples.py`
  - AST ノード数（278）・IR ノード数（222）・examples 17/17・C99 バイト一致（examples 11/11, stage5, aquarium, aquarium_state, token_block）はすべて維持。
- **旧 `.0` 浮動小数表示の文字列期待値のみにより失敗**: **6 / 21 本**（いずれも本裁定前の Python `float` 表示 `"0.0"` / `"1.0"` / `"2.0"` / `"3.0"` / `"100.0"` をハードコードしており、論理・静的検査・C 一致の退行は 0 件）
  1. `tests/test_names_v4.py`（6/7 ケース通過、`case7` のみ失敗: L764–765 `"-> Step: val (out: 1.0)"` / `"2.0"`）
  2. `tests/test_shape_v4.py`（6/7 ケース通過、`case4` のみ失敗: L987–988 `"-> Step: gold (out: 100.0)"` / `"read_gold (out: 100.0)"`）
  3. `tests/test_state_v4.py`（2/5 ケース通過、`case1` L272/275/280、`case2` L436/445、`case5` L748–750 の `"0.0 -> 1.0"`, `"100.0"`, `"2.0"`, `"3.0"`）
  4. `tests/test_boundary_v4.py`（3/6 ケース通過、`case2` L398、`case5` L1019/1023/1037/1039、`case6` L1206–1209/1232 の `"1.0"`, `"100.0"`, `"50.0"`, `"8.0"`, `"3.0"`）
  5. `tests/test_dynamic_ext.py`（6/8 ケース通過、`case2` L260/270、`case3` L403 の `"(3.0, 3.0)"`, `"3.0 -> 9.0"`, `"4.0 -> 7.0"`）
  6. `tests/test_dynamic2_ext.py`（7/8 ケース通過、`case2` のみ失敗: L340 の `match(e)` 側が旧浮動小数表示に合わせて `"1.0" -> { path { despawn(c) } }` と書いていた箇所）

委託側の「独断で既存テストを書き換えるな」の指示に従い、上記 6 本のテストファイルは無変更のまま保持している。統合時に電卓式表示裁定に合わせてこれら 6 本の `.0` 期待値を更新するかの最終判断は委託側へ委ねる。

### 5.1 統合時の判断と実施（2026-12-24、統合担当）

統合担当が判断し、6 本の `.0` 表示期待値を電卓式表示へ更新した。理由: 仕様項目 3 は数の表示そのものを裁定で変更するものであり、旧表示を固定した期待値は新仕様と両立しない。失敗 6 本は全て表示文字列の期待値（および旧表示に合わせた埋め込みプログラムの match リテラル 1 件）のみが原因で、論理・静的検査・C 一致の退行は 0 件であることを統合担当が自前実行で確認した。実プログラム・サンプル・src には `.0` 形式のリテラルが存在しないことも確認済み（影響範囲は当該 6 テストファイルのみ）。更新は表示文字列リテラル 25 箇所（test_names_v4: 2、test_shape_v4: 2、test_state_v4: 8、test_boundary_v4: 10、test_dynamic_ext: 3、test_dynamic2_ext: 1＝埋め込みプログラムの match リテラル）。Python の float 値そのものへの比較（`== 50.0` 等）は表示と無関係なため無変更。更新後、既存テストは 21/21 本通過（統合担当の自前実行で確認）。本件は §6 の未決事項 3 に対応する統合判断として記録する。

---

## 6. 未決事項（将来の設計判断待ち）

1. **比較演算 `<` `>` `=` の一般式（`Boolean` 値）への拡張可否**:
   - 本段では最も保守的な解釈として、`<` `>` `=` を既存の `invariant` 比較形に限定して数値比較と整合させた。`path` や `match` 内で `a < b` を `Boolean` 式として評価する構文（例：`<=` / `>=` / `!=` を含む条件式や `if` 相当）を核へ入れるかは未決。
2. **浮動小数オーバーフロー（`inf` / `-inf`）の扱い**:
   - 現行は IEEE-754 倍精度の `inf` / `-inf` として計算・表示（Python・C とも `"inf"` / `"-inf"` で一致）し、ゼロ除算のみを実行時エラーとしている。オーバーフローも実行時エラーにするかは未決。
3. **既存テスト 6 本の `.0` 期待値の統合方針**: **解消済み**（§5.1 の統合判断で更新を実施し、21/21 通過を確認）。
4. **電卓の範囲を超える演算（剰余・整数除算・累乗・数学関数）**:
   - 今回の裁定で明示的に「入れないもの」と確定したため未実装。将来的に必要となった場合は核ではなく拡張・標準ライブラリ側で検討する。
