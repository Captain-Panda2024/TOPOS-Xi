# TOPOS-Ξ v4 実装段2「shape」実装注記（SHAPE_NOTES）

- **作成日**: 2026-12-23
- **規範根拠**: `docs/specs/language/axioms.md`（第1〜第3公理・第5〜第7公理・核の決定1・2・細部の決定1・3）、`docs/specs/language/grammar-spec.md` v4.0（§2.2, §2.4, §3, §4.1, §4.2, §4.3, §5.1, §5.5, §6.1, §6.5）、`docs/specs/language/NAMES_NOTES.md`（段1の解釈12項目を引き継ぎ）
- **対象外（後続段）**: `unknown` 宣言と未宣言未定義名の全面静的エラー化（第8公理・D7）、`verify` における「未検証（unverified）」明記出力（第7公理・A7 残件）、量子拡張の核からの分離（C4・D5）。

---

## 1. 実装概要

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | 変更不要（`'shape'` は `KEYWORDS` に、`.` は `DELIMITER` に前段までに登録済み）。 |
| `src/ast_nodes.py` | `ShapeDef` ノードを追加（`SpaceDef` と同一構造で境界専用構文なし）。`MappingDef` に入れ子 `mapping` 用の `members: List[MappingDef]` を追加。`ast_to_jsonable()` で `MappingDef` の空 `members` を省略し既存 examples 17本の AST ノード数（278）と JSON 形式を不変維持。 |
| `src/parser.py` | `space`／`shape` 共通の `_parse_container_body()` と `parse_shape()` を追加（`properties`・`mapping`・`shape` を再帰受理；トップレベル `shape`・コンテナ内 `space`・`mapping` 内 `shape`・ドット付き `shape` 名は位置付き `SyntaxError`）。`parse_mapping()` で `properties` と `path` の間に入れ子 `mapping` 定義列を受理。`_assign_container_qnames()`／`_assign_mapping_qnames()` により `Space.Shape.SubShape.mapping.inner` 形式の完全名を再帰付与。 |
| `src/ir.py` | `IRShape` を追加、`IRSpace.shapes`・`Transition.transitions` を追加（空フィールドは JSON 省略し既存 IR ノード数 222 と JSON 互換を維持）。`Call.explicit_call`（JSON 非出力）により 0 引数呼び出しと裸ステップを区別。`normalize_ast_paths()`・`reconstruct_paths()`・`collect_unresolved()` を `shape` ツリーおよび入れ子 `mapping` へ拡張。 |
| `src/compiler.py` | `SemanticAnalyzer` に `ShapeDef` と入れ子 `MappingDef` の再帰登録・完全名型正規化・全衝突検査・所有コンテナ限定の状態アクセス検査（親／子／兄弟／他 `space`／入れ子 `mapping` からの直接参照を全て `Access Error` 等で静的拒否）・対象呼び出し禁止（`Call Error`）・コンテナ／`mapping` 単位の `preserves_euler_characteristic()` 静的検査を実装。`Interpreter` に `execute_ShapeDef()`（局所名表示）、入れ子 `mapping` の再帰登録・解決・所有コンテナ分離（`owner=None`）、および `space` 直下 `main` 優先の入口解決を実装。 |
| `src/verify.py` | `IRShape`・入れ子 `Transition`・`explicit_call` に対応し、`SemanticAnalyzer` と同一の衝突検査・完全名型正規化・状態所有限定検査・対象呼び出し禁止・`shape` 単位の `preserves_euler_characteristic()` 静的検査を独立検証層へ実装（全件収集）。 |
| `src/codegen.py` | `IRSpace`＋`IRShape` ツリーを宣言順（前順走査）でコンテナ ID 化し、各 `shape` に独立 struct・独立プロパティ登録・独立実行時不変条件チェッカを生成。全 `Transition`（直接・入れ子）を完全名キーで一意な C 関数へ変換し、入れ子 `mapping` では `rt->current_space = -1` を設定してコンテナ状態アクセスを遮断。表示名は局所名のまま維持し Python 実行トレースとバイト一致。 |
| `src/runtime/topos_runtime.h` | `space_id`／`current_space` が `space`・`shape` 共通の所有コンテナ ID（入れ子 `mapping` では `-1`）を表すことを明記。`topos_resolve_var()`・`topos_step_measurement()` により全コンテナ（`space`／`shape`）間で所有コンテナ限定の状態アクセスをそのまま強制。 |

---

## 2. 採用した解釈（規範が黙っている点への最小解釈：10項目）

既存の `examples/` 17本、`programs/token_block/` 3本、および既存テスト8本が無変更で通過する最小の解釈を採用した。

1. **入れ子 `mapping` の可視性境界と所有コンテナ（`grammar-spec.md` §8 #3）**:
   - 細部の決定2（スコープチェーン探索なし）と細部の決定3（`properties` は所有コンテナに直接属する `mapping` のみ読み書き可）を最小解釈で一貫適用した。
   - 入れ子 `mapping`（例：`World.outer.helper`）が局所名で見えるのは、自身の仮引数・自身のローカル `properties`・自身の直接の入れ子 `mapping` のみとし、外側 `mapping` の仮引数・ローカル `properties`・兄弟入れ子 `mapping`、および祖先 `space`／`shape` の `properties`・メンバーは局所名で見えない（静的エラー）。
   - また入れ子 `mapping` はデータコンテナ（`space`／`shape`）に直接属さないため、祖先コンテナの `properties` を完全名（例：`World.secret`）で直接参照することも静的エラー（`Access Error`）とし、実行時（`Interpreter` および C ランタイム）でも `current_space = None / -1` で遮断した。データの受け渡しは引数／`cv` または所有コンテナの直接 `mapping` 呼び出し経由で行う。
2. **入れ子 `mapping` の外部からの完全名呼び出し**:
   - `grammar-spec.md` §2.4・§4.1.3 に従い、入れ子 `mapping` は包含木上の完全名（例：`Calc.Pipeline.run.step1.leaf`）を持つため、外側 `mapping` 内からは局所名・完全名の双方で、外部からは完全名のみで呼び出し可能とした（外側ローカル束縛に依存しないため Python／C 双方で安全に呼び出せる）。非修飾での外部参照は静的エラー。
3. **入れ子 `mapping` に関する名前衝突範囲**:
   - 入れ子 `mapping` の名前自体は外側 `mapping` のメンバーであるため、外側 `mapping` の仮引数・ローカル `properties`・他の入れ子 `mapping`、および（外側 `mapping` がコンテナ直接所属なら）所有コンテナのメンバーと衝突することを静的エラー（`Name Collision`）とした。
   - 一方、入れ子 `mapping` の内部の仮引数・ローカル `properties` は異なる完全名を持つ別コンテナであり外側スコープを継承しないため、外側 `mapping` の仮引数等と同じ局所名（例：`outer(x)` 内の `helper(x)`）を用いても衝突としない（`grammar-spec.md` §4.3 準拠）。
4. **部分修飾名（相対パス）の拒否と `shape` 名の局所可視性**:
   - 第6公理・細部の決定2に従い、最外 `space` から始まらない部分修飾名（例：`space World` 内で `Dungeon.enter` と書く形）は完全名ではないため `Unresolved qualified name` の静的エラーとした（正しくは `World.Dungeon.enter`）。
   - 直接の子 `shape` 名（例：`World` 内の `Dungeon`）は `World` の直接メンバーとして型位置・状態列で局所名参照できる。一方 `World.Dungeon` の内部や兄弟 `shape`・他 `space` から `World.Dungeon` を指すときは完全名 `World.Dungeon` を用いる。
5. **`shape` 型の完全名正規化による型等価判定（`grammar-spec.md` §3）**:
   - コンテナ `C` 内で直接の子 `shape S` を局所名 `S` として型注釈・引数型・ローカル状態型に書いた場合、`SemanticAnalyzer` と `verify_ir` の双方で完全名 `C.S` に正規化して型等価判定を行う。これにより `World` 内の `Hero` と `World.Dungeon` 内の `World.Hero` は同一型として合成でき、別コンテナの同名 `World.Dungeon.Hero` とは別型として `Composition Error` を検出する。
6. **状態アクセスの所有限定（細部の決定3）における「書き込み」経路**:
   - 現行 v4.0 核文法には初期値宣言（`=`）以外の `properties` 代入・書き換え構文が存在しない（`grammar-spec.md` §8 #1）。このため他コンテナの `properties` への直接書き込みの試み（`path` 内の `World.Vault.gold = 0` や `gold = 0`、`properties` 宣言左辺の修飾名 `World.Vault.gold: Number = 0`）は構文解析段（`SyntaxError`）で全コマンド（`check`/`verify`/`c`）にて静的拒否される。
   - 読み取りの全経路（裸ステップ・呼び出し引数・`match` 対象・`properties` 初期値・`invariant` 式）は `SemanticAnalyzer` と `verify_ir` で静的エラーとし、実行時（`Interpreter._resolve_var`・`topos_resolve_var`・`Measurement` フォールバック）でも所有コンテナ ID 一致のみに限定した。
7. **`shape` 初期化順序・トレース表示名と C 出力一致**:
   - `grammar-spec.md` §6.1 に従い、`space` とその子孫 `shape` ツリーを宣言順（前順走査）で初期化する。各 `shape` の初期化開始時に局所名のみで `[Run] Entering Shape: <局所名>` を出力する形式を `Interpreter` と C99 出力で統一し、完全名がトレース出力へ一切現れないこと（表示名不変）を保証した。
8. **`shape` 内 `invariant` のスコープと静的検査の統一**:
   - `preserves_euler_characteristic()` を `space` または `shape` に宣言した場合、そのコンテナに直接属する名前付き `mapping` のみを検査対象とし、子 `shape` や親コンテナには波及させない。実行時不変条件（comparison・`monotonic`）も各 `shape` の初期化完了直後および当該 `shape` 直接所属 `mapping` の終了直後のみ検査する。
   - `SemanticAnalyzer` 側にも `preserves_euler_characteristic()` の静的検査を追加し、`check`・`verify`・`c` の全経路で一貫して検出できるようにした。
9. **入口 `main` の解決優先順位（`space` 直下 vs `shape`／入れ子 `mapping` 内）**:
   - デフォルト入口 `'main'` の解決では、`space` 直下の `mapping`（完全名のドット数が1：`Space.main`）を `shape` 内や入れ子 `mapping` 内の同名 `main` より優先する（該当する複数 `space` 間では段1互換の後定義優先を暫定維持）。`space` 直下に `main` が無い場合のみ `shape` 等の `main` にフォールバックし、Python と C で同一規則を適用した。
10. **AST / IR 表現および `Call.explicit_call` による第1公理（0 引数対象呼び出し）の検証**:
    - `ShapeDef`／`IRShape` および `MappingDef.members`／`Transition.transitions` を追加し、空コレクションは JSON 出力から省略することで、既存 examples 17本の AST ノード数（278）・IR ノード数（222）・JSON 形式を完全不変に保った。
    - `normalize_ast_paths()`・`reconstruct_paths()` はコンテナ完全名（例：`GameWorld.Dungeon.BossRoom`）をキーとし、入れ子 `mapping` は相対名（例：`battle.phase_one`）で往復検証する。`collect_unresolved()` も同じコンテナ完全名・相対 `mapping` 名で未解決ステップを列挙する。
    - `Call` に内部フラグ `explicit_call: bool = False`（JSON 非出力）を持たせることで、`verify_ir` 単体でも `Box()` や `W.Box()` 等の 0 引数対象呼び出しを第1公理違反（`Call Error`）として検出できるようにした（`NAMES_NOTES.md` §2 #12 からの拡張）。

---

## 3. 未決事項（意味を変える判断が要るため未実装：5項目）

1. **入れ子 `mapping` から外側 `mapping` ローカル束縛・所有コンテナ `properties` へのアクセス可否**（`grammar-spec.md` §8 #3）:
   - 本段では最小解釈（完全分離・引数渡しおよび完全名呼び出しのみ）を採用した。将来的に外側 `mapping` の引数や所有 `space`／`shape` の `properties` を入れ子 `mapping` から直接参照できるようにするか、現行の完全分離を確定仕様とするか。
   - **裁定済み（2026-12-24、Captain、裁定シート項目2）**: 現行の完全分離を確定仕様とする。
2. **所有コンテナ内での `properties` 書き換え構文の導入有無**（`grammar-spec.md` §8 #1）:
   - 現行核文法は初期値宣言（`=`）のみで再代入構文を持たない。所有コンテナ内 `mapping` に限定した明示的更新構文を足すか、初期化のみ＋`path` を流れる値 `cv` 正本を維持するか。
3. **入れ子 `mapping` の外部からの可視性（プライベート限定 vs 完全名公開）**:
   - 本段では `grammar-spec.md` §4.1.3 に従い完全名（`Space.outer.inner`）による外部呼び出しを許可したが、入れ子 `mapping` を外側 `mapping` 内部専用の補助射として外部からの完全名呼び出しも禁止するか、完全名公開を維持するか。
4. **`shape`／`mapping` の型パラメータ宣言構文（`shape Generic<T>`、`mapping construct<T, U>`）の扱い**:
   - 旧仕様文書（`type-system-spec.md`）には型パラメータ付き `shape`／`mapping` 宣言が記載されているが、v4.0 核文法（`grammar-spec.md` §2.2・§2.4）には含まれない。拡張仕様に留めるか、将来の核へ昇格させるか。
5. **`shape` を含む全 `invariant` における「未検証（unverified）」明記出力**（第7公理、`v4-gap-inventory.md` A7 残件）:
   - 静的に検証不能な `invariant`（型不明・χ未定義・実行時検証専用）を `verify` 出力で理由付き列挙する機構は、次段（未知宣言と検証層の完備）で一括実装予定。

---

## 4. 旧仕様文書3本の `shape` コード片に対する構文検証結果

対象文書（いずれも文書自体は変更せず、そのまま `Lexer` + `Parser.parse_program()` で検証）：
- `docs/specs/language/core-language-spec.md`（`shape` を含むコード片 2件）
- `docs/specs/language/type-system-spec.md`（`shape` を含むコード片 11件）
- `docs/specs/language/operator-spec.md`（`shape` を含むコード片 8件）

### 集計サマリー

- **合計**: `shape` を含むコード片 **21件**
- **そのまま `parse_program()` 通過（PASS）**: **10 / 21件**
- **トップレベル `shape` 断片のため単独では失敗（FAIL）だが、`space` 内に置けば通過**: **6 / 21件**（v4.0 規範 §2.1「プログラムは `space` の列のみ・トップレベル `shape` 不可」に従う正当な拒否）
- **v3 拡張／非核構文を含むため `space` 内に置いても失敗（FAIL）**: **5 / 21件**（予約語 `transform` の関数名使用・`path` 省略・ジェネリック宣言 `shape Name<T>` / `mapping name<T, U>`）

### コード片別結果一覧

| 文書 | ブロック / 行 | 先頭行 | 単独パース結果 | `space` 包装時 | 失敗理由（該当のみ） |
|---|---|---|---|---|---|
| `core-language-spec.md` | #1 (L33) | `space CoreElements {` | **PASS** | — | — |
| `core-language-spec.md` | #3 (L79) | `shape ExampleShape {` | **FAIL** | FAIL | トップレベル `shape`（v4 §2.1 違反）；さらに予約語 `transform` を `mapping` 名に使用、かつ `path` ブロック欠如 |
| `type-system-spec.md` | #1 (L9) | `space CoreTypes {` | **PASS** | — | — |
| `type-system-spec.md` | #2 (L52) | `space TypeConstruction {` | **FAIL** | — | 内部で `mapping construct<T, U> {` を使用（`mapping` の型パラメータ宣言および `()` 省略は v4 核文法 §2.4 外） |
| `type-system-spec.md` | #3 (L74) | `shape Generic<T> {` | **FAIL** | FAIL | トップレベル `shape`、かつ `shape` の型パラメータ宣言 `<T>` は v4 核文法 §2.2 外 |
| `type-system-spec.md` | #4 (L84) | `shape TypeIntersection<T, U> {` | **FAIL** | FAIL | トップレベル `shape`、かつ `shape` の型パラメータ宣言 `<T, U>` は v4 核文法 §2.2 外 |
| `type-system-spec.md` | #5 (L96) | `space TypeVerification {` | **PASS** | — | — |
| `type-system-spec.md` | #6 (L117) | `space TypeInference {` | **PASS** | — | — |
| `type-system-spec.md` | #7 (L156) | `space ConstraintValidation {` | **PASS** | — | — |
| `type-system-spec.md` | #8 (L174) | `space TypeExtension {` | **PASS** | — | — |
| `type-system-spec.md` | #9 (L196) | `shape CustomType<T> {` | **FAIL** | FAIL | トップレベル `shape`、かつ `shape` の型パラメータ宣言 `<T>` は v4 核文法 §2.2 外 |
| `type-system-spec.md` | #11 (L256) | `space TypeSafety {` | **PASS** | — | — |
| `type-system-spec.md` | #12 (L285) | `shape ErrorHandler {` | **FAIL** | **PASS** | トップレベル `shape` 断片のため単独では v4 §2.1 により拒否（`space` 内では構文通過） |
| `operator-spec.md` | #1 (L9) | `space PathOperators {` | **PASS** | — | — |
| `operator-spec.md` | #3 (L52) | `shape OperatorPrecedence {` | **FAIL** | **PASS** | トップレベル `shape` 断片（`space` 内では構文通過） |
| `operator-spec.md` | #4 (L70) | `shape OperatorComposition {` | **FAIL** | **PASS** | トップレベル `shape` 断片（`space` 内では構文通過） |
| `operator-spec.md` | #5 (L91) | `space ParserIntegration {` | **PASS** | — | — |
| `operator-spec.md` | #6 (L107) | `space OperatorTypeChecking {` | **PASS** | — | — |
| `operator-spec.md` | #7 (L125) | `shape TopologicalProperties {` | **FAIL** | **PASS** | トップレベル `shape` 断片（`space` 内では構文通過） |
| `operator-spec.md` | #8 (L144) | `shape QuantumProperties {` | **FAIL** | **PASS** | トップレベル `shape` 断片（`space` 内では構文通過） |
| `operator-spec.md` | #9 (L189) | `shape CustomOperator {` | **FAIL** | **PASS** | トップレベル `shape` 断片（`space` 内では構文通過） |

---

## 5. `docs/specs/language/v4-gap-inventory.md` 更新内容（A1〜A3, D1, D3, C1, C2 行）

- **A1（第1公理：二分）**: `shape` 実装および対象（`space`・`shape`・`property`・ローカル変数）への呼び出し構文 `name(...)` の静的エラー化（`SemanticAnalyzer`・`verify_ir` の `Call Error`、`Call.explicit_call`）を実コード根拠として反映。残作業を `path` 内型名ステップ・`mapping` ローカル `properties` の裁定整理に限定。
- **A2（第2公理：包含の再帰）**: 「未達」→「**達成（v4 実装段2完了：`shape` 再帰包含・入れ子 `mapping` 全層実装；`unknown` メンバーのみ後続段）**」へ更新。
- **A3（第3公理：広がりの自由）**: 「未達」→「**達成（v4 実装段2完了）**」へ更新。局所 `shape`（例：`Inn`）と空間全体の場的 `shape`（例：`GravityField`）を単一構文で制限なく記述・実行・C99 一致検証した根拠を追記。
- **D1（細部の決定1：`shape` の構文と境界）**: 「未実装」→「**達成（v4 実装段2完了）**」へ更新（`unknown` のみ次段）。
- **D3（細部の決定3：状態へのアクセス）**: 「未実装」→「**達成（v4 実装段2完了：読み書き全経路＋Interpreter／C ランタイムで所有コンテナ限定を全面施行）**」へ更新（書き換え構文の有無のみ §8 #1 未決事項として残置）。
- **C1・C2（§3 核の決定サマリー）**: C1 を「**達成（v4 実装段2完了；`unknown`・未決事項のみ後続）**」、C2 を「**概ね達成（v4 実装段2で全コンテナの `properties` 所有限定を全面施行；量子 `Measurement` 分離は後続段）**」へ更新。
