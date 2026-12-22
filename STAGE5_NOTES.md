# TOPOS-Ξ 第5段「保存性質の検証」設計・検証ノート

実施日: 2026-12-22
対象リポジトリ: `topos-stage5-work/repo`
前提: 第1段（言語核凍結）〜第4段（Cトランスパイラ）を土台とし、工程表で予定されていた言語拡張として `invariant` 構文の最小形を導入（`grammar-spec.md` v3.2 / `core-freeze.md` §6 に反映）。実行意味論の正本は `src/compiler.py` の実コードと `topos.py` の実測出力。`examples/` 配下と既存テスト5本は無変更で維持。

---

## 1. 設計判断と根拠

### 1.1 `invariant` 構文形と判別規則
- `properties` ブロック内に property 定義と混在できるメンバーとして `invariant_decl ::= 'invariant' (predicate_call | comparison)` を導入した。
- 字句追加は `KEYWORDS` への `'invariant'` 1語のみとし、他の字句規則（演算子・リテラル・コメント等）には手を触れていない。
- パーサ判別規則: `invariant` の直後が `IDENTIFIER` かつその次が `(` の場合のみ predicate 形（引数0でも `()` 必須）、それ以外は comparison 形（`value_or_call ('<' | '>' | '=') value_or_call`）として読む。
  - **既知の構文制限**: comparison の左辺に裸の呼び出し（例: `fst(p) > 0`）を書くと、先読み2トークンが `IDENTIFIER '('` になるため predicate 形として読まれる。比較対象に呼び出し結果を使いたい場合はローカル property へ一度受けてから比較する設計とした。
- 組み込み predicate は閉じた2種のみ:
  - `preserves_euler_characteristic()`: 静的検証専用（引数0）。
  - `monotonic(<name>)` / `monotonic(<name>, <field>)`: 実行時検証（`<field>` は `line` / `column` / `offset`）。

### 1.2 検査点の置き方（Interpreter / C 共通）
- `Interpreter` の実コードでは space properties は初期化時のみ設定され、mapping ローカル properties は呼び出しごとに初期化される。値が変わり得るのは `QuantumState` の測定と、再帰呼び出しごとに生成されるローカル初期値である。これに合わせて4つの検査点を定めた:
  - **(a)** space の properties 初期化完了直後（`execute_SpaceDef` / 生成 C `main()`）。
  - **(b)** 任意の mapping 実行完了直後（scope pop 後、初期化済み全 space 分を再評価）。
  - **(c)** mapping のローカル properties 初期化直後（`execute_MappingDef` / 生成 C mapping 関数）。
  - **(d)** mapping の path 実行完了直後（scope pop 前）。
- **再帰巻き戻しとローカル `monotonic` の扱い**: TOPOS-Ξ にはローカル変数への再代入がなく、mapping ローカル束縛（引数・ローカル property）の数値／Position 値は (c) から (d) の間で変化しない。一方、再帰 mapping（`ok_count.topology` の `countup(1)->countup(2)->countup(3)` や `ok_position.topology` の `scan(1)->scan(2)->scan(3)`）では、(d) はコールスタックの巻き戻し順（`3 -> 2 -> 1`）に実行されるため、古いフレームのローカル値を (d) で `monotonic` へ再投入すると `2 < 3` として誤って違反になる。このため、mapping のローカル束縛を対象とする `monotonic` は (c)（値生成時）のみで評価し、(d) では comparison 形および非ローカル対象の `monotonic` のみを再評価する（Interpreter と C で同一規則）。
- 成功した検査は何も出力しないことで、既存プログラムおよび保存例の実行トレースをバイト単位で不変に保った。

### 1.3 `verify` を独立コマンドにした理由
- 既存の `topos.py check` は `SemanticAnalyzer` による単一例外送出型の検証であり、既存テスト・期待出力の基準になっている。
- 第5段では IR 上の静的検証を `src/verify.py`（`verify_ir(ir_program, symbol_table) -> List[dict]`）として独立させ、`topos.py verify <file>` は `SemanticAnalyzer.visit_list` を実行せず（stdlib シンボル表の取得のみ行い、読み込みログは抑制）、AST → IR → `verify_ir` の経路で遷移ごとに全エラーを収集する。
- これにより `check` の挙動・出力を一切変えずに、IR ベースの独立検証層と `preserves_euler_characteristic()` の検証を追加できた。

### 1.4 IR に `invariants` を保持する方式と JSON フォールバック
- `src/ir.py` に AST `InvariantDecl` の鏡像 `IRInvariant` を追加し、`IRSpace.invariants` と `Transition.invariants`（デフォルト空リスト）に保持した。既存の IR 4種（`StateDecl` / `Transition` / `Branch` / `Call`）と `reconstruct_paths` の往復構造は不変。
- **JSON 出力フォールバック（仕様書 §3）**: `ir_to_jsonable` および `ast_to_jsonable` で **空リストの `invariants` フィールドを JSON 出力から省略** した。これにより、`invariant` を含まない既存プログラムに対する `topos.py ir` の出力が第4段とバイト単位で完全一致する（合格条件2の回帰不変を保証）。`invariant` を1件以上持つノードでは通常通り `"invariants": [...]` が出力される。

---

## 2. 実装対応表

| 層 | ファイル | 主なシンボル / 担当内容 |
|---|---|---|
| 字句 | `src/lexer.py` | `Lexer.KEYWORDS` に `'invariant'` を追加 |
| AST | `src/ast_nodes.py` | `InvariantDecl` 追加、`SpaceDef.invariants` / `MappingDef.invariants` 追加（デフォルト空リスト）、`ast_to_jsonable` で空 `invariants` 省略 |
| 構文解析 | `src/parser.py` | `parse_properties` を `(properties, invariants)` 返却へ変更、`parse_invariant`（predicate 形／comparison 形の判別と正規形 `text` 生成）追加、`parse_space` / `parse_mapping` 追随 |
| IR | `src/ir.py` | `IRInvariant` 追加、`IRSpace.invariants` / `Transition.invariants` 追加、`_convert_invariant`、`ir_to_jsonable` で空 `invariants` 省略 |
| 整形性検証 | `src/compiler.py` | `InvariantDecl` 再エクスポート、`SemanticAnalyzer.visit_InvariantDecl`（未知 predicate・引数個数・第1引数識別子・`monotonic` 第2引数 `line`/`column`/`offset` の検証） |
| IR 静的検証 | `src/verify.py` | `verify_ir(ir_program, symbol_table)`、型文字列パーサ `_parse_type_str`、型等価・性質解決・path 検証（`analyze_path` の鏡像）および `preserves_euler_characteristic()` 検証 |
| CLI | `topos.py` | `verify` サブコマンド追加（`check` / `run` / `ir` / `c` の既存経路・出力は不変） |
| Interpreter 実行時 | `src/compiler.py` | `Interpreter._check_invariant` / `_check_invariants` / `_monotonic_prev`、検査点 (a)〜(d)、違反時 `RuntimeError("[Invariant] Violation: ...")` |
| C 実行時 | `src/codegen.py`, `src/runtime/topos_runtime.h` | `_emit_invariant_check`、ファイル静的 `g_mono_init_*` / `g_mono_prev_*`、`topos_check_space_invs_*` / `topos_check_all_space_invs`、`topos_inv_check_cmp` / `topos_inv_check_monotonic` / `topos_inv_fail`（`stderr` 出力＋終了コード 1） |
| テスト・フィクスチャ | `tests/fixtures_stage5/*.topology` (9本), `tests/test_invariant_stage5.py` | パース・ASTノード数・check・run・verify・C 生成/コンパイル/実行比較の自動検証 |
| 仕様書 | `docs/specs/language/grammar-spec.md` (v3.2), `docs/specs/language/core-freeze.md` (§6) | 第5段改訂の反映 |

---

## 3. 実行したテストと実測数字（合格条件 1〜3）

環境: `gcc (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0`（`pytest` 未導入環境のため単体実行モードで全件実行。`tests/test_invariant_stage5.py` は `test_*` 関数構成で `pytest` でも実行可能）。

### 合格条件 1: `tests/test_invariant_stage5.py`
| 検証項目 | 結果 | 実測数字 |
|---|---|---|
| パース＋AST ノード数維持 | PASS | フィクスチャ **9/9** パース成功（`InvariantDecl` predicate 2種・comparison 形を確認）、examples 17本 AST 総ノード数 **278**（不変） |
| `topos.py check`（整形性＋既存検証） | PASS | フィクスチャ 1〜7: **7/7** exit 0、8〜9: **2/2** exit 1、不正/未知 predicate 合成入力 **5/5** `SemanticError` |
| 静的検出（`topos.py verify`） | PASS | examples 17本で `verify` と `check` の終了コード一致 **17/17**、フィクスチャ 1〜7: **7/7** exit 0（`[Verify] OK`）、フィクスチャ 8（`euler_bad`）: exit 1・`preserves_euler_characteristic` 検出、フィクスチャ 9（`endpoint_bad`）: exit 1・終点不一致検出 → 静的検出 **2/2** |
| 実行時検出（Interpreter: `topos.py run`） | PASS | 保存例（1, 3, 5, 7）通過 **4/4**（exit 0）、違反例（2, 4, 6）検出 **3/3**（exit 非0・`[Invariant] Violation` 出力） |
| 実行時検出（C: `topos.py c` → `gcc -std=c99 -Wall -Wextra -pedantic`） | PASS | 保存例（1, 3, 5, 7）生成・コンパイル・通過＋Interpreter とバイト単位一致 **4/4**、違反例（2, 4, 6）生成・コンパイル・検出 **3/3**（exit 非0・`stderr` に `[Invariant] Violation`） |
| `gcc` 不在時のスキップ動作（`PATH="" /usr/bin/python3 tests/test_invariant_stage5.py`） | PASS | C コンパイル／実行系を `C SKIPPED` と明示してスキップし、非 C テストを完走 |

### 合格条件 2: 回帰不変
| テスト / 検証 | 結果 | 実測数字 |
|---|---|---|
| `python3 tests/test_examples.py` | PASS | `check`: **17/17** 期待通り、`run`: **11/11** exit 0 |
| `python3 tests/test_parser_stage2.py` | PASS | examples **17/17** positions+JSON（**278** AST ノード）、broken **10/10** |
| `python3 tests/test_grammar_coverage.py` | PASS | examples **17/17**、grammar coverage OK（**差分ゼロ**） |
| `python3 tests/test_ir_stage3.py` | PASS | examples IR+JSON **17/17**（**222** IR ノード）、roundtrip **17/17**、CRPG unresolved **4/4**、CLI `ir` OK |
| `python3 tests/test_c_stage4.py` | PASS | 生成 **11/11**、コンパイル **11/11**、一致 **11/11**、再帰深度ガード OK、拒否 **6/6** |
| `HEAD` との出力比較（invariant なし examples） | PASS | `check` **17/17**（stdlib 読み込み順除く本体）、`ir` **17/17**、`c` **17/17**、決定的 `run` **9/9** でバイト単位完全一致 |

### 合格条件 3: 変更禁止ファイルの差分ゼロ
- `git status` / `git diff` により、`examples/` 配下すべておよび既存テスト5本（`test_examples.py`, `test_parser_stage2.py`, `test_grammar_coverage.py`, `test_ir_stage3.py`, `test_c_stage4.py`）に差分がないことを確認済み。

---

## 4. 未検証として明示する項目

1. **静的には検出できない comparison / monotonic の違反**
   - `n > 0`、`monotonic(seen)`、`monotonic(cur, offset)` 等の値は実行時まで確定しないため、`check` および `verify` では検出せず、実行時層（Interpreter / C）でのみ検出する（フィクスチャ 2, 4, 6 で実測済み）。
2. **`cv` の中を流れるだけの値（property に格納されない値）への `monotonic`**
   - `monotonic` は変数名解決（ローカル／space property またはパラメータ）経由でのみ観測するため、property に格納されず `path` の `cv` のみを流れる値の変化は検査点で観測できない。
3. **`QuantumState` を被演算子とする comparison の意味**
   - 数値強制できない場合の `=` 比較において、`QuantumState` は `str()` 表現で比較する暫定規則とした。未測定状態の浮動小数表現（`0.71+0.00j|0> + ...`）や測定後の `'0'`/`'1'` との比較意味論は暫定であり未検証。
4. **未定義名を被演算子とする comparison**
   - 既存の `Interpreter._evaluate_arg` 意味論では未定義識別子は名前文字列そのものになるため、`invariant foo = foo` のように未定義名を含む comparison がエラーにならず黙って通る場合がある（`<` / `>` では非数値評価エラーで fail-closed）。
5. **χ が stdlib に無い型（パラメータ付き型等）への `preserves_euler_characteristic`**
   - `verify_ir` は基底型名で stdlib の `euler_characteristic` を引き、片方でも不明な場合はエラーにせずスキップする。`Topology<T>` 等のパラメータ付き型やユーザ定義 space 型に対する χ 定義・検証は未検証。
6. **IR の `input_type` が注釈由来かパラメータ由来か区別できないことによる `verify` と `check` の一般論での乖離可能性**
   - Stage 3 IR では `MappingDef.source` が無い場合に `params` から `input_type` を埋めるため、`verify` は注釈由来とパラメータ由来を区別できない。`examples/` 17本では `verify` と `check` の終了コード完全一致（17/17）を実測したが、一般の任意入力（例: `source` 未指定の引数付き mapping に対して別型のカーソルから遷移するケース等）での完全な等価性は未検証。

---

## 5. 未決事項（意味を変える判断を要するため実装・確定しなかった点）

### 5.1 第3段未決4件（`STAGE3_NOTES.md` §2）との関係
1. **`end` の言語核における正式な位置づけ**: 未決のまま。本段の `verify_ir` でも `SemanticAnalyzer` と同様に未定義ステップの素通りとして扱い、特別扱いは追加していない。
2. **path 内の変数ロードおよび stdlib ENTITY の未解決判定**: 未決のまま。`src/ir.py` の `collect_unresolved` の定義は変更せず、`verify_ir` 側で stdlib シンボル表と space 名・遷移名を参照する構成に留めた。
3. **裸の path ステップの個別トークン位置**: 未決のまま。IR の裸ステップは引き続き包含ノードの `line` / `column` を継承しており、`verify_ir` のエラー位置もその IR 位置をそのまま報告する。
4. **複数パラメータかつ `source` 未指定 mapping の `input_type` 表現**: 未決のまま。`verify_ir` の型文字列パーサ `_parse_type_str` はトップレベルに `,` を含む複数パラメータ列を単一型とみなさず `None`（カーソル未設定相当）として扱うことで推測を回避した。

### 5.2 第4段未決3件（`STAGE4_NOTES.md` §4）との関係
1. **裸ステップ `f` と 0 引数呼び出し `f()` の IR 上の非区別**: 未決のまま。本段でも IR の `Call` 表現は変更せず、既存 C 生成規則を維持した。`verify_ir` の終端 `init` 判定では引数なし `Call(name="init", args=[])` を `init` ステップとして扱った。
2. **4種の外部プリミティブ以外の stdlib `ExternalEntity` の実行時扱い**: 未決のまま。C 側の `invariant` 式評価でも既存の 4 外部プリミティブとフォールバック規則をそのまま再利用した。
3. **量子測定の乱数シード制御インターフェース**: 未決のまま。第5段のフィクスチャ9本はすべて決定的であり乱数に依存しない。

### 5.3 第5段で新たに生じた未決事項
1. **comparison 左辺の裸の呼び出し構文**: 現状は2トークン先読み規則により `invariant fst(p) > 0` 等が predicate 形と誤認される。括弧付き式や別キーワード・先読み拡張で許容するかは未決。
2. **mapping ローカル束縛に対する `monotonic` の再帰巻き戻し時評価**: 現状は再帰呼び出しの巻き戻し（検査点 d）で古いフレームのローカル値を比較しないよう、ローカル束縛の `monotonic` は初期化直後（検査点 c）のみで評価している。将来ローカル変数の破壊的更新が導入された場合の再評価規則は未決。
3. **comparison における `Boolean` 値と識別子 `true` / `false` の等価性**: 現状 `Boolean` 型 property は実行時に真偽値（Python `bool` / C `TOPOS_BOOL`）になり、`true` / `false` リテラル相当は未定義識別子（文字列 `"true"` / `"false"`）として評価されるため、`invariant flag = true` は等価にならない。`true` / `false` をブールリテラルとして評価するかは既存の言語核仕様に関わるため未決。
4. **`QuantumState` に対する comparison の正式な意味論**: 現状の `str()` 比較は暫定。未測定状態の振幅比較・確率比較・測定済み値のみ許可等の仕様は未決。
5. **IR における `source` 注釈とパラメータ由来 `input_type` の分離**: `verify_ir` と `SemanticAnalyzer` の一般ケースでの完全等価を保証するため、IR 側で明示 `source` とパラメータ型を分離保持するかは未決（第3段未決4と連動）。
