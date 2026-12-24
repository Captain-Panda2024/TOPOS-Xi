# TOPOS-Ξ 新看板・段2「第4のプログラム: 在庫・物流」実装注記（LOGISTICS_NOTES）

- **作成日**: 2026-12-24
- **位置づけ**: `ROADMAP-GENERALITY.md` 段2。水槽系（`aquarium` / `aquarium_dynamic` / `biosim` / `biosim_observer`）以外の業務領域「在庫・物流」において、現行の表面（状態の書き換え `:=`、境界宣言、動的生成 7 要素）が `src/` 無変更のままどこまで通用するかを実測する。
- **制約遵守**: 言語処理系（`src/`）および既存資産（`examples/`・既存 `programs/`・`samples-v4/`・既存テスト 20 本）への変更は **0 件**（新規ファイル追加のみ）。
- **成果物構成**:
  - `programs/logistics/logistics.topology` — 倉庫 `space Warehouse`、動的生成種 `dynamic shape Parcel`、境界受付係 `boundary shape Clerk`
  - `programs/logistics/driver.py` — 10 日間の日次運行ドライバ（全観測の純粋性検証・実生存個体との照合・`[Spawn]`/`[Despawn]`/`[Update]` 完全名トレース収集）
  - `programs/logistics/expected_runs.txt` — 固定した期待運行記録（ドライバ出力とバイト単位一致）
  - `programs/logistics/LOGISTICS_NOTES.md` — 本注記
  - `tests/test_logistics.py` — 合格条件全項目の自動検証テスト（6 ケース）

---

## 1. 使った表面の一覧

### 1.1 状態の書き換え（`STATE_NOTES.md`）

| 構文・機構 | `logistics.topology` での使用箇所と役割 |
|---|---|
| `prop := value_or_call`（`path` ステップ） | `Warehouse` の在庫・棚・集計・日次フロー（`day`, `stock_count`, `free_slots`, `shelf_pressure`, `count_*`, `expired_*`, `day_*`, `total_*`, `dispatch_done`）および `Parcel` の状態遷移（`status := "stored"`, `status := "shipped"`, `status := "delivered"`, `ttl := nt`）をすべて所有コンテナ自身の `mapping` 内 `path` ステップで更新。 |
| 所有限定（他コンテナ書換禁止） | `Warehouse` は `Parcel` のプロパティへ直接触れず `p.store()` / `p.ship()` / `p.mark_delivered()` / `p.tick_ttl()` を呼ぶ。`Clerk` も `Warehouse` のプロパティへ直接触れず `Warehouse` の `mapping` のみを呼ぶ。 |
| `invariant` 再検査 | `Warehouse` に `invariant stock_count < 6`・`invariant free_slots < 6`、`Parcel` に `invariant ttl < 10` を配置し、各 `mapping` 完了後の再検査で容量・期限の健全性を保証。 |

### 1.2 境界宣言（`BOUNDARY_NOTES.md`）

| 構文・機構 | `logistics.topology` での使用箇所と役割 |
|---|---|
| `boundary shape Clerk` | 倉庫世界の唯一の外部接点（受付係）。実行環境側の入口面制限により、`Warehouse.step_day` 等の内部写像への直接起動は実行時 `Entry Point Error` で拒否される。 |
| `boundary mapping` | `Warehouse` の `stock_count_view()`, `live_snapshot()`, `inventory_view()`、および **`dynamic shape Parcel` の `inspect()`** に付与。非境界コンテナからの呼び出しは静的 `Access Error` で禁止され、`Clerk` からのみ参照可能。 |
| `observe mapping` | `Clerk.observe()`, `Clerk.observe_count()`, `Clerk.observe_live()`, `Clerk.inspect_parcel(p)`。推移閉包に `:=` / `spawn` / `despawn` が無いことを静的検査（`check`/`verify`）で保証し、実行時も全観測（`21/21` + `61/61`）で状態完全不変を確認。 |
| `input <名前>` | `Clerk` に 3 つの入力点 `input order_decision`（注文を受けるか）、`input ship_decision`（どれを出荷するか）、`input day_trigger`（日次進行トリガ）を宣言。パーサ段で `UnknownDecl` へ脱糖され、`check`/`verify`/`ir` の全 3 経路で宣言 3 件＋使用 4 件＝計 7 件が第 8 公理の未知一覧に常時可視化される。 |

### 1.3 動的生成の表面 7 要素（`DYNAMIC_NOTES.md` §1・§7）

固定スロット（`slot1`〜`slotN`）および生存フラグ（`alive`）は **0 個** とし、段4・段5a で整備された動的生成の表面 7 要素をすべて実使用した。

| # | 要素 | `logistics.topology` での使用箇所と役割 |
|---:|---|---|
| 1 | `dynamic shape Parcel` | 荷物の種を `Warehouse` 内に宣言（プロパティ: `status`, `zone`, `ttl`、不変量 `ttl < 10`）。起動時個体数は `0`。 |
| 2 | `Ref<Parcel>` / `Ref<Warehouse.Parcel>` | 個別出荷 `Warehouse.dispatch_parcel(p: Ref<Parcel>)`、境界越しの参照受け渡し `Clerk.ship_parcel(p: Ref<Warehouse.Parcel>)` および個別観測 `Clerk.inspect_parcel(p: Ref<Warehouse.Parcel>)`、反復コールバック引数 `tally_parcel` / `deliver_if_shipped` / `try_ship_zone` で使用。 |
| 3 | `spawn(Parcel, prop = val, ...)` | `Warehouse.receive_order(z, d)` 内で空き棚確認後に `spawn(Parcel, status = "received", zone = z, ttl = d)` を実行。名前付き初期引数で宛先区分と初期期限を個体ごとに設定し、単調連番完全名 `Warehouse.Parcel#1`..`#12` を発行。 |
| 4 | `despawn(p)` | `Warehouse.deliver_if_shipped(p)` 内で `p.mark_delivered()`（`shipped -> delivered`）直後に `despawn(p)` を実行。配達完了個体を即座に消滅させ、消滅後参照は実行時 `Dead Reference Error` として検出される。 |
| 5 | `<ref>.<mapping>(...)` | 親 `Warehouse` からの状態遷移・読み取り（`p.ship()`, `p.mark_delivered()`, `p.get_status()`, `p.get_zone()`, `p.get_ttl()`）、および境界 `Clerk` からの `boundary mapping` 呼び出し（`p.inspect()`）。 |
| 6 | `count_of(Parcel)` | `Warehouse.receive_order` の満杯判定（`calc_free_slots(count_of(Parcel))`）、`sync_alert_and_shelf` の在庫数・空き棚同期、`stock_count_view`・`inventory_view` の純粋観測で使用。 |
| 7 | `List<Ref<Parcel>>` + `instances_of(Parcel)` + `for_each(...)` | 一覧観測 `live_snapshot()` / `Clerk.observe_live()`、全個体への日次配達完了（`deliver_if_shipped`）・期限減少（`tick_ttl`）・棚入れ（`store`）・集計（`tally_parcel`）、および追加引数付き反復 `for_each(instances_of(Parcel), try_ship_zone, target_zone)` で使用。 |

---

## 2. 一般性の評価（現行表面のまま通用した点と通用しなかった点）

### 2.1 現行の表面のまま通用した点

1. **業務エンティティの生成〜多段状態遷移〜消滅の表現**:
   - 「注文による動的生成 → 4 段階状態遷移（`received -> stored -> shipped -> delivered`）→ 配達完了での即時消滅」は、`dynamic shape`・`spawn` 初期引数・`:=` ステップ・`despawn`・`for_each(instances_of(...), ...)` の組み合わせで、固定スロットも生存フラグも使わずに素直に記述できた。
   - `[Spawn]` → `[Update] ...status: received -> stored` → `stored -> shipped` → `shipped -> delivered` → `[Despawn]` の全過程が世界発行の完全名 `Warehouse.Parcel#<seq>` 付きでそのままトレースに現れ、外部ドライバ・テストによる監査と高い親和性を示した。
2. **所有限定と境界形の分離モデル（水槽以外の業務領域への転用）**:
   - `space Warehouse`（ドメイン規則・容量制約・状態正本）と `boundary shape Clerk`（純粋観測と外部判断の入口）の分離は、倉庫・受付係の業務構造と極めて自然に噛み合った。
   - とくに **`dynamic shape Parcel` の `boundary mapping inspect()`** を通じて `Clerk.inspect_parcel(p: Ref<Warehouse.Parcel>)` から個別荷物を純粋観測し、その `Ref<Warehouse.Parcel>` を `Clerk.ship_parcel(p)` 経由で倉庫へ返して出荷する一連の往復は、参照型と境界規則の組み合わせが水槽以外でも実用に耐えることを示した。
   - 満杯時の受け入れ停止（`free_slots == "0"` で `spawn` を止め `day_rejected` を加算）も、外部判断の「辞退（`decline`）」と倉庫規則の「満杯拒否（`reject`）」を明確に分離して記述できた。
3. **決定性と消滅後参照の安全性**:
   - `instances_of(Parcel)` の連番昇順スナップショット性により、同一注文列・同一判断規則での再実行は完全決定的に一致し、配達済み参照の再利用も `Dead Reference Error` で確実に阻止できた。

### 2.2 通用しなかった点・書けなかったもの（既知の限界 vs 本領域で初めて出た限界）

#### (A) 水槽（`biosim` / `biosim_observer`）で既知の限界が再確認された点

1. **数値演算・値比較式の不在（`+`, `-`, `<`, `==` の欠如）と `Interpreter.max_depth = 10`**:
   - 加算（`inc_count`）・減算（`dec_small`）・空き棚計算（`calc_free_slots`）・宛先一致比較（`same_zone(a, b)`）をすべて離散 `match` 表で手書きする必要があった。とくに `same_zone` のような 2 値の等値比較すら定数リテラル `match` の 2 重入れ子になる。
2. **純粋観測内での動的集約（`map` / `filter` / `reduce` / `count_where`）の不在**:
   - `for_each` は値を返さない副作用反復であり、`observe mapping` 内で `:=` を使うと静的 `Purity Error` になるため、状態別個数・宛先別個数・期限切れ個数・警告を `Clerk.observe()` 内でオンザフライ集計することは書けなかった。
   - **採った代替設計**: `biosim` と同じく、すべての状態変更写像の末尾で `Warehouse.refresh_summary()` を呼び、集計キャッシュプロパティを更新しておくことで観測純粋性と実態一致（21/21）を両立させた。
3. **`List<Ref<Species>>` に対する索引アクセス・対選択の不在**:
   - `List` 内の先頭取り出しや 2 要素比較（例: 2 つの荷物の期限を比べるソート）は書けなかった。

#### (B) 在庫・物流の領域で**初めて顕在化した限界**（段4 の設計判断材料）

1. **条件付き単一選択・優先選択（`find_first` / `argmin` / `for_each` の早期打ち切り `break` の不在、および空参照 `none`・`Option<Ref<S>>`・`is_alive` の不在）**:
   - **なぜ水槽では出ず物流で出たか**: 水槽（`biosim`）では全個体一斉適用（全員成長・全員淘汰・全員繁殖）だけで済んだため、`for_each` の全件走査がそのまま適合した。一方、物流では「保管中の中から **1 件だけ** 選んで出荷する（宛先一致の先頭 1 件、あるいは期限最短 FEFO の 1 件）」という **単一選択・優先選択** が領域の中核操作になる。
   - **書けなかったこと**:
     - (i) `for_each` に `break`（早期打ち切り）や返り値が無いため、宛先一致の 1 件出荷（`dispatch_by_zone`）でも `Warehouse` に一時作業プロパティ `dispatch_done: String` を置き、1 件出荷したあとも残りの全個体を空回しする迂回が必要になった。
     - (ii) 「保管中で最も `ttl` が小さい 1 件（FEFO）を倉庫内部の規則だけで選んで `Ref<Parcel>` として保持・出荷する（`argmin`）」処理は、一時保持用の空参照リテラル（`none` / `Option<Ref<Parcel>>`）も生存判定（`is_alive(ref)`）も無いため、参照スロットを安全に初期化・クリアできず書けなかった。結果として FEFO の個別選定は、境界外のドライバ側で `Clerk.observe_live()` + `Clerk.inspect_parcel(p)` を読んで対象 `Ref<Warehouse.Parcel>` を選び `Clerk.ship_parcel(p)` へ渡す設計とした。
2. **入力点（`input`）と入力データの構文分離（`input` が値を運ばない通過マーカーに留まる点）**:
   - **なぜ水槽では出ず物流で出たか**: 水槽では外部介入が 0 引数の動詞選択（`feed()`, `change_water()`, `advance_day()`）で完結した。物流では「注文を受けるか（＋その注文の宛先区分・残り期限は何か）」「どの荷物を出荷するか（特定の `Ref<Parcel>` や宛先区分）」のように、外部判断が **判断値と業務パラメータを伴って入ってくる**。
   - **書けなかったこと**: 現行の `input order_decision` / `input ship_decision` は `UnknownDecl` へ脱糖される単なる未解決通過ステップであり、値を受け取ったり変数へ束縛する構文（例: `d := read(order_decision)` 等）を持たない。そのため「外部判断の宣言（`input`）」と「判断データ・業務入力の受け取り（`mapping` の仮引数 `decision, zone, ttl` や `p: Ref<Warehouse.Parcel>`）」が構文上分離したままになる。さらに境界静的検査 2 は「当該境界形のいずれか 1 つの `UnknownDecl` を通れば合格」と判定するため、`handle_order` が `order_decision` ではなく誤って `ship_decision` を通っても静的エラーにはならない。
3. **世界の自律的日次進行と境界入口面・入力点通過規則の緊張**:
   - **実測した摩擦**: 配達完了・期限減少・棚入れは倉庫内部の日次時計進行だが、`boundary shape Clerk` を置くと実行環境の入口面が `Clerk` 写像に限定され、さらに `Clerk` の書き込み写像はすべて `input` 通過を強制されるため、純粋な業務判断ではない日次進行（`Clerk.advance_day()`）のためにも 3 つ目の入力点 `input day_trigger` を設ける必要が生じた。
4. **構造化データ型（レコード）・汎用値リスト（`List<T>`）・消滅後履歴の不在**:
   - 物流の在庫ビューは 16 項目に及び、`token(tag, pair(a, pair(b, ...)))` の深い 2 分木でしか表現できずフィールド名参照も書けない。また `List<T>` は `List<Ref<Species>>` 専用のため、到着待ちの注文キューや配達完了済みの配送台帳（`despawn` 後のレコード一覧）を世界内部に保持できず、配達完了件数を `despawn` 直前に親コンテナの集計プロパティへ手動転記する構成に留まった。
5. **`Number` ローカルプロパティの `float` 強制と `count_of` 不変条件の構文制約（実装で実測した細部）**:
   - `live_n: Number = count_of(Parcel)` のように `count_of`（実行時 `int`）を `Number` ローカルプロパティへ一旦受けると、実行時型強制により `float`（例: `3.0`）になり `match(live_n)` の `"3"` パターンと不一致になる現象を実測した（`calc_free_slots(count_of(Parcel))` と直接渡すことで回避）。
   - また `Parser.parse_invariant()` が `IDENTIFIER '('` を述語形式（`monotonic(...)` 等）として先に分岐するため、`invariant count_of(Parcel) < 6` は比較不変条件として構文上書けず、同期プロパティに対する `invariant stock_count < 6` で代替した。

---

## 3. 実測した運行の数字（10 日間運行）

`python3 programs/logistics/driver.py` の実測結果（`programs/logistics/expected_runs.txt` とバイト単位完全一致、2 回連続実行で完全一致）。

### 3.1 日ごとの在庫・棚・状態別・警告・フロー・完全名トレース

倉庫容量: **`5` 棚**（`stock + free == 5`）。各日の注文は外部判断（`ttl <= 1` は辞退 `dec`、それ以外は受諾要求 → 満杯 `free == 0` 時は倉庫規則 `Warehouse.receive_order` が `spawn` を止めて `rej` 計上）を経て処理される。

| Day | 在庫数 | 空き棚 | 逼迫度 | 受付 (`R`) | 保管 (`St`) | 出荷 (`Sh`) | 宛先 (`N/S/E`) | 期限切れ警告 (`exp`) | 入荷 (`in`) | 満杯停止 (`rej`) | 外部辞退 (`dec`) | 出荷 (`shp`) | 配達完了 (`del`) | 生成・消滅イベント（完全名） |
|---:|---:|---:|---|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---|
| 0 | 0/5 | 5 | `open` | 0 | 0 | 0 | 0/0/0 | `OK` (0) | 0 | 0 | 0 | 0 | 0 | (none) |
| 1 | 3/5 | 2 | `open` | 3 | 0 | 0 | 1/1/1 | `OK` (0) | 3 | 0 | 0 | 0 | 0 | `+Parcel#1`, `+Parcel#2`, `+Parcel#3` |
| 2 | 5/5 | 0 | **`full`** | 2 | 2 | 1 | 2/1/2 | `OK` (0) | 2 | **1** | 0 | 1 | 0 | `+Parcel#4`, `+Parcel#5` |
| 3 | 5/5 | 0 | **`full`** | 1 | 2 | 2 | 2/1/2 | **`WARN` (1)** | 1 | **1** | 0 | 2 | 1 | `+Parcel#6`, `-Parcel#1` |
| 4 | 5/5 | 0 | **`full`** | 2 | 2 | 1 | 3/1/1 | **`WARN` (1)** | 2 | 0 | 0 | 1 | 2 | `+Parcel#7`, `+Parcel#8`, `-Parcel#2`, `-Parcel#3` |
| 5 | 5/5 | 0 | **`full`** | 1 | 2 | 2 | 3/1/1 | `OK` (0) | 1 | **2** | 0 | 2 | 1 | `+Parcel#9`, `-Parcel#5` |
| 6 | 4/5 | 1 | **`tight`** | 1 | 1 | 2 | 1/2/1 | **`WARN` (1)** | 1 | 0 | **1** | 2 | 2 | `+Parcel#10`, `-Parcel#4`, `-Parcel#6` |
| 7 | 3/5 | 2 | `open` | 1 | 1 | 1 | 1/1/1 | `OK` (0) | 1 | 0 | 0 | 1 | 2 | `+Parcel#11`, `-Parcel#7`, `-Parcel#8` |
| 8 | 3/5 | 2 | `open` | 1 | 0 | 2 | 1/1/1 | `OK` (0) | 1 | 0 | 0 | 2 | 1 | `+Parcel#12`, `-Parcel#9` |
| 9 | 1/5 | 4 | `open` | 0 | 0 | 1 | 0/0/1 | `OK` (0) | 0 | 0 | 0 | 1 | 2 | `-Parcel#10`, `-Parcel#11` |
| 10 | 0/5 | 5 | `open` | 0 | 0 | 0 | 0/0/0 | `OK` (0) | 0 | 0 | 0 | 0 | 1 | `-Parcel#12` |

*(注: 表中の `Parcel#k` はすべて実行トレース上 `Warehouse.Parcel#k` の完全名で出力される。)*

### 3.2 運行全体の集計と検証結果

| 指標 | 実測値 |
|---|---|
| 運行日数 | **10 日**（Day 0 初期在庫 `0` → ピーク在庫 `5`［Day 2–5］ → Day 10 最終在庫 `0`） |
| 総入荷数（`[Spawn]`） | **12**（`Warehouse.Parcel#1` 〜 `Warehouse.Parcel#12`、単調連番・再利用なし） |
| 総出荷数（`stored -> shipped`） | **12**（`Ref<Warehouse.Parcel>` 直接出荷 `8` 回 + 宛先規則出荷 `ship_by_zone` `4` 回） |
| 総配達完了数（`[Despawn]`） | **12**（全 12 個体が `[Spawn] -> received->stored -> stored->shipped -> shipped->delivered -> [Despawn]` の全過程をトレース上で完走） |
| 満杯による受け入れ停止回数（規則ブロック） | **4 回**（Day 2: 1 回、Day 3: 1 回、Day 5: 2 回 — いずれも `free_slots == 0`・`shelf_pressure == "full"`） |
| 外部判断による注文辞退回数（`order_decision = "decline"`） | **1 回**（Day 6、`ttl = "1"` の短期限注文を棚空きあり `free = 1 (tight)` の状態で辞退） |
| 期限切れ警告（`WARN`）出現日 | **3 日**（Day 3: `#2` 期限切れ、Day 4: `#5` 期限切れ、Day 6: `#8` 期限切れ；配達消滅後は `OK` へ復帰） |
| 棚逼迫度の出現 | `open`・`tight`・`full` の全 3 段階が観測に現れる |
| 観測の純粋性（`Clerk.observe`） | **21 / 21**（全観測前後で `runtime_state`・`live_instances`・`species_counters`・`despawned` が完全不変） |
| 個別観測の純粋性（`observe_live` + `inspect_parcel`） | **61 / 61**（全呼び出し前後で世界状態完全不変） |
| 観測ビューと実生存個体の整合性 | **21 / 21**（在庫・空き棚・状態別・宛先別・期限切れ・警告がすべて完全一致） |
| 決定性 | プロセス内・CLI とも 2 回連続実行でバイト単位完全一致、`expected_runs.txt` と完全一致 |
