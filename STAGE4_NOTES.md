# TOPOS-Ξ 第4段「Cトランスパイラ」設計・検証ノート

実施日: 2026-12-22
対象リポジトリ: `topos-stage4-work/repo`
前提: 第1段（言語核凍結）・第2段（Lexer/Parser/AST 分離）・第3段（IR 4種）および既存テスト4本・`examples/` 配下は無変更で維持。実行意味論の正本は `src/compiler.py` の `Interpreter` 実コードと `python3 topos.py run <file>` の実測出力。

---

## 1. 設計判断

### 1.1 IR → C99 の生成形（`src/codegen.py`）
公開 API は `ir_to_c(ir_program: IRProgram) -> str` とし、入力は `src/ir.py` の4種 IR ノード（`StateDecl` / `Transition` / `Branch`（+ `BranchCase`） / `Call`）とコンテナ（`IRProgram` / `IRSpace`）のみとする。AST（`src/ast_nodes.py`）や `SemanticAnalyzer`（`src/compiler.py`）は一切参照しない。

| IR 要素 | 生成される C99 構造 |
|---|---|
| `IRSpace` | `typedef struct { ToposValue prop_<name>; ... } ToposSpace_<idx>_<name>;` と静的インスタンス `g_space_<idx>`（プロパティ 0 件の space は ISO C99 準拠のため `int _dummy;` を付与） |
| `StateDecl`（space 内） | `main()` 内で順に初期値を評価・型変換・`[Init]` 出力し、`g_space_<idx>.prop_<name>` へ代入した上で、そのポインタをランタイムの space プロパティ表へ登録 |
| `StateDecl`（mapping 内） | mapping 関数内のローカルスコープへ順に評価・型変換・`[Init]` 出力・登録（後続プロパティから先行プロパティを参照可能） |
| `Transition`（名前付き mapping） | `static ToposValue topos_map_<idx>_<name>(ToposRuntime *rt, const ToposValue *args, int argc, int depth)`。先頭で全関数を前方宣言し、再帰・相互再帰を許容。引数評価経由（`_evaluate_arg` 相当）での呼び出し時は `Interpreter` と同一の `depth = 0` を渡し、`examples/16, 17` の再帰挙動を忠実に再現 |
| `Transition`（匿名 lambda, `name=None`） | ヘルパ関数 `static ToposValue topos_lambda_<id>(ToposRuntime *rt, ToposValue cv, int depth)` を生成し、空スコープを積んで `depth + 1` で本体ステップを実行 |
| `Branch`（`match`） | パターン文字列配列と `topos_match_select()` で最初に一致する arm インデックス（ワイルドカード `_` 含む）を求め、C の `switch (_arm)` で分岐。各ケース本体はヘルパ関数 `topos_case_<id>(rt, cv, depth + 1)` として呼び出す |
| `Call`（path ステップ） | 現在値 `cv` を引き回すステップ列として生成。引数評価は C の未規定な引数評価順序を避けるため必ず左から右へ一時変数に束縛してから呼び出す |

識別子衝突対策:
- TOPOS の識別子（例: `examples/16, 17` の `char` や `main`）は C キーワードや C の `main()` と衝突し得るため、生成 C 識別子には必ず `ToposSpace_`, `prop_`, `topos_map_`, `topos_lambda_`, `topos_case_` 等の接頭辞を付与し、トレース表示・変数名解決には元の TOPOS 名文字列リテラルを渡す。
- 生成コードは `gcc -std=c99 -Wall -Wextra -pedantic -Isrc/runtime gen.c -lm` で 11 本すべて **警告ゼロ** でコンパイル可能とした。

### 1.2 最小ランタイムの値表現とメモリ管理（`src/runtime/topos_runtime.h`）
依存は ISO C99 標準ライブラリ（`<ctype.h>`, `<math.h>`, `<stdint.h>`, `<stdio.h>`, `<stdlib.h>`, `<string.h>`, `<time.h>`）と `libm` のみ（POSIX 拡張なし）。全関数を `static inline` として単一ヘッダに収めた。

- **動的値型 `ToposValue`（タグ付き共用体）**:
  - `TOPOS_NONE` → `None`
  - `TOPOS_BOOL` → `True` / `False`
  - `TOPOS_NUMBER`（`double`）→ Python の `str(float)` 相当（整数値には `.0` を補完、例: `0.0`, `1.0`, `100.0`）
  - `TOPOS_INT`（`long long`）→ 整数そのまま表示（`advance_pos` の改行時 `column = 0`、引数不足時の `init_pos` デフォルト `{'line': 1, 'column': 0, 'offset': 0}`、異常時フォールバック `0` に対応）
  - `TOPOS_STRING` → `str` 表示では引用符なし、Position 辞書内の `repr` 表示では Python `repr(str)` 相当の引用符・エスケープ付き
  - `TOPOS_PAIR`（`ToposPair*`）→ `({left}, {right})`（要素は `str` 表示）
  - `TOPOS_POSITION`（`ToposPosition*`: `line`, `column`, `offset` の3つの `ToposValue`）→ `{'line': <repr>, 'column': <repr>, 'offset': <repr>}`。`advance_pos` では複製を返すため元の Position を破壊しない
  - `TOPOS_QUBIT`（`ToposQubit*`: 複素数振幅 `alpha`, `beta`、複素表示フラグ `is_complex`、測定済みフラグ `measured`、`last_result`）→ 参照型として共有されるため、`Measurement` による状態崩壊が space 構造体フィールドやローカル参照すべてに反映される。測定確率は $|\alpha|^2$、乱数源は C99 標準 `rand()`（`time(NULL)`・`clock()`・スタック/ヒープアドレスを混合して `srand()`）。未測定時は重ね合わせを `0.71+0.00j|0> + 0.71+0.00j|1>`、`0`/`1` 初期化を `1.00|0> + 0.00|1>` 形式で表示し、測定後は `'0'`/`'1'` を返す
- **動的バッファとアリーナ解放**:
  - 文字列化は動的伸長バッファ `ToposBuf` で統一実装し、入れ子 `Pair`（`examples/16, 17` のトークン列）でもバッファ長制限を持たない。
  - 実行時確保（文字列・Pair・Position・Qubit）は `ToposRuntime` 内の単方向リストで追跡し、`main()` 終了時の `topos_runtime_destroy()` で一括解放する。
- **再帰深度上限**:
  - `Interpreter` の `max_depth = 10` に合わせ、`depth > 10` で `stderr` に `RuntimeError: Recursion depth exceeded: {depth}` を出力し終了コード `1` で終了する（成功 11 本では発動しない。`tests/test_c_stage4.py` の合成テストで発動を確認済み）。

### 1.3 `match` の実現方法
1. `topos_match_resolve(rt, target, cv)` で `target` をスコープ→space プロパティの順に解決し、見つからなければ `target` が `fst` / `snd` かつ `cv` が `Pair` の場合に射影を採用する。
2. 解決値の `str` 表現から前後 `"` を除去し、`static const char *const _pats[]` に対して `topos_match_select()` で先頭から完全一致またはワイルドカード `"_"` を探す。
3. 返却されたインデックス `_arm` を C の `switch (_arm)` で分岐し、`topos_print_match(depth, case_str)` 出力後に `topos_case_<id>(rt, cv, depth + 1)` を実行する。

### 1.4 CLI `topos.py c` における意味解析の前置方式
- `topos.py` に `c` サブコマンドを追加（既存の `check` / `run` / `ir` の処理経路と出力はバイト単位で不変）。
- `c` 実行時は `Lexer` → `Parser` の後に `SemanticAnalyzer` を `contextlib.redirect_stdout(io.StringIO())` 配下で実行し、stdlib 読み込みログやチェックログが `stdout` に混入しないようにした。
- 意味エラー・字句エラー・構文エラー・ファイル不在はいずれもエラーメッセージを `stderr` に出力し、`stdout` は空のまま終了コード `1` で終了する。
- 意味解析に合格した場合のみ `ast_to_ir(ast)` → `ir_to_c(ir_program)` を実行し、生成 C99 ソースのみを `stdout` へ出力する（`stderr` は空、終了コード `0`）。

---

## 2. 出力一致の定義（仕様書 §5）

量子測定（`Measurement`）は重ね合わせ状態で確率 1/2 の乱数を伴うため、テスト時にその場で `python3 topos.py run <file>` を実行して実行時セクション（`\n--- 4. Execution (Runtime) ---` から末尾まで）を取得し、以下の一致定義で C 実行出力と比較する。

1. **基本正規化 `canon(text)`**:
   - `(out: 0)` および `(out: 1)` を `(out: <M>)` へ置換する。
   - `[Match] Case '0' matched!` および `[Match] Case '1' matched!` を `[Match] Case '<M>' matched!` へ置換する。
2. **`examples/04_scoping.topology` の内部整合性検証**:
   - Interpreter 生トレース・C 生トレースの双方について、`-> Step: Measurement (out: D)`（`D ∈ {'0', '1'}`）の数字 `D` が、後続の `-> Step: end (out: D)` および `-> Step: sub_task (out: D)` と一致することを検証し、さらに `canon` 後の完全一致を確認する。
3. **`examples/06_match.topology` の分岐正規化と内部整合性検証**:
   - `canon` に加え `step_a` / `step_b` を `step_X` に置換する `canon_06(text)` を定義する。
   - Interpreter 生トレース・C 生トレースの双方について、`Case '0' matched!` なら `Mapping 'step_a'`（内部ステップ `Measurement`）を含み `Mapping 'step_b'` を含まないこと、`Case '1' matched!` なら `Mapping 'step_b'`（内部ステップ `init`）を含み `Mapping 'step_a'` を含まないことを検証する。
   - なお `step_a` の本体ステップは `Measurement`、`step_b` の本体ステップは `init` であり、異なる測定結果のトレース同士をそのまま比較すると本体ステップ行が異なる。そのためテストでは Interpreter・C の双方を複数回実行して `'0'` / `'1'` の各分岐を動的に収集し、全観測トレースで内部整合性を検証した上で、同一測定結果のペアについて `canon_06` 一致および生出力のバイト完全一致を両方確認する（`Measurement`/`init` を隠蔽せずに検証している）。
4. **その他 9 本（`01, 03, 05, 09, 13, 14, 15, 16, 17`）**:
   - `canon` 後の一致に加え、生出力のバイト単位完全一致を検証する。

---

## 3. `check` 失敗 6 本の扱い

意味エラーを含む 6 本（`02_euler_check.topology`, `07_category_composition.topology`, `08_categorical_errors.topology`, `10_product_spaces.topology`, `11_projections.topology`, `12_product_properties.topology`）は、`topos.py c` がコード生成前の `SemanticAnalyzer` で検出し、C コードを生成せず `stderr` に `[FAILURE] Semantic Error: ...` を出力して終了コード `1`・`stdout` 空で終了する。

---

## 4. 未決事項（意味判断を要するため実装しなかった点）

### 4.1 第3段未決 4 件（`STAGE3_NOTES.md` §2）との関係
1. **`end` の言語核における正式な位置づけ**: 未決のまま、今回は `Interpreter.execute_path` の実コード通り特別分岐を設けず素通りステップ（`cv` 不変のまま `-> Step: end` 行を出力）として扱った。
2. **path 内変数ロードおよび stdlib ENTITY の未解決判定**: 未決のまま、`src/ir.py` の `collect_unresolved` は変更せず、生成 C では引数なし `Call` ステップに対して実行時に `topos_resolve_var` を優先して変数ロード（`nil_token` 等）を再現し、未解決かつ組み込み・mapping でもない名前は素通りとした。
3. **裸の path ステップの個別トークン位置**: 未決のまま、第4段の C コード生成では位置情報を要しないため影響なく既存 IR をそのまま消費した。
4. **複数パラメータかつ `source` 未指定 mapping の `input_type` 表現**: 未決のまま、生成 C の mapping 関数は `Transition.params` の引数名列から順に `args[i]` を束縛するため `input_type` に依存せず処理した。

### 4.2 第4段で新たに整理した未決事項
1. **裸ステップ `f` と 0 引数呼び出し `f()` の IR 上の非区別**:
   - Stage 3 IR（`src/ir.py`）では裸ステップ `f` と 0 引数 `MappingCall("f", [])` の双方が `Call(name="f", args=[])` に正規化される。
   - `Interpreter.execute_path` では、裸の `f` は変数解決を優先し mapping 呼び出し時に非 `None` の `cv` を `[cv]` として引き継ぐのに対し、0 引数 `f()` は変数解決をスキップし引数 `[]`（`cv=None`）で呼び出すという違いがある。
   - 凍結済みの `src/ir.py` を変更しない前提のもと、今回は引数なし `Call` を裸ステップ扱い（変数解決優先、mapping・外部関数へ非 `None` の `cv` を 1 引数転送）とした。成功 11 本すべてで出力差は生じない（`15_lexer_position.topology` の `test_advance_newline()` は先頭ステップ `pair(...)` が直ちに `cv` を上書きするため）。IR に明示呼び出し区別フラグを追加するかは未決。
2. **4 種の外部プリミティブ以外の stdlib `ExternalEntity` の実行時扱い**:
   - `ir_to_c(ir_program)` は仕様上 `IRProgram` のみを受け取り `SemanticAnalyzer`（stdlib シンボル表）に依存しない。そのため `src/compiler.py` に実行ロジックがある4種（`token`, `init_pos`, `read_char`, `advance_pos`）をランタイム組み込みとし、その他の stdlib 名（例: `09` の未実行 `torus_to_klein` 内の `Torus` / `KleinBottle`）は素通りとした。汎用 stdlib 実体のフォールバック実行（`call_args[0] if call_args else arg.name`）を IR 経由で伝えるかは未決。
3. **量子測定の乱数シード制御インターフェース**:
   - 現状は C99 標準 `rand()` を実行時エントロピーで初期化している。再現テスト用のシード指定（環境変数や CLI オプション等）をランタイム仕様へ導入するかは未決。

---

## 5. 実行したテストと実測結果

環境: `gcc (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0`（`pytest` 未導入環境のため単体実行モードで全件実行。`tests/test_c_stage4.py` は `test_*` 関数構成で `pytest` でも実行可能）。

| テスト / 検証コマンド | 結果 | 実測数字 |
|---|---|---|
| `python3 tests/test_c_stage4.py` | PASS (exit 0) | 生成 **11/11**、コンパイル成功 **11/11**（`gcc -std=c99 -Wall -Wextra -pedantic` 警告 0 件）、出力一致 **11/11**、check 失敗 6 本の拒否（exit 1・stdout 空）**6/6**、字句/構文/ファイル不在エラー拒否 OK、再帰深度超過（depth 11）`stderr` + exit 1 確認 OK |
| `PATH="" /usr/bin/python3 tests/test_c_stage4.py` | PASS (exit 0) | `gcc` 不在時にコンパイル/実行系を `SKIPPED` と明示してスキップし、非 `gcc` テスト（6/6 拒否・構文エラー検証）を実行 |
| `python3 tests/test_examples.py` | PASS (exit 0) | `check`: **17/17** 期待通り、`run`: **11/11** exit 0 |
| `python3 tests/test_parser_stage2.py` | PASS (exit 0) | modules ok、examples **17/17**（278 AST ノード）、broken **10/10** |
| `python3 tests/test_grammar_coverage.py` | PASS (exit 0) | examples **17/17**、grammar coverage OK（差分ゼロ） |
| `python3 tests/test_ir_stage3.py` | PASS (exit 0) | examples IR+JSON **17/17**（222 IR ノード）、roundtrip **17/17**、CRPG unresolved **4/4**、CLI `ir` OK |
| 既存コマンド回帰比較（`check` / `run` / `ir` vs `HEAD:topos.py`） | PASS | バイト単位完全一致を確認 |
| `git status` / `git diff`（禁止ファイル確認） | PASS | 変更禁止ファイル（`src/lexer.py`, `src/parser.py`, `src/ast_nodes.py`, `src/compiler.py`, `src/ir.py`, 既存テスト4本, `examples/`）の差分ゼロ |
