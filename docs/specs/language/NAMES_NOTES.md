# TOPOS-Ξ v4 実装段1「完全名」実装注記（NAMES_NOTES）

- **作成日**: 2026-12-23
- **対象ブランチ**: `v4-foundation`
- **規範根拠**: `docs/specs/language/axioms.md`（第6公理・核の決定3・細部の決定2・細部の決定4）、`docs/specs/language/grammar-spec.md` v4.0（§1, §2, §4.1, §4.3, §5.1, §6.2）
- **対象外（後続段）**: `shape`（次段）、`unknown` 宣言および未宣言未定義名の全面エラー化（後の段）、状態アクセス（細部の決定3）の全面検査および書き換え構文、量子拡張分離。

---

## 1. 実装概要

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | `DELIMITER` に `.` を追加。`NUMBER`（`\d+(\.\d*)?`）を `DELIMITER` より前に維持することで、数値リテラルの小数点（例: `3.14`, `2.`）と識別子間の `.` 区切り子を字句上区別。 |
| `src/ast_nodes.py` | 文字列・数値リテラルを識別子と区別するための `str` サブクラス `LiteralStr` を追加（`isinstance(..., str)`・等価比較・JSON 出力・AST ノード数 278 を不変維持）。`SpaceDef`・`PropertyDef`・`MappingDef`・`Parameter` に `qualified_name` フィールドを追加。 |
| `src/parser.py` | `parse_qualified_name()` を導入し、`type_atom`・`value_or_call`・`match` ターゲットで `identifier ('.' identifier)*` を受理。不正形（`.foo` / `foo.` / `A..B` / `A.1` 等）は位置付き `SyntaxError`。`parse_space` で全宣言ノードに完全名（`Space`, `Space.prop`, `Space.mapping`, `Space.mapping.param`, `Space.mapping.local_prop`）を付与。 |
| `src/ir.py` | `IRSpace`・`Transition`・`StateDecl` に `qualified_name` を追加（IR ノード数 222 不変）。`collect_unresolved()` をコンテナ限定（自 space の `mapping`＋完全名 `Space.mapping`＋`BUILTIN_NAMES`）へ改修し、他 space の非修飾 `mapping` 名を解決済みに含めないよう変更。 |
| `src/compiler.py` | `SemanticAnalyzer` に2パス解析を導入：第1パスで全宣言を完全名登録し同一コンテナ内およびシャドーイング衝突を全て `SemanticError` として検出、第2パスで自コンテナ限定＋完全名解決＋外部参照の静的エラー検査を実施。`Interpreter` は `mappings` を完全名キー化し、`scope_stack` 遡り探索と `runtime_state.values()` 全 space 横断探索を廃止。トレース表示名は局所名のまま維持。 |
| `src/verify.py` | `_TYPE_TOKEN_RE` を完全名対応へ拡張。平坦な `transitions_by_name` と lambda での `dict(scope)` 引き継ぎを廃止し、`SemanticAnalyzer` と同一の衝突検査・自コンテナ限定・完全名解決・外部参照エラー検査を独立検証層へ実装（最初のエラーで停止せず全件収集）。 |
| `src/codegen.py` | `mapping_c_names` を完全名キー化し、C 関数名を `topos_map_<idx>_<space>_<name>` で一意化。呼び出し解決を自 space 限定＋完全名参照へ切替。各 mapping 関数で `rt->current_space` を保存・切替・復元し、終了時は所有 space の不変条件のみ検査。トレース表示名は局所名のまま維持。 |
| `src/runtime/topos_runtime.h` | `ToposSpaceProp` に `space_id` と `qualified_name`、`ToposRuntime` に `current_space` を追加。`topos_resolve_var()` からスコープチェーン遡りループと全 space 横断ループを廃止し、最上位ローカルフレームと `rt->current_space` のプロパティのみ探索。`topos_step_measurement()` のフォールバック走査も `rt->current_space` に限定。 |

---

## 2. 採用した解釈（規範が黙っている点への最小解釈）

既存 `examples/` 17本、`programs/token_block/` 3本、および既存テスト7本が無変更で通過する最小の解釈を採用した。

1. **stdlib 登録名（`src/stdlib/*.htf`）の扱い**:
   - `grammar-spec.md` §4.1.3 の「組み込み語彙はコンテナに属さない大域既定語彙として解決される」に従い、`StdLibLoader` が読み込むエンティティ名・関数名（`Sphere`, `Torus`, `KleinBottle`, `Circle`, `Qubit`, `Position`, `SourceStream`, `LexedToken`, `LexerState`, `Pair`, `Object`, `Measurement`, `token`, `init_pos`, `read_char`, `advance_pos` 等）はコンテナに属さない大域既定語彙として解決する。
2. **組み込み語彙・従来語彙の扱い**:
   - 型名 `Boolean`, `Number`, `String` および現行核互換の `Topology`, `Quantum`、値・ステップ語彙 `fst`, `snd`, `pair`, `init`, `end`, `true`, `false`, `_` はコンテナに属さない大域既定語彙として扱う（`Quantum` 降格および `end`/`init` の最終扱いは後続段）。
3. **最外 `space` 名の完全名**:
   - `grammar-spec.md` §4.1.1（例: `World`（最外 space））に従い、トップレベル `space` の完全名はピリオドを含まない1セグメントの自身の名前（例: `SpaceA`, `EmptySection`）である。したがって別 `space` の型注釈・状態列から `SpaceA` と書くことはすでに完全名参照であり合法とする。
4. **他コンテナに属さない完全未定義名の扱い（`unknown` 実装前）**:
   - `unknown` 宣言と第8公理の全面エラー化は本段の範囲外であるため、以下を区別した：
     - ピリオドを含む完全名（`A.b`）が未登録である場合 → **静的エラー**（`Unresolved qualified name`）。
     - 非修飾名（`foo`）が自コンテナ・トップレベル `space`・組み込み／stdlib に無く、かつ**他の `space` の `mapping`／`property` または他の `mapping` の引数／ローカル `property` として存在する**場合 → **静的エラー**（完全名でない外部参照／スコープチェーン依存の禁止）。
     - プログラム全体にも stdlib にも一切定義が無い非修飾名 → 本段では従来の通過挙動を維持（`unknown` 宣言導入段で全面エラー化）。
5. **状態アクセス限定（細部の決定3）との境界**:
   - 名前解決の置換により実行時（`Interpreter._resolve_var`・`topos_resolve_var`）で他 `space` の `properties` は一切参照不能になる。これと整合させ、規範（`axioms.md` 細部の決定3・`grammar-spec.md` §4.2.2）に従い、他 `space` の `properties` への参照は非修飾名（`secret`）だけでなく完全名（`OtherSpace.secret`）も静的エラー（`Access Error`）とした。
   - 自 `space` の `properties` に対する自 `space` からの完全名参照（例: `SpaceA` 内の `SpaceA.x`）は所有コンテナ一致のため許可する。
   - `Measurement` の非 `Qubit` `cv` 時フォールバック走査は、全 `space` 横断を廃止し `current_space` のみに限定した（既存量子例 01/03/04/05/06 は全て単一 space 内の `Qubit` を対象とするため互換不変）。
6. **`lambda` 内の局所スコープ**:
   - スコープチェーン廃止に伴い、`lambda` 実行時および静的検証（`SemanticAnalyzer`・`verify_ir`）では外側 `mapping` のローカル束縛をコピー／遡り探索せず、`lambda` 自身の仮引数と所有 `space` の直接メンバーのみを局所名の対象とした。
   - ただし衝突検査では `lambda` 仮引数が外側 `mapping` の仮引数・ローカル `property` および所有 `space` のメンバーと衝突することを静的エラーとして禁止した。
7. **`space` 不変条件（`invariant`）の評価対象**:
   - `grammar-spec.md` §6.5(b) に従い、`mapping` 終了後の `space` 不変条件検査は全 `space` ではなく**当該 `mapping` の所有 `space` の不変条件のみ**をその `space` の文脈で評価する（他 `space` の不変条件は各 `space` の初期化直後および自身の `mapping` 終了後に評価される）。
8. **実行トレース・C 出力の表示名不変**:
   - `[Exec] Mapping '<name>'`・`[Init] Property '<name>'` は従来通り局所名を表示する。
   - `-> Step: <name> (out: ...)` についても、完全名ステップ（例: `Alpha.work`, `Left.val`）は最後の `.` 以降の局所名（`work`, `val`）を表示する形を Interpreter と C99 出力の双方で統一し、表示名不変および Python/C バイト一致を保証した。
9. **文字列・数値リテラルと識別子の区別**:
   - `Parser.parse_value_or_call` で `STRING`/`NUMBER` トークンを `LiteralStr` として保持することで、例えば `token("secret")` のように別 `space` のプロパティ名と偶然同じ綴りの文字列リテラルが外部参照エラーや変数展開として誤解釈されないようにした。
10. **入口 `main` の解決（複数 `space` 時）**:
    - `Interpreter.run(ast, entry_point=...)` は完全名（例: `'App.main'`）を直接指定可能とし、デフォルト `'main'` はローカル名が `'main'` の `mapping` から解決する。複数 `space` に `main` が共存する場合は現行互換（後定義優先）を暫定維持し、下記未決事項へ記録した。
11. **AST / IR 表現の互換性**:
    - `qualified_name` は文字列フィールドとして付与し、新たな `ASTNode`/`IRNode` サブクラスを増やさないことで、既存テストが固定するノード数（AST 278 / IR 222）と JSON 互換を維持した。
12. **IR における 0 引数呼び出しと裸ステップの表現差**:
    - Stage 3 IR では `prop`（裸ステップ）と `prop()`（0 引数呼び出し）がいずれも `Call(name="prop", args=[])` に正規化される。このため非 `mapping` に対する 0 引数呼び出し `prop()` の静的エラーは `SemanticAnalyzer` で検出し、`verify_ir` では引数付き呼び出し（`bool(step.args)`）のみを `Call Error` とした（`examples/16_bootstrap_lexer.topology` の `nil_token` 等の裸プロパティ参照を誤検出しないための最小解釈）。

---

## 3. 未決事項（意味を変える判断が要るため未実装・Captain 裁定待ち）

1. **複数 `space` に `mapping main()` が共存する場合の入口規則**（`grammar-spec.md` §8 #8）:
   - 静的エラーにするか、CLI で `--entry Space.main` を必須にするか、既定規則を置くか。
   - **裁定済み（2026-12-24、Captain、裁定シート項目1）**: 現行の暫定規則（`space` 直下優先・後定義優先）を確定仕様とする。
2. **入れ子 `mapping` および `shape` 導入時の名前可視性境界**（`grammar-spec.md` §8 #3、次段）:
   - `shape` 内の `mapping` が親 `space` や親 `shape` のメンバーを局所名で見えるか完全名限定か、入れ子 `mapping` が外側 `mapping` の仮引数・ローカル束縛を参照できるか。
   - **裁定済み（2026-12-24、Captain、裁定シート項目2）**: 入れ子 `mapping` については現行の完全分離を確定仕様とする。
3. **`lambda` パラメータへの値束縛と外側 `mapping` ローカル参照の要否**（`grammar-spec.md` §8 #6）:
   - 本段ではスコープチェーン廃止を優先し `lambda` から外側 `mapping` ローカルを辿らない形としたが、将来的に `lambda` がクロージャ的に外側ローカルを参照する設計にするか、純粋な引数渡し（`cv` 束縛）とするか。
4. **状態アクセス規則（細部の決定3）の全面検査と `properties` 書き換え構文**（`grammar-spec.md` §8 #1）:
   - 所有コンテナ内での明示的な状態更新構文を設けるか、初期化のみ＋`cv` 正本を維持するか。
5. **未宣言未定義名の全面静的エラー化と `init` / `end` の扱い**（`grammar-spec.md` §8 #4、`unknown` 導入段）:
   - 本段では他コンテナ／他 `mapping` に実在する名前の非修飾参照のみエラー化したが、`unknown` 宣言導入時に全未定義名をエラー化する際の既存例 `end` 等の移行方針。
   - **裁定済み（2026-12-24、Captain、裁定シート項目8）**: `end` を核の組み込み語彙として確定する（全面静的エラー化自体は unknown 段で実装済み）。
6. **組み込み名・stdlib 名と同一名のユーザー定義（プロパティ／引数／mapping）の衝突扱い**:
   - 例えばユーザーが `space S { mapping token() { ... } }` や `properties { Sphere: Number = 1 }` のように組み込み・stdlib 名を宣言した場合を静的エラーとするか、自コンテナ定義が優先するか。
   - **裁定済み（2026-12-24、Captain、裁定シート項目3）**: 現行（自コンテナ定義が優先）を確定仕様とする。
7. **`properties` 初期値での `Number`／`Boolean` への関数呼び出し代入の型検査**（`grammar-spec.md` §8 #9）:
   - 現行 `_verify_assignment` は `Number`/`Boolean` の初期値をリテラル前提で検証しているため、`x: Number = Lib.calc()` のような完全名呼び出し初期値を型推論ベースで許可するか。
8. **IR 上での「裸ステップ」と「0 引数呼び出し `f()`」の区別有無**:
   - 第1公理（対象は呼ばれない）を IR 検証層 `verify_ir` 単体でも 0 引数呼び出し `prop()` まで厳密検出するために、`Call` に `is_explicit_call` フラグを追加するか。

---

## 4. `docs/specs/language/v4-gap-inventory.md` 更新内容（A6 / D2 / D4 行）

本段（実装段1「完全名」）の完了に伴い、`docs/specs/language/v4-gap-inventory.md` の以下を更新した：

- **A6（第6公理：名前）**: 「未達（平らな名前表）」→「**部分達成（`space`・`mapping` 層で完全名実装済み、`shape`・入れ子 `mapping` は次段）**」へ更新。`src/lexer.py`（`.` 区切り子）、`src/parser.py`（`parse_qualified_name`）、`src/ast_nodes.py`・`src/ir.py`（`qualified_name` フィールド）、`src/compiler.py`・`src/verify.py`・`src/codegen.py`・`src/runtime/topos_runtime.h` の完全名キー化を実コード根拠として追記。残作業を `shape`・入れ子 `mapping` への完全名木拡張に限定。
- **D2（細部の決定2：名前解決の規則）**: 「未実装（逆の方式＝スコープチェーン＋大域探索）」→「**達成（`space`・`mapping` 層；`shape` 層は次段で拡張）**」へ更新。`Interpreter._resolve_var`・`topos_resolve_var`・`SemanticAnalyzer`・`verify_ir`・`collect_unresolved` からスコープチェーン探索および全 `space` 横断探索を廃止し、局所名の自コンテナ内限定と外部参照の完全名必須・非修飾外部参照の静的エラー化を完了した実コード根拠を追記。
- **D4（細部の決定4：名前の衝突）**: 「未実装（解決順序依存＋無検査の上書き）」→「**達成（`space`・`mapping` 層；`shape`・`unknown` は後続段で追加）**」へ更新。`SemanticAnalyzer._register_program` と `verify_ir` による同一コンテナ内の全衝突（プロパティ同士、プロパティと `mapping`、引数と `mapping`、引数同士、引数とプロパティ、`mapping` 同士、`space` 同士、lambda 引数衝突およびシャドーイング）の静的エラー化を実コード根拠として追記。あわせて §3 サマリー C3 行のステータスを D4 と整合させた。
