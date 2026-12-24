# TOPOS-Ξ 段5c「観測者の成長」実装注記（OBSERVER_NOTES）

- **作成日**: 2026-12-24
- **位置づけ**: ロードマップ段5の最終部（段5c）。設計の出所は `OBSERVATION-DESIGN.md`「観測者の成長」（2026-12-23 Captain の発案）。
- **土台と非変更範囲**:
  - 舞台は段5b の閉鎖水槽生態系 `BioTank`（`programs/biosim/biosim.topology` をコピーして観測者 `boundary shape Keeper` を成長型へ差し替え）。
  - 元の `programs/biosim/`、言語処理系 `src/`、既存テスト全 19 本はいずれも **無変更**（新規ファイルの追加のみ）。
- **成果物構成**:
  - `programs/biosim_observer/biosim_observer.topology` — 成長する境界観測者 `boundary shape Keeper` を備えた `space BioTank`
  - `programs/biosim_observer/driver.py` — 通常 22 日運行・説明不能事象対照 10 日運行・同一世界状態制御プローブを実行し全観測の純粋性を検証するドライバ
  - `programs/biosim_observer/expected_runs.txt` — 固定した期待運行・プローブ記録
  - `programs/biosim_observer/OBSERVER_NOTES.md` — 本注記
  - `tests/test_observer_growth.py` — 合格条件全項目の自動検証テスト（6 ケース）

---

## 1. 中心の設計問題：記録ステップと入力点通過の区別（精密化の有無と理由）

### 1.1 本段の主線解釈（確定済み）

観測の純粋性は「観測写像（`observe mapping`）の推移閉包に書き換えが無いこと」である。したがって、観測者が記憶を持つためには、記憶の書き込みは必ず観測写像の**外のステップ**で行わなければならない。

一方で段3の静的規則では、境界形の非観測写像のうち書き換えへ到達するものは入力点（`input`）を必ず通るよう検査される。ここで、入力点通過の規則が本来縛るのは**境界形の外の世界を変える介入**である。観測者が**自分自身のプロパティ（＝内側の記憶）だけを書き換える記録ステップ**は世界の状態を一切変えず、観測者の内側の成長そのものであるため、概念上は入力点通過の対象外とすべきである。

### 1.2 段3検査への精密化の有無と理由

- **本段における `src/` 精密化の有無**: **未実施（`src/` は無変更）**。
- **理由（既存テストとの実測照合）**:
  - 段3の既存テスト `tests/test_boundary_v4.py`（`test_case3_intervention_input_point_traversal`, L600–L612）に、境界形 `Keeper` の非観測写像 `mapping sneak()` が **自己プロパティ `memo := 1` のみを書き換える** ケース `bypass_input_own_prop_write` が存在し、`check` / `verify` / `c` の全層で `Boundary Error` として拒否されることが明示的にアサートされている。
  - そのため、「書き換え対象が当該境界形自身のプロパティのみである書き込みを入力点通過判定から外す」精密化を `src/compiler.py` および `src/verify.py` へ入れると、既存テスト `tests/test_boundary_v4.py` が無変更では通過しなくなる。
  - 本段の厳守条件である **(1) 精密化を入れた場合も `tests/test_boundary_v4.py` が全て無変更で通過すること（拒否されていた違反が通るようになってはならない）**、**(2) 既存テスト全19本が無変更で通過すること**、**(3) 精密化以外で言語を広げず既存構文の組み合わせで設計し直すこと** をすべて満たすため、本段では `src/` を無変更に保ち、既存構文の組み合わせで記録ステップを構成した。

### 1.3 既存構文の組み合わせによる実現と「成長の閉鎖性」の担保

- `BioTank.Keeper` の世界遷移写像（`seed()`, `advance_day()`, `silent_blight()`）はいずれも `BioTank` 側の世界状態を変更するために入力点 `command` を通過し、世界遷移の完了後に `path` 後半で `Keeper` 自身のプライベート記憶プロパティを更新する。
- **入力点 `command` は世界介入のためだけにあり、観測者の焦点・記憶・問いを外から指示する経路は一切存在しない**:
  - `Keeper` の全観測写像（`observe`, `observe_memory`, `observe_count`, `observe_live`）はすべて **0 引数**。
  - `Keeper` の全状態更新写像（`seed`, `advance_day`, `silent_blight`）もすべて **0 引数**であり、焦点モードや記憶値を外から渡す仮引数が 1 つも無い。
  - 3 つの遷移はすべて**同一の閉じた内部規則**（`max_count`, `classify_delta`, `next_calm_streak`, `next_mystery_day`, `assess_mystery`）を `BioTank` の純粋な `boundary mapping` 読み取り結果に対して適用するだけである。`silent_blight()` 側に「問いを立てよ」という直接代入は無く、記憶と環境読み取りの比較だけから自律的に検出される。
  - `BioTank`（世界側）から `Keeper` の記憶プロパティを直接書き換える試みは静的 `Access Error`、観測写像内で自己プロパティを書き換える試みは静的 `Purity Error`、`command` を通らずに世界を書き換える試みは静的 `Boundary Error` としてすべて静的に拒否される（`tests/test_observer_growth.py` Case 5 で実測確認）。

---

## 2. 段階ごとの実現形（固定の眺め → 記憶 → 適応 → 問い）

| 段階 | 位置づけ | `biosim_observer.topology` での実現形 |
|---|---|---|
| **0. 固定の眺め**（段5b 基準） | `programs/biosim/` の `Keeper` | 毎回同じ `Census` 構造をそのまま返す（履歴なし）。 |
| **1. 記憶（Memory）** | 観測者自身のプライベート状態への日次蓄積 | `boundary shape Keeper` が `obs_steps`, `last_day`, `prev_pop`, `cur_pop`, `peak_pop`, `last_food`, `last_water`, `last_env`, `last_fast`, `last_steady`, `last_hardy`, `last_delta`, `calm_streak` を所有。観測写像の外（世界遷移後の記録ステップ）でのみ更新し、`observe mapping` の純粋性を 100% 維持。変化量分類は `classify_delta(prev_pop, cur_pop)`（`+3` 以上で `surge`、`-3` 以下で `crash`、それ以外は `steady`、初回は `init`）、複数日安定度は `calm_streak` で保持。 |
| **2. 適応（Adaptation）** | 蓄積した記憶と閉じた規則による眺めの自動切替 | `observe mapping observe()` 内で純粋補助写像 `choose_focus(last_delta, calm_streak, mystery_flag)` を呼び、返り値に応じて出力構造そのものを切り替える。<br>- **`summary`（平常時）**: `calm_streak >= 2` かつ異常なし → `Day`・`Pop`・`Memory` 要約のみを表示し、環境・形質分布・最大世代・出生死亡フローは省略。<br>- **`detailed`（急変・警戒時）**: `delta` が `surge` または `crash`、あるいは急変直後の警戒期間（`calm_streak <= 1`）→ `Env (Food/Water/Band)`・`Traits (fast/steady/hardy)`・`MaxGen`・`Flow (Births/SenDeaths/EnvDeaths)` まで展開。<br>- **`inquiry`（未説明事象検出後）**: 下記「問い」段階へ昇格。 |
| **3. 問い（Question）** | 説明不能事象の検出と宣言済み未知（第8公理）の掲示 | `boundary shape Keeper` に宣言済み未知 `unknown why_unexplained_drop` を持つ。内部規則 `assess_mystery(cur_flag, delta, env_band)` が「**環境が正常（`env == "rich"`：`food >= 6` かつ `water >= 6`）なのに個体数が急落（`delta == "crash"`：`prev - cur >= 3`）した**」事象を記憶から検出したときのみ `mystery_flag := "yes"`・`mystery_day := last_day` と記録する。以後 `observe()` は `inquiry` 分岐で `why_unexplained_drop` ステップを実際に通過し、`TOKEN(Question: (TOKEN(Unknown: why_unexplained_drop), TOKEN(DetectedDay: ...)))` を眺めに掲げ続ける。`BioTank.Keeper.why_unexplained_drop` は `check`・`verify`・`ir` の全 3 経路で宣言済み未知（宣言 1 件＋`observe` 内使用 1 件）として常時可視化される。 |

---

## 3. 実測した眺めの変化の記録

`python3 programs/biosim_observer/driver.py` の実測結果（`programs/biosim_observer/expected_runs.txt` とバイト単位完全一致）。

### 3.1 Run 1：通常自律運行（22 日間 — 記憶と適応、問い不発の対照）

生態系の軌道は段5b `biosim` と完全一致（`pop: 2 → 16 → 1 → 14 → 7`、形質 `fast 2 → hardy 7`）。

| 日程 | 操作 | Pop | 記憶 (`steps`, `prev→cur`, `peak`, `delta`, `streak`, `env`) | 選択された眺め (`focus`) | 眺めの中身 | 問い (`q`) |
|---|---|---:|---|---|---|---|
| Day 0 | `(init)` | 0 | `0, none→none, peak=0, init, streak=2, rich` | `summary` | 要約のみ（Env/Traits 省略） | `none` |
| Day 0 | `seed` | 2 | `1, none→2, peak=2, init, streak=3, rich` | `summary` | 要約のみ（Env/Traits 省略） | `none` |
| Day 1–2 | `advance_day` | 4 → 6 | `2..3, steady, streak=4..5, rich` | `summary` | 要約のみ（Env/Traits 省略） | `none` |
| Day 3–4 | `advance_day` | 10 → 16 | `4..5, 6→10→16, peak=16, surge, streak=0, rich` | **`detailed`** | **Env・Traits・MaxGen・Flow を展開** | `none` |
| Day 5 | `advance_day` | 14 | `6, 16→14, peak=16, steady, streak=1, poor` | **`detailed`** | 急変直後の警戒維持（`streak=1`） | `none` |
| Day 6 | `advance_day` | 2 | `7, 14→2, peak=16, crash, streak=0, harsh` | **`detailed`** | 急落展開（**`env=harsh` のため説明可能 → 問い不発**） | `none` |
| Day 7 | `advance_day` | 1 | `8, 2→1, peak=16, steady, streak=1, poor` | **`detailed`** | 崩壊直後の警戒維持（`streak=1`） | `none` |
| Day 8–17 | `advance_day` | 1 → 7 | `9..18, steady, streak=2..11, mild→rich` | **`summary`** | **2日連続安定で平常要約へ自動復帰** | `none` |
| Day 18–19 | `advance_day` | 10 → 14 | `19..20, 7→10→14, surge, streak=0, rich→mild` | **`detailed`** | 第2増殖波で再び詳細展開 | `none` |
| Day 20 | `advance_day` | 13 | `21, 14→13, steady, streak=1, poor` | **`detailed`** | 急変直後の警戒維持 | `none` |
| Day 21 | `advance_day` | 8 | `22, 13→8, crash, streak=0, harsh` | **`detailed`** | 第2急落（**`env=harsh` のため説明可能 → 問い不発**） | `none` |
| Day 22 | `advance_day` | 7 | `23, 8→7, steady, streak=1, harsh` | **`detailed`** | 警戒継続 | `none` |

- 焦点遷移: `Day 0:summary → Day 3:detailed → Day 8:summary → Day 18:detailed`
- 問い出現日数: **`[]`（0 日）**
- 純粋性: `observe_pure = 24/24`, `memory_pure = 24/24`, `live_pop_match = 24/24`

### 3.2 Run 2：説明不能事象の対照運行（10 日間 — Day 4 に正常環境下での急落）

Day 1–3 を通常運行した後、Day 4 に `silent_blight`（餌 `8`・水質 `9`［`env=rich`］を保ったまま `fast` 個体 8 体が消滅、`pop: 10 → 2`）が起き、Day 5–10 は再び通常運行する。

| 日程 | 操作 | Pop | 記憶 (`prev→cur`, `delta`, `env`) | 眺め (`focus`) | 問い (`q`) |
|---|---|---:|---|---|---|
| Day 0–2 | `seed`, `advance_day` | 2 → 4 → 6 | `init / steady`, `rich` | `summary` | `none` |
| Day 3 | `advance_day` | 10 | `6→10`, `surge`, `rich` | `detailed` | `none` |
| **Day 4** | **`silent_blight`** | **2** | **`10→2`, `crash`, `rich` (`food=8, water=9`)** | **`inquiry`** | **`QUESTION(why_unexplained_drop@day4)`** |
| Day 5–10 | `advance_day` | 3 → 5 → 7 → 12 → 18 → 17 | 回復・再増殖（`rich → mild → harsh`） | **`inquiry`** | **`QUESTION(why_unexplained_drop@day4)` 継続** |

- 焦点遷移: `Day 0:summary → Day 3:detailed → Day 4:inquiry`
- 問い出現日: **`[4, 5, 6, 7, 8, 9, 10]`**（Day 4 の `observe()` 実行トレースで実際に `-> Step: why_unexplained_drop` を通過、Day 3 までは不通過）
- 純粋性: `observe_pure = 12/12`, `memory_pure = 12/12`, `live_pop_match = 12/12`

### 3.3 同一世界状態での対照（適応の直接証拠）

#### (A) 制御プローブ（ビット単位で完全同一の `BioTank` 世界状態 × 異なる記憶履歴）

固定した世界状態: **Day 4（`Pop=16, Food=6, Water=7`, 生存個体 `BioTank.Organism#1..#16` 全 16 体が 3 ケース間でビット一致：`worlds_bit_identical = True`）**。引数 0 個の同一 `BioTank.Keeper.observe()` を呼んだ結果:

| プローブ条件（`Keeper` 内部記憶のみ相違） | `focus` | Env 表示 | Traits 表示 | 問い表示 | 純粋性 |
|---|---|---|---|---|---|
| `surge_history`（実運行 Day 0..4：`prev=10→16, delta=surge, streak=0, mystery=no`） | **`detailed`** | あり | あり | なし | `True` |
| `calm_history`（安定履歴：`prev=16→16, delta=steady, streak=3, mystery=no`） | **`summary`** | **なし** | **なし** | なし | `True` |
| `mystery_history`（未説明急落履歴：`mystery=yes, mystery_day=4`） | **`inquiry`** | あり | あり | **`why_unexplained_drop`** | `True` |

#### (B) 状態改変ゼロの運行間対照（いずれも `Pop = 2` の時点）

- Run 1 Day 0（`seed`）: `Pop=2, Env=rich` → **`summary`**（問いなし）
- Run 1 Day 6（`advance_day`）: `Pop=2, Env=harsh` → **`detailed`**（環境悪化で説明可能な崩壊のため問いなし）
- Run 2 Day 4（`silent_blight`）: `Pop=2, Env=rich` → **`inquiry`**（正常環境での急落のため `why_unexplained_drop` を掲示）

---

## 4. 未決事項（段6 以降の規範整理・裁定待ち）

1. **段3検査の精密化と `tests/test_boundary_v4.py` の規範調整**:
   - §1.2 の通り、本段では既存テスト `bypass_input_own_prop_write` を無変更で通すため `src/` を無変更とした。段6 の規範整理で「境界形の自己プロパティのみを書き換える記録写像は、世界介入ではないため入力点通過の対象外とする」規則を正式に採用し、`test_boundary_v4.py` の当該ケースを改訂すれば、入力点を一切持たない観測専用世界（アクアドーム）の境界形でも独立した記録ステップ（例: `mapping record_day()`）をそのまま記述できるようになる。
   - **裁定済み（2026-12-24、Captain、裁定シート項目10）**: 精密化を採用せず、現行の厳格規則を維持する。当該テストケースの改訂は行わない。
2. **「問い」用 `unknown` と入力点 `input` の静的検査上の分離**:
   - 現行仕様では `input command` はパーサ段で `UnknownDecl` に脱糖されるため、境界形内の `unknown why_unexplained_drop` と同じ `kind="Unknown"` になる。本プログラムでは構造上およびテストで「介入は `command` のみ、`observe` は `why_unexplained_drop` のみ」を厳守しているが、言語検査側でも `input` と一般の `unknown` を静的チェック2（入力点通過判定）上で区別すべきかは段6 で検討課題となる。
3. **記憶表現の拡張（スカラー要約から時系列リストへ）**:
   - 現行の `List<T>` は `List<Ref<Species>>` のみに限定されており、数値や文字列の履歴配列（`List<String>` やリングバッファ）は持てないため、本段では固定個数の要約プロパティ（直前値・最大値・連続安定日数・未説明異常フラグ）で記憶を表現した。長期トレンド回帰や複数日窓の統計を観測者内部で書くには、値リストまたは純粋な集約演算が将来拡張の候補となる。
