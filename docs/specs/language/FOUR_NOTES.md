# TOPOS-Ξ 実装段「4件解決（単一選択・値を運ぶ入力点・比較・オーバーフロー）」実装注記（FOUR_NOTES）

- **作成日**: 2026-12-24
- **位置づけ**: 演算導入で固定した指針（**守る静的検査からの逆算、必要を満たす最も弱い力**）に基づき、`LOGISTICS_NOTES.md` §2.2・`NUMERIC_NOTES.md` §6 で顕在化した4件をまとめて解決する実装段。土台はブランチ `v4-foundation`（HEAD `c616dee`）。
- **指示（2026-12-24、Captain）**: 「単一選択、値を運ぶ入力点、比較、オーバーフロー、解決しよう。」
- **更新済み規範仕様**: `docs/specs/language/grammar-spec.md`（§0, §0.1, §2, §2.5, §2.6, §5.4, §5.7, §6.2, §6.3, §6.5）。
- **参照注記**: `NUMERIC_NOTES.md`、`BOUNDARY_NOTES.md`、`DYNAMIC_NOTES.md`、`STATE_NOTES.md`、`programs/logistics/LOGISTICS_NOTES.md`。

---

## 1. 4件の導出（守る静的検査からの逆算・最も弱い力）

TOPOS-Ξ が守る静的検査は (1) 名前の静的解決と衝突排除、(2) 状態所有と観測純粋性の静的判定、(3) 境界の入力点通過と迂回禁止、(4) 評価の終了性である。4件はいずれもこの4検査を一切緩めずに必要を満たす最も弱い力として導出した。

1. **単一選択（`select_one(Species, 述語)` と述語つき `count_of(Species, 述語)`）**:
   - `LOGISTICS_NOTES.md` §2.2 (B) #1 で露呈した「保管中から1件だけ選ぶ（FEFO・宛先一致）操作のために、参照を外へ出してドライバ側で選び直す必要がある」問題を解決するため、汎用ループや `break` や `Option<T>` 型を増やさず、**生成順（`spawn` 順）で最初の1個体を返す純粋読み取り式 `select_one(Species, 述語)`** と **条件付き計数 `count_of(Species, 述語)`** のみを導入する。
   - 述語はその種の候補プロパティを裸の名前で指す単純比較式に限定するため、式は有限木・1走査で必ず終了し、副作用を含めない。候補ゼロのときは不在 `Ref`（`<Species>#absent`）を返し、既存の `Dead Reference Error` 機構へそのまま合流させる（`Option` 型や null チェック構文を新設しない）。
   - 純粋な読み取りであるため `observe mapping` 内で使用でき、述語内の呼び出しも既存の純粋性・境界の呼び出し辺へ含める。
2. **値を運ぶ入力点（型つきスカラー引数つき `input` 宣言）**:
   - `LOGISTICS_NOTES.md` §2.2 (B) #2 で露呈した「`input` が値を運ばず、`mapping` 仮引数と分離したままになる」問題を解決するため、`boundary shape` 内の `input` 宣言に型つき引数 `input <名前>(p1: T1, ...)` を追加可能にした。
   - 運べるのはスカラー値（`Number` / `String` / `Boolean`）のみに厳格制限し、`Ref` や `List` や `space`/`shape`・積型などの世界内部値の流入を静的に禁止する。
   - `input` は引き続きパーサ段で `UnknownDecl`（`params` 付き）へ脱糖するため、第8公理の未解決可視性（`check`/`verify`/`ir` 3経路）および段3の境界検査3件は不変。さらに型つき `input` を採用した境界形では、介入写像の全仮引数が通過する型つき `input` 呼び出しに明示的に現れることを静的強制し、宣言されていない値の流入を静的に不可能とした。
   - 受けた値が `invariant` を破る場合の検出は、新しい仕組みを作らず既存の遷移後 `invariant` 再検査に委ねる。
3. **比較の一般化（`<` `>` `=`）**:
   - `NUMERIC_NOTES.md` §6 #1 の未決を解き、既存の `invariant` 比較形（`<` `>` `=`）を、真偽値が読まれるすべての場所（`invariant`、`match` の条件位置、`select_one`/`count_of` の述語、`Boolean` 値位置）で使えるように一般化した。両辺は任意の算術演算式でよい。
   - 論理結合子（`and`/`or`/`not`）および追加比較演算子は入れず、字句規則（`src/lexer.py`）は無変更のまま保った。
4. **オーバーフロー検出（非有限 `inf` / `NaN`）**:
   - `NUMERIC_NOTES.md` §6 #2 の未決を解き、四則演算（`+` `-` `*` `/`、単項 `-`）の結果が非有限（`inf` / `-inf` / `NaN`）になった場合、その演算の時点で実行時エラー（`[Numeric] Arithmetic overflow (non-finite result)`、終了コード 1）とする。Python 解釈系と C99 ランタイムの双方で `!isfinite(res)` により同一の検出を行い、エラー直前までの標準出力バイト一致を保つ。

---

## 2. 実装概要（変更したモジュール）

| モジュール | 変更の要点 |
|---|---|
| `src/lexer.py` | **変更なし**（新規キーワード・新規演算子トークン 0 件）。 |
| `src/ast_nodes.py` | `ComparisonExpr(op, left, right)` を追加。`UnknownDecl.params: List[Parameter]` を追加（空のときは `ast_to_jsonable` で省略し既存 JSON 完全互換）。`MatchExpr.target` を `IdentStr | ComparisonExpr` へ拡張。`examples/` 17本の AST ノード数（278）は完全不変。 |
| `src/parser.py` | `parse_input()` に任意の `('(' parameter_list? ')')?` を追加。`parse_expr()` / `_parse_cmp_tail()` / `_parse_add_expr()` を整備し、`match(...)` 条件位置・`select_one`/`count_of` 引数・`properties` 初期値・`:=` 右辺・括弧内 `(a < b)` で比較式を受理（通常関数呼び出し引数 `helper(x = 1)` および裸の `path` ステップ `gold = 0` では `=` を許可せず、既存テストの `SyntaxError` 規則と完全整合）。`parse_invariant()` は `_parse_add_expr()` を直接呼び出し既存 `InvariantDecl` AST 互換を維持。 |
| `src/ir.py` | `IRComparisonExpr` と `IRUnknown.params` を追加（空 `params` は `ir_to_jsonable` で省略）。`Branch.target`・`normalize_ast_path`・`_reconstruct_ir_steps` を対応させ AST↔IR ラウンドトリップを維持。`collect_unresolved()` が `select_one`・2引数 `count_of`（候補種のプロパティを解決済みとして扱う）・`IRComparisonExpr`・`Branch.target` 内の未知・未宣言を正確に列挙するよう拡張。`examples/` 17本の IR ノード数（222）は完全不変。 |
| `src/compiler.py` | `SemanticAnalyzer` に (1) `select_one`・2引数 `count_of` の親コンテナ限定・述語検証・種プロパティ解決と衝突検査、(2) `UnknownDecl.params` のスカラー型限定・`input` 呼び出しの引数個数/型検査・型つき `input` 境界形での未宣言パラメータ流入拒否、(3) `ComparisonExpr` 型検査（`<`/`>` は `Number`、`=` は型等価）と純粋性/境界呼び出し辺への連動を実装。`Interpreter` に `_predicate_props` オーバーレイによる `select_one`（生成順タイ・不在 Ref `#absent` → `Dead Reference Error`）と2引数 `count_of`、`_eval_comparison`、`match` の `Boolean` (`true`/`false`) 照合、裸 `true`/`false` の `bool` 評価、および四則の `not math.isfinite(res)` オーバーフロー検出を実装。 |
| `src/verify.py` | `verify_ir()` に `SemanticAnalyzer` と同一の全静的規則（`select_one`・2引数 `count_of`・述語衝突検査・`IRUnknown.params` スカラー限定・`input` 呼び出し検証・未宣言流入拒否・`IRComparisonExpr` 型検査・純粋性/境界呼び出し辺連動）を IR 上で独立に二重実装。 |
| `src/codegen.py` | `IRComparisonExpr`（`topos_cmp_op`）、`Branch.target` の比較式評価（`topos_match_val_to_cstr`）、型つき `input` 呼び出し引数の評価、および `_detect_dynamic_extension` への `select_one`・`IRComparisonExpr`・`Branch.target` 走査を追加。 |
| `src/runtime/topos_runtime.h` | `topos_num_binop`・`topos_num_neg` に `!isfinite(res)` によるオーバーフロー実行時エラー検出を追加。`topos_cmp_op`・`topos_match_val_to_cstr` を追加し、`topos_eval_ident_or_lit` で裸の `"true"`/`"false"` を `TOPOS_BOOL` として評価し Python と完全一致化。 |

---

## 3. 採用した解釈（最小かつ保守的な解釈の記録）

1. **比較演算子の集合（`<` `>` `=` のみ、`<=` / `>=` / `!=` は今回非導入）**:
   - 仕様 §3 は比較演算子を `<` `>` `=` と明示し、§1 は述語を「`invariant` の比較形と同じ構文」と定めている。§1 の括弧内例に `expiry <= today` の表記があるが、字句文法（`src/lexer.py`）に `<=` トークンは存在しないため、最も小さい解釈として新規字句演算子（`<=` / `>=` / `!=`）は増やさず `<` `>` `=` の3種に固定した（例: 整数期限 `expiry <= today` は `expiry < today + 1`、一致は `ttl = 0` 等で記述可能）。`<=` / `>=` / `!=` の追加可否は §6 未決事項に記録する。
2. **述語内の名前解決と衝突の静的拒否**:
   - `select_one(Species, 述語)` および `count_of(Species, 述語)` の述語内では、候補 `Species` のプロパティを裸の名前で参照でき、呼び出し側の仮引数・ローカル `properties`・所有コンテナメンバーも参照できる（例: `select_one(Parcel, zone = want_zone)`、`select_one(Parcel, expiry < today)`）。
   - TOPOS-Ξ のシャドーイング禁止原則（核の決定3）に従い、述語内で参照された裸の名前が「候補 `Species` のプロパティ」と「呼び出し側スコープ（仮引数・ローカル・所有コンテナメンバー）」の双方に存在する場合は優先順位に委ねず静的 `Name Collision` として拒否する。また、述語内で `Species` の `mapping` を裸で呼ぶことは許可しない（プロパティ参照のみ）。
3. **不在 `Ref` の表現と `Dead Reference Error` への合流**:
   - 候補が0件のとき `select_one(Species, pred)` は `InstanceRef(qname=f"{sp_qname}#absent", species_qname=sp_qname, parent_qname=parent_qname, seq=0)` を返す。`live_instances` に含まれないため、メソッド呼び出し（`p.ship()` 等）や `despawn(p)` を行うと既存の生存検査で即座に `[Dynamic] Dead Reference Error` となる。事前判定は `count_of(Species, pred) > 0` と `match` の組み合わせで安全に書ける。
4. **型つき `input` の構文・脱糖と既存 0 引数境界形との後方互換**:
   - `input <名前>(p1: T1, ...)` はパーサ段で `UnknownDecl(name, params=[...])` へ直接脱糖する（`params` はスカラー型 `Number` / `String` / `Boolean` のみ許可）。
   - 呼び出し規則: 型つき `input` は引数個数一致＋厳格なスカラー型一致での呼び出しを必須とし、裸使用を静的エラーとする。逆に 0 引数 `input` へ引数を渡す記述（例: `trigger(x)`）も「宣言されていない値の流入」として静的エラーとする。
   - 介入写像のパラメータ流入検査: 型つき `input` を1つ以上宣言する境界形では、すべての状態変更介入写像の仮引数が、その `path` の全到達経路上で型つき `input(...)` 呼び出しの直接引数として現れることを静的強制する（余分な仮引数や `Ref` 仮引数のすり抜けを `Boundary Error` で拒否）。既存の無変更資産（`programs/logistics/`・`programs/logistics_numeric/` のように 0 引数 `input` のみ宣言する境界形）はそのまま後方互換で通過する。
5. **通常関数呼び出し引数および裸の `path` ステップでの `=` 禁止（既存テストとの整合）**:
   - 比較式 `comparison` は真偽値が読まれる場所（`invariant`、`match(...)` 条件位置、`select_one`/`count_of` 述語、`properties` 初期値、`:=` 右辺、および括弧内 `(a = b)`）で受理する。通常の写像呼び出し引数 `helper(x = 1)` や裸の `path` ステップ `gold = 0` では `=` を許可しないため、既存の「`spawn` 以外での名前付き引数 `helper(x = 1)` を `SyntaxError` とする」（`test_dynamic2_ext.py`）および「`path` 内での `=` 代入風記述 `World.Vault.gold = 0` を `SyntaxError` とする」（`test_shape_v4.py`）規則と完全に整合する。
6. **`match` における `Boolean` 値の照合**:
   - `Boolean` プロパティの表示（`True`/`False`）は既存テスト（`test_state_v4.py`）互換のため不変としつつ、`match` の照合キー化に限り `Boolean` 値（比較式結果および `Boolean` 変数）を TOPOS-Ξ の真偽リテラルと同じ `"true"` / `"false"` に正規化する（Python・C 共通）。これにより `match(x < 10) { true -> { ... } false -> { ... } }` が自然に書ける。また裸の識別子 `true` / `false` の式評価を `bool` / `TOPOS_BOOL` に統一し、`flag = true` 比較も Python・C 双方で正しく成立させた。
7. **オーバーフローの検出点と Python / C バイト一致**:
   - Python（`_evaluate_arg` の `BinaryExpr` / `UnaryExpr`）と C99（`topos_num_binop` / `topos_num_neg`）の双方で、四則の直後に `not math.isfinite(res)` / `!isfinite(res)` を検査し、非有限であれば標準出力をフラッシュした上で `[Numeric] Arithmetic overflow (non-finite result) at <line>:<col>` を標準エラー出力へ出して終了コード 1 で中断する。エラー直前までの標準出力は Python・C でバイト一致する。

---

## 4. 物流 FEFO 書き換え実証（`programs/logistics_select/` vs `programs/logistics_numeric/`）

既存の `programs/logistics/` および `programs/logistics_numeric/` を **1 バイトも変更せず**、新規ディレクトリ `programs/logistics_select/` に以下を作成して実測した。

- `programs/logistics_select/logistics_select.topology`
- `programs/logistics_select/driver.py`

### 4.1 何を世界の中へ移したか

- **FEFO 選択の完全内在化**: 従来 `programs/logistics/driver.py`（Python 側）で `Clerk.observe_live()` + `Clerk.inspect_parcel(p)` を 61 回呼んで選定していた優先出荷規則（優先1: 期限切れ `ttl = 0` → 優先2: 指定ルート一致 → 優先3a: 緊急 `ttl = 1` → 優先3b: 最古の保管中個体）を、`Warehouse.dispatch_fefo(route)` 内の `select_one(Parcel, ...)` + `count_of(Parcel, ...)` に完全移植した。
  - 論理結合子 `and` を入れない制約の下、保管中のみ有効となる `Parcel` のドメイン状態 `shelf_ttl` / `shelf_zone` を用いることで、単一比較述語のみで全4段の優先選択と生成順タイを過不足なく表現できた。
- **境界 `Clerk` からの `Ref` 追放と値つき `input`**: `Clerk` に `input order_decision(decision: String, zone: String, ttl: Number)`・`input ship_decision(route: String)`・`input day_trigger` を宣言し、境界を跨ぐ引数をスカラー値のみに限定した（`observe_live`・`inspect_parcel`・`ship_parcel`・`ship_by_zone` を全廃）。
- **観測内オンザフライ集計**: 述語つき `count_of(Parcel, status = ...)` / `count_of(Parcel, zone = ...)` / `count_of(Parcel, ttl = 0)` を `Warehouse.inventory_view()` 内で直接呼び出すことで、集計キャッシュ7プロパティと `tally_parcel`・`for_each` 集計を全廃しつつ観測純粋性 `21/21` を維持した。

### 4.2 規模の変化

| 版 | 行数 | バイト数 | AST ノード数 | 外部 `inspect_parcel` 回数 | 境界を跨ぐ `Ref` 引数 |
|---|---:|---:|---:|---:|---:|
| 元版 `programs/logistics/logistics.topology` | 590 | 20,213 | 517 | 61 | あり（`ship_parcel`, `inspect_parcel`） |
| 演算版 `programs/logistics_numeric/logistics_numeric.topology` | 500 | 15,996 | 424 | 61 | あり（`ship_parcel`, `inspect_parcel`） |
| **今回版 `programs/logistics_select/logistics_select.topology`** | **450**（-50 vs numeric, -140 vs 元版） | **14,950** | **367**（-57 vs numeric, -150 vs 元版） | **0** | **0** |

### 4.3 結果一致の実測方法と証拠

**比較方法**:
1. 静的検査: `python3 topos.py check programs/logistics_select/logistics_select.topology`（終了コード 0）、`python3 topos.py verify programs/logistics_select/logistics_select.topology`（`[Verify] OK`、終了コード 0）、`python3 topos.py ir programs/logistics_select/logistics_select.topology`（`undeclared = 0`、`declared unknown = 6`［宣言3＋使用3］）。
2. 運行比較: `python3 programs/logistics_select/driver.py` および `tests/test_four.py` `case7` にて、`run_logistics_select(program_path="programs/logistics_select/logistics_select.topology")` と `run_logistics(program_path="programs/logistics_numeric/logistics_numeric.topology")` を同一の 10 日間注文列・出荷計画（`DAILY_ORDERS`・`DAILY_SHIP_PLAN`）で実行し、外部検査件数（`inspect_pure=61/61` vs `0/0`）を除く全運行レポート（Day 0〜10 の在庫・空き棚・逼迫度・状態別・宛先別・警告・日次フロー・生成/消滅イベント、`Summary`、`Totals`、`AllSpawns`、`AllDespawns`、全12個体の `Parcel Lifecycle Trace`）を `format_operational_report` でバイト単位比較した。

**一致した出力（両版で全 29 行がバイト単位で完全一致）**:
```text
=== Warehouse Logistics Run (Species: Warehouse.Parcel, Boundary: Warehouse.Clerk) ===
Day  0 | stock=0/5 free=5 (open ) | R=0 St=0 Sh=0 | Z(N=0,S=0,E=0) | alert=OK  (exp=0) | flow(in=0,rej=0,dec=0,shp=0,del=0) | events=(none)
Day  1 | stock=3/5 free=2 (open ) | R=3 St=0 Sh=0 | Z(N=1,S=1,E=1) | alert=OK  (exp=0) | flow(in=3,rej=0,dec=0,shp=0,del=0) | events=+Warehouse.Parcel#1, +Warehouse.Parcel#2, +Warehouse.Parcel#3
Day  2 | stock=5/5 free=0 (full ) | R=2 St=2 Sh=1 | Z(N=2,S=1,E=2) | alert=OK  (exp=0) | flow(in=2,rej=1,dec=0,shp=1,del=0) | events=+Warehouse.Parcel#4, +Warehouse.Parcel#5
Day  3 | stock=5/5 free=0 (full ) | R=1 St=2 Sh=2 | Z(N=2,S=1,E=2) | alert=WARN(exp=1) | flow(in=1,rej=1,dec=0,shp=2,del=1) | events=+Warehouse.Parcel#6, -Warehouse.Parcel#1
Day  4 | stock=5/5 free=0 (full ) | R=2 St=2 Sh=1 | Z(N=3,S=1,E=1) | alert=WARN(exp=1) | flow(in=2,rej=0,dec=0,shp=1,del=2) | events=+Warehouse.Parcel#7, +Warehouse.Parcel#8, -Warehouse.Parcel#2, -Warehouse.Parcel#3
Day  5 | stock=5/5 free=0 (full ) | R=1 St=2 Sh=2 | Z(N=3,S=1,E=1) | alert=OK  (exp=0) | flow(in=1,rej=2,dec=0,shp=2,del=1) | events=+Warehouse.Parcel#9, -Warehouse.Parcel#5
Day  6 | stock=4/5 free=1 (tight) | R=1 St=1 Sh=2 | Z(N=1,S=2,E=1) | alert=WARN(exp=1) | flow(in=1,rej=0,dec=1,shp=2,del=2) | events=+Warehouse.Parcel#10, -Warehouse.Parcel#4, -Warehouse.Parcel#6
Day  7 | stock=3/5 free=2 (open ) | R=1 St=1 Sh=1 | Z(N=1,S=1,E=1) | alert=OK  (exp=0) | flow(in=1,rej=0,dec=0,shp=1,del=2) | events=+Warehouse.Parcel#11, -Warehouse.Parcel#7, -Warehouse.Parcel#8
Day  8 | stock=3/5 free=2 (open ) | R=1 St=0 Sh=2 | Z(N=1,S=1,E=1) | alert=OK  (exp=0) | flow(in=1,rej=0,dec=0,shp=2,del=1) | events=+Warehouse.Parcel#12, -Warehouse.Parcel#9
Day  9 | stock=1/5 free=4 (open ) | R=0 St=0 Sh=1 | Z(N=0,S=0,E=1) | alert=OK  (exp=0) | flow(in=0,rej=0,dec=0,shp=1,del=2) | events=-Warehouse.Parcel#10, -Warehouse.Parcel#11
Day 10 | stock=0/5 free=5 (open ) | R=0 St=0 Sh=0 | Z(N=0,S=0,E=0) | alert=OK  (exp=0) | flow(in=0,rej=0,dec=0,shp=0,del=1) | events=-Warehouse.Parcel#12
Summary: capacity=5, days=10, accepted=12, rejected_full=4 (days=[2, 3, 5]), declined=1, shipped=12, delivered=12, final_stock=0, warn_days=[3, 4, 6]
Totals: spawns=12, despawns=12, full_lifecycle=12/12, observe_pure=21/21, inventory_consistent=21/21
AllSpawns: Warehouse.Parcel#1, Warehouse.Parcel#2, Warehouse.Parcel#3, Warehouse.Parcel#4, Warehouse.Parcel#5, Warehouse.Parcel#6, Warehouse.Parcel#7, Warehouse.Parcel#8, Warehouse.Parcel#9, Warehouse.Parcel#10, Warehouse.Parcel#11, Warehouse.Parcel#12
AllDespawns: Warehouse.Parcel#1, Warehouse.Parcel#2, Warehouse.Parcel#3, Warehouse.Parcel#5, Warehouse.Parcel#4, Warehouse.Parcel#6, Warehouse.Parcel#7, Warehouse.Parcel#8, Warehouse.Parcel#9, Warehouse.Parcel#10, Warehouse.Parcel#11, Warehouse.Parcel#12
=== Parcel Lifecycle Trace (Spawn -> Status Transitions -> Despawn) ===
  Warehouse.Parcel#1: [Spawn] -> received->stored -> stored->shipped -> shipped->delivered -> [Despawn]
  ... (Warehouse.Parcel#2 .. #12 すべて同一)
```

---

## 5. 既存テストへの影響

- **既存テスト変更**: **0 件**（全 22 本の既存テストファイルを一切変更していない）。
- 既存 22 本すべて＋新規 `tests/test_four.py`（7 ケース）が全通過することを確認済み。

---

## 6. 残った未決事項（将来の設計判断待ち）

1. **比較演算子 `<=` / `>=` / `!=` の追加可否**:
   - 今回は §3 の明示に従い `<` `>` `=` の3種に固定した。小数比較で `x <= y`（整数のように `x < y + 1` で代替できない）や非等値 `!=` が実プログラムで頻出する場合、字句演算子として追加するかは別途判断する。
2. **論理結合子（`and` / `or` / `not`）の要否**:
   - 今回は非導入とした。`logistics_select` では `Parcel` の状態鏡像（`shelf_ttl` / `shelf_zone`）により単一比較述語のみで FEFO を表現できたが、複数条件の直接結合（例: `status = "stored" and ttl = 0`）を核へ入れるかは今後の実プログラム実績を見て判断する。
3. **最小・最大選択（`argmin` / `select_min`）の要否**:
   - 今回の `select_one(Species, 述語)` は述語一致の先頭1件を選ぶ形であり、任意の連続値に対する最小1件選択（`argmin`）は含めていない。必要性が顕在化した際に検討する。
4. **0 引数 `input` のみを宣言する旧境界形での仮引数付き介入写像の扱い**:
   - 既存の `programs/logistics/logistics.topology`・`programs/logistics_numeric/logistics_numeric.topology` の後方互換を保つため、未宣言パラメータ流入の静的拒否は「型つき `input` を宣言している境界形」に適用した。将来、旧 0 引数形式での仮引数付き介入を全面廃止するかは既存資産移行方針と併せて判断する。
5. **動的生成拡張（`select_one`・述語つき `count_of` を含む）の C99 コード生成対応**:
   - 現行の動的生成拡張と同じく `topos.py c` は明示的 `Codegen Error` で Python 実行を案内する。C99 ランタイム側へ動的個体プールを載せるかは別段の課題。
