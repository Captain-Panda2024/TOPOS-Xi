# パターン1: 型付き合成による遷移

## 意図

遷移の列（運行表、手順、処理の流れ）の正しさを、実行してから確かめるのではなく、実行前に型だけで保証したい。順序の間違いは、実行時の事故ではなく静的なエラーとして弾く。

## 構造

- 状態を型として表す `space` を用意する（例: `EmptySection` と `OccupiedSection`）。
- 各遷移を、始点の型と終点の型を明記した `mapping` として宣言する（例: `enter(): EmptySection * Token -> OccupiedSection`）。
- 実行したい遷移の列を、呼び出しの連鎖として `path` に書く。
- 連鎖の正しさは、隣り合う終点の型と始点の型の一致だけで決まる。途中で型が合わなければ、その `path` は静的に拒否される。

## 実例

- `programs/token_block/normal.topology` — `schedule` の `path { enter -> leave -> enter -> leave }` が正当な合成として通過する。
- `programs/token_block/double_entry.topology` — `path { enter -> enter -> leave }` が `Composition Error`（`enter` は `EmptySection * Token` を期待するが直前の出力は `OccupiedSection`）として、`check` と `verify` の両方で静的に拒否される（実測済み）。
- `samples-v4/positive/07_dock_control.topology` — 係留バース管理で同型の合成を用いる小さな実プログラム。
- `samples-v4/positive/01_space_basics.topology`、`samples-v4/positive/02_qualified_reference.topology` — 合成の基本形と、完全名による外部の遷移の合成。
- `examples/07_category_composition.topology`、`examples/08_categorical_errors.topology` — 合成とその拒否の基礎例（同じ終端照合機構を使う）。

## 効力の範囲と限界

- **保証するもの**: 1つの `path` の中での隣接合成の端点一致。静的層（`check` の意味解析、`verify` の IR 検証、`c` の生成前チェック）で同じ機構により判定される。
- **保証しないもの**:
  - `match` の後のカーソル型は `None` にリセットされるため、`match` による分岐ディスパッチと型付き合成を1つの `path` に混在させると、後続の静的終端照合は失われる（`programs/token_block/TOKEN_BLOCK_NOTES.md` §4.7）。
  - 分岐先ごとの順序、並行に進む列の間の順序は、このパターンの対象外。
  - 値そのものへの条件（「列車数は2未満」のような性質）は型では表せない。それは「保存の宣言」（パターン4）の領分。

## 公理との関係

- 第4公理（合成）の直接の定石化である。`mapping` が始点型・終点型を持ち、正しさが端点の一致だけで決まるという規則を、そのまま設計の形にしたもの。
- 第1公理（二分）の射の側のパターンであり、対象の側の状態には触れない。
