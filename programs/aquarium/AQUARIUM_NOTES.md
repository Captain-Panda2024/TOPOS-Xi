# TOPOS-Ξ 実プログラム2「水槽」設計・検証ノート

実施日: 2026-12-23
対象仕様: `AQUARIUM_SPEC.md`
前提環境: ブランチ `v4-foundation`（HEAD `615d533`）、`Python 3.12.3`、`gcc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`。
既存資産（`src/`、`docs/`、`examples/`、`samples-v4/`、`programs/token_block/`、既存テスト12本）は一切変更せず、`programs/aquarium/` と `tests/test_aquarium.py` の追加のみで実装・検証した。

---

## 1. 正直な前提と模型化の対応表

裁定6Bにより、**観測点と入力点は TOPOS-Ξ の言語構文としてはまだ存在しない（拡張の概念）**。
本プログラムが実証するのは、

1. 観測点・入力点・アバターの規律が、現行 v4 構文による**模型化**の上で破綻なく動くこと
2. 同一の水槽世界（`space Aquarium` と魚・水草の法則）が、`Keeper` の宣言の違い（入力点と介入の有無）だけで観測専用（アクアドーム）にもゲームにもなること

であり、**観測点構文や入力点構文が言語本体に実装されたことではない**。

### 1.1 模型化の対応表

| 設計概念 | 本プログラムでの模型化（現行 v4 構文） | 実体（ファイル・完全名） | 役割と規律 |
|---|---|---|---|
| **アバター** | 水槽 `space` の内側に置かれた `shape` | `Aquarium.Keeper`（`aquarium.topology`） | プレイヤーが世界と接する唯一の窓口として位置づけた `shape` |
| **入力点** | `Keeper` 内に宣言された `unknown` | `Aquarium.Keeper.decision`（`unknown decision`） | 日次判断の源が世界の外（プレイヤー／ドライバ）にあることを宣言。`check` / `verify` / `ir` で常に未解決として列挙される |
| **介入** | ドライバが1日に1回、`Keeper` のどの介入 `mapping` を呼ぶかを外から選択 | `Aquarium.Keeper.feed` / `change_water` / `do_nothing` | 選択そのものは言語外（`driver.py` の単純方針）で決まり、選択された mapping が `decision` を通過して所有コンテナの遷移を呼ぶ |
| **観測点** | `Keeper` の観測 `mapping` が返す状態の眺め | `Aquarium.Keeper.observe` | `Aquarium.env_view`・`Fish1..3.status`・`Plant.status` のみを完全名経由で呼び、`TOKEN(Keeper: ...)` を返す。状態を変更しない |
| **外側の描画・判断** | `programs/aquarium/driver.py` | `parse_observation`, `choose_keeper_action`, `format_observation_line` | 観測結果文字列だけを受け取って表示・判断し、世界の内部状態（`WorldState` の生 `Pair` や `Interpreter.runtime_state`）を直接書き換えない |

---

## 2. 世界の設計と設計判断

### 2.1 コンテナ構成と所有権（v4 規則準拠）
- **`space Aquarium`**（最外コンテナ1つ、530行 / AST 917ノード / IR 520ノード）
  - 所有 `properties`: `initial_day = "0"`, `initial_water = "10"`, `water_min = 3`、`invariant initial_water > 2`, `invariant water_min > 0`
  - 所有 `mapping`: 離散遷移テーブル（`inc_day`, `inc_to_10`, `dec_by_2`, `dec_by_4`, `inc_by_4`, `apply_plant_bonus`, `refresh_water`, `water_survivable`, `hunger_survivable`, `combine_alive`）、水質不変条件検査 `verify_water_quality`、観測補助 `env_view`、初期化 `init_world`、日次更新 `tick_day`、固定介入列デモ `main`
- **`shape` 3種（計5個体）**:
  1. **魚（3個体）**: `Aquarium.Fish1`（`NeonTetra`, 初期空腹 `1`）、`Aquarium.Fish2`（`Guppy`, 初期空腹 `2`）、`Aquarium.Fish3`（`Platy`, 初期空腹 `1`）
     - 各個体が `species`, `initial_hunger`, `initial_alive`, `water_min = 3`, `max_hunger = 10` と `invariant initial_hunger < 10`, `invariant water_min > 0` を所有し、`init_state` / `tick` / `eat` / `status` を持つ。
  2. **水草**: `Aquarium.Plant`（`Anubias`, 初期成長 `1`, 浄化閾値 `purify_threshold = 4`, `invariant initial_growth > 0`, `invariant purify_threshold > 0`）
     - `init_state` / `grow` / `purify_bonus` / `status` を所有。
  3. **飼育員（アバター）**: `Aquarium.Keeper`（`role = "Keeper"`, `unknown decision`, `observe`, `feed`, `change_water`, `do_nothing`）

すべての `properties` は所有コンテナに置き、その読み取りは所有者の `mapping` のみが行う（`Keeper` から `Aquarium.Fish1.species` を直接参照する負例が `check` / `verify` / `c` すべてで `Access Error` となることを `tests/test_aquarium.py` で確認済み）。
一方で現行 v4 文法には `properties` の書き換え構文が存在しないため（`grammar-spec.md` §8.1）、初期値・種名・閾値は所有コンテナの `properties` に置き、日次変化する状態は第5公理の正本である `path` を流れる値（`cv`、ネストした積型 `WorldState`）として所有者の `mapping` を経由して更新する設計とした。

### 2.2 離散進行と数値設計（1日=1ターン、20日分）
- **水質（`0..10`、初期 `10`）**:
  - 毎日の自然悪化: `-2`（魚3匹の排泄）
  - 水草の浄化効果: 毎日 `growth` が `+1`（上限 `10`）進み、`growth >= 4`（3日目以降）で毎日 `+1` の水質改善をもたらす（初期2日間は根付き前で `+0`、3日目以降は正味 `-1`/日）
  - 水質下限: `water_min = 3`（すなわち `wq > 2` が安全、`wq <= 2` が致死）
- **魚3匹の空腹（`0..10`、初期 `1, 2, 1`）**:
  - 毎日 `+1`（上限 `10`）。`hunger == 10` で餓死、`wq <= 2` で水質悪化死。すでに `dead` の個体は状態が凍結される。
- **飼育員の介入（1日最大1回、3択）**:
  - `change_water`: 水質を `+4`（上限 `10`）
  - `feed`: 生存している魚3匹の空腹を `-4`（下限 `0`）
  - `do_nothing`: 変化なし
- **ゲーム運行の外部方針**（`driver.py` の `choose_keeper_action`、観測結果のみを参照）:
  - `water <= 5` なら `change_water`
  - そうでなく `max_hunger >= 5` なら `feed`
  - それ以外は `do_nothing`

### 2.3 `invariant` 設計の判断理由
仕様の選択肢「水質が下限以下になった魚は死ぬ」と「水質そのものに下限 `invariant` を置き違反として検出する」について、本実装では**両方を組み合わせて分離配置**した。

- **理由**: `tick_day` の内部に直接 `invariant wq > 2` を置くと、6日目に水質が `2` になった瞬間にランタイムが即座に異常終了してしまい、「水質悪化によって魚が死んだ状態を `Keeper.observe` を通して観測する」ことができなくなる。
- **採った構成**:
  1. `Fish1..3.tick` で `wq <= 2` 時に生存状態を `"alive" -> "dead"` へ遷移させ、アクアドーム運行で死んだ魚を `Keeper.observe` 経由で観測可能にした。
  2. 同時に `Aquarium.verify_water_quality(wq)` に `invariant wq > 2` を宣言し、毎ターンの水質検査（および単体実行・C99 検証）で TOPOS-Ξ ランタイム自身の `[Invariant] Violation: wq > 2` として検出できるようにした。
  3. 各コンテナの `properties` にも初期値整合 `invariant`（`initial_water > 2`, `water_min > 0`, `initial_hunger < 10`, `initial_growth > 0`, `purify_threshold > 0`）を置いた。

---

## 3. 実測結果（自己検証の全記録）

### 3.1 静的解析・検証・IR（合格条件 1）

| コマンド | 終了コード | 実測出力要約 |
|---|---:|---|
| `python3 topos.py check programs/aquarium/*.topology` | **0** | `[Unresolved]` 4件列挙後に `[SUCCESS] Semantic Analysis Complete.` |
| `python3 topos.py verify programs/aquarium/aquarium.topology` | **0** | `[Verify][Unresolved]` 4件列挙後に `[Verify] OK` |
| `python3 topos.py ir programs/aquarium/aquarium.topology` | **0** | `unresolved` 計4件（すべて `declared: true`、`Aquarium.Keeper.decision`）、未宣言 `undeclared` は **0件** |

列挙された未解決項目（実測行・列番号そのまま）:
- `unknown_decl`: `Aquarium.Keeper.decision` at `408:9`
- `unknown_usage`: `Aquarium.Keeper.decision` (step `decision`) in `Aquarium.Keeper.feed` at `437:17`
- `unknown_usage`: `Aquarium.Keeper.decision` (step `decision`) in `Aquarium.Keeper.change_water` at `452:17`
- `unknown_usage`: `Aquarium.Keeper.decision` (step `decision`) in `Aquarium.Keeper.do_nothing` at `459:26`

### 3.2 2つの運行の実測結果（合格条件 2・3）

`python3 programs/aquarium/driver.py` の実測出力（全文は `programs/aquarium/expected_runs.txt` に保存済み）:

#### 運行1: 観測専用（アクアドーム／入力点を閉じた運行）
- **結末**: **6日目**に水質が `2`（`<= 2`）まで悪化し、3匹全員（`NeonTetra`, `Guppy`, `Platy`）が死亡。
  - 6日目の観測値: `Day 6 | act=(none) | water= 2 | plant= 7 | NeonTetra(h=7,DEAD) Guppy(h=8,DEAD) Platy(h=7,DEAD) | inv=VIOLATION(wq<=2)`
  - 6日目時点の空腹は `7, 8, 7`（餓死閾値 `10` 未満）であり、**水質悪化による死亡**であることが確認できる。
  - 同日、`Aquarium.verify_water_quality("2")` が `RuntimeError: [Invariant] Violation: wq > 2 at 189:13` を送出。
  - なお、水草（`Anubias`）が3日目（`plant=4`）から浄化 `+1`/日 を発揮したことで、水質推移は `10 -> 8 -> 6 -> 5 -> 4 -> 3 -> 2` となり、水草なしの場合（4日目死）より2日延命している。
- **観測純粋性の検証**: 全21回（Day 0〜20）の `Aquarium.Keeper.observe` 前後で `WorldState` (`cv`) と `Interpreter.runtime_state` の完全一致を確認（`observe_pure=21/21`）。

#### 運行2: ゲーム（飼育員の判断を外から毎日与える運行）
- **結末**: **20日間、3匹全員が生存**（`all_survived=True`, `first_death_day=None`, `first_invariant_violation_day=None`）。
  - 介入履歴（1日1回、3択すべてを使用）:
    - `change_water`: 4, 8, 12, 16, 20日目（計5回）
    - `feed`: 5, 9, 13, 17日目（計4回）
    - `do_nothing`: 1, 2, 3, 6, 7, 10, 11, 14, 15, 18, 19日目（計11回）
  - 水質は全期間 `5..10`、空腹は `1..6`、水草は `1 -> 10` まで成長。
  - 20日目の観測値: `Day 20 | act=change_water | water= 8 | plant=10 | NeonTetra(h=5,ALIVE) Guppy(h=6,ALIVE) Platy(h=5,ALIVE) | inv=OK`
- **観測純粋性の検証**: 全21回（Day 0〜20）の `Aquarium.Keeper.observe` 前後で状態同一を確認（`observe_pure=21/21`）。

#### 同一世界の宣言切替検証（観測専用 vs ゲーム）
- `tests/test_aquarium.py::test_same_world_declaration_switch_aquadome_vs_game` にて、`aquarium.topology` から `Keeper` の `unknown decision` と介入3 mapping のみを除いた変種を生成し検証した:
  - `check` / `verify` 通過、IR 未解決件数は **0件**（`[]`）。
  - 6日目に `TOKEN(Water: 2)` と3匹の `dead` を `Keeper.observe` 経由で観測。
  - C99 生成・コンパイル・Python/C バイト一致も通過。

### 3.3 Python / C99 トレース一致の実測結果（納品物 3）

`aquarium.topology` の全構文は現行 C99 トランスパイラ（`src/codegen.py` + `src/runtime/topos_runtime.h`）で変換可能であり、決定論的な固定介入列について以下の通り完全一致を確認した。

| 検証対象 | `topos.py c` + `gcc -std=c99 -Wall -Wextra -pedantic` | 実行結果（Python vs C99） |
|---|---|---|
| `programs/aquarium/aquarium.topology`（固定5日介入列: `do_nothing`×3 → `change_water` → `feed`） | 生成 exit 0 / コンパイル exit 0（警告 **0件**） | 両方 exit 0 / ランタイムトレース **31,810 bytes バイト単位完全一致** |
| 固定20日ゲーム列（運行2の20日介入列を `main()` へ展開した変種） | 生成 exit 0 / コンパイル exit 0（警告 **0件**） | 両方 exit 0 / 20日目全個体生存 / **110,091 bytes バイト単位完全一致** |
| 6日目アクアドーム `invariant` 違反変種（`verify_water_quality` 呼出） | 生成 exit 0 / コンパイル exit 0（警告 **0件**） | Python・C99 とも非0終了 / `[Invariant] Violation: wq > 2` 一致 |

※ 対話的な1ターンごとの外部判断ループ自体は TOPOS-Ξ 単体の言語機能では書けないため（§4 #8）、Python/C 一致検証の対象は「固定した介入列」である。

### 3.4 新規テストおよび既存回帰テスト全本の実測結果（合格条件 4）

| テストファイル | 終了コード | 実測要約 |
|---|---:|---|
| `tests/test_aquarium.py`（新規） | **0** | `check/verify/ir(unknown=4,undeclared=0) OK, aquadome(death=Day 6, inv=Day 6, pure=21/21) OK, game(20d all survived, pure=21/21) OK, declaration-switch(0 unresolved) OK, ownership-isolation OK, expected_runs OK, C parity OK (5-day 31810 bytes, 20-day 110091 bytes exact), Day-6 C invariant halt OK` |
| `tests/test_c_stage4.py` | **0** | `generated 11/11, compiled 11/11, matched 11/11, recursion depth guard OK; rejected invalid 6/6` |
| `tests/test_examples.py` | **0** | `check: 17/17 as expected`, `run: 11/11 exit 0` |
| `tests/test_fragment_audit.py` | **0** | `6/6 cases passed` |
| `tests/test_grammar_coverage.py` | **0** | `grammar coverage: OK (diff zero)` |
| `tests/test_invariant_stage5.py` | **0** | `parse/AST(278) OK, check OK, verify examples 17/17 + static detect 2/2, Interpreter pass 4/4 + detect 3/3, C pass 4/4, C detect 3/3` |
| `tests/test_ir_stage3.py` | **0** | `examples IR+JSON 17/17 (222 IR nodes), roundtrip 17/17, CRPG unresolved 4/4, CLI ir OK` |
| `tests/test_names_v4.py` | **0** | `7/7 cases passed` |
| `tests/test_parser_stage2.py` | **0** | `examples 17/17 positions+JSON (278 nodes), broken 10/10 positioned SyntaxError` |
| `tests/test_shape_v4.py` | **0** | `7/7 cases passed` |
| `tests/test_token_block.py` | **0** | `parse/IR/unresolved(0/0/0) OK, normal/double_entry/invariant_break/non-vacuity 3/3/C parity(1512 bytes) OK` |
| `tests/test_unknown_v4.py` | **0** | `7/7 cases passed` |
| `tests/test_v4_samples.py` | **0** | `3/3 cases passed` |

既存テスト 12/12 本が無変更で通過、新規テスト `tests/test_aquarium.py` も全ケース通過。

---

## 4. 構文として不足している点（模型化で無理をした箇所の正直な列挙）

本プログラムを現行 v4 構文で記述・運行して実際に突き当たった不足・無理を、包み隠さず列挙する。

1. **観測点の非破壊性（純粋性・read-only）を構文・型で強制できない**
   - `Aquarium.Keeper.observe` が状態を変えないことは、実装規律とドライバ側の前後スナップショット比較（`observe_pure=21/21`）で後追い確認しているだけで、言語の静的検査が保証しているわけではない。
2. **入力点（`unknown`）が外部からの値を受け取る口にならない**
   - 第8公理の `unknown decision` は `path` 上で値をそのまま通過させる宣言に過ぎず、外から `"feed"` / `"change_water"` / `"do_nothing"` のような値を受け取って `match` で分岐する入力チャネルにはならない。そのため「どの介入 mapping を呼ぶか」のディスパッチをドライバ側（Python）へ追い出す無理をした。設計メモの「外からの入力は入力点からだけ入り、`path` を流れる値として扱われる」は言語内では未実現である。
3. **アバター経由のアクセス限定（境界強制）が構文にない**
   - `driver.py` は規律として `Keeper.observe` と `Keeper.{feed, change_water, do_nothing}` のみを使うが、言語自体は外部（ドライバや `main`）が `Keeper` を迂回して `Aquarium.refresh_water` や `Fish1.eat` を直接呼ぶことを禁じられない（細部の決定1「境界専用構文を設けない」とのトレードオフでもある）。
4. **所有コンテナの `properties` 書き換え構文の不在（`grammar-spec.md` §8.1）**
   - 「状態はすべて所有コンテナの `properties` に置き、読み書きは所有者の mapping だけが行う」に対して、「読み」はできるが「書き」の構文がない。その結果、初期値・種名・閾値だけを `properties` に置き、日次変化する状態全体は巨大な積型 `WorldState` として `path` の `cv` を引き回す必要があった。これにより `Keeper` や `Aquarium.tick_day` が全個体の状態タプル構造を知らざるを得なくなり、コンテナごとのカプセル化が弱まっている。
5. **型別名（type alias）と名前付きレコード型の不在**
   - `WorldState` の型 `(String * (String * String)) * ((String * String) * ((String * String) * (String * String)))` を複数 mapping の引数・ローカルプロパティに毎回展開して手書きする羽目になり、分解も `fst(snd(fst(w5)))` のような位置依存アクセスに頼った。
6. **式レベルの算術演算・比較演算の不在と `match` の文字列比較**
   - `+` / `-` や `<=` / `>=` の中置式がないため、`inc_day`（0..20）・`inc_to_10`・`dec_by_2`・`dec_by_4`・`inc_by_4`・`water_survivable` をすべて `match` の文字列ルックアップ表で手書きした。また `Number` は実行時に `"10.0"` のように小数付き文字列になるため、`match` で素直に扱うために離散数値を `String`（`"10"` 等）として引き回す工夫を要した（`invariant wq > 2` 側は数値文字列を float 強制できるため両立できたが、型としては不自然）。
7. **`shape` のテンプレート／複数個体インスタンス化構文の不在**
   - 魚3匹（`Fish1`, `Fish2`, `Fish3`）は種名と初期空腹だけが異なる同型構造だが、テンプレートやインスタンス化構文がないため `shape` 定義を3回複製した（純粋な数値テーブルだけは `Aquarium` に寄せて重複を抑えた）。
8. **ターン制の外部駆動ループ・継続プロトコルの不在**
   - TOPOS-Ξ プログラムは単発の `main()` 実行で完結するため、「観測を返す → 外の入力を待つ → 次ターンへ進む」という反復プロトコルを言語内で記述できない。20日運行は Python ドライバが `Interpreter.execute_MappingDef` を1ターンずつ外部駆動して実現し、C99 での実行・一致確認は固定介入列を `main()` に展開した形でのみ行えた。
9. **単一引数 mapping の `verify_ir` `input_type` 推論と stdlib `token` の干渉**
   - `Fish1..3.status(state: String * String)` や `Keeper.observe(world: ...)` の `path` に直接 `token(...)` を書くと、`verify_ir` が単一引数型をカーソル初期型として stdlib `token`（`String -> LexedToken`）と照合し `Composition Error` を報告する。本実装では `view: String = token(...)` をローカル `properties` に置いて `path { view }` と書くことで回避した。

---

## 5. 未決事項（観測点・入力点の昇格判断に向けた論点）

1. **観測点の構文化（裁定6B の判断材料）**: `observe` のような読み取り専用 mapping に「状態不変（pure / read-only）」を静的検査する注釈や構文を拡張から核へ昇格させるか。今回の模型化では、規律自体は破綻なく運用できたが、言語による保証がない点が最大の弱点として露呈した。
2. **入力点と `unknown` の関係**: 第8公理の `unknown`（値素通り・未解決列挙）を拡張して「外部から型付き値を受け取り `cv` として流す入力点（例: `input decision: Action`）」を導入するか、`unknown` とは別構文にするか。また、固定入力列を流し込んで C99 バイナリでもリプレイ・トレース一致検証できる標準実行規約をどう定義するか。
3. **所有コンテナ `properties` の更新とカプセル化（`grammar-spec.md` §8.1 連動）**: 状態を所有コンテナの `properties` に閉じ込めたまま日次更新できれば、`WorldState` の巨大タプル引き回し（§4 #4・#5）が解消され、アバター経由の設計がさらに自然になる。
4. **アバター境界の強制と細部の決定1の折り合い**: 「境界専用構文を設けない」（細部の決定1）を維持しつつ、外部ドライバ／プレイヤーからの入口をアバター `shape` に限定する規律をどこまで言語側で支援するか。
5. **同種 `shape` の複数個体記述**: 魚3匹のような複数個体を重複なく書くための `shape` インスタンス化／パラメータ化を将来拡張に入れるか。
