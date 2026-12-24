# TOPOS-Ξ 段5b「生物シミュレーション」実装注記（BIOSIM_NOTES）

- **作成日**: 2026-12-24
- **位置づけ**: ロードマップ段5b（段5a `79aceff` の `instances_of` / `for_each` / `spawn` 初期引数の上で作る実プログラム）。言語処理系（`src/`）および既存資産は無変更。
- **成果物構成**:
  - `programs/biosim/biosim.topology` — 閉鎖水槽生態系 `space BioTank`、動的生成種 `dynamic shape Organism`、境界観測者 `boundary shape Keeper`
  - `programs/biosim/driver.py` — TOPOS-Ξ 解釈系ドライバ（初期投入 1 回 + 自律日次進行 22 日、全観測の純粋性検証・live 個体実態照合・完全名トレース収集）
  - `programs/biosim/expected_runs.txt` — 固定した期待運行記録
  - `tests/test_biosim.py` — 合格条件全項目の自動検証テスト（6 ケース）

---

## 1. 構造と設計方針（固定スロット・生存フラグ禁止）

- **動的生成種 `BioTank.Organism`**:
  - 各個体は独立した `trait`（離散形質: `"fast"` / `"steady"` / `"hardy"`）、`age`、`energy`、`generation`、`stage`（`"juvenile"` / `"mature"` / `"senescent"`）を所有する。
  - **固定スロット（`slot1`〜`slotN` や `Ref<Organism>` プロパティ）は 0 個**、**生存フラグ（`alive` 等）も 0 個**。死んだ個体は即座に `despawn(org)` で世界から消滅させる。
  - **テキスト側の個体数上限は設けない**。全個体操作は `for_each(instances_of(Organism), ...)`、密度判定は `count_of(Organism)`（`11` 以上はすべてワイルドカード `_` の過密帯で無上限処理）で行う。
- **境界形 `BioTank.Keeper`（固定観測者）**:
  - 入力点 `input command`（`BioTank.Keeper.command` へ脱糖）を経由する介入写像は **`seed()`（創始個体 2 体の初期投入）** と **`advance_day()`（1 日進める）** の 2 つだけである。
  - 観測写像 `observe mapping observe()`（および `observe_count()`・`observe_live()`）は `BioTank` の `boundary mapping` のみを通じて純粋に読み取る（静的検査 `check` / `verify` で `Purity Error` 不在を確認、実行時も全 24 観測で状態完全不変を確認）。

---

## 2. 局所規則の一覧

`BioTank.step_day()` は毎ステップ次の 6 段階の局所規則を順に適用するだけである（日数や特定個体を名指しする脚本は一切ない）。

| # | 規則（写像） | 入力（局所条件） | 規則の内容 |
|---|---|---|---|
| R1 | **時計更新** (`advance_clock`) | `day` | `day` を `+1` し、当日の観測用フロー計数（`day_births`, `day_sen_deaths`, `day_env_deaths`）を `"0"` に初期化する。 |
| R2 | **環境フィードバック** (`update_environment`, `next_food`, `next_water`) | `food`, `water`, `count_of(Organism)` | 現在の生存個体数 `pop = count_of(Organism)` に応じて水槽環境を更新する（負のフィードバック）。<br>- **餌 `food` (0..10)**: `pop <= 3` で `+2`、`4..6` で `-1`、`7..10` で `-2`、`11以上 (_)` で `-3`。<br>- **水質 `water` (0..10)**: `pop <= 2` で `+2`、`3..4` で `+1`、`5..6` で `-1`、`7..10` で `-2`、`11以上 (_)` で `-3`。 |
| R3 | **成長・成熟・老衰と形質別代謝** (`step_individuals` → `for_each(..., daily_life, lvl)`) | 個体の `(trait, age, energy)` と環境帯 `lvl = env_stress(food, water)` | 環境帯は `food` と `water` の厳しい側で分類（`>=6: rich`, `4..5: mild`, `2..3: poor`, `<=1: harsh`）。全生存個体が独立に歳を取り、段階とエネルギーを更新する。<br>- **`fast`（速繁殖・環境脆弱型）**: 成熟 `age 2..5`、老衰 `age >= 6`（寿命 6）。代謝: `rich +2`, `mild +1`, `poor -2`, `harsh -> 0`。<br>- **`steady`（中間型）**: 成熟 `age 2..7`、老衰 `age >= 8`（寿命 8）。代謝: `rich +2`, `mild +1`, `poor -1`, `harsh -2`。<br>- **`hardy`（耐環境・長寿型）**: 成熟 `age 3..9`、老衰 `age >= 10`（寿命 10）。代謝: `rich +1`, `mild +1`, `poor 0`, `harsh -1`。 |
| R4 | **二系統の死亡と即時消滅** (`cull_dead` → `for_each(..., cull_if_dead)`) | 個体の `(stage, energy)` | `stage == "senescent"` なら **寿命死（老衰）** として即 `despawn(org)`（`day_sen_deaths + 1`）。そうでなく `energy == "0"` なら **環境死（飢餓・水質悪化）** として即 `despawn(org)`（`day_env_deaths + 1`）。 |
| R5 | **条件付き繁殖・形質継承・決定的変異** (`breed_mature` → `for_each(..., try_reproduce)`) | `food`, `water`, 個体の `(stage, trait, energy, generation)`, 世界の `mut_phase` | 環境が繁殖可能（`food >= 3` かつ `water >= 4`）なとき、`stage == "mature"` かつ形質別エネルギー閾値（`fast >= 4`, `steady/hardy >= 5`）を満たす個体が繁殖する。<br>- 親は `spend_reproduction()` でエネルギー `-2` を消費。<br>- 出生位相 `mut_phase`（`0 -> 1 -> 2 -> 0` の周期、乱数不使用）が `0, 1` のときは **親の形質をそのまま継承**、`2`（3 出生に 1 回）のときは **決定的変異**（`fast -> steady -> hardy -> fast`）。<br>- `spawn(Organism, trait = child_tr, age = "0", energy = "3", generation = inc(gn), stage = "juvenile")` で新個体を生成。 |
| R6 | **国勢集計の更新** (`refresh_census` → `for_each(..., tally_individual)`) | `instances_of(Organism)` | 遷移末尾に `count_fast`, `count_steady`, `count_hardy`, `max_gen` を `"0"` に戻し、生存個体一覧を 1 回走査して再集計する。これにより `Keeper.observe()` は副作用 0 のまま正確な個体数と形質分布を返せる。 |

---

## 3. 「脚本でなく規則から出た」根拠（規則と局面の対応）

外部ドライバ（`programs/biosim/driver.py`）が行うのは **Day 0 の `Keeper.seed()` 1 回** と **Day 1〜22 の `Keeper.advance_day()` の単純反復** のみである。途中での給餌・間引き・手動生成・日数依存の分岐は一切存在しない。それにもかかわらず、上記局所規則 R1〜R6 の相互作用のみから次の 5 局面が自律的に現れた。

| 局面 | 日程 | 軌跡の動き | 生み出した局所規則の連鎖 |
|---|---|---|---|
| **1. 第 1 増加局面（r 選択的急増）** | Day 0→4 | `pop: 2 → 4 → 6 → 10 → 16`<br>`F: 2 → 11, S: 0 → 5, H: 0`<br>`maxG: 0 → 2` | 初期水槽は富栄養（`food=9, water=10`）。R3 により `fast` 創始 2 体が Day 1 で成熟（`age=2`）し `energy=5` に到達。R5 の低い繁殖閾値（`>=4`）で連鎖繁殖が起き、固定スロット上限なしに 16 個体まで急増。同時に R5 の 3 出生周期の決定的変異で `steady` が 5 体出現。 |
| **2. 第 1 減少局面（負のフィードバック崩壊 + 老衰死 + 自然淘汰）** | Day 5→7 | `pop: 16 → 14 → 2 → 1`<br>`food: 6 → 3 → 0 → 2`<br>`water: 7 → 4 → 1 → 3`<br>`F: 11 → 9 → 0, S: 5 → 2 → 1` | Day 5 で `pop=16`（R2 の過密帯 `>=11`）が `food -3, water -3` を引き起こし環境が `poor` へ急落。R3 でエネルギーが減少して繁殖が自然停止し、創始 2 体（`#1, #2`）が寿命 `age=6` に達して **老衰死（sen=2）**。Day 6 は `pop=14` が環境を `harsh (food=0, water=1)` へ落とし、R3 の環境脆弱性により残存 `fast` 9 体が全員 `energy=0` で **環境死**、衰弱 `steady` 3 体も死亡（計 `env=12`）。Day 7 でさらに `steady` 1 体が環境死し、耐えた `steady` 1 体（`#8`）のみが残る。 |
| **3. 環境回復と `hardy` 誕生・世代交代** | Day 8→12 | `pop: 1 → 2 → 1`<br>`food: 4 → 10, water: 5 → 10`<br>`S: 1 → 0, H: 0 → 1`<br>`maxG: 1 → 2` | `pop=1`（R2 の低密度帯 `<=2`）により水槽が自動浄化・餌回復（`+2/日`）。回復した環境で Day 10 に生存個体 `#8`（`steady`）が繁殖し、ちょうど `mut_phase=2` に当たって初の **`hardy` 個体 `#17`**（第 2 世代）が誕生。翌 Day 11 に親 `#8` が寿命 `age=8` で **老衰死（sen=1）** し、`hardy` 系統へ完全に世代交代。 |
| **4. 第 2 増加局面（`hardy` 中心の再拡大と 3 形質共存）** | Day 13→19 | `pop: 1 → 2 → 3 → 3 → 5 → 7 → 10 → 14`<br>`Day 19: F=5, S=1, H=8`<br>`maxG: 2 → 5` | `#17` は `hardy` のため成熟に 3 日（`age=3`）を要して Day 13 から繁殖開始。`hardy` を継承しつつ周期変異で `fast`・`steady` も再出現し、Day 18〜20 に 3 形質が共存、世代は **第 5 世代（`maxG=5`）** に到達。 |
| **5. 第 2 減少局面（再淘汰による `hardy` 優勢の確立）** | Day 20→22 | `pop: 14 → 13 → 8 → 7`<br>`food: 5 → 2 → 0 → 0`<br>`water: 5 → 2 → 0 → 0`<br>`F: 5 → 0, S: 1 → 0, H: 8 → 7` | `pop=14` が再び R2 の過密フィードバックを発動。Day 20 に `#17` が寿命 `age=10` で **老衰死（sen=1）**。Day 21 の `harsh (0, 0)` で `fast` 5 体が全員 **環境死（env=5）** する一方、R3 の耐環境性により `hardy` 7 体は全員生存。Day 22 に `steady` 1 体（`#26`）が環境死し、最終的には **初期の `fast` 100%（2 体）から末期の `hardy` 100%（7 体）** へ形質分布が明確に転換。 |

---

## 4. 実測した軌跡の全記録（22 日間運行）

`python3 programs/biosim/driver.py` の実測結果（`programs/biosim/expected_runs.txt` と完全一致、2 回連続実行でバイト単位一致）。

### 4.1 日ごとの個体数・環境・形質分布・出生／死亡・完全名トレース

| Day | 操作 | Food | Water | Pop | fast | steady | hardy | MaxGen | 出生 | 老衰死 | 環境死 | 生成・消滅イベント（完全名） |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | `(init)` | 9 | 10 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | (none) |
| 0 | `seed` | 9 | 10 | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | `+BioTank.Organism#1`, `+BioTank.Organism#2` |
| 1 | `advance_day` | 10 | 10 | 4 | 4 | 0 | 0 | 1 | 2 | 0 | 0 | `+BioTank.Organism#3`, `+BioTank.Organism#4` |
| 2 | `advance_day` | 9 | 10 | 6 | 5 | 1 | 0 | 1 | 2 | 0 | 0 | `+BioTank.Organism#5`, `+BioTank.Organism#6` |
| 3 | `advance_day` | 8 | 9 | 10 | 8 | 2 | 0 | 2 | 4 | 0 | 0 | `+BioTank.Organism#7`..`#10` |
| 4 | `advance_day` | 6 | 7 | 16 | 11 | 5 | 0 | 2 | 6 | 0 | 0 | `+BioTank.Organism#11`..`#16` |
| 5 | `advance_day` | 3 | 4 | 14 | 9 | 5 | 0 | 2 | 0 | 2 | 0 | `-BioTank.Organism#1`, `-BioTank.Organism#2` |
| 6 | `advance_day` | 0 | 1 | 2 | 0 | 2 | 0 | 1 | 0 | 0 | 12 | `-BioTank.Organism#3`, `#4`, `#6`, `#7`, `#9`..`#16` |
| 7 | `advance_day` | 2 | 3 | 1 | 0 | 1 | 0 | 1 | 0 | 0 | 1 | `-BioTank.Organism#5` |
| 8 | `advance_day` | 4 | 5 | 1 | 0 | 1 | 0 | 1 | 0 | 0 | 0 | (none) |
| 9 | `advance_day` | 6 | 7 | 1 | 0 | 1 | 0 | 1 | 0 | 0 | 0 | (none) |
| 10 | `advance_day` | 8 | 9 | 2 | 0 | 1 | 1 | 2 | 1 | 0 | 0 | `+BioTank.Organism#17` |
| 11 | `advance_day` | 10 | 10 | 1 | 0 | 0 | 1 | 2 | 0 | 1 | 0 | `-BioTank.Organism#8` |
| 12 | `advance_day` | 10 | 10 | 1 | 0 | 0 | 1 | 2 | 0 | 0 | 0 | (none) |
| 13 | `advance_day` | 10 | 10 | 2 | 0 | 0 | 2 | 3 | 1 | 0 | 0 | `+BioTank.Organism#18` |
| 14 | `advance_day` | 10 | 10 | 3 | 0 | 0 | 3 | 3 | 1 | 0 | 0 | `+BioTank.Organism#19` |
| 15 | `advance_day` | 10 | 10 | 3 | 0 | 0 | 3 | 3 | 0 | 0 | 0 | (none) |
| 16 | `advance_day` | 10 | 10 | 5 | 1 | 0 | 4 | 4 | 2 | 0 | 0 | `+BioTank.Organism#20`, `+BioTank.Organism#21` |
| 17 | `advance_day` | 9 | 9 | 7 | 2 | 0 | 5 | 4 | 2 | 0 | 0 | `+BioTank.Organism#22`, `+BioTank.Organism#23` |
| 18 | `advance_day` | 7 | 7 | 10 | 2 | 1 | 7 | 4 | 3 | 0 | 0 | `+BioTank.Organism#24`, `+BioTank.Organism#25`, `+BioTank.Organism#26` |
| 19 | `advance_day` | 5 | 5 | 14 | 5 | 1 | 8 | 5 | 4 | 0 | 0 | `+BioTank.Organism#27`..`#30` |
| 20 | `advance_day` | 2 | 2 | 13 | 5 | 1 | 7 | 5 | 0 | 1 | 0 | `-BioTank.Organism#17` |
| 21 | `advance_day` | 0 | 0 | 8 | 0 | 1 | 7 | 4 | 0 | 0 | 5 | `-BioTank.Organism#20`, `#23`, `#28`, `#29`, `#30` |
| 22 | `advance_day` | 0 | 0 | 7 | 0 | 0 | 7 | 4 | 0 | 0 | 1 | `-BioTank.Organism#26` |

### 4.2 集計・形質分布の初期と末期

| 指標 | 実測値 |
|---|---|
| 初期状態（Day 0 創始投入後） | `pop = 2`（`fast = 2 [100%]`, `steady = 0 [0%]`, `hardy = 0 [0%]`、`maxG = 0`） |
| 第 1 ピーク（Day 4） | `pop = 16`（`fast = 11`, `steady = 5`, `hardy = 0`、`maxG = 2`） |
| 第 1 谷（Day 7） | `pop = 1`（`fast = 0`, `steady = 1`, `hardy = 0`、`maxG = 1`） |
| 第 2 ピーク（Day 19） | `pop = 14`（`fast = 5`, `steady = 1`, `hardy = 8`、`maxG = 5`） |
| 末期状態（Day 22） | `pop = 7`（`fast = 0 [0%]`, `steady = 0 [0%]`, `hardy = 7 [100%]`、`maxG = 4`、到達最大世代 `5`） |
| 総生成数 (`[Spawn]`) | **30**（創始 2 + 繁殖出生 28、`BioTank.Organism#1` 〜 `#30`、連番単調・再利用なし） |
| 総消滅数 (`[Despawn]`) | **23**（寿命死 4［`fast` 2 + `steady` 1 + `hardy` 1］ + 環境死 19） |
| 最終生存個体 | **7**（`#18, #19, #21, #22, #24, #25, #27` — 全員 `hardy`） |
| 境界観測純粋性 | **24 / 24**（`runtime_state`, `live_instances`, `species_counters`, `despawned` 全観測で完全不変） |
| 観測形質分布と実態の一致 | **24 / 24**（全ステップで `Keeper.observe()` の値と実生存個体の集計が完全一致） |
| 決定性 | 同一運行 2 回実行（プロセス内・CLI とも）で出力バイト完全一致 |

---

## 5. 言語制約の実測所見（`src/` 無変更で確認した範囲と未整備事項）

今回の段 5b は `src/` に一切手を入れず、段 5a までの既存構文のみで全要件を満たした。一方で、実プログラムを書いて実測した結果、以下の 3 点が言語表現力上の境界として確認された（`DYNAMIC_NOTES.md` §7.4 の未決事項への実測回答）。

1. **純粋観測の中での動的集計（`filter` / `reduce` / `count_where` 相当の不在）**:
   - `for_each` は値を返さない副作用反復であり、`observe mapping` からは `:=` への到達が静的 `Purity Error` となるため、`Keeper.observe()` の内部で `instances_of(Organism)` を走査して形質ごとの件数をその場で集計する書き方はできない。
   - **採った設計**: 世界遷移の末尾（`seed_founders` および `step_day` の最後）に `refresh_census()` で `for_each(instances_of(Organism), tally_individual)` を実行して集計プロパティを最新化し、`Keeper.observe()` はそれらを純粋読み取りする形とした。これにより観測純粋性と実態一致（24/24）を両立できた。
2. **数値演算の不在と `Interpreter.max_depth = 10`**:
   - 加減算や大小比較は離散 `match` 表で表現した。当初 `max_gen` の比較 `gt_small(a, b)` を再帰で書いたところ、`for_each` や `match` 入れ子込みで呼び出し深さが 11 に達し `Interpreter.max_depth = 10`（`Recursion depth exceeded: 11`）に抵触したため、定数深さの非再帰 `match` 比較へ設計し直して解決した。
   - 個体群の生成・消滅・反復・環境フィードバック（`count_of(Organism)` の `_` 分岐）自体は個体数上限を一切持たないが、離散文字列カウンタ `inc_count` は `match` 列挙の都合上 `"0"`〜`"30"`（超過時は `"30+"` 飽和）で記述している（本運行の形質別実測最大値は `11`）。将来的に純粋な集計演算や整数加算が入れば、この離散表は不要になる。
3. **2 個体の対選択（有性交配）**:
   - `List<Ref<Species>>` には要素の索引参照や対生成（2 体の組合せ反復）が未定義のため、本シミュレーションでは「成熟した個体が環境条件と自己エネルギーを満たしたときに繁殖し、親形質を継承＋決定的変異周期で変異させる」局所規則（単親繁殖＋変異）を採用した。2 親の遺伝子組換えを記述するには、`List` からの対抽出や先頭・末尾分解などの列操作が将来拡張の候補となる。
