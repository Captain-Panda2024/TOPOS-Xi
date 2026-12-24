# TOPOS-Ξ v4 実装段4「状態の正本の一本化」実装注記（STATE_NOTES）

- **作成日**: 2026-12-23
- **規範根拠**:
  - `docs/specs/language/axioms.md`（第5公理・核の決定2・細部の決定3・裁定 3A 反映）
  - `docs/specs/language/grammar-spec.md` v4.0（§0, §1, §2, §2.5, §4.2, §5.1.4, §5.3, §5.4, §6.2, §6.5, §8 #1 解消）
  - Captain 裁定（**1A**: 所有コンテナの `mapping` だけが自分の `properties` を書き換えられる構文を足す、**2A**: `path` のステップとして書く、**3A**: プロパティ＝持続的内部状態の正本、`path` の値＝写像の作業値かつ状態遷移記録の正本）
  - 前段注記: `docs/specs/language/NAMES_NOTES.md`、`docs/specs/language/SHAPE_NOTES.md`、`docs/specs/language/UNKNOWN_NOTES.md`
- **対象外（後続段）**: `verify` における検証不能 `invariant` の「未検証（unverified）」明記出力（A7 残件）、量子拡張（`Quantum`/`Qubit`/`Measurement`）の核からの分離（C4・D5）。

---

## 1. 採用した書き換え構文の字句形と最小整合性の理由

### 1.1 字句形と構文規則

- **字句（`src/lexer.py`）**: 既存の `OPERATOR` 規則へ2文字演算子 `:=` を追加（`->|:=|[=<>+\-*/]`）。新規キーワードは追加しない。
- **構文（`src/parser.py`、`grammar-spec.md` §2）**: `path_step` の1選択肢として `property_update` を追加する。

```bnf
path_step       ::= property_update | lambda_mapping | match_expression | value_or_call
property_update ::= qualified_name ':=' value_or_call
```

記述例:

```topos
path {
    day := next_day ->
    World.weather := next_weather ->
    bag := pair("broken", snd(bag)) ->
    hp
}
```

### 1.2 既存の `path` 構文と最も整合する最小の形である理由

1. **`=` の既存用途との完全な非衝突（字句・構文の曖昧さゼロ）**:
   - `=` はすでに `properties` ブロックの初期値宣言（`x: Number = 0`）および `invariant` の比較式（`a = b`）で使われている。
   - 更新専用の2文字演算子 `:=` を採ることで、初期値宣言・等値比較と字句段階から明確に分離でき、パーサ側も `parse_path_content()` 内で `qualified_name` を読んだ直後の1トークン先読み（`:=` なら `PropertyUpdate`、`(` なら `MappingCall`、それ以外なら `IdentStr`）だけで曖昧さなく一意に分岐できる。
2. **新規キーワードを増やさず既存資産と衝突しない**:
   - `set x to v` や `update x v` のようにキーワードを足す案は `KEYWORDS` を増やし、ユーザー識別子（`set`・`update` 等）との衝突や `grammar-spec.md` の予約語表変更を招く。`:=` 演算子であれば既存 `.topology` ファイル（`examples/`・`programs/`・`samples-v4/`・`tests/fixtures_stage5/`）の識別子と一切衝突しない。
3. **右辺に既存の `value_or_call` をそのまま再利用できる**:
   - TOPOS-Ξ の核には中置式がなく、式位置はすべて `value_or_call`（リテラル・変数参照・`mapping` / `pair` / `fst` / `snd` / 外部関数呼び出し）で統一されている。右辺を `value_or_call` に固定することで、追加の式文法を一切作らずに `day := next_day`、`hp := 0`、`bag := pair("broken", snd(bag))` などの実用的更新が自然に書ける。
4. **`path` の連鎖と左辺の完全名対称性**:
   - 裁定 2A に従い `path` の1ステップとして `->` でそのまま前後に繋げるため、状態遷移の記録（`path` の流れ）の中に更新ステップがそのまま現れる。
   - 左辺を `qualified_name` とすることで、読み取り・呼び出しステップと同じく自コンテナの局所名（`day := ...`）と自己完全名（`World.weather := ...`）を統一的に扱え、同時に他コンテナの完全名書き込み（`World.Vault.gold := 0`）を構文エラーではなく明確な静的 `Access Error`（所有違反）として診断できる。
5. **配置制限の簡明さ**:
   - `property_update` を `path_step` にのみ置くことで、`properties` ブロック内（`x: Number := 1`）、呼び出し引数（`f(x := 2)`）、リテラル左辺（`123 := 456`）、右辺欠落（`x :=`）はすべてパーサ段で位置付き `SyntaxError` として拒否される。

---

## 2. 実装概要（変更した `src/` 8ファイル）

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | `OPERATOR` 正規表現に `:=` を追加（`r'->|:=|[=<>+\-*/]'`）。既存キーワード・区切り子は不変。 |
| `src/ast_nodes.py` | `PropertyUpdate(ASTNode)`（`target: str`, `value: Any`, `line`, `column`）を追加。右辺の型検証で文字列リテラルと数値リテラルを正確に区別するため、`LiteralStr` のサブクラス `StringLitStr`・`NumberLitStr` を追加（`isinstance(..., LiteralStr)`・`isinstance(..., str)`・JSON 出力・examples 17本の AST ノード数 278 を不変維持）。 |
| `src/parser.py` | `parse_path_content()` で `IDENTIFIER` から `parse_qualified_name()` を読んだ直後に `:=` を検出したら `PropertyUpdate` を生成（それ以外は従来通り `MappingCall` または `IdentStr`）。`parse_value_or_call()` で `STRING` を `StringLitStr`、`NUMBER` を `NumberLitStr` として返すよう更新。 |
| `src/ir.py` | `StateUpdate(IRNode)`（`target`, `value`, `line`, `column`）を追加。`_convert_steps`・`normalize_ast_path`・`_reconstruct_ir_steps` を対応させ、AST↔IR ラウンドトリップを保持。`collect_unresolved()` で所有コンテナ自身のプロパティ以外の書き換えを `kind="invalid_write"`, `declared=False` として列挙し、右辺の未解決参照・宣言済み `unknown` 参照も併せて検証・列挙。 |
| `src/compiler.py` | `SemanticAnalyzer` に `_check_property_update()` を追加し、所有コンテナ直接プロパティ以外への書き込み（他コンテナ・入れ子 `mapping`・ローカル `properties`・仮引数・`lambda` 仮引数・`mapping`/`shape`/`space`/`unknown`/組み込み/stdlib/未宣言名）を静的エラー化、右辺の参照検査・型整合検査（`pair`/`fst`/`snd`/`true`/`false`/自己完全名プロパティの `_infer_type` 強化含む）を実行し、`cursor_type` を不変通過。`Interpreter` に `_coerce_property_value()`・`_update_own_property()`・`prop_types` 保持を追加し、`execute_path()` で `PropertyUpdate` を実行（所有プロパティ更新・`[Update]` と `-> Step:` トレース出力・`cv` 不変通過；既存 `_check_invariants` 経路が `mapping` 完了後に所有コンテナの `invariant` を再検査）。 |
| `src/verify.py` | `verify_ir()` に `verify_update_step()` と `local_props` 追跡、`infer_type` の `StringLitStr`/`NumberLitStr`/`Boolean`/`pair`/`fst`/`snd`/自己完全名プロパティ対応を追加。`SemanticAnalyzer` と同一規則（所有権・ローカル/引数不変・非プロパティ拒否・型整合・`cursor_type` 保存）を IR 上で独立検証。 |
| `src/codegen.py` | `StateUpdate` の C99 コード生成（`topos_step_update_prop(rt, target, val, cv, depth)` 呼び出し）を追加。`topos_register_space_prop()` に型名 `base_type` を渡すよう拡張。併せて、0引数明示呼び出し（`explicit_call=True` かつ `args=[]`、例：`tick_day()`・`Aquarium.Plant.grow()`）が裸ステップ扱いされず `fn(rt, NULL, 0, depth + 1)` として呼ばれるよう分岐条件を修正（`if not step.explicit_call and not step.args:`）。 |
| `src/runtime/topos_runtime.h` | `ToposSpaceProp` に `type_name` を追加し、`topos_coerce_property()` の `Number`/`Boolean` 強制を Python と完全一致化（`Boolean` を `Number` に誤強制しない・`TOPOS_BOOL` の再強制を保存）。`topos_step_update_prop()` を追加し、現行 `rt->current_space` の直接所有プロパティのみを更新して `[Update] <完全名>: <旧値> -> <新値>` と `-> Step: <局所名> := <新値> (out: <cv>)` を出力（`cv` 不変）。 |

---

## 3. 採用した解釈の一覧（規範が黙っている点への最小解釈）

既存の検証済み資産（`examples/` 17本、`programs/token_block/` 3本、`programs/aquarium/aquarium.topology`、`samples-v4/` 17本、`tests/fixtures_stage5/` 9本、既存テスト13本）がすべて無変更で通過する最小の解釈を採用した。

1. **値（`cv`）と静的型カーソル（`cursor_type`）の完全保存（要件6）**:
   - `target := value_or_call` は、所有プロパティの持続状態を更新する副作用ステップであり、`path` を流れる作業値 `cv` は変更せずそのまま次のステップへ渡す。
   - 静的解析（`SemanticAnalyzer.analyze_path`・`verify_ir.verify_steps`）でも `cursor_type` を変更せずそのまま次ステップへ引き継ぐ（例：`Sphere -> Torus` の `path` に `count := 1` だけ書けば `Sphere != Torus` で `Morphism Error` となる）。
2. **自己完全名での書き換え許可**:
   - 所有コンテナの直接 `mapping` からは、局所名（`day := next_day`）だけでなく自己所有の完全名（`World.weather := next_weather`、`World.Hero.mood := "hurt"`）による書き換えも許可する。読み取り側の所有コンテナ限定規則（`SHAPE_NOTES.md` §2）と完全に対称である。
3. **所有権違反・非プロパティ・不変束縛の静的拒否（要件1・5）**:
   - **他コンテナへの書き込み**: 親 `space`→子 `shape`、子 `shape`→親 `space`、兄弟 `shape` 間、別 `space` 間、いずれも完全名・非修飾を問わず `Access Error`（`check`/`verify`/`c` で終了コード 1、`ir` では `kind="invalid_write"`, `declared=False` として列挙）。
   - **入れ子 `mapping` からの書き込み**: `SHAPE_NOTES.md` §2 #1 を引き継ぎ、入れ子 `mapping` は独立した所有コンテナを持たない（`owner_container=None` / `current_space=-1`）ため、外側コンテナのプロパティへの書き込みも `Access Error` として拒否する。
   - **`mapping` ローカル `properties` および仮引数**: 要件5に従い、`mapping` のローカル `properties` は一時束縛として書き換え不可（`Write Error: Cannot modify local property`）。`mapping` 仮引数および `lambda` 仮引数も同様に書き換え不可（`Write Error: Cannot modify parameter`）。
   - **非プロパティ対象**: `mapping`・入れ子 `mapping`・`shape`・`space`・`unknown`・組み込み語彙・stdlib シンボルへの書き込みは `Write Error`、未宣言名への書き込みは `Name Error`（`Undeclared undefined name`）とする。
   - **`lambda` からの所有コンテナ `properties` 書き込み**: `NAMES_NOTES.md` §2 #6・`UNKNOWN_NOTES.md` §2 #3 と整合し、所有コンテナに直接属する `mapping` 内の `lambda` は所有コンテナに留まるため、所有コンテナ自身の `properties` 書き換えは許可し、`lambda` 仮引数への書き換えのみ拒否する。
4. **ランタイム隔離の二段防御（`SemanticAnalyzer` 迂回時）**:
   - `SemanticAnalyzer` を通さず直接 `Interpreter` または `ir_to_c()` を呼び出した場合でも、Python `_update_own_property()` と C `topos_step_update_prop()` の双方が `current_space` の直接所有プロパティ表だけを照合し、非所有プロパティへの更新要求は状態を一切変更せず（`[Update]` も出力せず）素通りする。
5. **右辺の型検証と実行時型強制（Python / C 同一意味論）**:
   - `Boolean` プロパティへのリテラルまたは非 `Boolean` 型式の書き込み、`Number` プロパティへの非数値リテラルまたは非 `Number` 型式の書き込み、名前付き型・積型プロパティへの非等価型式の書き込みを `SemanticAnalyzer` と `verify_ir` の双方で `Type Mismatch` として静的拒否する。
   - `String` プロパティへの書き込みは、現行の初期値代入検証（`grammar-spec.md` §5.2）と整合させて文字列化を許容する（厳格化可否は下記未決事項 #4）。
   - 実行時の型強制は、初期化と更新で同一の関数（Python `_coerce_property_value` / C `topos_coerce_property`）を共有し、Python と C の表示・値表現を完全に一致させる。
6. **実行トレースの可視性（要件4）**:
   - 所有プロパティの更新時に必ず次の2行を出力する（Python・C バイト一致）:
     - `<indent>  [Update] <完全名>: <旧値> -> <新値>`
     - `<indent>  -> Step: <局所名> := <新値> (out: <cv>)`
   - これにより、どのコンテナのどのプロパティが何から何へ変化したか、およびその前後で `cv` がどう通過したかが実行トレース上で一目で追える。
7. **`invariant` の再検査経路（要件2）**:
   - 所有コンテナの `invariant`（比較式および `monotonic`）は、従来通り `mapping` 実行完了直後（ローカルフレーム終了後）に再検査される（Python `Interpreter._check_invariants` / C 生成コードのコンテナ不変量チェック関数）。
   - 書き換えを含む `mapping` が完了した直後に更新後のプロパティ値に対して同じ経路が発火し、違反時は Python・C ともに `[Invariant] Violation: <正規形> at <line>:<column>` で終了コード 1 中断となる。
8. **0引数明示呼び出しの C コード生成整合**:
   - 持続状態をプロパティに置くスタイルでは、`Aquarium.Plant.grow()` や `tick_day()` のように「引数 0 個の明示呼び出し `f()`」を `path` のステップとして連鎖する頻度が大きく上がる。
   - 従来の `src/codegen.py` は `if not step.args:` で裸ステップ扱いしていたため、0引数明示呼び出し `f()` に対して `cv` が渡る裸呼び出し経路に入っていた。`Call.explicit_call` を参照して `if not step.explicit_call and not step.args:` と分岐することで、Python `Interpreter` と同じく明示0引数呼び出しは引数0個（`NULL, 0`）で実行するよう統一した。既存13テストの出力・バイト一致はすべて不変である。
9. **既存資産への影響ゼロ**:
   - 既存ファイル（`examples/` 17本、`programs/` 既存ファイル、`samples-v4/` 17本、`tests/fixtures_stage5/` 9本、既存テスト13本）の変更は **0件**。AST ノード数（278）・IR ノード数（222）も完全不変。

---

## 4. 未決事項（意味を変える判断が要るため未実装・Captain 裁定待ち）

1. **書き換えステップ右辺から現在の `cv` を直接参照する記法の有無**:
   - 現行は `target := value_or_call` であり、右辺には引数・ローカル `properties`・所有 `properties`・呼び出し式を書けるが、「直前ステップの結果として流れてきた匿名 `cv`」を直接指す記法（例：`x := _` や暗黙 `cv` 束縛）は設けていない。現在はローカル `properties` または引数経由で明示名を与えることで十分表現できるが、将来的に専用記法を導入するかは未決。
2. **単一 `mapping` 内の複数書き換えに対する `invariant` 検査粒度**:
   - 現行仕様（`grammar-spec.md` §6.5 (b)）に従い、所有コンテナの `invariant` は `mapping` 実行完了直後に再検査する。これにより、複数プロパティを整合させながら更新する途中（例：`a := ... -> b := ...` の中間時点）で一時的に不変量から外れても、完了時に回復していれば許容される。各書き換えステップ直後の即時検査モードを設けるかは未決。
3. **入れ子 `mapping` からの外側コンテナ `properties` アクセス（`grammar-spec.md` §8 #3 連動）**:
   - 本段では `SHAPE_NOTES.md` §2 #1 の読み取り規則と揃えて、入れ子 `mapping` からの外側所有コンテナ `properties` 書き込みを静的エラーとした。§8 #3 の最終裁定が出た際は、読み取りと書き込みを一貫して見直す必要がある。
   - **裁定済み（2026-12-24、Captain、裁定シート項目2）**: §8 #3 は現行の完全分離で確定したため、本件も現行（読み書きとも静的エラー）で確定する。
4. **`String` プロパティへの書き換え時の厳格型検査（`grammar-spec.md` §8 #9 連動）**:
   - 現行の `properties` 初期値代入（§5.2）と揃え、`String` プロパティへの書き換えでは文字列化を許容している。初期値・書き換えの双方で `String` に対しても厳格な型一致を要求するかは §8 #9 と併せて裁定待ち。
5. **`mapping` ローカル `properties` の将来構文（`grammar-spec.md` §8 #2 連動）**:
   - 本段では要件5に従い、ローカル `properties` を一時束縛（書き換え不可）として維持した。将来的に `let` 等へ構文分離するかは §8 #2 のまま継続する。
   - **裁定済み（2026-12-24、Captain、裁定シート項目6）**: §8 #2 は現行形（一時ローカル束縛・書き換え不可）の確定で裁定されたため、本件も現行維持で確定する。
