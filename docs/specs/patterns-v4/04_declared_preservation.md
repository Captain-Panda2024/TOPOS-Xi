# パターン4: 保存の宣言

## 意図

「壊れないこと」を、書き手の暗黙の期待や読み手の注意に任せず、宣言としてコードの中に置き、機械に検証させたい。検証できない性質については、検証できたふりをせず、その旨を明記させたい。

## 構造

- 保存したい性質を、状態を持つコンテナ（`space`／`shape`）の `properties` の中に `invariant` として宣言する。
  - 述語の形: `invariant preserves_euler_characteristic()`
  - 比較の形: `invariant occupied_trains < 2`
  - 引数を取る形: `invariant monotonic(seq)`
- 検証は層に分かれる。型に紐づいて静的に判定できるものは静的に検証される。残りは実行時に、コンテナの初期化直後と各 `mapping` の終了後に検査され、違反は `[Invariant] Violation` として実行を止める。
- 宣言された性質のうち検証できないものは、黙って成功とされず「未検証（unverified）」として明記・列挙される。

## 実例

- `samples-v4/positive/06_invariant_static.topology` — `preserves_euler_characteristic()` が静的検証だけで通過する（`Torus` と `KleinBottle` のオイラー標数はともに 0）。
- `programs/token_block/invariant_break.topology` — 宣言に反する初期値（`occupied_trains = 2`）が、実行時に違反として停止する。Python インタプリタと C の双方で同じ違反が報告される（実測済み）。
- `programs/token_block/normal.topology` と `samples-v4/positive/07_dock_control.topology` — 各状態空間に宣言された invariant が正常運行の下で保持される。
- `tests/fixtures_stage5/` — 静的検出と実行時検出の検証用フィクスチャ群（段5で静的検出 2/2、実行時検出は Interpreter 3/3・C 3/3、さらに token_block 側で非空虚性 3/3 を実測）。

## 効力の範囲と限界

- **保証するもの**: 宣言された `invariant` のうち検証可能なものについて、静的または実行時の違反検出。検出は Python と C の両経路で一致する。
- **保証しないもの**（`programs/token_block/TOKEN_BLOCK_NOTES.md` §4 の実測に基づく）:
  - 核には可変状態への再代入と算術の中置式が無いため、`invariant` の実行時検査は宣言された初期値と不変の維持の検査に留まる。「遷移のたびに値がどう変わるか」の追跡はできない。
  - `monotonic` は非減少（`cur >= prev`）の判定であり、重複した番号（`1 -> 1 -> 2`）を通す。狭義の単調増加は表現できない。
  - 検証できない性質については、違反の検出ではなく「未検証」の明記が保証の全てである。宣言しただけでは検証されたことにはならない。

## 公理との関係

- 第7公理（保存の明示）の直接の定石化である。保存する性質は宣言されなければならず、検証できないものは「未検証」と明記される、という規則をそのまま設計の形にしたもの。
- 第5公理（状態と遷移の分離）を前提とする。状態を持つのは `properties` だけであり、保存の宣言もその場所に置かれる。
