# TOPOS-Ξ v4 実装段3「unknown」実装注記（UNKNOWN_NOTES）

- **作成日**: 2026-12-23
- **規範根拠**: `docs/specs/language/axioms.md`（第8公理・細部の決定7）、`docs/specs/language/grammar-spec.md` v4.0（§1, §2, §2.2, §4.3, §4.4, §5.1.2, §5.1.3, §5.4, §5.6, §6.2）、`docs/specs/language/NAMES_NOTES.md` および `docs/specs/language/SHAPE_NOTES.md`（前段までの解釈を引き継ぎ）
- **対象外（後続段）**: `verify` における検証不能 `invariant` の「未検証（unverified）」明記出力（第7公理・A7 残件）、量子拡張（`Quantum`/`Qubit`/`Measurement`）の核からの分離（C4・D5）。

---

## 1. 実装概要

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | `KEYWORDS` に `'unknown'` を追加（`grammar-spec.md` §1 準拠）。既存資産に識別子 `unknown` の使用がないことを事前確認済み。 |
| `src/ast_nodes.py` | `UnknownDecl(ASTNode)`（`name`, `qualified_name`, `line`, `column`）を追加。裸識別子トークンに正確な行・列を保持させるため `str` サブクラス `IdentStr` を追加（`LiteralStr` と同じく `isinstance(..., str)`・等価比較・JSON 出力・examples 17本の AST ノード数 278 を不変維持）。 |
| `src/parser.py` | `_parse_container_body()` に `parse_unknown()`（`unknown <identifier>`）を追加し、`space`/`shape` のメンバーとして任意位置で受理。`_assign_container_qnames()` で `<コンテナ完全名>.<名前>` を付与。トップレベル `unknown`・`mapping` 内 `unknown`・`properties` 内 `unknown`・ドット付き名・予約語名は位置付き `SyntaxError`。`parse_value_or_call()` と `match` ターゲットで裸識別子を `IdentStr` として位置保持。 |
| `src/ir.py` | `IRUnknown(IRNode)` と `IRSpace.unknowns` / `IRShape.unknowns` を追加（空リストは JSON 省略し既存 examples 17本の IR ノード数 222 と JSON 互換を維持）。裸ステップの `Call` に `IdentStr` の正確な行・列を反映。`collect_unresolved()` を刷新し、(1) 全宣言済み `unknown`（`kind="unknown_decl"`, `declared=True`）と `path` 上の全使用箇所（`kind="unknown_usage"`, `declared=True`）を完全名・行・列付きで常時列挙、(2) `StateDecl`（所有コンテナの `properties`・引数・ローカル状態）・`IRSpace`/`IRShape` 名・stdlib 登録名を解決済みとして精密化し、未解決誤検出（`nil_token`・`Sphere`/`Torus`/`KleinBottle` 等）を解消。 |
| `src/compiler.py` | `SemanticAnalyzer` に `UnknownDecl` の完全名登録・全衝突検査（同一コンテナの `property`/`mapping`/`shape`/`unknown`、および所属 `mapping` の引数・ローカル `property`・入れ子 `mapping`・`lambda` 引数との衝突を全て `Name Collision` として静的拒否）・外部非修飾参照エラー（`Unqualified reference to external unknown`）・宣言済み `unknown` の型カーソル保存通過・`get_unresolved()` による宣言／使用箇所（完全名・行・列）の記録を実装。未宣言の未定義名（ステップ・呼び出し・引数・`match` 対象・`properties` 初期値・`invariant`）を `Undeclared undefined name` として静的エラー化し、未定義型名（全型位置）を `Unknown type` として静的エラー化。`Interpreter` に `self.unknowns` 登録と `_is_declared_unknown()` を追加し、宣言済み `unknown` ステップで `cv` を不変通過（局所名表示）。 |
| `src/verify.py` | `verify_ir()` に `IRUnknown` 登録・衝突検査・外部非修飾参照エラー・宣言済み `unknown` の型カーソル保存通過・未宣言未定義名および未定義型名の静的エラー検出を実装（`SemanticAnalyzer` と同一規則を全件収集）。宣言済み `unknown` の未解決一覧を返す `collect_verify_unresolved()` を追加。 |
| `src/codegen.py` | `_CCodegen` に `declared_unknowns` 登録と `_resolve_unknown_qname()` を追加し、宣言済み `unknown` ステップ（局所名・完全名とも）を stdlib 判定より前に明示通過（`cv` 不変・局所名表示）として出力。Python 実行トレースとバイト一致。未宣言名は `topos.py c` の前段 `SemanticAnalyzer` により C 生成前に静的拒否。 |
| `src/runtime/topos_runtime.h` | 変更不要（宣言済み `unknown` は `cv` 不変の恒等通過であり、既存の `topos_resolve_var`・`topos_print_step` で Python と同一挙動）。 |
| `topos.py` | `check`・`run`（解析段）および `verify` で、宣言済み `unknown` の宣言箇所と全使用箇所を `[Unresolved]` / `[Verify][Unresolved]` として完全名・`line:column` 付きで常時出力（`unknown` を含まないプログラムの既存出力は不変）。 |

---

## 2. 採用した解釈（規範が黙っている点への最小解釈）

既存 `examples/` 17本、`programs/token_block/` 3本、`samples-v4/` 17本、`tests/fixtures_stage5/` 9本が無変更で通過する最小の解釈を採用した。

1. **宣言済み `unknown` の型位置での扱い**:
   - `grammar-spec.md` §3 は名前付き型を「`space` 名、`shape` 名（完全名含む）、核 stdlib の ENTITY 名」と定め、§4.4.2 は宣言済み `unknown` の用途を「`path` のステップとして使える」と定める。
   - これに従い、`unknown` 宣言された名前は型位置（プロパティ型・引数型・始点/終点型・型引数・積型）では有効な型名とはみなさず静的エラー（非修飾は `Unknown type`、完全名は `Unresolved qualified type`）とした。
2. **未使用の `unknown` 宣言の可視性**:
   - `grammar-spec.md` §5.6「宣言された `unknown` の一覧および `path` 内での使用箇所（完全名・行・列）を未解決として必ず含める」に従い、`path` 内で一度も使われていない `unknown <名前>` 宣言も `check`・`ir`・`verify` 全てで `unknown_decl` として完全名・行・列付きで列挙する。
3. **入れ子 `mapping` および `lambda` からの `unknown` 参照**:
   - `SHAPE_NOTES.md` §2 #1 を引き継ぎ、入れ子 `mapping` は所有コンテナを持たないため、外側コンテナの `unknown` は完全名のみ有効とし非修飾参照は静的エラーとした。
   - `lambda` は所有コンテナの直接メンバーを局所名で見える（`NAMES_NOTES.md` §2 #6）ため、所有コンテナの `unknown` を局所名・完全名の双方で参照可能とし、未解決一覧へ記録する。
4. **宣言済み `unknown` の呼び出し構文 `Ghost(...)` 扱い**:
   - `grammar-spec.md` §5.1.5 の対象呼び出し禁止は `space`・`shape`・`property` を対象とし、`unknown` を含まない。本段では最小解釈として、`path` ステップ上で宣言済み `unknown` に呼び出し構文が使われた場合も引数の名前解決を検証した上で `cv`・型カーソルをそのまま通過させ、未解決使用箇所として記録する（将来的に呼び出し構文を禁止するかは下記未決事項）。
5. **宣言済み `unknown` と stdlib 語彙の名前の優先関係**:
   - 同一コンテナ内で stdlib エンティティと同名の `unknown` を宣言した場合、自コンテナの `unknown` 宣言が stdlib ステップより優先して恒等通過（`cv == None` でも `None` のまま、stdlib 名文字列へ化けない）するよう `Interpreter` と `codegen.py` で統一した（stdlib 同名宣言の衝突可否自体は `NAMES_NOTES.md` §3 #6 の未決事項を引き継ぐ）。
6. **`topos.py ir`（`collect_unresolved`）と `SemanticAnalyzer` の独立性維持**:
   - `topos.py ir` は第3段仕様通り `SemanticAnalyzer` に依存せず、AST→IR 変換のみで完結する。そのため `collect_unresolved(ir)` は宣言済み `unknown`（`declared: True`, `kind: "unknown_decl" | "unknown_usage"`）に加え、`ir` 単独実行時に残存する未宣言ステップも `declared: False`, `kind: "undeclared"` として列挙し、`tests/test_ir_stage3.py`・`tests/test_shape_v4.py`（Case 6）の後方互換を保った。
   - `ir_to_c(ir_program)` 直接呼び出し API も `SemanticAnalyzer` 非依存を維持し（`tests/test_names_v4.py` Case 6d・`tests/test_shape_v4.py` Case 3/4c のランタイム隔離直接検証と整合）、CLI `topos.py c` 経路で `SemanticAnalyzer` による未宣言名の静的拒否を保証する。
7. **実行トレース・C 出力の表示名不変**:
   - `NAMES_NOTES.md` §2 #8・`SHAPE_NOTES.md` §2 #7 を引き継ぎ、外部コンテナの `unknown` を完全名（例: `World.Forest.MistCreature`）で踏んだ場合も、実行トレースでは局所名（`-> Step: MistCreature (out: ...)`）を表示する形を Python と C で統一した。
   - 一方、`check`・`ir`・`verify` の未解決列挙では常に**完全名**（`World.Forest.MistCreature`）と正確な 1-based 行・列を出力する。
8. **裸ステップのソース位置精度向上（`IdentStr`）**:
   - 従来の Stage 2 AST では裸ステップが素の `str` だったため、位置が `0:0` または親 `mapping` 行列へフォールバックしていた。`str` サブクラス `IdentStr` を導入することで、既存の AST ノード数（278）・IR ノード数（222）・JSON 形式を一切変えずに、`unknown` 使用箇所および未宣言名エラーの行・列をトークン単位の正確な位置で報告できるようにした。

---

## 3. `init` と `end` の扱い（`grammar-spec.md` §8 未確定事項 #4）

### 実測結果

リポジトリ内の全検証済み `.topology` 資産における `init`・`end` の使用状況を実測した：

- **`init`**:
  - `examples/`: 8本（`01, 04, 05, 06, 07, 08, 10, 12`）
  - `programs/token_block/`: 3本全て（`normal, double_entry, invariant_break`）
  - `samples-v4/positive/`: 1本（`07_dock_control`）
- **`end`**:
  - `examples/`: 4本（`01, 04, 05, 06`）
  - `programs/token_block/`: 2本（`normal, invariant_break`）
  - `samples-v4/negative/`: 1本（`01_unqualified_external_ref`）
  - `tests/fixtures_stage5/`: 6本（`ok_number, bad_number, ok_count, bad_count, ok_position, bad_position`）

また実装上も、`init` は `src/ir.py` の `COMPILER_BUILTIN_NAMES`・`src/compiler.py` / `src/verify.py` の `BUILTIN_VALUE_NAMES` に登録済み（`grammar-spec.md` §5.4 の位相不変量検証と型カーソル遷移の特別規則を持つ）、`end` は `src/ir.py` の `CONVENTIONAL_BUILTIN_NAMES`（`BUILTIN_NAMES` の一部）・`src/compiler.py` / `src/verify.py` の `BUILTIN_VALUE_NAMES` に登録済みであった。

### 採用した最小解釈

- **`init` および `end` を核の組み込み語彙（`BUILTIN_VALUE_NAMES` / `BUILTIN_NAMES`）として維持・定義する**ことが、既存の検証済み資産（examples 17本・programs 3本・samples-v4 17本・fixtures_stage5 9本・全テスト）を一切改変せずに通す最小の解釈である。
- これにより `init`・`end` は `unknown` 宣言なしで使用でき、`check`/`ir`/`verify` の `unresolved` にも含まれない。
- 将来的に `end` を廃止し `unknown end` 宣言または最終ステップ表現へ移行するかどうかは意味変更を伴うため、下記未決事項として残す。

---

## 4. 既存資産への影響の切り分け（実測報告）

### 4.1 `examples/` 17本 — **変更不要（影響 0件）**

事前の実測メモでは examples 17本の未解決ステップが 6件（02・09 の `Sphere`/`Torus`/`KleinBottle` と 16・17 の `nil_token`）とされていたが、本段での実コード精査により以下が判明した：

1. **`examples/02_euler_check.topology`・`09_manifold_orientation.topology`**: `Sphere`・`Torus`・`KleinBottle` は `src/stdlib/geometry.htf`・`src/stdlib/manifolds.htf` に定義された stdlib 語彙であり、`SemanticAnalyzer`・`verify_ir` では元々解決済みだった。旧 `collect_unresolved()` が stdlib 語彙を参照していなかったため誤って未解決として列挙されていた。
2. **`examples/16_bootstrap_lexer.topology`・`17_vocabulary_lexer.topology`**: `nil_token` は**両ファイルとも 11行目の `properties` ブロック内で既に定義済み**であった（`nil_token: LexedToken = token("NIL")` / `token("NIL", "")`）。旧 `collect_unresolved()` が `StateDecl`（コンテナのプロパティ）を解決対象に含めていなかったために 30行目の裸プロパティ参照 `nil_token` が未解決として誤報告されていた。
   - したがって、**`examples/16`・`17` に `unknown nil_token` を追加する必要はない**（追加すると既存の `nil_token` プロパティと `Name Collision` になる）。
3. `collect_unresolved()` を stdlib・コンテナ状態・引数・`space`/`shape` 名対応へ精密化した結果、**`examples/` 17本すべてで無変更のまま `SemanticAnalyzer` の未宣言名エラーは 0件、IR の `unresolved` も全17本 0件**となった（AST ノード数 278・IR ノード数 222 も完全不変）。

### 4.2 `programs/token_block/`（3本）・`samples-v4/`（17本）・`tests/fixtures_stage5/`（9本） — **変更不要（影響 0件）**

全ファイルを監査した結果、未宣言の未定義名・未定義型名は 0件であり、すべて無変更のまま通過する。

### 4.3 `tests/test_fragment_audit.py` — **裁定（規則4）の前提変更に伴う更新（1ファイルのみ）**

既存テスト11本のうち、10本（`test_examples`, `test_parser_stage2`, `test_grammar_coverage`, `test_ir_stage3`, `test_c_stage4`, `test_invariant_stage5`, `test_token_block`, `test_names_v4`, `test_shape_v4`, `test_v4_samples`）は**無変更で全通過**した。

唯一影響を受けたのは `tests/test_fragment_audit.py` である。同テストは旧 v3 時代の仕様文書3本（`core-language-spec.md`, `type-system-spec.md`, `operator-spec.md`、規範／履歴文書のため無変更）から抽出した `shape` コード片21件を `Lexer`→`Parser`→`SemanticAnalyzer` に通すもので、段2時点の「未定義ステップ名・未定義型名は意味解析を素通りする」挙動を前提にしていた。

全21件の切り分け結果は以下の通り（構文段階の分類 A=4 / B=1 / C=6 / そのまま構文通過=10 は **21/21 件すべて不変**）：

| 切り分け区分 | 件数 | 該当コード片 | 意味解析での結果（段3・規則4施行後） |
|---|---|---|---|
| 構文通過・意味通過（未定義名・未定義型なし） | 3 | `operator-spec.md #1`（そのまま）、`type-system-spec.md #4`（包装+`<T,U>`除去）、`core-language-spec.md #3`（包装+予約語/path修正） | **PASS**（段2と不変） |
| 未宣言の擬似ステップ名を含むため意味拒否（規則4） | 13 | そのまま構文通過7件（`operator-spec.md #5, #6`、`type-system-spec.md #5, #6, #7, #8, #11`）、C包装5件（`operator-spec.md #3, #4, #7, #9`、`type-system-spec.md #12`）、A修正1件（`type-system-spec.md #2`） | **FAIL（意味）**: `Undeclared undefined name`（v3 擬似コードの未定義ステップ連鎖が第8公理・細部の決定7により正当に拒否） |
| v3／拡張の未定義型名を含むため意味拒否（規則4） | 5 | そのまま構文通過2件（`core-language-spec.md #1` `Observable`、`type-system-spec.md #1` `Observable`）、C包装1件（`operator-spec.md #8` `Observable`＋未定義ステップ）、A修正2件（`type-system-spec.md #3` `Collection`、`type-system-spec.md #9` `BasicType`） | **FAIL（意味）**: `Unknown type`（細部の決定6で核外へ置かれた `Observable` や未定義型が規則4により正当に拒否） |

これを受け、`tests/test_fragment_audit.py` については構文段階の分類検証をそのまま維持しつつ、意味段階の期待値のみ「上記18件は規則4（`Undeclared undefined name` または `Unknown type`）で拒否され、それ以外の隠れた意味欠陥は存在しない」形へ更新した。他の既存テスト10本には一切変更を加えていない。

---

## 5. 未決事項（意味を変える判断が要るため未実装・Captain 裁定待ち）

1. **宣言済み `unknown` に対する呼び出し構文 `Ghost(...)` および非 `path` 位置（`match` 対象・引数式）での使用可否**:
   - 本段では最小解釈として、`path` ステップでの `Ghost`／`Ghost(...)` を恒等通過＋未解決記録とした。第1公理に準じて `Ghost(...)` の呼び出し構文や `match(Ghost)` 等の非 `path` 位置での使用を静的エラーとして禁止するか、現行の通過維持とするか。
   - **裁定済み（2026-12-24、Captain、裁定シート項目7）**: 現行の最小解釈を確定し、呼び出し構文・非 `path` 使用は認めない。
2. **`end` の将来的な位置づけ（`grammar-spec.md` §8 #4）**:
   - 本段では既存資産との互換から `init` と併せて組み込み語彙として定義したが、将来的に `end` を組み込み語彙から外すか、正式な核組み込み語彙として確定するか。
   - **裁定済み（2026-12-24、Captain、裁定シート項目8）**: `end` を正式な核組み込み語彙として確定する。
3. **組み込み名・stdlib 名と同名の `unknown` 宣言の衝突扱い（`NAMES_NOTES.md` §3 #6 引き継ぎ）**:
   - ユーザーが `unknown Sphere` や `unknown end` のように組み込み・stdlib 名と同一の `unknown` を宣言した場合を静的エラーとするか、自コンテナ宣言優先とするか。
   - **裁定済み（2026-12-24、Captain、裁定シート項目3）**: 現行（自コンテナ宣言が優先）を確定仕様とする。
4. **`docs/specs/language/FRAGMENT_AUDIT.md` の段3反映要否**:
   - `FRAGMENT_AUDIT.md` はコミット `a001848`（段2）時点の監査記録であるため本文書は改変せず、段3以降の差分は本注記（§4.3）および `tests/test_fragment_audit.py` に記録した。監査報告書自体へ段3補足を追記するかは統括判断とする。
   - **裁定済み（2026-12-24、Captain、裁定シート項目11）**: 段3補足を `FRAGMENT_AUDIT.md` へ追記する（同日実施済み）。

---

## 6. `docs/specs/language/v4-gap-inventory.md` 更新内容（A8 / D7 行）

- **A8（第8公理：未知の明示）**: 「未解決列挙の原型のみ・宣言と未宣言エラーは未達」→「**達成（v4 実装段3完了）**」へ更新。`src/lexer.py`（`'unknown'` キーワード）・`src/ast_nodes.py`（`UnknownDecl`, `IdentStr`）・`src/parser.py`（`parse_unknown`）・`src/ir.py`（`IRUnknown`, `collect_unresolved` 精密化）・`src/compiler.py`（`SemanticAnalyzer`・`Interpreter`）・`src/verify.py`（`verify_ir`, `collect_verify_unresolved`）・`src/codegen.py`・`topos.py` の実コード根拠、および `tests/test_unknown_v4.py`・`docs/specs/language/UNKNOWN_NOTES.md` を記載。
- **D7（細部の決定7：第8公理の正式採用）**: 「未実装」→「**達成（v4 実装段3完了）**」へ更新。宣言済み `unknown` の恒等通過（値・型カーソル保存、Python/C 一致）、`check`/`ir`/`verify` 全層での完全名・行・列付き未解決列挙、未宣言未定義名（ステップ・識別子・呼び出し・型名）および `unknown` 衝突の全層静的エラー化、`init`/`end` の組み込み語彙確定を実コード根拠として反映。
