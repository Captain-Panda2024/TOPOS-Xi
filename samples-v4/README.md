# TOPOS-Ξ v4 サンプル集（samples-v4）

v4 の核に適合したサンプルコード集。v3 時代の仕様文書に埋まっていたコード片（監査文書 `docs/specs/language/FRAGMENT_AUDIT.md` で21件を分類済み）と同じ役割を、現行実装で検証済みの形で用意したもの。

全サンプルは `tests/test_v4_samples.py` で固定されている。positive は全件 `check` を通り、実行可能なものは `run` の結果まで、C 変換が可能なものは C 出力のバイト一致まで検証する。negative は全件、明記した理由と段階（構文／意味）で拒否されることを検証する。

## 収録範囲と範囲外

含むもの: 核の規則（space／properties／mapping／path、完全名、shape と入れ子、状態アクセスの所有限定、名前衝突、invariant の静的検証）を示すサンプル。

含まないもの:

- **未実装の領域は含まない。** `unknown` 宣言と状態正本の一本化は現行実装に無いので、それらに触れるサンプルは作っていない
- 量子（拡張）のサンプルは作っていない
- ジェネリクス等の拡張構文（監査分類 A）は収録していない。拡張は核の外であり、必要になった時点で別途裁定する

## positive（通るサンプル）

| ファイル | 示す規則 | v3 コード片との対応 |
|---|---|---|
| `01_space_basics.topology` | 文法 §2.1／§2.3／§2.4: space・properties・mapping／path の基本、自コンテナの properties の局所名参照 | — |
| `02_qualified_reference.topology` | 第6公理・細部の決定2（文法 §4.1）: 完全名による外部参照 | — |
| `03_shape_basic.topology` | 核の決定1・細部の決定1（文法 §2.2）: shape の基本、完全名 `World.Inn.check_in` での到達 | — |
| `04_nested_shape.topology` | 第2公理（包含の再帰）・第6公理: 入れ子 shape と完全名 `World.Dungeon.Room.look` | — |
| `05_nested_mapping.topology` | 第2公理（文法 §2.4）: 入れ子 mapping、局所名と完全名 `Calc.run.shout` の両方での呼び出し | — |
| `06_invariant_static.topology` | 第7公理: 静的に検証できる invariant（`preserves_euler_characteristic()`） | — |
| `07_dock_control.topology` | 第4公理（端点一致による合成）・第5公理・第7公理: `programs/token_block` と同種の小さな実プログラム（係留バース管理） | — |
| `08_basic_shape_v4.topology` | shape の基本（v4 の正しい形） | `core-language-spec.md` §2.1 の `shape BasicShape`（監査 #1、そのまま通過）の意図を、拡張側の型（`Topology<Number>`、`Observable<Boolean>`）を核の型に置き換え、実行可能な完全なプログラムとして書き直した |
| `09_example_shape_v4.topology` | shape と mapping の正しい形 | `core-language-spec.md` §3.2 の `shape ExampleShape`（監査 #2、分類 B）の意図を、欠陥2点（予約語 `transform` の mapping 名使用、path の欠如）を正して書き直した |
| `10_type_checker_v4.topology` | shape 内の mapping 連鎖 | `type-system-spec.md` §3.1 の `shape TypeChecker`（監査 #7）と `operator-spec.md` §3 の `shape TypeChecker`（監査 #18）の意図を、全ステップを実在の mapping として定義し実行可能に書き直した |
| `11_error_handler_v4.topology` | shape の配置と mapping 連鎖 | `type-system-spec.md` §4.2 の `shape ErrorHandler`（監査 #13、分類 C）の意図を、space の中へ配置して書き直した |

### 06 の C トレースについて

`06_invariant_static.topology` の型名だけの path（`Torus -> KleinBottle`）では、現在値を持たない stdlib 名の裸ステップは、その名前文字列自身を値とする。これは Python インタプリタと生成 C の両方で同じであり、実行トレースはバイト一致する。テストは全 positive サンプルについてバイト一致を固定している。

## negative（落ちるサンプル）

各ファイルの冒頭コメントに、落ちる理由と違反する規則を明記してある。

| ファイル | 段階 | 違反する規則 |
|---|---|---|
| `01_unqualified_external_ref.topology` | 意味 | 細部の決定2（文法 §4.1）: 他コンテナの mapping を局所名で参照した |
| `02_name_collision.topology` | 意味 | 細部の決定4（文法 §4.3）: 同一コンテナ内で property 名と mapping 名が衝突した |
| `03_cross_container_property.topology` | 意味 | 細部の決定3（文法 §4.2）: 他コンテナの properties を完全名で直接参照した |
| `04_reserved_word_mapping.topology` | 構文 | 文法 §1・§2.4: 予約語 `transform` を mapping 名に使った（監査分類 B の欠陥1） |
| `05_missing_path.topology` | 構文 | 文法 §2.4: mapping に必須の path ブロックが無い（監査分類 B の欠陥2） |
| `06_toplevel_shape.topology` | 構文 | 文法 §2.1: トップレベルに shape を置いた（監査分類 C の配置規則） |
