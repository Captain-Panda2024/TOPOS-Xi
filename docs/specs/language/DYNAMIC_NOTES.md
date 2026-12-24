# TOPOS-Ξ 拡張「動的生成」実装注記（DYNAMIC_NOTES）

- **作成日**: 2026-12-23
- **位置づけ**: **第3層「拡張」（`docs/specs/EXTENSIONS.md` 登録）**。言語核（第2層 `grammar-spec.md`）には入れない。土台はブランチ `v4-foundation`（HEAD `1544cca`）。
- **対象範囲**: 解釈系（Python）および静的検査・IR・独立検証層（`check` / `ir` / `verify` / `run`）。C 変換（`topos.py c` / `ir_to_c`）は対象外とし、動的生成を含むプログラムを明示的に拒否する。永続化・種の継承・総称は対象外。
- **参照注記**: `docs/specs/language/NAMES_NOTES.md`、`docs/specs/language/SHAPE_NOTES.md`、`docs/specs/language/UNKNOWN_NOTES.md`、`docs/specs/language/STATE_NOTES.md`、`docs/specs/language/BOUNDARY_NOTES.md`

---

## 1. 採用した字句・構文形と理由

### 1.1 字句形と構文規則

新規の字句予約語（`Lexer.KEYWORDS`）は**1つも追加しない**。`BOUNDARY_NOTES.md` と同じ方針を採り、パーサ段の文脈修飾子および既存の型・呼び出し構文で以下 5 要素を導入した。

```bnf
/* 1. 種の宣言（コンテナ本体先頭で 'dynamic' + 'shape' の1トークン先読み） */
shape_definition ::= ('boundary' | 'dynamic')? 'shape' identifier '{' container_body '}'

/* 2. 参照型（既存のパラメータ付き型構文 TypeExpr をそのまま再利用） */
ref_type         ::= 'Ref' '<' qualified_name '>'

/* 3. 生成（親コンテナ直接 mapping の path 内のみ許可） */
spawn_call       ::= 'spawn' '(' qualified_name ')'

/* 4. 消滅（親コンテナ直接 mapping の path 内のみ許可） */
despawn_call     ::= 'despawn' '(' value_or_call ')'

/* 5. 個体への操作（参照値変数または自己所有参照プロパティを介した mapping 呼び出し） */
ref_method_call  ::= qualified_name '(' argument_list? ')'   /* <ref_var>.<mapping>(...) */

/* 6. 個体数の観測（親コンテナ直接 mapping および不変条件式から利用可能・純粋） */
count_call       ::= 'count_of' '(' qualified_name ')'
```

記述例:

```topos
space Aquarium {
    properties {
        slot1: Ref<Plankton>
    }

    dynamic shape Plankton {
        properties {
            energy: String = "2"
            invariant energy < 10
        }

        mapping tick() -> String {
            properties {
                ne: String = Aquarium.dec_small(energy)
            }
            path {
                energy := ne -> energy
            }
        }

        boundary mapping status() -> LexedToken {
            path { token("Plankton", energy) }
        }
    }

    mapping bloom() -> Ref<Plankton> {
        path {
            slot1 := spawn(Plankton) ->
            slot1
        }
    }

    mapping step_and_cull() {
        path {
            slot1.tick() ->
            despawn(slot1)
        }
    }

    boundary mapping plankton_count() -> Number {
        path { count_of(Plankton) }
    }
}
```

### 1.2 既存文法と最も整合する最小の形である理由

1. **既存資産との衝突ゼロ（新規予約語ゼロ・衝突実測に基づく命名）**:
   - リポジトリ全体の実測により、以下の既存識別子使用を確認した:
     - `species` は `programs/aquarium/aquarium.topology` および `aquarium_state.topology` のプロパティ名（`species: String = "NeonTetra"`）として実使用中。
     - `count` は `tests/test_shape_v4.py` の写像名（`mapping count(...)`）および `tests/test_state_v4.py` のプロパティ名（`count: Number = 0`）として実使用中。
   - これらとの衝突を完全に避けるため、種の宣言には `boundary shape` と対称な前置文脈修飾子 **`dynamic shape`** を採用し、個体数観測には **`count_of(...)`** を採用した。`dynamic`・`Ref`・`spawn`・`despawn`・`count_of` はいずれも既存 `.topology` 資産および既存テスト全16本と衝突 0 件であり、`Lexer.KEYWORDS` を変更しないため `dynamic: String = "..."` のような一般識別子使用も破壊しない。
2. **`boundary shape` との完全な構文対称性**:
   - 静的単一個体 `shape`、境界形 `boundary shape`、動的生成の種 `dynamic shape` をすべて `shape` 宣言の前置文脈修飾子として統一した。`_parse_container_body` の1トークン先読みで 100% 無曖昧に分岐でき、`ShapeDef.is_dynamic: bool = False`／`IRShape.is_dynamic: bool = False` として既存ノードに既定値 `False` で載せるため、動的生成を使わないプログラムの AST/IR ノード数（examples 17本: AST 278・IR 222）と JSON 出力は一切変化しない。
3. **既存の型構文・呼び出し構文の完全再利用**:
   - `Ref<Plankton>`／`Ref<Aquarium.Plankton>` は既存の `Parser.parse_type_atom()`（`Name<T>`）でパーサ変更なしにそのまま受理される。
   - `spawn(Plankton)`、`despawn(slot1)`、`count_of(Plankton)`、`slot1.tick()` はいずれも既存の `MappingCall`／IR `Call` 構文にそのまま収まり、AST↔IR 往復検証（`normalize_ast_paths` / `reconstruct_paths`）や `match`/`lambda` 内包も無変更で整合する。
4. **配置制限の構文段階での即時検出**:
   - トップレベル `dynamic shape`、`dynamic mapping`、`boundary dynamic shape`／`dynamic boundary shape`、`dynamic shape` 内の入れ子 `shape`／`boundary shape`／`dynamic shape`／`observe mapping`／`input`、および `boundary shape` 内の `dynamic shape` は、いずれもパーサ段で位置付き `SyntaxError` として拒否する。

---

## 2. 名前の発行規則（世界の中での自動発行）

動的生成された個体の完全名は、生成（`spawn`）実行時に世界（`Interpreter`）の内部で次の決定規則により自動発行される。

```text
<発行完全名> ::= <親コンテナ完全名> "." <種名> "#" <連番>
```

- **例**: `space Aquarium` 内の `dynamic shape Plankton` から生成された 1 体目・2 体目・3 体目は、順に `Aquarium.Plankton#1`、`Aquarium.Plankton#2`、`Aquarium.Plankton#3` となる。
- **連番（`<連番>`）の規則**:
  1. `(親コンテナ完全名, 種名)` の組ごとに独立したカウンタを持ち、`1` から開始して生成のたびに `+1` 単調増加する（例：`Aquarium.Plankton#1` と `Aquarium.Fry#1` は独立）。
  2. **消滅後も連番は再利用しない**（`#1` が消滅しても次の生成は `#2` または `#3` になる）。これにより世界の全履歴を通じて個体 ID の一意性と決定性を保つ。
  3. 同一プログラム・同一入力列の再実行に対して常に同一の完全名列が発行される（決定性）。
- **区切り文字 `#` を採用した理由（第1の柱の構造的保証）**:
  - TOPOS-Ξ の識別子字句規則は `[A-Za-z_][A-Za-z0-9_]*` であり、`#` は字句上エラー文字である。
  - したがって `Aquarium.Plankton#1` のような発行完全名をソーステキストに書くことは字句段階から構造的に不可能であり、「実行時に生まれた個体の名前をテキストから直接名指しする形は禁止」という第1の柱を構文レベルでも補強する。
  - 同様に `Aquarium.Plankton.1` は構文エラー、`Aquarium.Plankton_1`／`Plankton_1` は静的 `Name Error`、`Aquarium.Plankton.tick()` のような種名への直接静的呼び出しは静的 `Species Error` としてすべて静的段階で拒否する。
- **トレース出力形式**:
  - 生成時: `<indent>  [Spawn] <発行完全名>`（例：`[Spawn] Aquarium.Plankton#1`）
  - 消滅時: `<indent>  [Despawn] <発行完全名>`（例：`[Despawn] Aquarium.Plankton#1`）
  - 個体内部プロパティ更新時: `<indent>  [Update] <発行完全名>.<プロパティ名>: <旧値> -> <新値>`

---

## 3. 実装概要（変更したモジュール）

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | 変更不要（`dynamic`・`Ref`・`spawn`・`despawn`・`count_of` はいずれも字句キーワードを追加しない）。 |
| `src/ast_nodes.py` | `ShapeDef.is_dynamic: bool = False` を追加し、`ast_to_jsonable` で `False` 既定値を省略（既存 JSON・ノード数不変）。 |
| `src/parser.py` | `_parse_container_body`・`parse_shape` で文脈修飾子 `dynamic shape` を受理。不正配置は位置付き `SyntaxError`。 |
| `src/ir.py` | `IRShape.is_dynamic: bool = False` を追加し `_convert_shape`／`ir_to_jsonable` を更新。`collect_unresolved` を動的種・`Ref<Species>`・`spawn`/`despawn`/`count_of`・`<ref>.<mapping>` に対応（種の写像を静的呼び出し可能表に入れない）。 |
| `src/compiler.py` | `SemanticAnalyzer` に種登録（`kind='Species'`）・`Ref<Species>` 型検証と正規化・種直接参照/呼び出し禁止・`spawn`/`despawn`/`count_of` 親所有限定および `path` 限定検査・`<ref>.<mapping>(...)` の種定義対照検査（存在・所有限定・`boundary mapping` 制限・引数個数/型・`source`/`target`）・境界規則への `spawn`/`despawn` 副作用および参照呼び出し辺の統合を実装。`Interpreter` に `InstanceRef`、起動時の動的種非インスタンス化、決定的連番発行・個体別 `runtime_state` 隔離・個体不変条件検査・消滅および消滅後/未初期化参照の実行時エラー検出を実装。 |
| `src/verify.py` | `verify_ir` に `SemanticAnalyzer` と同一の動的生成静的検査群（種登録・衝突・`Ref<Species>` 型検査・`spawn`/`despawn`/`count_of`・`<ref>.<mapping>`・境界純粋性/入力点通過/迂回禁止）を IR 上で独立に二重実装。 |
| `src/codegen.py` | `_detect_dynamic_extension(ir_program)` を追加し、`IRShape.is_dynamic`・`Ref<...>` 型・`spawn`/`despawn`/`count_of` 呼び出しのいずれかを含む IR を検出したら `NotImplementedError` で明示拒否（誤った C を一切生成しない）。 |
| `topos.py` | `c` コマンドで `ir_to_c` の `NotImplementedError` を捕捉し、`stderr` へ `[FAILURE] Codegen Error: ...` を出力して終了コード 1 で終了（`stdout` 空）。 |

---

## 4. 採用した解釈（両立4柱および既存規則との整合）

1. **種（`dynamic shape`）と静的 `shape` の厳格な分離（第1・第3の柱）**:
   - `dynamic shape` はコンテナ起動時にはインスタンス化されない（初期個体数は常に `0`）。
   - 種名（`Plankton` / `Aquarium.Plankton`）を値型として直接書くこと（例：`p: Plankton`）は静的 `Type Error` とし、必ず `Ref<Plankton>`（または外部から `Ref<Aquarium.Plankton>`）として参照値の型で表す。
   - 静的 `shape` や組み込み型に対する `Ref<StaticShape>`・`Ref<Number>` は静的 `Type Error` とする。
   - 種名に対して直接 `Aquarium.Plankton.tick()` を呼ぶこと、あるいは `path` 内に裸で `Plankton` を置くことは静的 `Species Error` とする（ただし種自身の `mapping` 内部から同一種の兄弟 `mapping` を呼ぶ場合は同一実行個体に対する内部呼び出しとして許可する）。
2. **参照値の静的型検査（第3の柱）**:
   - `Ref<Plankton>`（親コンテナ内）と `Ref<Aquarium.Plankton>`（外部コンテナ内）は完全名 `Ref<Aquarium.Plankton>` へ正規化され等価となる。別種 `Ref<Aquarium.Fry>` との代入・引数渡し・戻り値不一致はすべて `SemanticAnalyzer` と `verify_ir` の双方で静的エラーとなる。
   - `<ref>.<mapping>(args...)` の呼び出しでは、参照値の静的な種定義に対して (a) 写像の存在、(b) `boundary mapping` 権限、(c) 引数個数と各引数型、(d) `source`/`target` 合成を静的に検査する。
3. **生成・消滅・個体数観測の親コンテナ限定（第4の柱）**:
   - `spawn(S)`・`despawn(ref)`・`count_of(S)` は、種 `S` を直接包含する親コンテナの直接 `mapping` からのみ呼び出し可能とし、他コンテナ（子 `shape`・境界形・他 `space`・入れ子 `mapping`）からの直接呼び出しは静的 `Access Error` とする（ランタイム側にも二重ガードを置く）。
   - `spawn` と `despawn` は `:=` と同じく `mapping` の `path` 内のみ許可し、`properties` 初期値・`invariant` 式内では静的エラーとする。
   - `count_of(S)` は副作用のない純粋観測演算子とし、親コンテナの直接 `mapping` の `path`・ローカル `properties`・`invariant` 式で利用でき、型は `Number`（実行時は現在の生存個体数 `int`）を返す。
4. **所有限定と境界規則の完全維持（第4の柱）**:
   - 個体の `properties` はその個体の種の `mapping` だけが読み書きできる。参照経由でのプロパティ直接読み取り（`p.energy`）や直接書き込み（`p.energy := ...`）は静的 `Access Error` とする。
   - 種の中に宣言された `boundary mapping` は、呼び出し側が `boundary shape` の直接 `mapping` である場合にのみ参照経由で呼び出せる（非境界コンテナからの `p.status()` 呼び出しは静的 `Access Error`）。
   - 境界形の `observe mapping` の純粋性検査では、`spawn`・`despawn` を `:=` と同等の世界変更副作用として扱い、また `<ref>.<mapping>` 呼び出し辺を種の写像へ辿ることで、間接的な状態変更・生成・消滅に到達する観測写像を静的 `Purity Error` として拒否する。同様に、境界形の非観測写像が `spawn`・`despawn`・個体状態変更へ到達する場合は入力点（`input`／`unknown`）通過を静的強制する（`Boundary Error`）。
5. **消滅後参照・未初期化参照の実行時エラー検出**:
   - 初期値なしの参照プロパティ（`slot1: Ref<Plankton>`）は実行時 `None` で初期化される。未設定参照に対する `<ref>.<mapping>()` は `[Dynamic] Null Reference Error`（`RuntimeError`）、`despawn` は `[Dynamic] Despawn Error`（`RuntimeError`）で即座に停止する。
   - `despawn(ref)` 済み個体への参照（別名コピーを含む）に対する `<ref>.<mapping>()` 呼び出しおよび二重 `despawn` は、いずれも `[Dynamic] Dead Reference Error`（`RuntimeError`）で即座に停止し、決して素通りしない。
6. **C 変換の明示拒否**:
   - `src/codegen.py` の `ir_to_c()` は動的生成要素を検出した時点で `NotImplementedError` を送出し、`topos.py c` は `stderr` へ未対応エラーを出して終了コード 1（`stdout` 空）で終了する。動的生成を使わない既存プログラムの C99 出力は 1 バイトも変わらない。

---

## 5. 実績プログラム（`programs/aquarium_dynamic/`）の実測結果

- **ファイル構成**:
  - `programs/aquarium_dynamic/aquarium_dynamic.topology`（`dynamic shape Plankton`、`boundary shape Keeper`、`input decision`、`observe mapping observe()`）
  - `programs/aquarium_dynamic/driver.py`（全日の観測純粋性検証・個体数推移と `[Spawn]`/`[Despawn]` 完全名トレース収集）
  - `programs/aquarium_dynamic/expected_runs.txt`（期待運行記録）
- **実測数値**:
  - 初期個体数: **0**（Day 0）
  - 生成による増加: Day 1（`0 -> 2`: `+Aquarium.Plankton#1`, `+Aquarium.Plankton#2`）、Day 2（`2 -> 3`: `+Aquarium.Plankton#3`）、Day 4（`1 -> 2`: `+Aquarium.Plankton#4`）、Day 6（`1 -> 2`: `+Aquarium.Plankton#5`） — 計 **5** 回生成
  - 消滅による減少: Day 3（`3 -> 1`: `-Aquarium.Plankton#1`, `-Aquarium.Plankton#2`［飢餓消滅］）、Day 5（`2 -> 1`: `-Aquarium.Plankton#4`［間引き消滅］） — 計 **3** 回消滅
  - 最終個体数: **2**（Day 6、生存個体 `Aquarium.Plankton#3`, `Aquarium.Plankton#5`）
  - 境界観測純粋性: **7/7**（全観測前後で `runtime_state`・`live_instances`・`species_counters`・`despawned` が完全不変）

---

## 6. 未決事項（将来の設計判断待ち）

1. **生存個体一覧の取得と反復構文（コレクション／イテレーション）**:
   - **段5a（2026-12-24）で最小形を実装済み（§7 参照）**: `List<Ref<Species>>`、`instances_of(Species)`、`for_each(list_expr, mapping, ...)` を追加。より一般的なコレクション操作（`map`/`filter`/`reduce`・索引アクセス・対の選択構文等）は引き続き未決。
2. **`spawn` 時の初期引数渡し（コンストラクタ引数）**:
   - **段5a（2026-12-24）で最小形を実装済み（§7 参照）**: 名前付き初期引数 `spawn(Species, prop = val, ...)` を追加（引数なし `spawn(Species)` の既定値初期化も完全互換で維持）。
3. **種内部の入れ子 `shape`／入れ子 `dynamic shape`**:
   - 初形では複雑化を避け、`dynamic shape` 内部の入れ子 `shape`・`dynamic shape` を構文エラーとして禁止した。動的個体の中に子コンテナを持たせるユースケースが出た際に再検討する。
4. **消滅（`despawn`）の実行主体（親コンテナ限定 vs 個体自身による自己消滅）**:
   - 初形および段5a では所有限定の対称性から、生成・消滅ともに親コンテナの直接 `mapping` のみに限定した。個体自身が自分の `mapping` 内で自己消滅（例：`despawn_self()`）できるようにするかは未決（`for_each` で親写像に `Ref<Species>` を渡す形により、親限定のままで条件付き淘汰が書ける）。
5. **参照の無効化（空参照値 `none` / `clear`）と存在判定（`is_alive(ref)`）**:
   - 初形・段5a ともに消滅した参照への操作を必ず実行時エラー（`Dead Reference Error`）とする方針を維持。将来的に `Option<Ref<S>>` や `is_alive(ref)` を拡張へ追加するかは未決。
6. **C99 変換対応・永続化・種の継承／総称**:
   - いずれも本拡張の対象外。動的生成（段4・段5a）を含むプログラムの C 変換は明示的に拒否する。

---

## 7. 段5a 追記：動的生成の最小拡張2件（2026-12-24）

- **位置づけ**: ロードマップ段5の前段（段5a）。根拠文書: `~/workspace/proactivity/topos-stage5-order-20261224.md`、仕様: `~/workspace/topos-xi/DYNAMIC2_SPEC.md`。どちらも力を増やす変更であるため核には入れず、第3層「拡張」として本注記に追記する（標準化の裁定は段6）。
- **目的**: 固定スロット（`slot1`〜`slot4`）と生存フラグ管理を外し、個体数がテキストではなく局所規則で決まる個体群操作と、親から子への形質継承を書ける最小の道具を揃える。

### 7.1 採用した字句・構文形と理由

新規の字句予約語（`Lexer.KEYWORDS`）および新規トークンは **0 件**。

```bnf
/* 1. 参照値の列型（既存のパラメータ付き型構文 TypeExpr をそのまま再利用） */
list_ref_type   ::= 'List' '<' 'Ref' '<' qualified_name '>' '>'

/* 2. 生存個体一覧の取得（親コンテナ直接 mapping 内のみ許可・純粋読み取り） */
instances_call  ::= 'instances_of' '(' qualified_name ')'

/* 3. 全個体反復（親コンテナ直接 mapping の path 内のみ許可） */
for_each_call   ::= 'for_each' '(' value_or_call ',' qualified_name (',' value_or_call)* ')'

/* 4. spawn の名前付き初期引数（親コンテナ直接 mapping の path 内のみ許可） */
spawn_call      ::= 'spawn' '(' qualified_name (',' spawn_init_arg)* ')'
spawn_init_arg  ::= identifier '=' value_or_call
```

記述例:

```topos
space Culture {
    dynamic shape Cell {
        properties {
            energy: String = "2"
            gene: String = "wild"
        }
        mapping nourish() { ... }
        mapping get_energy() -> String { path { energy } }
        mapping get_gene() -> String { path { gene } }
    }

    mapping divide_if_ready(c: Ref<Cell>) {
        properties {
            e: String = c.get_energy()
            g: String = c.get_gene()
        }
        path {
            match(e) {
                "4" -> { path { spawn(Cell, energy = "2", gene = g) } }
                _ -> { path { end } }
            }
        }
    }

    mapping step_all() {
        path {
            for_each(instances_of(Cell), nourish) ->
            for_each(instances_of(Cell), divide_if_ready)
        }
    }

    boundary mapping live_snapshot() -> List<Ref<Cell>> {
        path { instances_of(Cell) }
    }
}
```

#### 採用理由（既存文法との整合・最小性）

1. **`List<Ref<Species>>`・`instances_of`・`for_each`（新規予約語・パーサ変更なし・衝突ゼロ）**:
   - リポジトリ全体（`examples/`・`programs/`・`samples-v4/`・`tests/`）の `.topology` 資産に `instances_of`・`for_each`・`List` の使用は **0 件**であり、衝突がない。
   - `count_of(Species)`（段4）と同じ snake_case 演算子規則に従い、`instances_of(Species)` と `for_each(...)` を既存の `MappingCall` 構文に収めた。型 `List<Ref<Species>>` も既存の `Parser.parse_type_atom()`（`Name<T>`）および `Lexer`（`>>` を2個の `>` として字句分割）でそのまま受理される。
   - ラムダを式引数として受け取る形（`for_each(xs, (p) { ... })`）は核文法（`grammar-spec.md` §2.5「`lambda_mapping` は `path` のステップとしてのみ現れ、値として受け渡しできない」）に反するため採用せず、既存の呼び出し構文で完結する `for_each(list_expr, mapping_name, extra_args...)` を採った。
2. **`spawn(Species, prop = val, ...)`（既存の `=` 初期値構文と完全整合・段4互換）**:
   - 種の `properties` 宣言は `name: Type = default` で初期値に `=` を使う（`:` は型注釈、`:=` は `path` 内の状態書き換え）。生成時の初期値指定も `prop = val` とすることで役割分担が一致する。
   - 名前付き指定により、未知のプロパティ名・重複指定・型不一致を種の `properties` 宣言に対して静的に検査でき、一部のみ指定して残りを種の既定値に委ねる記述も自然に書ける。
   - 引数なし `spawn(Species)` はそのまま完全互換で動作する。
   - パーサは `name = value_or_call`（`NamedArg`）を `spawn(...)` の引数リストに限定して受理し、通常の `mapping` 呼び出しに名前付き引数を書いた場合は位置付き `SyntaxError` として核文法の厳格さ（`grammar-spec.md` §2.5）を保つ。`spawn` を使わない既存プログラムの AST/IR ノード数（examples 17本: AST 278・IR 222）と JSON 出力は一切変化しない。

### 7.2 実装概要（段5a で更新したモジュール）

| モジュール | 段5a の変更要点 |
|---|---|
| `src/lexer.py` | 変更なし（予約語・トークン追加 0 件）。 |
| `src/ast_nodes.py` | `NamedArg(name, value)` を追加（`spawn` 初期引数用。既存プログラムの AST には出現しない）。 |
| `src/parser.py` | `_parse_call_args(allow_named=(name == 'spawn'))` を追加し、`spawn(...)` 内でのみ `identifier '=' value_or_call` を `NamedArg` として受理。 |
| `src/ir.py` | `IRNamedArg(name, value)` を追加し、`_convert_call`・`_normalize_ast_arg`・`_reconstruct_ir_arg` を往復対応。`collect_unresolved` を `spawn` 初期引数・`instances_of`・`for_each`・`List<Ref<Species>>` に対応。 |
| `src/compiler.py` | `SemanticAnalyzer` に `List<Ref<Species>>` 型検証・`instances_of`／`for_each` の親直接 mapping 限定検査・`for_each` 対象写像解決（種写像／親写像／曖昧拒否／引数個数と型）・境界純粋性および入力点通過検査への `for_each` 呼び出し辺組み込み・`spawn` 名前付き初期引数の静的名前/重複/厳格型検査を実装。`Interpreter` に `instance_refs`、スナップショットかつ連番昇順の `_list_instances`、決定的順序の `_for_each_instances`、呼び出し側文脈で初期引数を評価してから新個体を初期化する `_spawn_instance`（不変条件検査込み）を実装。 |
| `src/verify.py` | `verify_ir` に `SemanticAnalyzer` と同一の段5a 静的検査群（`List<Ref<Species>>`、`instances_of`、`for_each`、`spawn` 初期引数、境界純粋性・入力点通過・迂回禁止）を IR 上で独立に二重実装。 |
| `src/codegen.py` | `_detect_dynamic_extension` に `instances_of`・`for_each`・`List<`・`IRNamedArg` を追加し、動的生成拡張を含むプログラムの C 変換拒否を維持。 |

### 7.3 採用した解釈

1. **生存個体一覧（`instances_of(Species)`）**:
   - 型は `List<Ref<Species>>`（完全名正規化後は `List<Ref<親.Species>>`）。本拡張での `List<T>` は `T` を `Ref<Species>` に限定する。
   - **親コンテナの直接 `mapping` 内でのみ許可**（コンテナ直下の `properties`・子 `shape`・`boundary shape`・他 `space`・祖父 `space`・入れ子 `mapping` からは静的 `Access Error`）。
   - 実行時はその時点の生存個体のみを **決定的順序（生成順＝連番 `seq` 昇順）** のスナップショット列として返す。消滅済み個体は含まれず、取得後の `spawn`/`despawn` は既に取得済みのスナップショットを変更しない。
   - **読み取り扱い（純粋）**: 副作用を持たず、`observe mapping` から直接・間接に到達しても純粋性違反にならない。
2. **全個体反復（`for_each(list_expr, mapping, extra_args...)`）**:
   - `mapping` の `path` 内、かつ `list_expr` の要素種 `S` を直接包含する **親コンテナの直接 `mapping` 内でのみ許可**（他コンテナへ `List<Ref<S>>` を渡して反復しようとしても静的 `Access Error`）。
   - 反復順序は `list_expr` の順（`instances_of(S)` 経由では **生成順＝連番昇順**）で決定的。反復開始前にスナップショットを確定するため、反復本体内で `spawn` された新個体が同一反復中に再訪問されることはない（無限反復を防止）。空一覧への反復は 0 回実行で正常終了する。
   - 第2引数 `mapping` の解決規則:
     - **種写像**: 要素種 `S` の直接 `mapping`（非修飾 `<m>` または完全名 `<S>.<m>`）。各生存個体 `ref` に対し `ref.<m>(extra_args...)` を適用する（消滅済み参照が古い一覧に残っていた場合は `Dead Reference Error`）。
     - **親／一般写像**: 第1仮引数が `Ref<S>` である写像（非修飾の親直接 `mapping`、または完全名 `<Container>.<m>`）。各個体 `ref` に対し `<m>(ref, extra_args...)` を適用する。これにより、自己消滅を入れず親限定の `spawn`/`despawn` のまま全個体に対する淘汰や繁殖を反復1回で記述できる。
     - 非修飾名が種 `S` と親コンテナの双方に存在する場合は暗黙優先せず静的 `Name Error`（曖昧）とし、完全名での明示を要求する（第6公理・細部の決定4）。
     - 別種 `S2` の写像を指定した場合は静的 `Species Error`。種の `boundary mapping` を非境界親の `for_each` から呼ぶ迂回は静的 `Access Error`。
   - **境界の純粋性・入力点通過検査への組み込み**:
     - `SemanticAnalyzer` と `verify_ir` の双方で、`for_each` の対象写像（および追加引数内の呼び出し）を呼び出しグラフの辺として辿る。
     - したがって、`observe mapping` から到達可能な `for_each` が読み取り専用写像のみを呼ぶ場合は許可され、書き換え（`:=`）・`spawn`・`despawn` に直接または間接に到達する場合は静的 `Purity Error` として拒否される。同様に、境界形の非観測写像から到達可能な状態変更 `for_each` が `input` を通過しない場合は静的 `Boundary Error` となる。
   - `path` の型カーソルおよび `cv` は `despawn`・`:=` と同じく変更せず保存して通過する。
3. **`spawn` の初期引数（`spawn(Species, prop = val, ...)`）**:
   - 種の `properties` 宣言に対して静的に検査する: 宣言にない名前（種の `mapping` 名を含む）・重複指定・名前なし位置引数は静的 `Spawn Error`、型不一致（`Number`/`String`/`Boolean`/`Ref<S>`/`List<Ref<S>>` 等の厳格照合）は静的 `Type Mismatch`（`check`・`verify` 両層）。
   - 引数なし `spawn(Species)` および省略されたプロパティは従来通り種の既定値で初期化する。
   - 初期値式は呼び出し側（親コンテナの `mapping`）の文脈で評価してから新個体の状態へ設定し、設定後に種の `invariant` を検査する（違反時は生成を巻き戻して `RuntimeError`）。

### 7.4 段5a の未決事項

1. **集約・変換反復（`map` / `filter` / `reduce`）および索引・対選択操作**:
   - 段5a では最小の反復形として副作用／手続き適用用の `for_each` と一覧取得 `instances_of` のみを導入した。段5b（生物シミュレーションの交配・対選択や分布集計）で追加の列操作が必要になるかは段5b の実測で判断する。
2. **参照の無効化・存在判定（`is_alive`）・自己消滅・C99 変換**:
   - いずれも段5a のスコープ外として据え置き（§6-4〜§6-6 継続）。

### 7.5 段5a の検証結果

- 新規テスト: `tests/test_dynamic2_ext.py`（8/8 通過）。一覧取得（生存個体のみ・連番決定的順序・スナップショット・`List<Ref<Species>>` 型検査）、`for_each`（種写像・引数付き種写像・親写像・空一覧・スナップショット安全性・消滅参照検出・曖昧/個数/型拒否）、親直接 mapping 限定の静的拒否（子 `shape`・`boundary shape`・他 `space`・祖父 `space`・入れ子 `mapping`・コンテナ `properties`）、境界純粋性検査（読み取り `instances_of` / 読み取り `for_each` 許可、書き換え/`spawn`/`despawn` 到達 `for_each` の `Purity Error`、`input` 未通過 `Boundary Error`、`boundary mapping` 迂回 `Access Error`）、`spawn` 初期引数（基本・部分指定・継承・種 `invariant`・0引数互換・未知名前/重複/型不一致の静的拒否）、C 変換明示拒否、および固定スロット無しの個体群実演プログラム（`Culture`：固定スロット0件、個体数 0→2→4→8→0 を規則と `for_each` 各1回で運行、形質 `alpha`/`beta` 継承、境界観測純粋性確認）をすべて実測確認。
