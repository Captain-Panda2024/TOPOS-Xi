# TOPOS-Ξ 言語核凍結宣言（第1段）

宣言日: 2026-12-21。工程表第1段「言語核の凍結」。
規範: `grammar-spec.md` v3.1（Frozen Core）。正本実装: `src/compiler.py` ＋ `topos.py`。

## 1. 凍結する核

核は3点である。

1. **space ＝ 状態の器**。プログラムは space の列。space が型付き状態と遷移を束ねる。
2. **properties ＝ 型付き状態**。space と mapping が持つ状態宣言。初期値は
   リテラル・識別子・呼び出しのいずれか。
3. **mapping ＋ path ＝ 遷移連鎖**。mapping は名前付き遷移（引数・始点型・終点型を
   宣言できる）。path は現在の値 cv を左から右へ渡すステップ連鎖。

核に含める補助構文: match（分岐）、lambda（匿名遷移ステップ）、積型 `A * B` と
`pair` / `fst` / `snd`、パラメータ付き型 `Name<T, ...>`（`Topology<T>` / `Quantum<T>`
を含む）、properties 内の関数呼び出し、再帰（mapping 呼び出し）。

型は Boolean / Number / String / Qubit と、space 名・stdlib ENTITY 名等の名前付き型。

凍結の意味: 第2段（パーサ独立）以降は本書と grammar-spec v3.1 を前提に進める。
核の構文・意味論を変える変更は、凍結の改訂として明示し、examples 17本の
期待表（`examples/EXPECTED.md`）への影響を測ってから入れる。

## 2. 核の外（拡張）

次は拡張であり、核の凍結対象ではない。記述が既存仕様書にあっても規範ではない。

- `shape` 定義、予約語 `quantum` / `topology` / `transform` / `verify` の構文
- 保存性質の宣言構文 `invariant`（第5段で最小形を導入済み。§6 参照。それ以外の性質体系は拡張のまま）
- `Observable<T>`、`Collection<T>`、依存型、型推論、部分型、別名
- 量子ゲート体系、圏論の高度な構成（Functor・自然変換は stdlib の名前のみ）
- 自己ホスティング（Phase 8）、TQFT（Phase 9）
- stdlib 仕様のうち `.htf` 実装がないもの（database / network / security /
  concurrency / event / io 等）
- 既存仕様書の位置づけ: `grammar-spec.md` v3.1 が核の規範。
  `core-language-spec.md`、`type-system-spec.md`、`operator-spec.md`、
  `namespace-spec.md`、`memory-model-spec.md` および `docs/specs/` 配下の
  その他の仕様書は、核と重なる部分では grammar-spec v3.1 が優先し、
  それ以外は拡張の設計メモとして扱う。

## 3. 仕様と実装の食い違いの裁定

実装（`src/compiler.py`）と examples 17本から実使用構文を全て抽出し、
旧仕様書と突き合わせた。裁定は次の通り。「仕様を直す」は grammar-spec v3.1 に
反映済み。「実装を正とする」は現状の挙動を意味論として明文化したもの。

| # | 食い違い | 裁定 | 理由 |
|---|---|---|---|
| 1 | match・lambda・積型・引数付き mapping・mapping の型注釈・properties 内呼び出しが旧 grammar-spec にない | 仕様を直す | examples 04〜17 で実使用。実装が先行していた |
| 2 | 旧仕様の shape 定義が実装にない | 拡張へ分離 | 予約語のみで構文・意味論とも未実装。examples にもない |
| 3 | 旧仕様の `Topology<T>` / `Quantum<T>` が専用構文として書かれている | 一般形に統一 | 実装は任意の `Name<T, ...>` を読む。専用扱いは代入検証の免除のみ |
| 4 | 「関数型 `A -> B`」 | 存在しないと明記 | 実装の `->` は mapping 型注釈・path 連鎖・match case のみ。一般の型式ではない。棚卸しの記述を訂正 |
| 5 | Boolean / Number / String が型名かつキーワード | 実装を正とする | Lexer のキーワード集合に含まれる。型名の位置でのみ使う |
| 6 | 文字列 `"\n"` が改行でない | 実装を正とし明文化 | エスケープ処理がなく2文字。examples 15 と `advance_pos` がこの前提で動いている |
| 7 | path の `->` 省略・末尾 `->` が通る | 実装を正とし、正書法を併記 | examples は全て `->` 形式。厳格化は第2段のエラー位置整備と合わせて判断 |
| 8 | 空の path が構文上読める | 意味論でエラーと明記 | SemanticAnalyzer が弾く。現状通り |
| 9 | 初期値のない property は型の存在を検証しない | 実装を正とし明文化 | Sphere 等 stdlib 型の宣言がこの前提。検証強化は意味を変えるため §4 |
| 10 | lambda / match の後の型カーソルが不定になる | 実装を正とし明文化 | 和型がないため。後続の合成検証は行われない |
| 11 | Measurement が cv を更新しない場合がある（examples 05/06 の None） | 実装を正とし明文化 | 04 との不整合の正体はこれ。挙動変更は §4 |
| 12 | 入口が `main` 固定で、なければ無実行（examples 03） | 実装を正とし明文化 | 変更は §4 |
| 13 | 再帰深さ上限10 | 実装を正とし明文化 | 言語仕様か実装制限かは §4 |
| 14 | stdlib `.htf` が言語構文でない | データ形式として明記 | ENTITY 宣言の読み込みであり、TOPOS-Ξ ソースではない |
| 15 | 外部関数の実体が4つ（token / init_pos / read_char / advance_pos）だけ | 実装を正とし明文化 | 他の外部遷移は素通り。実体の追加は拡張 |
| 16 | 旧 core-language-spec の Observable / Collection / 依存型 / 型推論 | 拡張へ分離 | 実装・examples ともにない |
| 17 | README の CMake / C++20 ビルド手順 | 主張のみとして凍結対象外 | 実体は Python 実装。README 修正は本段の範囲外（別途） |

## 4. Captain 裁量級の残件（変更せず一覧化）

言語の意味を変えるため、本段では変更していない。裁定があれば凍結の改訂として入れる。

1. **match の網羅性**: 現状は一致する case がなければ素通り（cv 不変）。
   工程表の当初案は「網羅でなければエラー」。エラー化すると examples 14
   （"A"/"B" のみで残り入力が尽きる形）等の合否が変わり得る。
2. **未定義ステップ名・未定義呼び出しの素通り**: `end` や未定義名は検証も
   実行も素通りする。`end` を核の語彙として定義するか、未定義をエラーに
   するか。CRPG の未定義ステップ連鎖（process_input 等）は素通りに依存している。
3. **space 内の未知トークンの読み飛ばし**: パーサは space 内で mapping 以外の
   トークンを黙って読み飛ばす。shape 等を書くと部分的に解釈される危険がある。
   厳格化は第2段（パーサ独立・エラー位置）と同時が自然。
4. **lambda パラメータへの値束縛**: 現状は宣言のみで値が渡らない。
   cv を束縛するか。
5. **Measurement の cv 更新**: cv が量子状態でない場合に測定結果を cv とするか。
6. **再帰深さ上限10**: 言語仕様とするか、実装制限として外すか。
   examples 16/17 の lexer 再帰は入力長に比例するため、上限が実用上の制約になる。
7. **入口名 `main` の固定**: 引数で指定可能にするか、無ければエラーにするか。
8. **初期値のない property の型検証**: 未知の型名をエラーにするか。
9. **path の `->` 省略の厳格化**: 正書法のみを許すか。

## 5. 合格条件との照合

- 改訂仕様の BNF で examples 17本全てが説明できること、
  仕様にない構文が examples に残っていないこと:
  `tests/test_grammar_coverage.py` が examples 17本からキーワード・構文要素を
  機械的に抽出し、grammar-spec v3.1 に全て現れることを検証する。
- 回帰不変: `tests/test_examples.py`（check 17/17 期待通り、run 11/11 終了0）。
  本段は仕様書のみの変更で、実装は触っていない。

## 6. 第5段改訂（2026-12-22）: `invariant` の導入

工程表第5段「保存性質の検証」として、第1段凍結時点で予定されていた言語拡張である `invariant` 宣言構文の最小形を導入し、`grammar-spec.md` を v3.2 に改訂した。

- **導入した最小形の範囲**:
  - 字句: キーワード `invariant` を追加（キーワード9語）。他の字句規則は不変。
  - 構文: `properties` ブロック内で property 定義と混在する `invariant <predicate_call | comparison>`。
  - 組み込み predicate（閉じた集合2種）: 静的検証専用の `preserves_euler_characteristic()` と、実行時単調性検証の `monotonic(<name>[, <field>])`（`<field>` は `line` / `column` / `offset`）。
  - comparison 形: `value_or_call ('<' | '>' | '=') value_or_call`（実行時検証）。
  - 検証層: `SemanticAnalyzer` による整形性検証、IR 上の独立静的検証層 `src/verify.py`（および `topos.py verify`）、`Interpreter` および生成 C99 での実行時アサーション。
- **回帰と互換性**: `invariant` を含まない既存プログラム（`examples/` 17本）の AST ノード数・IR ノード数・`check` / `run` / `ir` / `c` の挙動と出力は不変。
- **未検証事項・未決事項**: 設計判断、実測結果、未検証項目および第3段・第4段未決事項との関係はリポジトリ直下の `STAGE5_NOTES.md` に記録する。
