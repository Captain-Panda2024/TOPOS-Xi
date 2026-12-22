# TOPOS-Ξ 実プログラム第1号「単線区間トークン制御」設計・検証ノート

実施日: 2026-12-22
対象仕様書: `PROGRAM1_SPEC.md`
前提: 言語本体（`src/`、`examples/`、既存テスト6本、文法仕様）は一切変更せず、凍結済み言語核（v3.2）および第5段 `invariant` / `verify` / C99 トランスパイラの上で新規プログラムと自動検証のみを追加した。意味論の正本は `src/compiler.py` の実コードと `topos.py` の実測出力。

---

## 1. 設計

### 1.1 状態の型表現とトークン消費モデル
単線区間の状態とトークンを3つの `space`（型＋状態不変条件の器）として定義した。

- `space EmptySection`
  - `empty_trains: Number = 0`
  - `invariant empty_trains = 0`（空側では列車数 = 0）
- `space OccupiedSection`
  - `occupied_trains: Number = 1`
  - `invariant occupied_trains < 2`（占有側では列車数 < 2）
- `space Token`
  - `token_count: Number = 1`
  - `invariant token_count = 1`（トークン数 = 1）

`space TokenBlock` 内に以下の遷移を定義した。

- `mapping enter(): EmptySection * Token -> OccupiedSection { path { init } }`
  - 進入には空の区間（`EmptySection`）とトークン（`Token`）の積型 `EmptySection * Token` を要求し、占有状態（`OccupiedSection`）へ遷移する。
- `mapping leave(): OccupiedSection -> EmptySection * Token { path { init } }`
  - 退出は占有状態（`OccupiedSection`）から空区間とトークンの対（`EmptySection * Token`）へ戻す。
- `mapping schedule(): EmptySection * Token -> EmptySection * Token`
  - `normal.topology` / `invariant_break.topology`: `path { enter -> leave -> enter -> leave }`（進入→退出→進入→退出の正当な合成）。
  - `double_entry.topology`: `path { enter -> enter -> leave }`（退出前に二重進入を試みる不正な合成）。
- `mapping step_seq(seq: String)`
  - `properties { invariant monotonic(seq) }`
  - `tests/fixtures_stage5/ok_count.topology` と同じ `match(seq)` による文字列ディスパッチ＋再帰で `"1" -> "2" -> "3" -> "4" -> end` を進行する。
  - なお、`ok_count.topology` の補助関数 `wrap(x)` を使うと `path { x }` の裸変数参照が `topos.py ir` の未解決ステップ（`unresolved`）として列挙されるため、引数 `seq` を直接 `monotonic(seq)` の対象とすることで未解決ステップをゼロ（`[]`）にした。
- `mapping run_sequence()` / `mapping main()`
  - `run_sequence()` が `step_seq("1")` を呼び出し、`main()` が `schedule -> run_sequence` を実行する（`schedule -> step_seq("1")` を直接書かなかった理由は §4.7 の通り、`verify_ir` と Stage 3 IR の `input_type` 仕様との干渉を回避するため）。

### 1.2 3シナリオ間の最小差分構成
3つの `.topology` ファイルは共通骨格を保ち、検証対象1点のみを変えた変種とした。

| ファイル | `normal.topology` からの差分 | 狙い |
|---|---|---|
| `normal.topology` | 基準 | 正常運行（進入→退出→進入→退出＋順序番号 1〜4） |
| `double_entry.topology` | `schedule` の path を `enter -> enter -> leave` に変更 | 静的検証（`check` / `verify`）による二重進入の終端不一致拒否 |
| `invariant_break.topology` | `OccupiedSection` の `occupied_trains` を `1` → `2` に変更 | 実行時検査（`run` / C）による `[Invariant] Violation` 停止 |

---

## 2. 実測数字

検証環境: `gcc (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0`、Python 3。

### 2.1 各シナリオのコマンド別実測結果（合格条件 1〜4）

| シナリオ | AST / IR ノード数 | `topos.py check` | `topos.py verify` | `topos.py ir` 未解決件数 | `topos.py run` | `topos.py c` + `gcc -std=c99 -Wall -Wextra -pedantic` | C 実行 / Interpreter 比較 |
|---|---:|---|---|---|---|---|---|
| `normal.topology` | 45 / 36 | **exit 0** (`[SUCCESS] Semantic Analysis Complete.`) | **exit 0** (`[Verify] OK`) | **0 件** (`[]`) | **exit 0**（`enter`×2, `leave`×2, `seq` 1→2→3→4 完走） | 生成 **exit 0** / `gcc` **exit 0**（警告 0 件） | **exit 0** / runtime 出力 **1512 bytes バイト単位完全一致** |
| `double_entry.topology` | 45 / 35 | **exit 1**（下記エラー） | **exit 1**（下記エラー） | **0 件** (`[]`) | **exit 1**（静的検査段で停止、実行段未到達） | 生成 **exit 1**（stdout 空、stderr に同エラー） | —（静的拒否） |
| `invariant_break.topology` | 45 / 36 | **exit 0** | **exit 0** (`[Verify] OK`) | **0 件** (`[]`) | **exit 1**（`RuntimeError: [Invariant] Violation: occupied_trains < 2 at 15:9`） | 生成 **exit 0** / `gcc` **exit 0**（警告 0 件） | **exit 1** / stderr に `[Invariant] Violation: occupied_trains < 2 at 15:9`（Interpreter と一致） |

**`double_entry.topology` の静的拒否エラー実測内容**:
- `topos.py check`:
  `[FAILURE] Semantic Error: Composition Error in 'schedule': Step 'enter' expects source EmptySection * Token, but previous output was OccupiedSection`
- `topos.py verify`:
  `[Verify] Composition Error in 'schedule': Step 'enter' expects source EmptySection * Token, but previous output was OccupiedSection at 39:5`

注記（`examples/07` との機構の対応）:
`examples/07_category_composition.topology` の `valid_comp` / `invalid_comp` と `examples/08_categorical_errors.topology` の `mismatch` はいずれも `SemanticAnalyzer.analyze_path`（および鏡像の `src/verify.py` `verify_ir`）による path 終端照合機構を使う。`enter -> enter -> leave` は隣接ステップ間の終端不一致（`cod(enter) = OccupiedSection` と `dom(enter) = EmptySection * Token` の不一致）であるため、同一機構内の `Composition Error` として静的に拒否される。

### 2.2 補助的な非空虚性（non-vacuity）確認
`tests/test_token_block.py` にて、`normal.topology` の他3件の `invariant`（`empty_trains = 0`, `token_count = 1`, `monotonic(seq)`）をそれぞれ個別に破った一時変種を生成し、Interpreter (`run`) とコンパイル済み C バイナリの双方で `[Invariant] Violation` により非 0 終了することも確認済み（**3/3 検出**）。

### 2.3 回帰不変の実測結果（合格条件 5）

| テスト | 結果 | 実測出力要約 |
|---|---|---|
| `tests/test_examples.py` | PASS | `check: 17/17 as expected`, `run: 11/11 exit 0` |
| `tests/test_parser_stage2.py` | PASS | `examples 17/17 positions+JSON (278 nodes), broken 10/10 positioned SyntaxError` |
| `tests/test_grammar_coverage.py` | PASS | `grammar coverage: OK (diff zero)` |
| `tests/test_ir_stage3.py` | PASS | `examples IR+JSON 17/17 (222 IR nodes), roundtrip 17/17, CRPG unresolved 4/4, CLI ir OK` |
| `tests/test_c_stage4.py` | PASS | `generated 11/11, compiled 11/11, matched 11/11, recursion depth guard OK; rejected invalid 6/6` |
| `tests/test_invariant_stage5.py` | PASS | `parse/AST(278) OK, check OK, verify examples 17/17 + static detect 2/2, Interpreter pass 4/4 + detect 3/3, C pass 4/4, C detect 3/3` |
| `tests/test_token_block.py`（新規） | PASS | `parse/IR/unresolved(0/0/0) OK, normal check/verify/run OK, double_entry static reject OK, invariant_break runtime halt OK, non-vacuity 3/3 OK, C parity OK (1512 bytes exact), C invariant_break halt OK` |

既存ファイル（`src/`、`examples/`、既存テスト6本、`docs/` 文法仕様）への変更はゼロ。

---

## 3. 安全条件 1〜3 の保護対応表（「何によって・どの層で」守られたか）

| 安全条件 | 守られた部分 | 守る機構（プログラム記述） | 検査される層 | 守れなかった部分（表現不能・要 §4 参照） |
|---|---|---|---|---|
| **1. 区間内の列車は常に最大1本（二重進入＝正面衝突の防止）** | (1a) 静的スケジュール上の連続進入（`enter -> enter`）の禁止 | `enter: EmptySection * Token -> OccupiedSection`、`leave: OccupiedSection -> EmptySection * Token`、`schedule` の path 合成 | **静的層**（`topos.py check` の `SemanticAnalyzer.analyze_path`、`topos.py verify` の `verify_ir`、`topos.py c` の事前チェック） | ・動的カウンタ（`trains + 1` / `trains - 1`）の追跡<br>・並行／対向2列車の同時進入（インターリーブ・レース）<br>・`match` 分岐後に続く遷移の静的終端照合 |
| | (1b) 各状態スペースの列車数宣言の整合（空=0、占有<2） | `EmptySection` の `invariant empty_trains = 0`、`OccupiedSection` の `invariant occupied_trains < 2` | **実行時層**（Interpreter `topos.py run` および C99 ランタイム。space 初期化直後・全 mapping 終了後に検査） | ・実行中の遷移による `empty_trains`/`occupied_trains` の動的書き換え不可（静的な初期値チェックに留まる） |
| **2. トークンは常にちょうど1個存在し、トークンを持つ側だけが進入できる** | (2a) トークンを消費する遷移型による進入前提の表現（`OccupiedSection` では `Token` 無しのため再進入不可） | `enter` の始点型を積型 `EmptySection * Token`、終点型を `OccupiedSection` とする型注釈 | **静的層**（`check` / `verify` / `c`） | ・**線形型／アフィン型の不在**: 任意 mapping の `path { init }` や `pair(t, t)` によるトークンの複製・無からの生成・破棄を静的に禁止できない<br>・**「トークンを持つ側だけが進入できる」の主体認証**: 駅 A / 駅 B や列車 ID ごとのトークン保持者を保持し、要求側との一致を検証するガード／依存型／条件付き invariant を表現できない |
| | (2b) トークン個数プロパティが 1 であることの実行時監視 | `Token` の `token_count: Number = 1` と `invariant token_count = 1` | **実行時層**（Interpreter および C99 ランタイム） | ・トークン個数が遷移ごとに動的に増減・保存されることの検証（可変状態・算術演算なし） |
| **3. 運行の順序番号は単調に増加する** | (3a) 実行列における順序番号の非減少（`cur >= prev`）の実行時監視 | `step_seq(seq: String)` の `invariant monotonic(seq)` と `match(seq)` 再帰ディスパッチ（`"1" -> "2" -> "3" -> "4"`） | **実行時層**（Interpreter および C99 ランタイム。`step_seq` 入口で前回値と比較） | ・**狭義単調増加（`cur > prev`）の強制不可**: 組み込み `monotonic` は `cur < prev` のみを違反とするため重複番号（`1 -> 1 -> 2`）を通す<br>・**静的証明不可**: `check` / `verify` は構文整形性のみ検査し、到達可能な全経路の単調性は検証しない<br>・**ステップ数上限**: 再帰深さ上限 `max_depth = 10` により約 4〜5 ステップ超は実行時エラー<br>・**`enter`/`leave` 遷移と順序番号の静的結合**: 型付き path と再帰 `match` を1つの型検査パスに統合できない |

---

## 4. 表現できなかった条件と、言語核との衝突一覧

以下は、現在の TOPOS-Ξ 凍結核（v3.2 + 第5段 `invariant`/`verify`）の仕様および `src/compiler.py` / `src/ir.py` / `src/verify.py` の実コードと照合した結果、**現在の意味論では検査できない（表現不能）** あるいは **言語核の規則と衝突した** 事項の正確な一覧である。いずれも言語本体を曲げずに記録した。

1. **可変状態と算術式の不在（安全条件 1・2）**
   - `grammar-spec.md` §1・§2 の通り、`+` / `-` / `/` は字句として存在するが中置式は構文に存在せず、`space` / `mapping` の `properties` への再代入構文もない。
   - そのため「進入で `trains := trains + 1`、退出で `trains := trains - 1`」といった状態更新は書けず、実行時 `invariant`（`empty_trains = 0`, `occupied_trains < 2`, `token_count = 1`）は宣言済み初期値（および実行中の不変維持）の検査に留まる。
2. **space 間プロパティ名のフラット名前空間衝突（安全条件 1 の実装上の衝突）**
   - `Interpreter._resolve_var`（`src/compiler.py` L403-405）と C ランタイム `topos_resolve_var`（`src/runtime/topos_runtime.h` L489-495）は、全 space のプロパティを宣言順の単一フラット表から先頭一致で検索する。
   - したがって `EmptySection` と `OccupiedSection` の双方に同名の `trains: Number` を置くと、`OccupiedSection` の `invariant trains < 2` 評価時に先に登録された `EmptySection.trains`（`0`）が参照され、`OccupiedSection.trains = 2` でも違反が黙って通過する。本実装では識別子を `empty_trains` / `occupied_trains` に分離することで衝突を回避したが、空間スコープ分離の欠如は核の制約である。
3. **線形型・資源保存則の不在（安全条件 2: トークンの複製・生成・消滅禁止）**
   - TOPOS-Ξ の型体系は積型 `A * B` を持つ直積（カルテシアン）構造であり、線形型・アフィン型ではない。
   - また `init` ステップは始点型・終点型に既知の位相不変量（χ・向き付け可能性・基本群）の矛盾がない限り無条件にカーソルを終点型へ進めるため、`forge(): EmptySection -> EmptySection * Token { path { init } }` のようなトークン偽造や `pair(t, t)` による複製を型検査器が禁止できない。
4. **「トークンを持つ側だけが進入できる」の保持主体・権限チェック（安全条件 2）**
   - 駅 A / 駅 B（または列車1 / 列車2）という複数主体と現在の保持者 `holder` を持ち、「`entering_side == holder` のときのみ進入可」を強制するには、依存型・条件付き前提条件（含意・`!=` 比較）・動的可変状態が必要となる。
   - 現在の `invariant` は `preserves_euler_characteristic()`、`monotonic(...)`、単純比較（`<` / `>` / `=`）のみで、条件分岐や `!=` / `<=` / `>=` を持たない。また `STAGE5_NOTES.md` §5.3 #3 の通り `Boolean` 型プロパティに対する `invariant flag = true` 比較も未決のまま等価にならない。
5. **`monotonic` の広義単調性（`cur >= prev`）と狭義単調増加（`cur > prev`）の差（安全条件 3）**
   - `src/compiler.py` L365 および `src/runtime/topos_runtime.h` L918 の実コードは `if cur < prev:` のみを違反とするため、同一番号の反復（例: `1 -> 1 -> 2`）は違反にならず通過する。「重複を許さない厳密な単調増加」は現行の `monotonic` 述語では表現不能。
6. **再帰深さ上限 `max_depth = 10` による長大スケジュール制約（安全条件 3）**
   - `src/compiler.py` L328（`self.max_depth = 10`）および `src/runtime/topos_runtime.h` L12（`TOPOS_MAX_DEPTH = 10`）により、再帰深さ 10 を超えると実行時エラーになる。
   - `match` による文字列ディスパッチ＋再帰では、1ステップごとに `match` 枝で `+1`・再帰呼び出しで `+1` の計 `+2` ずつ深さが増えるため（本実装の 4 ステップで最大深さ 8: `main(0) -> run_sequence(1) -> step_seq("1")(2) -> ... -> step_seq("4")(8)`）、5 ステップ超の連続運行は現行ランタイムでは完走できない。
7. **`match` によるカーソル型消失および Stage 3 IR `input_type` と `verify_ir` の干渉（安全条件 1・3 の結合）**
   - `grammar-spec.md` §4 #2 の通り、`match` の後に `cursor_type` は `None` へリセットされるため、1つの path 内で `match` による順序ディスパッチと `enter`/`leave` の型付き合成を混在させると後続の静的終端検査が失われる。
   - また `src/ir.py` L251（`STAGE5_NOTES.md` §4 #6）により、型注釈 `: Source -> Target` を持たない単一引数 mapping（`step_seq(seq: String)`）は IR 上で `input_type = "String"` とみなされる。このため `main()` 内で `schedule -> step_seq("1")` の順に直接繋ぐと、`check` は通過するが `verify` が `EmptySection * Token` と `String` の不一致として `Composition Error` を報告する。本実装では 0 引数ラッパー `run_sequence()` を介して `schedule -> run_sequence` とすることで、`check` と `verify` の双方を通過させた。
8. **並行性・同時進入（インターリーブ）の表現不能（安全条件 1・2）**
   - TOPOS-Ξ の実行モデルは単一スレッドの決定的な `path` 順次実行であり、単線区間の両端から2列車が並行にトークン取得・進入を競合するモデルや排他ロック検証は言語核の範囲外である。
9. **（補足）`ok_count.topology` 型の `wrap(x)` 補助関数と `topos.py ir` 未解決列挙の衝突**
   - `tests/fixtures_stage5/ok_count.topology` の `wrap(x: String) { path { x } }` をそのまま流用すると、`src/ir.py` の `collect_unresolved` は `path` 内の裸変数参照 `x` を定義済み mapping でも組み込み名でもない「未解決ステップ」として報告する（`STAGE3_NOTES.md` §2 #2 の未決事項）。本実装では `monotonic(seq)` を直接パラメータ `seq` に対して宣言することで、未解決ステップ 0 件（合格条件 4）を満たした。

---

## 5. 環境メモ（合格条件 6 について）

本作業ディレクトリ（`/home/captain/topos-program1-work/repo`）は `.git` ディレクトリを含まない展開済み作業ツリーであるため、ローカルコミット操作はこのツリー上では実行できない（`git status` が `not a git repository` を返すことを確認済み）。成果物ファイルの作成および合格条件 1〜5 の全実測検証を完了した状態で引き渡す。
