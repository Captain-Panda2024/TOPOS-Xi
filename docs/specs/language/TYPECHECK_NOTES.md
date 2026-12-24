# TOPOS-Ξ 実装段「静的引数型検査と比較演算子の完成」実装注記（TYPECHECK_NOTES）

- **作成日**: 2026-12-24
- **位置づけ**: 前段プローブで実測された静的保証の穴（通常の写像呼び出しの引数型が言語全体で静的に検査されておらず、誤型リテラルが介入写像の仮引数を経由して入力点の先へ到達しうる）を塞ぐ実装段。力を増やす変更ではない。土台はブランチ `v4-foundation`（HEAD `e1e083b` の隔離コピー）。
- **指示（2026-12-24、Captain）**: 「続いてタスクを続けましょう。」（仕様: `TYPECHECK_SPEC.md`。UNDECIDED-INDEX 項目11の材料、FOUR_NOTES §6）
- **更新済み規範仕様**: `docs/specs/language/grammar-spec.md`（§0.1, §1, §2, §2.3, §2.5, §5.4, §5.5, §6.2, §6.5）。
- **新規テスト**: `tests/test_typecheck.py`（10ケース、全て通過。内訳は §5）。

---

## 1. 静的引数型検査（実装）

- 実装箇所: `src/compiler.py` の `SemanticAnalyzer._check_call_arguments` と、`src/verify.py` の独立検証層 `check_call_args`（二重化は従来通り維持）。
- 変更前: 仮引数の宣言型が `Ref`／`List` の場合か、参照経由呼び出し（`strict_arity`）の場合にしか実引数を照合しなかった。その他の型（`Number`／`String`／`Boolean`／名前付き型／積型）は無検査だった。
- 変更後: **全ての写像呼び出し地点で、明示された実引数の静的型を仮引数の宣言型と照合する**。対象はリテラル、演算式、呼び出しの結果、プロパティ参照、`select_one` の結果（`Ref<Species>`）、`count_of` の結果（`Number`）の全て。境界の内外を問わず一様に効く（呼び出し検証の共通経路 `_validate_expr_refs`／`analyze_path` を通るため、式位置・path ステップ位置・プロパティ初期値・`:=` 右辺・述語内部の呼び出しまで同じ規則になる）。
- リテラルの厳格さは、従来から型つき入力点の呼び出し地点で使われていた `strict_literals=True` に統一した（`Number` 仮引数への文字列リテラル、`String` 仮引数への数値リテラル、リテラルの `Boolean` 仮引数への代入は全て静的エラー）。
- これにより仕様の穴は塞がった: 境界形の介入写像 `apply(n: Number)` が内部で型つき入力点 `feed(n)` を呼ぶ形でも、呼び出し側が `apply("oops")` と書けば **apply の呼び出し地点**で静的に拒否される（入力点の先へ誤型値が到達しない）。`tests/test_typecheck.py` case6 がこの経路を固定する。
- 型推論側の付随修正: 宣言された未知（`unknown`）を指す識別子（局所名・完全名とも）の推論型が、従来は未知の名前そのものや `String` に化ける場合があったのを、型 `Unknown`（静的に定まらない）に統一した（`src/compiler.py` `_infer_type`、`src/verify.py` `infer_type`）。第8公理の「宣言済み未知は未解決として可視化する」扱いは不変（未知の使用記録・列挙は従来通り）。

## 2. 比較演算子の完成（実装）

- 字句（`src/lexer.py`）: 演算子パターンに `<=`／`>=`／`!=` を追加（2文字演算子を1文字より先に照合）。
- 構文（`src/parser.py`）: 比較の末尾解析（`_parse_cmp_tail`）と `invariant` の判別規則に3演算子を追加。比較が使える全ての場所（`invariant`、`match` の条件位置、`select_one`／`count_of` の述語、一般の真偽値位置＝プロパティ初期値・`:=` 右辺・括弧内式）で従来の `<`／`>`／`=` と同格に使える。連鎖比較（`a <= b <= c`）は従来通り構文エラー。
- 静的検査（`src/compiler.py` `_check_comparison_expr`、`src/verify.py` `check_comparison_expr`）: `<=`／`>=` は `<`／`>` と同じく両辺 `Number` を要求。`!=` は `=` と同じく両辺の型等価を要求。
- Python 実行（`src/compiler.py` `Interpreter._eval_comparison`／`_check_invariant`）: `<=`／`>=` は数値比較、`!=` は `=` の否定（数値なら数値等価、それ以外は型整合な値等価の否定）。
- C 変換（`src/codegen.py`、`src/runtime/topos_runtime.h`）: 生成コードは従来 `topos_cmp_op`／`topos_inv_check_cmp` へ演算子を `char` で渡していたため、2文字演算子を渡せるよう両関数の演算子引数を `const char *` へ変更し、生成側も文字列リテラルで渡すよう変更した。意味・判定は Python と同一（`tests/test_typecheck.py` case9 で実行出力バイト一致、違反時停止も両側 rc=1 で一致を実測）。

## 3. 採用した解釈

1. **リテラル厳格さは入力点検査と同一（strict）**: §1 の通り。根拠は既存の型つき入力点の呼び出し地点検査が既にこの厳格さだったこと（言語内の一貫性）。
2. **`!=` の静的規則は `=` の鏡像**（型等価要求、実行は `=` の否定）。`<=`／`>=` の静的規則は `<`／`>` の鏡像（`Number` 要求）。新しい規則を発明せず既存演算子の規則をそのまま拡張した。
3. **裸の比較式は path ステップ位置では従来通り受理しない**。これは既存の `<`／`>`／`=` からの不変事項であり、`path` 内の `=` 代入風記述を構文エラーとする既存規則（FOUR_NOTES §61、`test_shape_v4.py`）と整合させるためである。本段で変えたのは「受理される位置で使える演算子の集合」だけである。
4. **仮引数の宣言型が `Unknown`（未注釈型）の場合、照合対象外**とした。既存資産に該当する仮引数は存在しない（`grep ": Unknown"` 実測0件）。

## 4. 既存資産との衝突（実測・全件）

既存の `programs/`、`examples/`、`samples-v4/`、既存 `tests/` は一切変更していない。ベースライン（HEAD `e1e083b`、変更を stash した状態）との対比で、**新たに静的拒否されるようになった既存資産は次の2件のみ**であり、いずれも「従来は呼び出し引数が無検査だったために通っていた、宣言型と実引数型の不一致」である。黙って緩めず、Captain 裁定待ちとして記録する。

### 衝突1: `examples/14_real_lexer.topology` 15:13

- 箇所: `mapping main` の path ステップ `process_char(input)`。
- 内容: プロパティ `input: String`（3行目）を、仮引数 `stream: SourceStream` を持つ `RealLexer.process_char`（8行目）へ渡している。
- エラー（check）: `Type Mismatch in 'main' at 15:13: Expected SourceStream for parameter 'stream' of 'RealLexer.process_char', got String`（verify も同内容）。
- ベースライン: check=0（通過）。変更後: check=1／verify=1。
- 備考: 実行時の `SourceStream` の実体は文字列であり `read_char` は文字列を消費するが、型系に `String` から `SourceStream` への互換宣言は存在しない。
- 影響する既存テスト: `tests/test_examples.py`（失敗）、`tests/test_c_stage4.py`（失敗）。
- 裁定候補（未決定）: (a) 例側のプロパティ型を `SourceStream` へ直す（資産変更、別途承認）、(b) `String`→`SourceStream` の互換を言語規則として宣言する、(c) その他。

### 衝突2: `examples/16_bootstrap_lexer.topology` 36:29

- 箇所: `mapping tokenize` の `match` case `_` 内の再帰呼び出し `tokenize(pair(rest_stream, next_pos))`。
- 内容: `pair(...)` の結果型は `SourceStream * Position` だが、仮引数 `state` の宣言型は `LexerState`。
- エラー（check）: `Type Mismatch in 'case _' at 36:29: Expected LexerState for parameter 'state' of 'BootstrapLexer.tokenize', got SourceStream * Position`（verify も同内容）。
- ベースライン: check=0（通過）。変更後: check=1／verify=1。
- 備考: stdlib `src/stdlib/compiler.htf` は `LexerState` を `[CLASS: SourceStream * Position]`・「The product space representing the current state of lexical analysis」と定義するが、核の型等価は構文的一致であり型別名は核に含めない（grammar-spec §3）。また `StdLibLoader` の CLASS 正規表現は積型形を捕捉しておらず、この定義は型等価の材料として実装上どこにも接続されていない。`examples/17_vocabulary_lexer.topology` は `LexerState` 型の局所プロパティを経由する書き方をしており衝突しない（変更後も通過）。
- 影響する既存テスト: `tests/test_examples.py`（失敗）、`tests/test_c_stage4.py`（失敗）。
- 裁定候補（未決定）: (a) stdlib の CLASS 積型定義を型等価へ展開する言語変更を行う、(b) 例16を例17と同じ宣言名経由の書き方へ直す（資産変更、別途承認）、(c) その他。

### 衝突しなかった範囲（実測）

- `programs/` 全8プログラム、`samples-v4/positive/` 全11本: 変更後も check／verify 通過。
- `examples/` の他の失敗（02, 07, 08, 10, 11, 12）はベースラインでも同一内容で失敗する既存の意図的エラー例であり、本段の変更とは無関係。`programs/token_block/double_entry.topology`、`samples-v4/negative/` 全6本も同様（従来通りの拒否）。
- 既存テスト23本の結果: **21本通過、2本失敗**（`test_examples.py`、`test_c_stage4.py`。失敗理由は上記衝突1・2のみで、両ファイルとも14／16の例に起因する）。

## 5. 新規テストの内訳（tests/test_typecheck.py、10/10 通過）

| ケース | 内容 | 結果 |
|---|---|---|
| case1 | 正しい型の呼び出し（リテラル／演算式／呼び出し結果／プロパティ参照／積型）通過＋Python/C 一致 | PASS |
| case2 | 誤型リテラルの静的拒否（境界外。文字列→Number、数値→String、数値・文字列→Boolean） | PASS |
| case3 | 誤型の式の静的拒否（プロパティ参照、演算結果、比較結果、積型の成分入替） | PASS |
| case4 | 誤型の呼び出し結果の静的拒否（直接・連鎖） | PASS |
| case5 | `select_one` 結果（`Ref<Species>`）／`count_of` 結果（`Number`）の型照合と誤型拒否 | PASS |
| case6 | 値つき入力点の先への誤型到達の遮断（介入写像の仮引数経由＝仕様の穴、境界内呼び出しの誤型リテラル） | PASS |
| case7 | 宣言された未知から来る値は型 `Unknown` として照合対象外（§6 未決1の解釈を固定） | PASS |
| case8 | `<=`／`>=`／`!=` の意味（境界値含む14組、文字列・真偽値の `!=` 含む、Python） | PASS |
| case9 | 全位置（invariant／match 条件／述語／真偽値位置）での使用＋Python/C バイト一致（動的述語部は Python 実行＋静的検査） | PASS |
| case10 | 比較の静的拒否（非数値 `<=`／`>=`、型不一致 `!=`、連鎖比較の構文エラー） | PASS |

## 6. 未決事項（Captain 裁定待ち）

1. **宣言された未知から来る値の型**: 現解釈は「型 `Unknown`（静的に定まらない）として引数照合の対象外」。値つき入力点を値として使った結果（例: `take(feed(n))`）も同じ扱いである。入力点自身の引数は宣言型で検査されるが、その「結果」には宣言された戻り型が存在しないため、これ以上静的に締める材料が言語内に無い。締める場合は入力点への戻り型宣言の追加（言語変更）が要る。
2. **暗黙の `cv` 渡し**: 仮引数への暗黙の現在の値（`cv`）の受け渡しは明示実引数ではないため本検査の対象外とし、始点型との合成検証のみが担う（従来設計）。始点型を宣言しない写像では、最初の仮引数の型と `cv` の型の照合は行われない。
3. **stdlib 外部遷移の呼び出し引数**: `token`／`init_pos`／`read_char`／`advance_pos` 等の核 stdlib 外部遷移と `pair`／`fst`／`snd` は「写像呼び出し」ではなく組み込み語彙として従来の個別規則のまま（本検査の対象外）。対象に含めるかは別途裁定を要する。
4. **衝突1・2の扱い**（§4 の裁定候補）。

---

## 7. 変更ファイル

- `src/lexer.py`（字句: `<=`／`>=`／`!=`）
- `src/parser.py`（構文: 比較末尾・invariant 判別）
- `src/ast_nodes.py`（`ComparisonExpr.op` のコメント更新のみ）
- `src/compiler.py`（引数型検査の全面化、未知の推論型統一、比較の静的検査・Python 実行・invariant 実行）
- `src/verify.py`（同規則の IR 独立検証側の鏡像実装）
- `src/codegen.py`（比較演算子を C 文字列として受け渡し）
- `src/runtime/topos_runtime.h`（`topos_cmp_op`／`topos_inv_check_cmp` の演算子引数を `const char *` 化し新演算子を実装）
- `tests/test_typecheck.py`（新規）
- `docs/specs/language/grammar-spec.md`（両件を反映）
- `docs/specs/language/TYPECHECK_NOTES.md`（本書、新規）

`UNDECIDED-INDEX.md` には触れていない（統合担当の仕事）。コミットはしていない（統合は別担当）。

---

## 8. 追記（段1資産修正に伴うテスト固定値の追随、再実測）

§4 の衝突1・2は、閉じ側台帳の裁定 R24（検査が正しく資産が間違っている場合は資産を直す）により段1で資産側を修正した。あわせて R34 の非網羅 match 修正も行った。その結果、資産の形を固定値で埋め込んでいたテスト3箇所が実態とずれ、再実測により追随させた。これは裁定変更に伴う期待値の追随（数値演算段の表示期待値の前例と同種）であり、意味論の変更ではない。

- AST ノード総数（examples 17件）: 278 → 281（+3）。内訳: `examples/06_match.topology` の `_` ケース追加 +1、`examples/16_bootstrap_lexer.topology` の next_state 宣言 +2、`examples/14_real_lexer.topology` は型名の付け替えのみ ±0。
- 追随箇所: `tests/test_parser_stage2.py`（278→281）、`tests/test_invariant_stage5.py`（278→281）、`tests/test_ir_stage3.py`（06_match のケース列 `["0", "1"]`→`["0", "1", "_"]`）。
