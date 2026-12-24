# TOPOS-Ξ v4 実装段「境界の静的強制」実装注記（BOUNDARY_NOTES）

- **作成日**: 2026-12-23
- **規範根拠**:
  - `BOUNDARY_SPEC.md`（ロードマップ段3「境界の静的強制」仕様）
  - `OBSERVATION-DESIGN.md`「境界の静的強制の設計方針」（2026-12-23 Captain 採用）
  - `PROMOTION-JUDGMENT.md`（昇格判定 テスト1〜3・Captain 裁定: 観測点・入力点・境界形の標準昇格方針決定、確定条件は静的強制の合格と慣用実績の2点）
  - 前段注記: `docs/specs/language/NAMES_NOTES.md`、`docs/specs/language/SHAPE_NOTES.md`、`docs/specs/language/UNKNOWN_NOTES.md`、`docs/specs/language/STATE_NOTES.md`

---

## 1. 採用した宣言構文の字句形と理由

### 1.1 字句形と構文規則

新規の字句予約語（`Lexer.KEYWORDS`）は**1つも追加しない**。`boundary`・`observe`・`input` の3語をパーサ段の文脈修飾子（`TokenType.IDENTIFIER` に対する先読み分岐）として受理し、次の4つの宣言形を設けた。

```bnf
shape_definition    ::= 'boundary'? 'shape' identifier '{' container_body '}'
mapping_definition  ::= ('boundary' | 'observe')? 'mapping' identifier '(' parameter_list? ')'
                        ( ':' type_expression '->' type_expression
                        | '->' type_expression )?
                        '{' properties_block? mapping_definition* path_block '}'
input_decl          ::= 'input' identifier          /* boundary shape 内のみ許可。パーサ段で UnknownDecl へ脱糖 */
```

記述例:

```topos
space Aquarium {
    shape Fish {
        properties {
            hunger: Number = 2
        }
        boundary mapping status() { path { hunger } }
        boundary mapping eat()    { path { hunger := 0 -> hunger } }
    }

    boundary shape Keeper {
        properties {
            role: String = "Keeper"
        }

        input decision                    // パーサ段で UnknownDecl("decision") へ脱糖

        observe mapping observe() {       // 観測写像（推移閉包に := が無いことを静的検査）
            properties {
                h: Number = Aquarium.Fish.status()
            }
            path { token(role, h) }
        }

        mapping feed() {                  // 介入写像（path が decision を必ず通ることを静的検査）
            path {
                decision -> Aquarium.Fish.eat()
            }
        }
    }
}
```

### 1.2 既存文法と最も整合する最小の形である理由

1. **既存資産との衝突ゼロ（字句キーワードを増やさない）**:
   - リポジトリ実測により、`examples/14_real_lexer.topology` にプロパティ名 `input: String = "ABC"`、`programs/aquarium/aquarium.topology` および `aquarium_state.topology` に写像名 `mapping observe(...)` が現存する。
   - `boundary`・`observe`・`input` を `Lexer.KEYWORDS` に入れず文脈修飾子として扱うことで、既存資産（`examples/`・`programs/`・`samples-v4/`・`tests/fixtures_stage5/`）の識別子と一切衝突せず、さらに `observe mapping observe()` のような自然な命名も衝突なく書ける。
2. **コンテナ本体先頭での1〜2トークン先読みによる完全な無曖昧性**:
   - 従来の `container_body` でメンバー先頭に現れるトークンは `mapping`・`shape`・`unknown` のキーワードのみであり、`IDENTIFIER` が先頭に来る構文は存在しない。
   - したがって `IDENTIFIER('boundary')` + `KEYWORD('shape' | 'mapping')`、`IDENTIFIER('observe')` + `KEYWORD('mapping')`、`IDENTIFIER('input')` + `IDENTIFIER` はすべて既存文法と100%無衝突かつ一意に判別できる。
3. **前置修飾による既存型注釈・本体構文の完全保存**:
   - `mapping` の後置修飾案（例：`mapping eat() from boundary { ... }`）は既存の型注釈（`: Source -> Target`／`-> Target`）との順序設計が煩雑になる。
   - 4つの境界宣言をすべてメンバー先頭の前置形（`boundary shape` / `boundary mapping` / `observe mapping` / `input <名前>`）に統一することで、`mapping` の仮引数・型注釈・本体構文および `shape` の本体構文を一切変更せずに済む。
4. **配置制限の構文段階での即時検出**:
   - `observe mapping` と `input <名前>` は `boundary shape` の内部にのみ許可し、`space`・通常の `shape`・`mapping`・`properties` 内での誤用はパーサ段で位置付き `SyntaxError` として拒否する。トップレベルの `boundary space`・`boundary shape` も同様に `SyntaxError` とする。
5. **還元制約（`UnknownDecl` へのパーサ段脱糖）の厳守**:
   - `Parser.parse_input()` は `input <名前>` を新しい AST ノード種別にせず、**既存の `UnknownDecl` ノードそのもの**（`type(node) is UnknownDecl`）を生成する。`UnknownDecl` および `IRUnknown` には一切フィールド追加・変更を行わない。
   - これにより、第8公理の未知列挙の3経路（`SemanticAnalyzer.get_unresolved` / `topos.py check`、`collect_unresolved` / `topos.py ir`、`collect_verify_unresolved` / `topos.py verify`）が無変更でそのまま働き、`input <名前>` の宣言箇所と全使用箇所が完全名・行・列付きで常時可視化される。
   - 境界形の印（`ShapeDef.is_boundary` / `IRShape.is_boundary`）と写像の印（`MappingDef.is_observation`, `boundary_only` / `Transition.is_observation`, `boundary_only`）はすべて既存ノード上の既定値 `False` のメタデータであり、未宣言プログラムの AST/IR JSON 出力およびノード数（examples 17本: AST 278・IR 222）は一切変化しない。

---

## 2. 実装概要（変更したモジュール）

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | 変更不要（`boundary`・`observe`・`input` は文脈修飾子のためキーワード表不変）。 |
| `src/ast_nodes.py` | `ShapeDef.is_boundary: bool = False`、`MappingDef.is_observation: bool = False`、`MappingDef.boundary_only: bool = False` を追加（`UnknownDecl` は不変）。`ast_to_jsonable` で `False` 既定値は省略し既存 JSON 互換を維持。 |
| `src/parser.py` | `_parse_container_body`・`parse_shape`・`parse_mapping` に `boundary shape`・`boundary mapping`・`observe mapping`・`input <名前>` を追加。`parse_input()` は既存の `UnknownDecl` へ直接脱糖。非境界コンテナでの `observe mapping`／`input` 等の不正配置は位置付き `SyntaxError`。 |
| `src/ir.py` | `IRShape.is_boundary`・`Transition.is_observation`・`Transition.boundary_only` を追加し `_convert_shape`／`_convert_mapping` で伝播（`IRUnknown` と `collect_unresolved` は不変）。`ir_to_jsonable` で `False` 既定値は省略。 |
| `src/compiler.py` | `SemanticAnalyzer` に (1) `boundary_shapes` 登録、(2) `_resolve_name` の全 `Mapping` 分岐への迂回禁止検査（`_check_boundary_access`）、(3) 呼び出しグラフ推移閉包（`path` ステップ＋ローカル `properties` 初期化子＋`invariant` 式）による観測純粋性検査および介入の入力点通過検査（`_check_boundary_rules`）を実装。`Interpreter` に実行環境側の入口面制限（`_check_entry_point_allowed`）を実装。 |
| `src/verify.py` | `verify_ir` に `boundary_shapes` 登録、`resolve_name` の全 `Mapping` 分岐への迂回禁止検査（`check_boundary_access`）、および Pass 3 として観測純粋性検査・介入の入力点通過検査を `SemanticAnalyzer` と同一規則で独立実装（二重化・全件収集）。 |
| `src/codegen.py` | 変更不要（境界宣言は既存の `shape`/`unknown`/`mapping` への還元であり C 変換の意味論は不変）。 |
| `topos.py` | `run` 向けに任意の `--entry <写像名>` オプションを追加（既定は従来通り `main`）。実行時 `RuntimeError`（入口面違反・不変量違反）を `stderr` へ出力し終了コード 1 で終了。 |

---

## 3. 採用した解釈（規範の細部に対する最小かつ厳格な解釈）

1. **観測の純粋性（静的検査 1）の走査範囲**:
   - `observe mapping` から辿れる呼び出しグラフの推移閉包を BFS で計算する。呼び出し辺は (a) `path` のステップ（明示呼び出し `f(...)`、裸ステップ `f`、引数内の入れ子呼び出し、`PropertyUpdate` 右辺、`match` 全分岐、`lambda` 本体）、(b) ローカル `properties` 初期化子（入れ子呼び出し含む）、(c) 比較形 `invariant` 式から収集する。
   - 閉包内に `PropertyUpdate` / `StateUpdate`（`:=`）が1つでも存在すれば、最短呼び出し経路と書き込み箇所を添えて `Purity Error`（静的エラー）とする。
   - 呼び出しグラフの循環（純粋な相互再帰・自己再帰）は訪問済み集合により停止し、書き込みが無ければ通過する。
   - 定義されているだけで呼ばれない入れ子 `mapping` は呼び出し辺に含めず、実際に呼ばれた場合のみ辿る。
2. **介入の入力点通過（静的検査 2）の判定基準**:
   - 対象は「境界形（`boundary shape`）に直接属する、`observe mapping` 以外の `mapping` のうち、推移閉包に1つ以上の `:=` を含むもの（状態を変えうるもの）」。
   - 状態を変えない非観測の純粋補助 `mapping`（推移閉包に `:=` が0件）は介入ではないため入力点通過を要求しない。
   - 入力点を持たない境界形（観測専用の世界＝アクアドーム）に状態を変えうる非観測 `mapping` を置いた場合は、通過可能な入力点が0件のため確実に静的エラー（`Boundary Error`）となる。
   - 「当該境界形の入力点」は、その境界形自身に直接宣言された `UnknownDecl`（`input` 脱糖または `unknown`）に限る。親 `space` や別の境界形の `unknown` を通っても満たしたことにならない。
   - 「その `path` の中で必ず通ること」の制御フロー判定:
     - `path` のトップレベルに当該境界形の入力点ステップ（局所名または自己完全名）があれば成立。
     - `lambda` ステップは `path` 上で直列実行されるため、内部 `path` が必ず通るなら成立。
     - `match` ステップはワイルドカード `_` を含み、**かつ全ての case の `path` が必ず通る**場合にのみ成立とする（一部 case のみの通過や、`_` 欠如で素通りしうる `match` は拒否）。
     - 別の介入 `mapping` へ委譲しているだけで自身の `path` に直接入力点を持たない場合も拒否する（各介入写像自身が入口になりうるため）。
3. **迂回の禁止（静的検査 3）の呼び出し側所属判定**:
   - `boundary mapping` として宣言された写像は、**呼び出し側の直接所有コンテナが `boundary shape` である場合（`current_space in boundary_shapes`）にのみ**呼び出しを許可する。
   - 以下からの呼び出しは、完全名・局所名・裸ステップ・初期化子内呼び出し・`lambda` 内呼び出しを問わず、すべて静的エラー（`Access Error`）とする:
     - `space` に直接属する `mapping` や `properties` 初期化子
     - 通常の（非境界）`shape` に属する `mapping`（**当該 `boundary mapping` を所有するコンテナ自身からの呼び出しも含む**。内部共用処理が必要な場合は通常の補助 `mapping` に分け、`boundary mapping` から委譲する設計とする）
     - 入れ子 `mapping`（境界形の `mapping` 内部に定義された入れ子 `mapping` を含む。入れ子 `mapping` は独立の所有コンテナを持たず、外部から完全名で直接呼び出しうるため、許可すると迂回経路になる）
     - 境界形の内側に入れ子にされた非境界の `shape`（それ自体が `boundary shape` と宣言されていない限り、入力点通過義務を持たないため迂回経路になりうる）
   - 検査は `SemanticAnalyzer._resolve_name`（`src/compiler.py`）と `verify_ir.resolve_name`（`src/verify.py`）の双方に二重実装した。
4. **入口面の制限は静的検査ではなく「実行環境側の規則」である（設計方針 §3・§5）**:
   - プログラムが1つ以上の `boundary shape` を宣言している場合、解釈系（`Interpreter.run` およびトップレベルの `Interpreter.execute_MappingDef`）と CLI（`topos.py run`、既定 `main` および `--entry`）の入口として呼び出せるのは、**境界形に直接属する `mapping` のみ**に制限する。それ以外の `mapping`（`space` の `main` や所有者の内部 `mapping`、入れ子 `mapping`）を入口として呼ぶと実行時エラー（`[Entry] Entry Point Error`、終了コード 1）となる。
   - **静的検査との明確な区別**:
     - `topos.py check` および `topos.py verify` は、`space` 側に非境界 `mapping`（`tick_day` や `main` 等）が定義されているだけではエラーにしない。入口面の制限はコンパイラの型・静的検査ではなく、実行環境（解釈系／CLI）がプログラム開始時の入口を境界形の写像へ限定する運用規則である。
     - 実行時の権限トークン・ケイパビリティ等の機構は一切導入していない（`OBSERVATION-DESIGN.md` 採用方針 §5 準拠）。境界形写像の内部から正規に呼ばれる下位写像（`depth > 0` または `current_mapping`/`current_space` 設定済み）には追加の実行時権限検査を行わず、呼び出し可否の強制は静的検査（検査 1〜3）で完結する。
   - **境界形を持たない既存プログラムへの非干渉**:
     - `boundary shape` を1つも宣言しないプログラム（既存の全資産: `examples/` 17本、`programs/aquarium/aquarium.topology`・`aquarium_state.topology`、`programs/token_block/`、`samples-v4/` 等）では `boundary_shapes` が空となるため、入口面の制限は一切発動しない。
5. **C 変換への非干渉**:
   - 境界宣言は既存の `shape`・`unknown`・`mapping` へ還元され、新しい実行意味を追加しない。`topos.py c` は前段の `SemanticAnalyzer` により静的検査 1〜3 をすべて強制した上で既存の `ir_to_c` へ渡すため、C 変換の意味論および既存の C99 バイト一致はすべて不変に保たれる。

---

## 4. 未決事項（意味を変える判断が要るため未実装・Captain 裁定待ち）

1. **介入 `mapping` における入力点通過と状態書き換えの順序制約**:
   - 本段では仕様通り「その `path` の中で当該境界形の入力点を通ること」を検査し、入力点より前のローカル `properties` 初期化子や `path` 前半での書き込み呼び出しとの前後順序までは制約していない（旧 `aquarium.topology` の `feed` がローカル `properties` で計算した後に `path { decision -> ... }` を通る書式とも整合）。将来的に「入力点より前の状態書き換えを禁止する」順序検査を加えるか否かは未決。
   - **裁定済み（2026-12-24、Captain、裁定シート項目9）**: 順序制約を入れず、現行（通過の有無のみを検査）を確定する。
2. **特定の境界形への限定公開（複数境界形がある世界）**:
   - 現行の `boundary mapping` は「任意の `boundary shape` からのみ呼び出し可」を意味する。複数の境界形（例：`Keeper` と `Inspector`）が存在する世界で、「`Keeper` からのみ呼び出し可」のように境界形名を指定する構文（例：`boundary(Keeper) mapping`）を設けるかは、複数境界形の実プログラム実績が出てから判断する。
3. **入れ子 `mapping` および境界形内の子 `shape` の所属扱い（`grammar-spec.md` §8 #3 連動）**:
   - 本段では迂回経路の封鎖と既存所有限定との一貫性から、`boundary mapping` 呼び出し許可を「直接所有コンテナが `boundary shape` であること」に限定した。入れ子 `mapping` 自体の外部可視性（`SHAPE_NOTES.md` §3 #1）が変更された場合は合わせて見直す必要がある。
   - **裁定済み（2026-12-24、Captain、裁定シート項目2）**: §8 #3 は現行の完全分離で確定したため、本件の所属判定も現行のまま確定する。
4. **C バイナリ生成時の入口面選択（`--entry` 連携と `main` の優先規則）**:
   - 本段は「C 変換の意味論は変えない」要件に従い `src/codegen.py` を無変更とした。境界形を持つプログラムで `space` に `main` がなく境界形に `main` がある場合は現状のまま Python・C ともに境界形の `main` を実行し一致する。今後 `topos.py c --entry <qname>` 等で境界形写像を入口指定できるようにするかは別段の課題とする。
5. **量子 `Measurement` の純粋性検査上の扱い（D5 連動）**:
   - 本段の純粋性検査は仕様通りプロパティ書き換え（`:=`）の不在を検査する。量子 `Measurement`（波束収縮）は拡張側（D5）であり、量子拡張の核分離後に観測純粋性との関係を整理する。
6. **標準昇格の確定条件（慣用の実績）**:
   - `PROMOTION-JUDGMENT.md` の Captain 裁定により、観測点・入力点・境界形の標準確定には (a) 本段「境界の静的強制」の合格、および (b) 第2の独立したプログラムでの慣用実績の両方が必要である。本段で条件 (a) を満たした段階であり、`grammar-spec.md` 本体への標準確定反映は条件 (b) 達成後に行う。
