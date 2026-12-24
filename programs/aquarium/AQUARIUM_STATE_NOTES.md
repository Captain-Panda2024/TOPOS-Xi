# TOPOS-Ξ 水槽書き直し注記（AQUARIUM_STATE_NOTES）

- **作成日**: 2026-12-23
- **対象ファイル**:
  - 書き直し本体: `programs/aquarium/aquarium_state.topology`
  - 書き直しドライバ: `programs/aquarium/driver_state.py`
  - 受け入れテスト: `tests/test_aquarium_state.py`
- **比較対象（無変更）**: `programs/aquarium/aquarium.topology`、`programs/aquarium/driver.py`、`programs/aquarium/expected_runs.txt`、`programs/aquarium/AQUARIUM_NOTES.md`
- **規範根拠**: Captain 裁定 1A・2A・3A、`docs/specs/language/STATE_NOTES.md`

---

## 1. 元の模型（`WorldState` 引き回し）との差分

元の水槽（`aquarium.topology` / `driver.py`）は、v4 実装段3時点でプロパティ書き換え構文が存在しなかったため、日次変化する全エンティティの状態を巨大なネスト積型 `WorldState`（`(String * (String * String)) * ((String * String) * ((String * String) * (String * String)))`）に詰めて `path` の作業値（`cv`）およびドライバ変数として引き回していた。

書き直し版（`aquarium_state.topology` / `driver_state.py`）では、裁定 1A・2A・3A に従い、**持続的な内部状態の正本を各所有コンテナの `properties` に移し、更新は所有者の直接 `mapping` の `:=` ステップのみで行う**構成へ全面的に改めた。

### 1.1 状態の置き場所の対照

| エンティティ | 元の模型（`aquarium.topology`） | 書き直し版（`aquarium_state.topology`） |
|---|---|---|
| **`space Aquarium`** | `properties` には `initial_day`・`initial_water`（初期定数のみ）。生きた `day`/`water` は `WorldState` の `fst(env)`・`fst(snd(env))` | `properties` に生きた `day: String = "0"`・`water: String = "10"` を保持。`refresh_water()`・`advance_water()`・`tick_day()` が `:=` で更新 |
| **`shape Fish1..3`** | `properties` には `initial_hunger`・`initial_alive` のみ。生きた状態は `state: String * String` 引数で毎回受け取り、`pair(nh, na)` を返却 | `properties` に生きた `hunger`・`alive` を直接所有（`invariant hunger < 11`・`invariant water_min > 0` を各個体が保持）。`tick(wq)`・`eat()` が `hunger := nh`・`alive := na` で自己更新 |
| **`shape Plant`** | `properties` には `initial_growth` のみ。`grow(g)`・`purify_bonus(g)`・`status(g)` が毎回 `g` を引数で受取 | `properties` に生きた `growth: String = "1"` を直接所有（`invariant growth > 0`）。`grow()` が `growth := ng` で更新し、`purify_bonus()`・`status()` は引数なしで自プロパティを参照 |
| **`shape Keeper`** | `observe(world)`・`feed(world)`・`change_water(world)`・`do_nothing(world)` が全エンティティの `WorldState` 構造を分解・再構成 | 全4 mapping が**引数ゼロ**。`observe()` は各所有者の読取 mapping を呼ぶだけ、`feed()`・`change_water()` は `decision` 通過後に各所有者の更新 mapping を呼ぶだけ |
| **水質不変量検査** | `verify_water_quality(wq: String)` に外から `wq` を渡して `invariant wq > 2` | `verify_water_quality()` が引数なしで生きた `Aquarium.water` を直接検査（`invariant water > 2`） |
| **ドライバ** | `driver.py` が `world_state = init_world()` を保持し、毎ターン全 mapping へ渡し直す | `driver_state.py` は `world_state` を一切持たない。`Keeper.observe()`・`Keeper.<act>()`・`tick_day()`・`verify_water_quality()` を引数ゼロで駆動するのみ |

### 1.2 定量比較（実測値）

| 指標 | 元（`aquarium.topology`） | 書き直し（`aquarium_state.topology`） | 差分 |
|---|---:|---:|---:|
| 行数 | 530 行 | 506 行 | -24 行（-4.5%） |
| バイト数 | 17,971 bytes | 14,995 bytes | -2,976 bytes（-16.6%） |
| AST ノード数 | 917 | 431 | **-486（-53.0%）** |
| IR ノード数 | 521 | 389 | **-132（-25.3%）** |
| `mapping` 定義数 | 37 | 32 | -5（`init_world`・各 `init_state`・`Plant.emit` 消滅） |
| `WorldState` 巨大積型の記述回数 | 11 回 | **0 回** | **-100%** |
| `pair(...)` 呼び出し（AST） | 36 回 | 8 回 | **-28 回（-77.8%）**（残8回は観測ビュー組立のみ） |
| `fst(...)` 呼び出し（AST） | 24 回 | **0 回** | **-100%** |
| `snd(...)` 呼び出し（AST） | 29 回 | **0 回** | **-100%** |
| `PropertyUpdate`（`:=`）数 | 0 回 | 13 回 | +13 回 |
| ドライバ行数 | 406 行（`driver.py`） | 395 行（`driver_state.py`） | -11 行 |
| C99 固定5日トレースサイズ | 31,810 bytes | 31,979 bytes | +169 bytes（`[Update]` 行増加分） |
| C99 固定20日ゲームトレースサイズ | 110,091 bytes | 116,092 bytes | +6,001 bytes（`[Update]` 行増加分） |

---

## 2. プロパティ更新で何がどう簡潔になったか（正直な評価）

### 2.1 明確に簡潔になり、設計が改善された点

1. **`WorldState` の巨大積型とタプル解体・再梱包が完全消滅した**
   - 元の模型で最も不自然だった `(String * (String * String)) * ((String * String) * ((String * String) * (String * String)))` の11回の手書き、`fst` 24回・`snd` 29回、状態更新用の `pair` 再構築 28回が**すべてゼロ**になった。AST ノード数は 917 → 431 と半減以下（-53.0%）である。
   - 初期化用の `init_world()`・`Fish1..3.init_state()`・`Plant.init_state()` も不要になり、各コンテナの `properties` 初期値宣言がそのまま世界の初期状態になった。
2. **カプセル化と所有権が「建前」ではなく実体になった**
   - 元の模型では `Keeper.change_water` や `Keeper.feed`、`Aquarium.tick_day` が全魚・水草の状態レイアウト（どの `fst`/`snd` 位置に何があるか）を知って組み直す必要があった。
   - 書き直し版では、`Keeper` も `Aquarium` も魚の内部プロパティ名（`hunger`/`alive`）や水草の内部プロパティ名（`growth`）を一切知らず、所有者の `mapping` を呼ぶだけになった。実際に `Keeper` から `Aquarium.Fish1.hunger := "0"` と直接書き換えようとすると、`check`・`verify`・`c` 全層で静的 `Access Error`、`ir` で `invalid_write` として拒否される（`tests/test_aquarium_state.py::test_ownership_write_isolation_in_aquarium` で実測確認）。
3. **`tick_day` と `main` がそのまま「世界の遷移手順」として読めるようになった**
   - 元の `main()` は `w0`〜`w5` の6個の中間タプル変数をローカル `properties` に並べて `fst(snd(fst(w5)))` で水質を抜き出す配線コードだった。
   - 書き直し版の `main()` と `tick_day()` は、`Aquarium.Keeper.change_water() -> tick_day()` や `day := next_d -> Aquarium.Plant.grow() -> advance_water() -> Aquarium.Fish1.tick(water) -> ...` と、**手順の連鎖そのものを `path` に直書き**できている（裁定 3A の「状態遷移の記録は `path`、持続状態は `properties`」が文字通り機能している）。
4. **ドライバから世界状態の複製管理が消えた**
   - `driver_state.py` は `world_state` 変数を保持せず、観測純粋性チェックも `Interpreter.runtime_state` のスナップショット前後比較一本で済む。

### 2.2 簡潔にならなかった点・正直に残っている課題

プロパティ更新の導入は `AQUARIUM_NOTES.md` §4 の不足9項目のうち **#4（書き換え構文の不在）と #5（巨大タプル引き回し）を完全に解消**したが、それ以外の項目はそのまま残っている。美化しすぎず記録する。

1. **総行数の削減は 530 → 506 行（-4.5%）にとどまった**
   - AST ノード数は半減したものの、ファイル行数の約半分を占める「算術・比較の代替 `match` テーブル（`inc_day`・`inc_to_10`・`dec_by_2`・`dec_by_4`・`inc_by_4` 等、約140行）」と「`Fish1`・`Fish2`・`Fish3` の同型定義の3回複製（約140行）」がそのまま残っているためである。
2. **中置算術・比較演算の不在と `String` による離散数値表現（旧 §4 #6）**
   - `match` が文字列比較であることと `+`/`-` の不在は変わらないため、`day`・`water`・`hunger`・`growth` は依然として `String`（`"10"` 等）として保持している。
   - また `Aquarium.Fish1..3` の `invariant hunger < 11` や `Aquarium.verify_water_quality()` の `invariant water > 2` は実行時の数値強制機能に支えられており、宣言型が `String` である不自然さは残る。
3. **`shape` テンプレート／複数個体インスタンス化の不在（旧 §4 #7）**
   - `Fish1`・`Fish2`・`Fish3` は `species` と初期 `hunger` だけが異なる同型 `shape` だが、依然として3回同じ `mapping` 群を手書き複製している。
4. **観測点の純粋性（read-only）の静的強制はまだない（旧 §4 #1）**
   - `Aquarium.Keeper.observe()` が `:=` を一切含まず、呼び先も読み取り専用であることを確認した上で、ドライバ側で前後スナップショット比較（`observe_pure=21/21`）を続けている。言語側で `observe` に書き換え禁止（pure）を静的強制する機能はまだない。
5. **入力点（`unknown decision`）と外部駆動ループの制約は不変（旧 §4 #2, #3, #8）**
   - `unknown decision` は依然として値通過の宣言であり、日次判断の選択自体は `driver_state.py`（または `main()` への固定展開）が担う。
6. **実行トレース長は `[Update]` 出力の分だけ増加した**
   - C99 固定20日トレースは 110,091 bytes → 116,092 bytes（+5.5%）へ増えた。これは「どのプロパティが何から何へ変わったか」を `[Update] <完全名>: <旧値> -> <新値>` として明示記録するようになった（要件4）ことによる正当な増加であり、トレースの可読性自体はタプル全体ダンプより大幅に向上している。

---

## 3. 実測結果（元の水槽との同一結末再現・検証記録）

### 3.1 静的解析・検証・IR

- `python3 topos.py check programs/aquarium/aquarium_state.topology`: **exit 0**（`[Unresolved]` 4件列挙後に `[SUCCESS] Semantic Analysis Complete.`）
- `python3 topos.py verify programs/aquarium/aquarium_state.topology`: **exit 0**（`[Verify][Unresolved]` 4件列挙後に `[Verify] OK`）
- `python3 topos.py ir programs/aquarium/aquarium_state.topology`: **exit 0**、`unresolved` 4件すべて `declared: true`（`Aquarium.Keeper.decision`: 宣言 `431:9`、使用 `feed` `451:17`・`change_water` `461:17`・`do_nothing` `469:17`）、未宣言・不正書き込みは **0件**。AST↔IR ラウンドトリップ一致。

### 3.2 2つの運行と元の `expected_runs.txt` との一致

- **運行1（アクアドーム／観測専用）**: **6日目**に `water = 2` まで低下し、3匹全員（`NeonTetra`, `Guppy`, `Platy`）が水質悪化で死亡（空腹は `7, 8, 7 < 10`）。同日 `Aquarium.verify_water_quality()` が `[Invariant] Violation: water > 2` を送出。`observe_pure = 21/21`。
- **運行2（ゲーム／観測に基づく単純方針）**: **20日間、3匹全員が生存**（`first_death_day = None`, `first_invariant_violation_day = None`、`change_water`/`feed`/`do_nothing` 全3択を使用、`observe_pure = 21/21`）。
- **元との完全一致**: `python3 programs/aquarium/driver_state.py` の全出力は、元の無変更 `programs/aquarium/expected_runs.txt` と**1文字の差もなく行単位で完全一致**する。

### 3.3 Python / C99 バイト一致・所有権・不変量停止

`python3 tests/test_aquarium_state.py` 実測結果:
- 固定5日介入列（`aquarium_state.topology`）: `gcc -std=c99 -Wall -Wextra -pedantic` 警告 0 件、Python/C99 ランタイムトレース **31,979 bytes バイト単位完全一致**（`[Update] Aquarium.day: 0 -> 1` 等を含む）。
- 固定20日ゲーム列: `gcc` 警告 0 件、20日目全個体生存、Python/C99 ランタイムトレース **116,092 bytes バイト単位完全一致**。
- 6日目アクアドーム不変量違反変種: Python・C99 ともに非0終了、`[Invariant] Violation: water > 2` 一致。
- 所有権書き込み隔離: `Keeper` からの `Aquarium.Fish1.hunger := "0"` は `check`/`verify`/`c` 全てで `Access Error`（rc=1）、`ir` で `invalid_write` 検出。
