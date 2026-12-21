# TOPOS-Ξ 第3段「中間表現 IR」設計・検証ノート

実施日: 2026-12-22
対象リポジトリ: `topos-stage3-work/repo`
前提: 第1段（言語核凍結 `grammar-spec.md` v3.1 / `core-freeze.md`）、第2段（`src/lexer.py` / `src/parser.py` / `src/ast_nodes.py` 分離）を無変更で維持。

---

## 1. 設計判断

### 1.1 IR 構造（`src/ir.py`）
AST（9種）を次の **4種の正規化 IR ノード** に写像する。全 IR ノードは基底 `IRNode` から `line` / `column`（1始まり）を持つ。

| IR ノード | 対応する AST | 主なフィールド |
|---|---|---|
| `StateDecl` | `PropertyDef`（space / mapping 内）、`Parameter`（mapping / lambda 引数） | `name`, `type`, `default`（`None \| str \| Call`）, `line`, `column` |
| `Transition` | `MappingDef` および匿名 `LambdaMapping` | `name`（lambda は `None`）, `input_type`, `output_type`, `params`, `states`, `body`, `line`, `column` |
| `Branch` | `MatchExpr`（ケースは `BranchCase`） | `target`, `cases`（各 `BranchCase`: `value`, `steps`, `line`, `column`）, `line`, `column` |
| `Call` | `MappingCall`（引数内の入れ子 `MappingCall` も再帰変換）および裸の `str` ステップ | `name`, `args`（`List[str \| Call]`）, `line`, `column` |

コンテナ型として以下を定義する:
- `IRProgram`: `spaces: List[IRSpace]`
- `IRSpace`: `name`, `states: List[StateDecl]`, `transitions: List[Transition]`, `line`, `column`

変換方針:
- **AST のみに依存**: `ast_to_ir(program)` は `SemanticAnalyzer` を一切呼ばないため、意味解析が失敗する examples（02, 07, 08, 10, 11, 12）もすべて IR 化できる。
- **型の文字列表現（`format_type`）**: `TypeExpr` を文字列化する。積型 `*` は右結合のため、左子も `*` の場合（例: `examples/13` の `(SourceStream * Position) * LexedToken`）は括弧を補って構造を保持する。
- **`input_type` / `output_type` の決定**:
  - `MappingDef.source` があれば `input_type = format_type(source)`。無い場合は `params` から決まる範囲のみ（1引数ならその型、複数引数ならカンマ区切り列挙、0引数なら `None`）。推測で埋めない。
  - `MappingDef.target` があれば `output_type = format_type(target)`。無ければ `None`。
- **位置情報の継承**:
  - `SpaceDef`, `PropertyDef`, `Parameter`, `MappingDef`, `LambdaMapping`, `MatchExpr`, `MatchCase`, `MappingCall` は元 AST ノードの `line` / `column` をそのまま引き継ぐ。
  - 裸の文字列ステップ（`init`, `end`, `Measurement` 等）は第2段 AST 上 `str` で個別位置を持たないため、包含する AST ノード（`MappingDef` / `LambdaMapping` / `MatchCase`）の `line` / `column` を継承する。
- **JSON 化（`ir_to_jsonable`）**: `ast_to_jsonable` と同様に全 dataclass に `"node"` タグを付与した dict へ変換し、`json.dumps` 可能とする。

### 1.2 lambda の扱い
`LambdaMapping` は **名前なし `Transition`（`name=None`）として `Transition.body`（または `BranchCase.steps`）に直接埋め込む方式** を採用した。
- `params` は `List[StateDecl]` として保持し、4ノード種を増やさずにパラメータ名・型・位置を保持する。
- `input_type` は `params` から決まる範囲で設定し、`output_type` は常に `None` とする。
- `reconstruct_paths(ir)` では `body` 内の `Transition` を `{"kind": "lambda", "params": [...], "path": [...]}` に復元し、`normalize_ast_path` と完全一致する。

### 1.3 往復一致（round-trip）
`normalize_ast_path(path)` / `normalize_ast_paths(program)` と `reconstruct_paths(ir)` は、ステップ列を以下の正規化表現へ写像して比較する:
- `Call` / `MappingCall` / 裸の `str`: `{"kind": "call", "name": <str>, "args": [<str | call_dict>, ...]}`
- `Branch` / `MatchExpr`: `{"kind": "match", "target": <str>, "cases": [{"value": <str>, "path": [...]}, ...]}`
- 匿名 `Transition` / `LambdaMapping`: `{"kind": "lambda", "params": [{"name": <str>, "type": <str>}, ...], "path": [...]}`

### 1.4 CLI 出力方式（`topos.py ir <file.topology>`）
**JSON 内の別キー方式** を採用した。
- 標準出力（`stdout`）に単一の JSON オブジェクトを出力する:
  ```json
  {
    "ir": { "node": "IRProgram", "spaces": [...] },
    "unresolved": [
      { "space": "...", "mapping": "...", "step": "...", "line": 1, "column": 1 }
    ]
  }
  ```
- 成功時の `stderr` は空とし、ファイル不在や字句/構文エラー時のみ `stderr` へ出力して終了コード 1 で終了する。
- `ir` コマンドは `Parser.parse_program()` 直後に IR 変換・出力して終了し、`SemanticAnalyzer` を実行しない。
- 既存の `check` / `run` コマンドの標準出力・終了コード・処理経路は一切変更していない。

### 1.5 組み込み名の出典（`BUILTIN_NAMES`）
`src/compiler.py` の `SemanticAnalyzer` および `Interpreter` で特別扱いされている名前を実コードから抽出し、`COMPILER_BUILTIN_NAMES` として定数化した。推測による追加は行っていない。

| 名前 | 定数区分 | 出典（`src/compiler.py` 等） |
|---|---|---|
| `init` | `COMPILER_BUILTIN_NAMES` | `SemanticAnalyzer.analyze_path` (L236, L239, L249) |
| `fst` | `COMPILER_BUILTIN_NAMES` | `SemanticAnalyzer.analyze_path` (L207), `Interpreter._evaluate_arg` (L317), `Interpreter.execute_path` (L407, L424) |
| `snd` | `COMPILER_BUILTIN_NAMES` | `SemanticAnalyzer.analyze_path` (L207), `Interpreter._evaluate_arg` (L320), `Interpreter.execute_path` (L408, L427) |
| `pair` | `COMPILER_BUILTIN_NAMES` | `SemanticAnalyzer.analyze_path` (L212), `Interpreter._evaluate_arg` (L313), `Interpreter.execute_path` (L430) |
| `Measurement` | `COMPILER_BUILTIN_NAMES` | `Interpreter.execute_path` (L431)（および `src/stdlib/quantum.htf`） |
| `token` | `COMPILER_BUILTIN_NAMES` | `Interpreter._evaluate_arg` (L327)（および `src/stdlib/compiler.htf`） |
| `init_pos` | `COMPILER_BUILTIN_NAMES` | `Interpreter._evaluate_arg` (L331)（および `src/stdlib/compiler.htf`） |
| `read_char` | `COMPILER_BUILTIN_NAMES` | `Interpreter._evaluate_arg` (L336)（および `src/stdlib/compiler.htf`） |
| `advance_pos` | `COMPILER_BUILTIN_NAMES` | `Interpreter._evaluate_arg` (L340)（および `src/stdlib/compiler.htf`） |
| `end` | `CONVENTIONAL_BUILTIN_NAMES` | `STAGE3_AGY_SPEC.md` §3・§5 にて組み込み指定（`examples/01, 04, 05, 06` で終端慣用名として使用。`src/compiler.py` には明示分岐なし） |

`BUILTIN_NAMES = COMPILER_BUILTIN_NAMES | CONVENTIONAL_BUILTIN_NAMES`。

---

## 2. 未決事項（意味を変える判断が要るため実装しなかった点）

1. **`end` の言語核における正式な位置づけ**
   - `src/compiler.py` には `end` を特別扱いする分岐がなく、現状は未定義ステップの素通りとして通過する（`core-freeze.md` §4 #2 と同一論点）。
   - 第3段では仕様書 §3・§5 に従い `CONVENTIONAL_BUILTIN_NAMES` として未解決から除外したが、コンパイラ本体で予約・特別扱いするかは未決。
2. **path 内の変数ロード（property / parameter）および stdlib ENTITY（型名ステップ）の未解決判定**
   - `collect_unresolved(ir)` は仕様書 §3 の定義（同一プログラム内で定義された mapping 名＋組み込み名）に厳密に従った。
   - その結果、examples 17本に対して AST のみから `collect_unresolved` を実行すると以下4ファイルが未解決ステップを報告する（残り13本は0件）:
     - `examples/02_euler_check.topology`: `['Sphere', 'Torus']`（`src/stdlib/geometry.htf` の Shape）
     - `examples/09_manifold_orientation.topology`: `['Torus', 'KleinBottle']`（`src/stdlib/geometry.htf`, `manifolds.htf` の Shape/Manifold）
     - `examples/16_bootstrap_lexer.topology`: `['nil_token']`（space `properties` 宣言、`Interpreter.execute_path` L421 で変数ロード）
     - `examples/17_vocabulary_lexer.topology`: `['nil_token']`（同上）
   - これらを IR の未解決判定で「解決済み」とみなすか（すなわち `StateDecl` 参照や stdlib 読み込みを IR 解析に含めるか）は意味論・層分離の設計判断を要するため未決とした。
3. **裸の path ステップの個別トークン位置**
   - 第2段 AST では引数なしステップが `str` のまま保持されており（`tests/test_parser_stage2.py` の `total == 278` でノード数が固定されている）、パーサや AST を変えずに個別ステップの正確な行・列を得る手段がない。
   - 現状は包含する AST ノード（`MappingDef` / `LambdaMapping` / `MatchCase`）の位置を継承している。AST に `StepRef` 等を追加するかは第2段 AST 凍結の改訂判断を要するため未決とした。
4. **複数パラメータかつ `source` 未指定 mapping の `input_type` 表現**
   - 現状は積型 `A * B` と推測せず、1引数ならその型文字列、複数引数なら `", ".join(...)` とし、各引数を `Transition.params` に保持している（examples 17本は全て 0〜1 引数）。複数パラメータを積型と同一視するかは型システム上の判断が必要なため未決とした。

---

## 3. 実行したテストと実測結果

| テスト / コマンド | 結果 | 実測数字 |
|---|---|---|
| `python3 tests/test_ir_stage3.py` | PASS (exit 0) | examples IR+JSON: **17/17**（総 IR ノード数 222）、往復一致: **17/17**、CRPG 合成入力未解決: **4/4**（`process_input`, `update_quantum_states`, `resolve_events`, `render_state`；定義済み `update`・組み込み `init`/`end` は非列挙）、CLI `ir` 検証 OK |
| `python3 tests/test_examples.py` | PASS (exit 0) | `check`: **17/17** 期待通り（意図的エラー6本含む）、`run`: **11/11** exit 0 |
| `python3 tests/test_parser_stage2.py` | PASS (exit 0) | モジュール独立・再エクスポート OK、examples **17/17** positions+JSON（278 AST ノード）、壊れた入力 **10/10** 位置付き `SyntaxError` |
| `python3 tests/test_grammar_coverage.py` | PASS (exit 0) | examples **17/17**、grammar coverage OK（差分ゼロ） |
| `python3 topos.py ir examples/06_match.topology` | PASS (exit 0) | 有効な JSON 出力（`ir.node == "IRProgram"`, `unresolved == []`）、終了コード **0** |
| 全 examples に対する `python3 topos.py ir <file>` | PASS (exit 0) | **17/17** 終了コード 0・有効な JSON 出力（意味エラー6本含む） |

注記: 環境に `pytest` モジュールは未導入（`python3 -m pytest`: `No module named pytest`）のため、各テストファイルは `python3 tests/...` の単体実行モードで全件実行・確認した（`tests/test_ir_stage3.py` は `test_*` 関数構成であり `pytest` でもそのまま実行可能）。
